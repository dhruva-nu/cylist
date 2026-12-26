"""The change that has been read back, and the one yes that makes it.

Board voice writes nothing until the person agrees, aloud or with the button.
Those two arrive in different processes, so a waiting change is a row, and
whoever turns it from waiting to confirmed is the only one who makes it: the
claim is one conditional UPDATE, and the loser of a race finds nothing waiting.

**The claim and the write are one transaction.** Either the change is made and
its row says so, or neither happened. A write the server refuses is undone to
a savepoint and its row cancelled, because the refusal has to be remembered
even though the change is not.

What is written is the caller's: :data:`Applier` is handed in, so this module
decides *whether* and knows nothing of cards.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.core.clock import now
from app.core.errors import AppError, ConflictError, NotFoundError
from app.db import attempt
from app.models.voice import (
    VoiceDecider,
    VoiceProposal,
    VoiceProposalKind,
    VoiceProposalStatus,
    VoiceSession,
)
from app.services.voice.liveness import unvouched

type Applier = Callable[[AsyncSession, Principal, VoiceProposal], Awaitable[bool]]
"""Makes the change as this person, in this transaction, and says whether it
did. ``False`` means what was read back is no longer so and nothing was
written. An :class:`~app.core.errors.AppError` is the server refusing it."""


class Outcome(StrEnum):
    MADE = "made"
    STALE = "stale"
    """The card changed after it was read back. Nothing was written."""

    REFUSED = "refused"
    """The server would not make it; :attr:`Decision.refusal` is its reason."""

    CANCELLED = "cancelled"

    TOO_SOON = "too_soon"
    """The yes was in the same breath as the request, or before the read-back.
    The change is still waiting."""

    ALREADY_DECIDED = "already_decided"
    """Somebody got there first: the other of voice and button, a newer
    request, or the session ending. :attr:`Decision.status` says which way."""


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    status: VoiceProposalStatus
    """What the change is now."""

    refusal: AppError | None = None


async def propose(
    session: AsyncSession,
    voice_session_id: UUID,
    kind: VoiceProposalKind,
    *,
    payload: dict[str, Any],
    precondition: dict[str, Any],
    read_back_turn: int,
) -> VoiceProposal:
    """Hold a change for a yes, dropping whatever was waiting before it.

    The session's row is locked first, which is what :mod:`.sessions` updates
    to end one: a change can therefore not slip in behind the ending that
    should have dropped it.

    Raises:
        ConflictError: if the session is over.
    """
    live = await session.scalar(
        select(VoiceSession.id)
        .where(VoiceSession.id == voice_session_id, VoiceSession.ended_at.is_(None))
        .with_for_update()
    )
    if live is None:
        raise ConflictError("That voice session is over.")
    await drop_waiting(session, VoiceProposal.voice_session_id == voice_session_id)
    proposal = VoiceProposal(
        voice_session_id=voice_session_id,
        kind=kind,
        payload=payload,
        precondition=precondition,
        read_back_turn=read_back_turn,
    )
    session.add(proposal)
    await session.flush()
    return proposal


async def confirm_aloud(
    session: AsyncSession, principal: Principal, proposal_id: UUID, *, turn: int, apply: Applier
) -> Decision:
    """Make the change because the person said yes, in a later turn of the call
    than the one it was read back in."""
    return await _confirm(
        session,
        principal,
        proposal_id,
        VoiceDecider.VOICE,
        apply,
        VoiceProposal.read_back_turn < turn,
    )


async def confirm_with_button(
    session: AsyncSession, principal: Principal, proposal_id: UUID, *, apply: Applier
) -> Decision:
    """Make the change because the person pressed its button."""
    return await _confirm(session, principal, proposal_id, VoiceDecider.BUTTON, apply)


async def _confirm(
    session: AsyncSession,
    principal: Principal,
    proposal_id: UUID,
    decider: VoiceDecider,
    apply: Applier,
    *conditions: ColumnElement[bool],
) -> Decision:
    # A second yes waits here on the first one's row lock. When that commits,
    # Postgres tests these conditions again against what it wrote.
    proposal = await session.scalar(
        update(VoiceProposal)
        .where(
            VoiceProposal.id == proposal_id,
            VoiceProposal.status == VoiceProposalStatus.WAITING,
            _belongs_to(principal, live=True),
            *conditions,
        )
        .values(status=VoiceProposalStatus.CONFIRMED, decided_by=decider, decided_at=now())
        .returning(VoiceProposal)
        .execution_options(populate_existing=True)
    )
    if proposal is None:
        return await _not_claimed(session, principal, proposal_id)

    refusal: AppError | None = None
    try:
        async with attempt(session):
            made = await apply(session, principal, proposal)
    except AppError as exc:
        made, refusal = False, exc
    if made:
        return Decision(Outcome.MADE, VoiceProposalStatus.CONFIRMED)

    status = VoiceProposalStatus.STALE if refusal is None else VoiceProposalStatus.CANCELLED
    await session.execute(
        update(VoiceProposal)
        .where(VoiceProposal.id == proposal_id)
        .values(status=status, payload={}, precondition={})
    )
    return Decision(Outcome.STALE if refusal is None else Outcome.REFUSED, status, refusal)


async def cancel(
    session: AsyncSession, principal: Principal, proposal_id: UUID, by: VoiceDecider | None
) -> Decision:
    """Drop a waiting change because the person said no, or pressed Cancel; or, with
    nobody it was decided ``by``, because they went on to something else."""
    dropped = await drop_waiting(
        session,
        VoiceProposal.id == proposal_id,
        _belongs_to(principal, live=False),
        decided_by=by,
    )
    if not dropped:
        return await _not_claimed(session, principal, proposal_id)
    return Decision(Outcome.CANCELLED, VoiceProposalStatus.CANCELLED)


async def waiting(session: AsyncSession, voice_session_id: UUID) -> VoiceProposal | None:
    """The change a session is waiting on a yes for, if there is one."""
    found: VoiceProposal | None = await session.scalar(
        select(VoiceProposal).where(
            VoiceProposal.voice_session_id == voice_session_id,
            VoiceProposal.status == VoiceProposalStatus.WAITING,
        )
    )
    return found


async def drop_waiting(
    session: AsyncSession, *which: ColumnElement[bool], decided_by: VoiceDecider | None = None
) -> int:
    """Cancel the waiting changes these conditions name, and forget their words."""
    dropped = await session.scalars(
        update(VoiceProposal)
        .where(VoiceProposal.status == VoiceProposalStatus.WAITING, *which)
        .values(
            status=VoiceProposalStatus.CANCELLED,
            decided_by=decided_by,
            decided_at=now(),
            payload={},
            precondition={},
        )
        .returning(VoiceProposal.id)
        .execution_options(synchronize_session=False)
    )
    return len(dropped.all())


def _belongs_to(principal: Principal, *, live: bool) -> ColumnElement[bool]:
    """That the change was read back to this person — and, with ``live``, in a
    session that is still going. One whose worker has died is not, though the
    sweep may take a minute more to say so."""
    owned = exists().where(
        VoiceSession.id == VoiceProposal.voice_session_id,
        VoiceSession.person_id == principal.person_id,
    )
    return owned.where(VoiceSession.ended_at.is_(None), ~unvouched(now())) if live else owned


async def _not_claimed(session: AsyncSession, principal: Principal, proposal_id: UUID) -> Decision:
    """Why there was nothing to decide.

    Somebody else's change is missing rather than forbidden, so an id cannot
    be tried to see whether it exists.
    """
    status = await session.scalar(
        select(VoiceProposal.status).where(
            VoiceProposal.id == proposal_id, _belongs_to(principal, live=False)
        )
    )
    if status is None:
        raise NotFoundError("No change of yours is waiting with that id.")
    if status is VoiceProposalStatus.WAITING:
        lost = ~_belongs_to(principal, live=True)
        if await drop_waiting(session, VoiceProposal.id == proposal_id, lost):
            return Decision(Outcome.ALREADY_DECIDED, VoiceProposalStatus.CANCELLED)
        return Decision(Outcome.TOO_SOON, status)
    return Decision(Outcome.ALREADY_DECIDED, status)

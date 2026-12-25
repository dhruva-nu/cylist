"""Who is in a voice session, and whether it is still going.

The app starts and ends sessions; the voice worker answers them. Neither can
see the other's memory, so the row is the truth of both: ending one is writing
``ended_at``, and the worker, which looks every second or so, hangs up.

**One live session per person**, kept by a partial unique index. Starting board
voice in a second tab moves it there. A live meeting is not moved: a room is
being listened to, so anything else is refused until it is paused or ended.

**A row is only live while somebody vouches for it.** The worker stamps
``seen_at`` on the calls it holds. A row nobody has stamped for
:data:`LOST_AFTER` is a page that never connected or a worker that died, and
must not lock its person out of voice — so it does not count here, whether or
not the sweep has ended it yet.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.auth.principal import Principal, principal_of
from app.auth.scopes import parse_scopes
from app.core.clock import now
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    Reason,
    ServiceUnavailableError,
)
from app.core.timezones import zone_for
from app.db import Database
from app.models.activity import Channel
from app.models.api_token import ApiToken
from app.models.person import Person
from app.models.project import ProjectMember
from app.models.voice import VoiceEndReason, VoiceKind, VoiceProposal, VoiceSession
from app.services.voice import proposals
from app.services.voice.gateway import VoiceUnavailableError, Voqalize

logger = logging.getLogger(__name__)

STAMP_EVERY = timedelta(seconds=15)
"""How often the worker vouches for the calls it holds."""

LOST_AFTER = timedelta(seconds=60)
"""How long an open row goes unvouched for before it stops counting. Also what
a page has to connect in, which takes a second or two when it works."""

FINISH_WITHIN = timedelta(seconds=15)
"""How long after a meeting's session ends the worker may still write down
what it heard before the end."""

type MeetingTitle = Callable[[AsyncSession, UUID], Awaitable[str | None]]
"""Reads a meeting's title. Handed in, because meetings are another part of
Cylist's and this one only has to name them."""


async def untitled(_session: AsyncSession, _meeting_id: UUID) -> str | None:
    """The :data:`MeetingTitle` of a caller that has none to give."""
    return None


@dataclass(frozen=True)
class Started:
    voice_session: VoiceSession
    connect: dict[str, Any]
    """Voqalize's answer, for the browser. Holds the session's token: pass it
    on and keep it nowhere."""


@dataclass(frozen=True)
class Live:
    voice_session: VoiceSession
    meeting_title: str | None


# --- The app's side ---------------------------------------------------------


async def start(
    database: Database,
    session: AsyncSession,
    principal: Principal,
    voqalize: Voqalize | None,
    *,
    kind: VoiceKind,
    tz: str | None,
    project_id: UUID | None = None,
    meeting_id: UUID | None = None,
    title_of: MeetingTitle = untitled,
) -> Started:
    """Open a session for this person, and return what their browser needs.

    Commits what ``session`` holds on the way, since Voqalize is asked with no
    connection held; see :meth:`~app.db.Database.release`. A caller with rows
    of its own to write — a meeting being started — has therefore written them
    even when voice then turns out to be unavailable.

    Raises:
        ServiceUnavailableError: ``voice_off`` here, or ``voice_unavailable``.
        ForbiddenError: for the bootstrap session, which is nobody.
        ConflictError: ``meeting_live`` when this person is in a meeting.
    """
    if voqalize is None:
        raise ServiceUnavailableError("Voice isn't set up on this server.", reason=Reason.VOICE_OFF)
    if principal.person_id is None or principal.token_id is None:
        raise ForbiddenError("Sign in as a person to use voice.")
    zone = zone_for(tz)

    await _make_way(session, principal.person_id, title_of)
    voice_session = VoiceSession(
        person_id=principal.person_id,
        token_id=principal.token_id,
        kind=kind,
        project_id=project_id,
        meeting_id=meeting_id,
        scopes=sorted(scope.value for scope in principal.scopes),
        tz=zone.key,
    )
    session.add(voice_session)
    await database.release(session)

    try:
        connect = await voqalize.connect(voice_session.id, kind)
    except VoiceUnavailableError:
        # Kept, not only raised: the request's own transaction is about to be
        # rolled back, and a row left open would be "already on" for a minute.
        await _end(session, VoiceSession.id == voice_session.id, reason=VoiceEndReason.FAILED)
        await database.release(session)
        raise

    still_wanted = await session.scalar(
        update(VoiceSession)
        .where(VoiceSession.id == voice_session.id, VoiceSession.ended_at.is_(None))
        .values(voqalize_session_id=connect["session_id"])
        .returning(VoiceSession.id)
    )
    if still_wanted is None:
        # Another tab started one while Voqalize was answering. Nobody is
        # given this one's token, so nothing will ever connect to it.
        raise ConflictError(
            "Voice was started somewhere else at the same moment.",
            reason=Reason.CHANGED_CONCURRENTLY,
        )
    logger.info(
        "Voice session started",
        extra={
            "context": {
                "voice_session_id": str(voice_session.id),
                "voqalize_session_id": connect["session_id"],
                "kind": kind.value,
            }
        },
    )
    return Started(voice_session, connect)


async def _make_way(session: AsyncSession, person_id: UUID, title_of: MeetingTitle) -> None:
    """End this person's board session, if they have one, for the next.

    Their row is locked first, so two tabs starting at once take turns and the
    later one replaces the earlier rather than colliding with it. ``NO KEY``,
    so as not to hold up everything else that merely refers to a person.
    """
    await session.execute(
        select(Person.id).where(Person.id == person_id).with_for_update(key_share=True)
    )
    mine = VoiceSession.person_id == person_id
    await _end(session, mine, _unvouched(now()), reason=VoiceEndReason.LOST)
    meeting = await session.scalar(
        select(VoiceSession).where(
            mine, VoiceSession.ended_at.is_(None), VoiceSession.kind == VoiceKind.MEETING
        )
    )
    if meeting is not None and meeting.meeting_id is not None:
        title = await title_of(session, meeting.meeting_id)
        named = f"“{title}”" if title else "A meeting"
        raise ConflictError(
            f"{named} is live. Pause or end it first.",
            details={"meeting_id": str(meeting.meeting_id), "title": title},
            log_message="A meeting is live. Pause or end it first.",
            reason=Reason.MEETING_LIVE,
        )
    await _end(session, mine, reason=VoiceEndReason.REPLACED)


async def live_for(
    session: AsyncSession, principal: Principal, title_of: MeetingTitle = untitled
) -> Live | None:
    """The session this person is in, in this tab or any other."""
    if principal.person_id is None:
        return None
    voice_session = await session.scalar(
        select(VoiceSession).where(
            VoiceSession.person_id == principal.person_id,
            VoiceSession.ended_at.is_(None),
            ~_unvouched(now()),
        )
    )
    if voice_session is None:
        return None
    meeting_id = voice_session.meeting_id
    title = None if meeting_id is None else await title_of(session, meeting_id)
    return Live(voice_session, title)


async def end(session: AsyncSession, principal: Principal, voice_session_id: UUID) -> None:
    """End one of the caller's own sessions. Ending one that is over is fine.

    Somebody else's is missing rather than forbidden, so an id cannot be tried
    to see whether it exists.
    """
    mine = and_(VoiceSession.id == voice_session_id, VoiceSession.person_id == principal.person_id)
    if not await _end(session, mine, reason=VoiceEndReason.USER):
        known = await session.scalar(select(VoiceSession.id).where(mine))
        if known is None:
            raise NotFoundError("No voice session of yours with that id.")


# --- The worker's side ------------------------------------------------------


@dataclass(frozen=True)
class Call:
    """A session the worker has been asked to answer: ids, and nothing that can
    go out of date while it runs."""

    voice_session_id: UUID
    person_id: UUID
    kind: VoiceKind
    project_id: UUID | None
    meeting_id: UUID | None
    zone: ZoneInfo
    started_at: datetime


async def answer(
    session: AsyncSession, voice_session_id: UUID, voqalize_session_id: str
) -> Call | None:
    """Take a call, or None if it is not one to take.

    The id arrives from outside, so it is not believed alone: it must name a
    session that is still open, whose credential is still good, and that
    Voqalize was asked for under exactly this session id of its own.
    """
    voice_session = await session.scalar(
        update(VoiceSession)
        .where(
            VoiceSession.id == voice_session_id,
            VoiceSession.voqalize_session_id == voqalize_session_id,
            VoiceSession.ended_at.is_(None),
            _credential_is_good(now()),
        )
        .values(seen_at=now())
        .returning(VoiceSession)
        .execution_options(populate_existing=True)
    )
    if voice_session is None:
        return None
    return Call(
        voice_session_id=voice_session.id,
        person_id=voice_session.person_id,
        kind=voice_session.kind,
        project_id=voice_session.project_id,
        meeting_id=voice_session.meeting_id,
        zone=zone_for(voice_session.tz),
        started_at=voice_session.started_at,
    )


async def principal_for(session: AsyncSession, voice_session_id: UUID) -> Principal | None:
    """Who a session acts as *now*, or None once it may act no more.

    Asked before every operation and never kept, so that a session ended, a
    sign-out or an archived account is felt by the very next thing it tries.
    Its scopes are those it started with, less any the credential has lost.
    """
    return await _acting(session, voice_session_id, VoiceSession.ended_at.is_(None))


async def principal_to_finish(session: AsyncSession, voice_session_id: UUID) -> Principal | None:
    """Who a meeting's session writes down what it already heard as, or None.

    :func:`principal_for`, and for :data:`FINISH_WITHIN` more once the session
    has ended: somebody said it while the meeting was listening, and pausing
    must not lose it. Leaving is another matter. Signing out, or being taken
    off the project, stops this as it stops everything else, and board voice
    never has it, since nothing it was still doing had been agreed to.
    """
    moment = now()
    return await _acting(
        session,
        voice_session_id,
        VoiceSession.kind == VoiceKind.MEETING,
        or_(
            VoiceSession.ended_at.is_(None),
            and_(
                VoiceSession.ended_at > moment - FINISH_WITHIN,
                VoiceSession.end_reason != VoiceEndReason.SIGNED_OUT,
            ),
        ),
        exists().where(
            ProjectMember.project_id == VoiceSession.project_id,
            ProjectMember.person_id == VoiceSession.person_id,
        ),
    )


async def _acting(
    session: AsyncSession, voice_session_id: UUID, *conditions: ColumnElement[bool]
) -> Principal | None:
    found = (
        await session.execute(
            select(VoiceSession, ApiToken)
            .join(ApiToken, ApiToken.id == VoiceSession.token_id)
            .where(
                VoiceSession.id == voice_session_id,
                _credential_is_good(now()),
                *conditions,
            )
            .options(joinedload(ApiToken.person))
        )
    ).one_or_none()
    if found is None:
        return None
    voice_session, token = found
    principal = principal_of(token, Channel.API)
    return Principal(
        token_id=principal.token_id,
        person_id=principal.person_id,
        label=principal.label,
        scopes=principal.scopes & parse_scopes(voice_session.scopes),
        channel=principal.channel,
    )


async def over(
    session: AsyncSession, voice_session_ids: Collection[UUID]
) -> dict[UUID, VoiceEndReason]:
    """Which of these sessions have ended, and why — ending first any whose
    credential has stopped being good."""
    if not voice_session_ids:
        return {}
    these = VoiceSession.id.in_(voice_session_ids)
    await _end(session, these, ~_credential_is_good(now()), reason=VoiceEndReason.SIGNED_OUT)
    rows = await session.execute(select(VoiceSession.id, VoiceSession.end_reason).where(these))
    # A row that is no longer there went with its person or its project.
    reasons: dict[UUID, VoiceEndReason | None] = dict.fromkeys(
        voice_session_ids, VoiceEndReason.SIGNED_OUT
    )
    reasons.update((row.id, row.end_reason) for row in rows)
    return {one: reason for one, reason in reasons.items() if reason is not None}


async def vouch(session: AsyncSession, voice_session_ids: Collection[UUID]) -> None:
    """Say that these calls are still being held."""
    if voice_session_ids:
        await session.execute(
            update(VoiceSession)
            .where(VoiceSession.id.in_(voice_session_ids), VoiceSession.ended_at.is_(None))
            .values(seen_at=now())
        )


async def finish(session: AsyncSession, voice_session_id: UUID, reason: VoiceEndReason) -> None:
    """Record that a call is over. The first reason given stands."""
    await _end(session, VoiceSession.id == voice_session_id, reason=reason)


async def never_opened(
    session: AsyncSession, voice_session_id: UUID, voqalize_session_id: str
) -> None:
    """Record that a call could not be answered, if it was this session's call.

    Both ids, as :func:`answer` asks: naming a session gives no say in it.
    """
    await _end(
        session,
        VoiceSession.id == voice_session_id,
        VoiceSession.voqalize_session_id == voqalize_session_id,
        reason=VoiceEndReason.FAILED,
    )


async def sweep_lost(session: AsyncSession) -> int:
    """End every row nobody has vouched for lately."""
    return len(await _end(session, _unvouched(now()), reason=VoiceEndReason.LOST))


# --- Shared -----------------------------------------------------------------


async def _end(
    session: AsyncSession, *which: ColumnElement[bool], reason: VoiceEndReason
) -> list[UUID]:
    """End the live sessions these conditions name, and drop what each was
    waiting on. The one place a session ends."""
    ended = list(
        await session.scalars(
            update(VoiceSession)
            .where(VoiceSession.ended_at.is_(None), *which)
            .values(ended_at=now(), end_reason=reason)
            .returning(VoiceSession.id)
            .execution_options(synchronize_session=False)
        )
    )
    if ended:
        await proposals.drop_waiting(session, VoiceProposal.voice_session_id.in_(ended))
        logger.info(
            "Voice session ended",
            extra={
                "context": {
                    "voice_session_ids": [str(one) for one in ended],
                    "reason": reason.value,
                }
            },
        )
    return ended


def _unvouched(moment: datetime) -> ColumnElement[bool]:
    last_word = func.coalesce(VoiceSession.seen_at, VoiceSession.started_at)
    return last_word < moment - LOST_AFTER


def _credential_is_good(moment: datetime) -> ColumnElement[bool]:
    """What :attr:`ApiToken.is_usable` and the account check at the door say,
    as SQL, so that one statement can both ask and act on it."""
    return exists().where(
        ApiToken.id == VoiceSession.token_id,
        ApiToken.revoked_at.is_(None),
        or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > moment),
        ApiToken.person_id == Person.id,
        Person.archived_at.is_(None),
    )

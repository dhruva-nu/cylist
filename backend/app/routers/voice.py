"""Voice: whether there is any here, its sessions, and the change one is waiting
to be told yes or no to.

The browser starts one here, connects to Voqalize with what it is given, and
talks to the voice worker from then on; nothing said passes through this app.
A meeting's session is started by the meeting it is for.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.voice_deps import voqalize
from app.auth.dependencies import require
from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.db import Database, SessionDependency, database_of
from app.models.voice import VoiceDecider, VoiceKind
from app.schemas.common import Acknowledged
from app.schemas.voice import (
    BoardVoiceStart,
    LiveMeeting,
    LiveVoiceSession,
    VoiceChangeDecided,
    VoiceChangeOutcome,
    VoiceSessionStarted,
    VoiceStatus,
)
from app.services.voice import changes, proposals, sessions
from app.services.voice.gateway import Voqalize

router = APIRouter(prefix="/voice", tags=["voice"])


@router.get("", response_model=VoiceStatus, summary="Is there voice, and am I in a session?")
async def read_voice(
    principal: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    gateway: Voqalize | None = Depends(voqalize),
) -> VoiceStatus:
    """Whether to offer voice at all, and the caller's live session if they have one."""
    live = await sessions.live_for(session, principal)
    return VoiceStatus(
        enabled=gateway is not None and principal.person_id is not None,
        live=None if live is None else _live(live),
    )


@router.post(
    "/sessions",
    response_model=VoiceSessionStarted,
    status_code=status.HTTP_201_CREATED,
    summary="Start board voice",
    responses={
        403: {"description": "The bootstrap session is nobody to talk to."},
        409: {"description": "`meeting_live`: the caller is in a meeting, named in `details`."},
        503: {
            "description": (
                "`voice_off`: this server has no voice. `voice_unavailable`: it has, and "
                "Voqalize did not open a session; try again in a minute."
            )
        },
    },
)
async def start_board_voice(
    body: BoardVoiceStart,
    response: Response,
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
    database: Database = Depends(database_of),
    gateway: Voqalize | None = Depends(voqalize),
) -> VoiceSessionStarted:
    """Open a session to talk to the board in, ending the caller's last one.

    Ask for the microphone before calling this: a session that nothing
    connects to within a minute is over.
    """
    started = await sessions.start(
        database, session, principal, gateway, kind=VoiceKind.BOARD, tz=body.tz
    )
    # The answer carries a credential, if a short-lived one.
    response.headers["Cache-Control"] = "no-store"
    return VoiceSessionStarted(
        id=started.voice_session.id,
        kind=started.voice_session.kind,
        started_at=started.voice_session.started_at,
        connect=started.connect,
    )


@router.delete(
    "/sessions/{voice_session_id}",
    response_model=Acknowledged,
    summary="End a voice session",
    responses={404: {"description": "No such session of yours."}},
)
async def end_voice(
    voice_session_id: UUID,
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> Acknowledged:
    """End one of the caller's sessions, from any tab. A change waiting for a yes
    is dropped. Ending a session that is already over is not an error."""
    await sessions.end(session, principal, voice_session_id)
    return Acknowledged()


@router.post(
    "/proposals/{proposal_id}/confirm",
    response_model=VoiceChangeDecided,
    summary="Say yes to a change",
    responses={
        403: {"description": "The caller may not make this change any more. It is dropped."},
        404: {"description": "No such change of yours, or what it was about is gone."},
        409: {"description": "Refused as making it by hand would be. It is dropped."},
        422: {"description": "Refused as making it by hand would be. It is dropped."},
    },
)
async def confirm_change(
    proposal_id: UUID,
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
    database: Database = Depends(database_of),
) -> VoiceChangeDecided:
    """Make the change board voice read back, as the button beside it does.

    Made once, however many times and in however many ways it is said yes to. The
    answer is how it ended: one already said yes or no to aloud answers with that.
    A refusal is final, and the change is over; after a 5xx it may still be waiting.
    """
    decision = await proposals.confirm_with_button(
        session, principal, proposal_id, apply=changes.apply
    )
    if decision.refusal is not None:
        # Kept, though the request fails: that the change is over is what stops
        # the same yes from being tried again.
        await database.release(session)
        raise decision.refusal
    return _decided(proposal_id, decision)


@router.post(
    "/proposals/{proposal_id}/cancel",
    response_model=VoiceChangeDecided,
    summary="Say no to a change",
    responses={404: {"description": "No such change of yours."}},
)
async def cancel_change(
    proposal_id: UUID,
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> VoiceChangeDecided:
    """Drop the change board voice read back.

    Answers `confirmed` when a yes got there first: the change was made, and this
    did not undo it.
    """
    return _decided(
        proposal_id, await proposals.cancel(session, principal, proposal_id, VoiceDecider.BUTTON)
    )


def _decided(proposal_id: UUID, decision: proposals.Decision) -> VoiceChangeDecided:
    return VoiceChangeDecided(id=proposal_id, outcome=VoiceChangeOutcome(decision.status.value))


def _live(live: sessions.Live) -> LiveVoiceSession:
    row = live.voice_session
    meeting = (
        None if row.meeting_id is None else LiveMeeting(id=row.meeting_id, title=live.meeting_title)
    )
    return LiveVoiceSession(
        id=row.id,
        kind=row.kind,
        started_at=row.started_at,
        project_id=row.project_id,
        meeting=meeting,
    )

"""Voice sessions: whether there is voice here, and starting and ending it.

The browser starts one here, connects to Voqalize with what it is given, and
talks to the voice worker from then on; nothing said passes through this app.
A meeting's session is started by the meeting it is for.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require
from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.db import Database, SessionDependency, database_of
from app.models.voice import VoiceKind
from app.schemas.common import Acknowledged
from app.schemas.voice import (
    BoardVoiceStart,
    LiveMeeting,
    LiveVoiceSession,
    VoiceSessionStarted,
    VoiceStatus,
)
from app.services.voice import sessions
from app.services.voice.gateway import Voqalize

router = APIRouter(prefix="/voice", tags=["voice"])


def voqalize(request: Request) -> Voqalize | None:
    """The way to Voqalize, or None where voice is off."""
    gateway: Voqalize | None = request.app.state.voqalize
    return gateway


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

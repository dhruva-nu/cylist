"""The voice sessions meetings are heard through.

What :class:`app.services.meetings.voice.MeetingVoiceSessions` asks for, made of
:mod:`.sessions`. Meetings know nothing of how a session is made; sessions know
only that some of them are a meeting's, and tell it when one ends.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.db import Database
from app.models.voice import VoiceKind
from app.services.readmodels.meetings import MeetingVoice
from app.services.voice import sessions
from app.services.voice.gateway import Voqalize


class MeetingSessions:
    def __init__(self, voqalize: Voqalize | None) -> None:
        self._voqalize = voqalize
        """``None`` where voice is off: nothing opens, and closing still works, for
        what was running when it was turned off."""

    async def open(
        self,
        database: Database,
        session: AsyncSession,
        principal: Principal,
        *,
        project_id: UUID,
        meeting_id: UUID,
        timezone: str,
    ) -> MeetingVoice:
        started = await sessions.start(
            database,
            session,
            principal,
            self._voqalize,
            kind=VoiceKind.MEETING,
            tz=timezone,
            project_id=project_id,
            meeting_id=meeting_id,
        )
        return MeetingVoice(voice_session_id=started.voice_session.id, connection=started.connect)

    async def close(self, session: AsyncSession, voice_session_id: UUID) -> None:
        await sessions.close_for_meeting(session, voice_session_id)

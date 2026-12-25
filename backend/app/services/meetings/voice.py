"""What a meeting needs from the voice services: a session to be heard through.

A protocol and not an import, because a meeting is listened to *through* a voice
session and has no use for how one is made. The implementation is handed in by
the route (``app.api.meeting_deps.meeting_voice``).
"""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.core.errors import Reason, ServiceUnavailableError
from app.db import Database
from app.services.readmodels.meetings import MeetingVoice


class MeetingVoiceSessions(Protocol):
    """Opens and closes the voice session a meeting is heard through."""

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
        """A new session for this person and this meeting, and how to connect to it.

        Called before the meeting is marked as live — for a new one, before its
        row exists — so that voice being refused leaves no meeting behind. Waits
        on the network, so it may :meth:`~app.db.Database.release` ``session``;
        no lock is held when it is called and nothing is written before it.

        Raises:
            ServiceUnavailableError: if voice is not set up or cannot be reached.
        """
        ...

    async def close(self, session: AsyncSession, voice_session_id: UUID) -> None:
        """End that session, in the caller's transaction. Closing one that has
        already ended, or that this deployment has never heard of, does nothing."""
        ...


class VoiceOff:
    """A deployment with no voice set up: nothing starts, and everything that is
    already there can still be paused, ended, read and undone."""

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
        raise ServiceUnavailableError("Voice is not set up here.", reason=Reason.VOICE_OFF)

    async def close(self, session: AsyncSession, voice_session_id: UUID) -> None:
        return None

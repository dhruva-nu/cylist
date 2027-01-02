"""Turning a meeting's paths into rows, and the voice sessions it is heard through."""

from __future__ import annotations

from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.voice_deps import voqalize
from app.auth.dependencies import current_principal
from app.auth.principal import Principal
from app.db import SessionDependency
from app.models.meeting import Meeting, MeetingChange, MeetingQuestion
from app.services.meetings import changes, meetings, questions
from app.services.meetings.voice import MeetingVoiceSessions
from app.services.voice.gateway import Voqalize
from app.services.voice.meeting import MeetingSessions


async def resolved_meeting(
    meeting_id: UUID,
    principal: Principal = Depends(current_principal),
    session: AsyncSession = SessionDependency,
) -> Meeting:
    """The meeting the path names, 404-ing if nothing matches — or if it is on a
    project the caller is not a member of."""
    return await meetings.reachable(session, principal, meeting_id)


async def resolved_meeting_change(
    change_id: UUID,
    principal: Principal = Depends(current_principal),
    session: AsyncSession = SessionDependency,
) -> MeetingChange:
    """The change the path names, fenced by the project its meeting is on."""
    return await changes.reachable(session, principal, change_id)


async def resolved_meeting_question(
    question_id: UUID,
    principal: Principal = Depends(current_principal),
    session: AsyncSession = SessionDependency,
) -> MeetingQuestion:
    """The question the path names, fenced by the project its meeting is on."""
    return await questions.reachable(session, principal, question_id)


def meeting_voice(gateway: Voqalize | None = Depends(voqalize)) -> MeetingVoiceSessions:
    """The voice sessions meetings are heard through."""
    return MeetingSessions(gateway)

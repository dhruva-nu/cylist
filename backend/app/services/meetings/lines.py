"""What was said: one line for each stretch of speech, however often it arrives."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.meeting import (
    LineState,
    Meeting,
    MeetingChange,
    MeetingLine,
    MeetingPhase,
    MeetingQuestion,
)
from app.models.voice import VoiceSession
from app.services.meetings import meetings
from app.services.paging import PageRequest, keyset
from app.services.readmodels.meetings import MeetingLineRead


async def page(
    session: AsyncSession, meeting: Meeting, request: PageRequest
) -> tuple[list[MeetingLineRead], UUID | None]:
    """A page of a meeting's lines, in the order they were first heard."""
    window = await keyset(
        session,
        select(MeetingLine).where(MeetingLine.meeting_id == meeting.id),
        keys=(MeetingLine.position, MeetingLine.id),
        page=request,
    )
    return [MeetingLineRead.model_validate(line) for line in window.rows], window.next


STILL_ARRIVING = timedelta(seconds=5)
"""How long after a meeting stops its last words may take to get here. A page lets
go of the microphone before it says Pause, so nothing in them was said since. The
worker stops taking any within about a second; this is for a slow one."""


async def record(
    session: AsyncSession,
    meeting: Meeting,
    *,
    voice_session_id: UUID,
    turn_key: str,
    text: str,
    heard_at: datetime,
) -> MeetingLine | None:
    """Write a stretch of speech down, or write more into the one already there.

    ``meeting`` is held by :func:`~app.services.meetings.meetings.lock`. Returns
    ``None`` for words that are not the meeting's: spoken through a session it is
    no longer heard through, or too long after it stopped listening to be its last words.
    """
    if not text.strip() or not await _belongs(session, meeting, voice_session_id, heard_at):
        return None

    line: MeetingLine | None = await session.scalar(
        select(MeetingLine).where(
            MeetingLine.meeting_id == meeting.id,
            MeetingLine.voice_session_id == voice_session_id,
            MeetingLine.turn_key == turn_key,
        )
    )
    if line is None:
        line = MeetingLine(
            meeting_id=meeting.id,
            voice_session_id=voice_session_id,
            turn_key=turn_key,
            position=meeting.line_counter,
            heard_ms=meetings.listened_ms(meeting, heard_at),
            text=text,
            revision=1,
            state=LineState.CHECKING,
        )
        meeting.line_counter += 1
        session.add(line)
    elif line.text != text:
        await _move_quotes(session, line, text)
        line.text = text
        line.revision += 1
        line.state = LineState.CHECKING
    else:
        return line
    await session.flush()
    meetings.announce(session, meeting)
    return line


async def _belongs(
    session: AsyncSession, meeting: Meeting, voice_session_id: UUID, heard_at: datetime
) -> bool:
    if meeting.voice_session_id == voice_session_id:
        if meeting.phase is MeetingPhase.LIVE:
            return True
        # Stopped, but this is how it was last heard: what was being said when Pause
        # was pressed is still being put into words, and arrives a moment after it.
        return meeting.stopped_at is not None and heard_at <= meeting.stopped_at + STILL_ARRIVING
    # Paused and resumed since, all within that moment. The words are of the session
    # before, which was this meeting's as much as the one it is heard through now.
    ended_at = await session.scalar(
        select(VoiceSession.ended_at).where(
            VoiceSession.id == voice_session_id, VoiceSession.meeting_id == meeting.id
        )
    )
    return ended_at is not None and heard_at <= ended_at + STILL_ARRIVING


async def _move_quotes(session: AsyncSession, line: MeetingLine, text: str) -> None:
    """Point what quoted the shorter version at the same words in the longer one,
    or at nothing where they are not in it any more."""
    quoting: list[MeetingChange | MeetingQuestion] = [
        *await session.scalars(select(MeetingChange).where(MeetingChange.line_id == line.id)),
        *await session.scalars(select(MeetingQuestion).where(MeetingQuestion.line_id == line.id)),
    ]
    for row in quoting:
        row.quote_start, row.quote_end = find(text, slice_of(line.text, row))


def find(text: str, quote: str | None) -> tuple[int | None, int | None]:
    """Where some words are in a line, as the two ends of them."""
    start = text.find(quote) if quote else -1
    if quote is None or start < 0:
        return None, None
    return start, start + len(quote)


def slice_of(text: str | None, row: MeetingChange | MeetingQuestion) -> str | None:
    """The words a change or question came from, read out of their line."""
    if text is None or row.quote_start is None or row.quote_end is None:
        return None
    return text[row.quote_start : row.quote_end] or None


async def quotes(
    session: AsyncSession, rows: Iterable[MeetingChange | MeetingQuestion]
) -> dict[UUID, str | None]:
    """The words behind each of these, by the row's own id, in one query."""
    found = list(rows)
    line_ids = {row.line_id for row in found if row.line_id is not None}
    texts = dict(
        (
            await session.execute(
                select(MeetingLine.id, MeetingLine.text).where(MeetingLine.id.in_(line_ids))
            )
        )
        .tuples()
        .all()
        if line_ids
        else ()
    )
    return {row.id: slice_of(texts.get(row.line_id) if row.line_id else None, row) for row in found}

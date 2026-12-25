"""When a voice session's row stops counting, though nothing has ended it."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, func

from app.models.voice import VoiceSession

LOST_AFTER = timedelta(seconds=60)
"""How long an open row goes unvouched for before it stops counting. Also what
a page has to connect in, which takes a second or two when it works."""


def unvouched(moment: datetime) -> ColumnElement[bool]:
    """That nobody has said lately that this session's call is being held."""
    last_word = func.coalesce(VoiceSession.seen_at, VoiceSession.started_at)
    return last_word < moment - LOST_AFTER

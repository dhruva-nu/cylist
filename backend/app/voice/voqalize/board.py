"""Board voice, before it can do anything.

Proves the line: it answers what it hears, can be talked over, and ends when
nobody speaks. Opening, asking and changing things replace :data:`NOT_YET`.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from voqalize.sdk import (
    Brain,
    Session,
    Speech,
    SpeechChunk,
    SpeechEnd,
    SpeechStart,
    UserIdle,
    UserMessage,
)

from app.models.voice import VoiceEndReason
from app.voice.calls import OpenCall
from app.voice.voqalize.silence import silence

NOT_YET = "I can hear you, but I can't look at the board yet."


class BoardBrain(Brain):
    def __init__(self, call: OpenCall) -> None:
        self._call = call

    async def on_user_message(
        self, session: Session, msg: UserMessage
    ) -> AsyncGenerator[Speech, None]:
        yield SpeechStart()
        yield SpeechChunk(NOT_YET)
        yield SpeechEnd()

    async def on_user_idle(self, session: Session, idle: UserIdle) -> AsyncGenerator[Speech, None]:
        """Two minutes of nobody speaking: stop, rather than listen to a room."""
        await self._call.end(VoiceEndReason.IDLE)
        async for nothing in silence():
            yield nothing

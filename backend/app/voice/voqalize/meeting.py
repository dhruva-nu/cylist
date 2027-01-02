"""The brain in a meeting: it hears, and has no way to speak.

Every turn is answered with silence, whatever is plugged in behind it. What was
said goes to a :class:`~app.voice.listening.Listener`; see there for why it is taken
in the call and not in the turn.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from voqalize.sdk import Brain, Session, Speech, UserIdle, UserMessage

from app.voice.calls import OpenCall
from app.voice.listening import ListenerFor
from app.voice.voqalize.silence import silence


class MeetingBrain(Brain):
    def __init__(self, call: OpenCall, listener_for: ListenerFor) -> None:
        self._call = call
        self._listener = listener_for(call)
        call.when_over(self._listener.finish)
        self._stretches = 0

    def on_user_message(self, session: Session, msg: UserMessage) -> AsyncGenerator[Speech, None]:
        # The connection outlives the call by the second it takes to hang up.
        if not self._call.is_over:
            self._stretches += 1
            self._listener.heard(self._stretches, msg.text)
        return silence()

    def on_user_idle(self, session: Session, idle: UserIdle) -> AsyncGenerator[Speech, None]:
        return silence()

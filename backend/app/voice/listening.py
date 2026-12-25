"""What a meeting brain does with what it hears.

The brain itself only listens: it hands each stretch of speech to a
:class:`Listener` the moment it arrives, and never waits for one. That split is
not tidiness. When somebody starts talking again, Voqalize interrupts whatever
the brain is still doing for the last thing said, so work done in the turn is
work that can be lost, and a line of a meeting must not be.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from app.voice.calls import OpenCall


class Listener(Protocol):
    def heard(self, ordinal: int, text: str) -> None:
        """Take one stretch of speech. Must queue it and return at once.

        ``ordinal`` counts from 1 within the call, and with the session's id
        names the line. Voqalize sends a sentence resumed after a pause as a
        new stretch holding only the new words, never the old ones again.
        """

    async def finish(self) -> None:
        """The call is over: write whatever is still queued.

        Called once, however the call ended, and nothing is heard after it.
        :meth:`~app.voice.calls.OpenCall.acting` is refused by now;
        :meth:`~app.voice.calls.OpenCall.finishing` is what still works, for a
        while. Stop working through the queue when
        :attr:`~app.voice.calls.OpenCall.seconds_to_finish` is up and use what
        is left to mark the lines that were not checked: soon after that the
        writes are refused and this is cancelled.
        """


type ListenerFor = Callable[[OpenCall], Listener]


class Unheard:
    """A :class:`Listener` that keeps nothing, for a meeting nothing listens to yet."""

    def __init__(self, _call: OpenCall) -> None:
        pass

    def heard(self, ordinal: int, text: str) -> None:
        """Nothing, and in particular not a log line."""

    async def finish(self) -> None:
        """Nothing is queued."""

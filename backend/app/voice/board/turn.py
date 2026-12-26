"""Having what a question needs by the time a model asks for it.

A model's tool has 20 ms, and a board is several queries. So the reads start
when the person stops talking, while the model is still being asked, and a tool
only collects one that is ready. One that is not says so, and the model asks
again: the round trip that takes is the wait, and is never spent holding up the
line.

What was read lasts one turn. The next question reads again, as whoever the
person is by then and of whatever the board has become.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Hashable
from typing import Any, Final, cast

PATIENCE: Final = 0.012
"""Seconds a tool waits for a read that is not ready, inside its 20 ms."""


class StillReadingError(Exception):
    """The read has started and is not back yet."""


class TurnReads:
    """The reads of one turn, each made once however often it is asked for."""

    def __init__(self, patience: float = PATIENCE) -> None:
        self._patience = patience
        self._reads: dict[Hashable, asyncio.Task[Any]] = {}

    def start[T](self, name: Hashable, read: Callable[[], Awaitable[T]]) -> asyncio.Task[T]:
        """Begin a read, unless it has been. Nothing is waited for."""
        task = self._reads.get(name)
        if task is None:

            async def reading() -> T:
                return await read()

            task = asyncio.create_task(reading(), name="cylist-voice-read")
            # A read nobody collects may fail unheard: the question it was
            # started for turned out not to need it.
            task.add_done_callback(lambda done: done.cancelled() or done.exception())
            self._reads[name] = task
        return cast("asyncio.Task[T]", task)

    async def collect[T](self, name: Hashable, read: Callable[[], Awaitable[T]]) -> T:
        """What a read came back with.

        Raises:
            StillReadingError: if it is not back.
            Exception: whatever the read raised.
        """
        task = self.start(name, read)
        done, _ = await asyncio.wait({task}, timeout=self._patience)
        if not done:
            raise StillReadingError
        return task.result()

    async def wait[T](self, name: Hashable, read: Callable[[], Awaitable[T]]) -> T:
        """The same, for as long as it takes: for outside a model's tool."""
        return await asyncio.shield(self.start(name, read))

    async def settle(self) -> None:
        """Wait out what is still being read. A read is short, and one cut off
        half way costs the pool a connection."""
        await asyncio.gather(*self._reads.values(), return_exceptions=True)

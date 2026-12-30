"""One answer, from whichever of several requests gives one first.

Gemini mostly starts to answer in about a second, and now and then not for ten,
several requests in a row. Which it will be cannot be told beforehand, and giving
up on a slow one throws away an answer that may be about to come. So a slow
request is left running, and another is made beside it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable, Sequence


async def first_to_answer[T](
    attempts: Sequence[Callable[[], AsyncGenerator[T]]], *, again_after: float, patience: float
) -> tuple[int, T | None, AsyncGenerator[T]]:
    """Start the attempts one after another until one says something.

    The next is started when nobody has spoken for ``again_after`` seconds, or at
    once when one fails. The others are stopped as soon as one answers.

    Returns:
        Which attempt answered, the first thing it said (``None`` if it ended
        without a word), and the rest of it, which is the caller's to close.

    Raises:
        TimeoutError: if none has said anything after ``patience`` seconds.
        Exception: the last failure, if every attempt failed.
    """
    clock = asyncio.get_running_loop().time
    gives_up = clock() + patience
    waiting = list(enumerate(attempts))
    running: dict[asyncio.Task[T | None], tuple[int, AsyncGenerator[T]]] = {}
    answered: AsyncGenerator[T] | None = None
    failure: Exception | None = None
    try:
        while True:
            if waiting:
                number, start = waiting.pop(0)
                stream = start()
                running[asyncio.create_task(_first(stream))] = number, stream
            elif not running and failure is not None:
                raise failure
            starts_next = clock() + again_after if waiting else gives_up
            failed = False
            while running and not failed:
                left = min(starts_next, gives_up) - clock()
                done, _ = await asyncio.wait(
                    running, timeout=max(left, 0), return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    if (error := task.exception()) is None:
                        number, answered = running.pop(task)
                        return number, task.result(), answered
                    if not isinstance(error, Exception):
                        raise error
                    running.pop(task)
                    failure, failed = error, True
                if not done:
                    if clock() >= gives_up:
                        raise TimeoutError
                    break
    finally:
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        for _, stream in running.values():
            if stream is not answered:
                await stream.aclose()


async def _first[T](stream: AsyncGenerator[T]) -> T | None:
    return await anext(stream, None)

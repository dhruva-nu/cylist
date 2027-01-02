"""Several requests for one answer: which is heard, and that the rest are stopped."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable

import pytest

from app.voice.gemini.racing import first_to_answer


class Requests:
    """Requests that each answer, or fail, after so many seconds."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.stopped: list[str] = []

    def one(
        self, name: str, after: float, fails: Exception | None = None
    ) -> Callable[[], AsyncGenerator[str]]:
        async def answering() -> AsyncGenerator[str]:
            self.started.append(name)
            try:
                await asyncio.sleep(after)
                if fails is not None:
                    raise fails
                yield name
                yield "more"
            finally:
                self.stopped.append(name)

        return answering


async def race(*attempts: Callable[[], AsyncGenerator[str]], patience: float = 1.0) -> list[str]:
    _, first, rest = await first_to_answer(attempts, again_after=0.05, patience=patience)
    return [str(first), *[each async for each in rest]]


async def test_a_quick_answer_is_asked_for_once() -> None:
    asked = Requests()
    assert await race(asked.one("a", 0), asked.one("b", 0)) == ["a", "more"]
    assert asked.started == ["a"]


async def test_a_slow_one_is_overtaken_and_stopped() -> None:
    asked = Requests()
    assert await race(asked.one("a", 5), asked.one("b", 0)) == ["b", "more"]
    assert asked.stopped == ["a", "b"]


async def test_a_slow_one_is_still_heard_if_it_comes_first() -> None:
    """What the old way threw away: an answer that was on its way."""
    asked = Requests()
    assert await race(asked.one("a", 0.15), asked.one("b", 5), asked.one("c", 5)) == ["a", "more"]
    assert asked.started == ["a", "b", "c"]


async def test_a_failure_is_not_waited_on() -> None:
    asked = Requests()
    failed = asked.one("a", 0, RuntimeError("a"))
    began = asyncio.get_running_loop().time()
    _, first, rest = await first_to_answer([failed, asked.one("b", 0)], again_after=5, patience=10)
    assert first == "b"
    assert asyncio.get_running_loop().time() - began < 1
    await rest.aclose()


async def test_a_later_failure_does_not_end_the_first() -> None:
    asked = Requests()
    assert await race(asked.one("a", 0.2), asked.one("b", 0, RuntimeError("b"))) == ["a", "more"]


async def test_when_all_fail_the_last_is_told() -> None:
    asked = Requests()
    with pytest.raises(RuntimeError, match="b"):
        await race(asked.one("a", 0, RuntimeError("a")), asked.one("b", 0, RuntimeError("b")))


async def test_nobody_answering_is_given_up_on() -> None:
    asked = Requests()
    with pytest.raises(TimeoutError):
        await race(asked.one("a", 5), asked.one("b", 5), patience=0.2)
    assert sorted(asked.stopped) == ["a", "b"]


async def test_being_spoken_over_stops_them_all() -> None:
    asked = Requests()
    racing = asyncio.create_task(race(asked.one("a", 5), asked.one("b", 5), patience=10))
    await asyncio.sleep(0.15)
    racing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await racing
    assert sorted(asked.stopped) == ["a", "b"]

"""A meeting as it really runs, with two stand-ins: Voqalize on the far end of the
line, and a model that answers from a script.

Everything between the two is what a deployment has. The words arrive over the SDK's
own wire, in a call that a meeting started over HTTP; they are written down, read
and acted on by the worker's code; and the test looks at the board over HTTP.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from httpx import AsyncClient
from voqalize.conformance.driver import VoqalizeDriver
from voqalize.conformance.host import brain_server
from voqalize.conformance.wire_voqalize import DirectConnection

from app.db import Database
from app.models.voice import VoiceKind
from app.voice.calls import Calls, OpenCall
from app.voice.meeting.listener import MeetingListener
from app.voice.meeting.reading import Page, PatientReader, Reading
from app.voice.voqalize.meeting import MeetingBrain
from app.voice.voqalize.switchboard import Switchboard
from tests.meetings import PretendVoice, Room

type Answer = list[dict[str, Any]] | Exception | Callable[[Page], list[dict[str, Any]]]


class ScriptedModel:
    """Says what a model would, line by line. A line it was given nothing for is
    small talk."""

    def __init__(self) -> None:
        self._script: dict[str, deque[Answer]] = {}
        self.pages: list[dict[str, Any]] = []
        self.away: asyncio.Event | None = None
        """While set to an event, every line waits for it."""

    def on(self, line: str, *answers: Answer) -> None:
        """What it answers when this is the line being read, first time and after."""
        self._script[line] = deque(answers)

    async def read(self, page: Page) -> Reading:
        self.pages.append(page.shown)
        if self.away is not None:
            await self.away.wait()
        waiting = self._script.get(page.shown["line"])
        answer: Answer = waiting.popleft() if waiting else []
        if isinstance(answer, Exception):
            raise answer
        items = answer(page) if callable(answer) else answer
        return Reading.model_validate({"items": items})


def item(kind: str, quote: str, *cards: str, **more: Any) -> dict[str, Any]:
    return {"kind": kind, "quote": quote, "cards": list(cards), **more}


class Ears(MeetingListener):
    """The listener, counting the lines it has been given for a test to wait on."""

    said = 0

    def heard(self, ordinal: int, text: str) -> None:
        self.said = max(self.said, ordinal)
        super().heard(ordinal, text)


@dataclass
class Table(Room):
    """A :class:`~tests.meetings.Room` whose meeting is really being listened to."""

    model: ScriptedModel = field(default_factory=ScriptedModel)
    calls: Calls = field(init=False)
    listeners: list[Ears] = field(default_factory=list)
    connection: dict[str, Any] = field(default_factory=dict)
    driver: VoqalizeDriver | None = None

    def __post_init__(self) -> None:
        self.calls = Calls(self.database)
        self._patient = PatientReader(self.model)

    def _listen(self, call: OpenCall) -> Ears:
        self.listeners.append(Ears(call, self._patient))
        return self.listeners[-1]

    @asynccontextmanager
    async def on_the_line(self) -> AsyncIterator[VoqalizeDriver]:
        """The page connects, with what starting or resuming the meeting gave it."""
        brains = {VoiceKind.MEETING: lambda call: MeetingBrain(call, self._listen)}
        name = self.connection["connection"]["session_id"]
        async with brain_server(
            lambda: Switchboard(self.calls, brains), allow_unverified=True
        ) as server:
            driver = VoqalizeDriver(DirectConnection(server.url, name, token=None), session_id=name)
            await driver.open()
            try:
                init: dict[str, object] = {"voice_session_id": self.connection["voice_session_id"]}
                assert await driver.start_session(init=init, greeting_timeout=0.05) is None
                self.driver = driver
                yield driver
            finally:
                await self.calls.stop()
                await self.calls.finished()
                await driver.aclose()

    async def speak(self, text: str, *items: dict[str, Any]) -> list[dict[str, Any]]:
        """Somebody says something, and it has been read. Returns the lines."""
        if items:
            self.model.on(text, list(items))
        await self.utter(text)
        return await self.quiet()

    async def utter(self, text: str) -> None:
        """Somebody says something, and nobody waits for anything."""
        assert self.driver is not None
        turn = await self.driver.user_says(text, timeout=0.02)
        assert turn.units == [], "a meeting is never spoken in"

    async def until(self, so: Callable[[], Awaitable[bool]]) -> None:
        """Wait for something the worker does in its own time."""
        for _ in range(500):
            if await so():
                return
            await asyncio.sleep(0.01)
        raise AssertionError("it never came to be so")

    async def taken(self) -> None:
        """Wait until the worker has picked the call up."""

        async def listening() -> bool:
            return bool(self.listeners)

        await self.until(listening)

    async def quiet(self) -> list[dict[str, Any]]:
        """Wait until every line said so far has been read, or given up on."""
        said = sum(listener.said for listener in self.listeners)
        for _ in range(500):
            lines = await self.lines()
            if len(lines) >= said and all(line["state"] != "checking" for line in lines):
                return lines
            await asyncio.sleep(0.01)
        raise AssertionError("a line was never read")

    # --- The board ---

    async def everything(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        return await self.changes(), await self.questions()

    async def cards(self) -> list[dict[str, Any]]:
        board = self.body(await self.starter.get("/projects/ATL/tasks"))
        return [card for column in board["columns"] for card in column["items"]]


async def sit_down(database: Database, starter: AsyncClient, room: Room, **start: Any) -> Table:
    """The same people as in ``room``, in a meeting with a voice service behind it."""
    started = await starter.post(
        "/projects/ATL/meetings",
        json={"title": "Platform sync", "timezone": "Asia/Kolkata", **start},
    )
    assert started.status_code == 201, started.text
    return Table(
        database=database,
        voice=PretendVoice(),
        starter=starter,
        started_by=room.started_by,
        member=room.member,
        aditi=room.aditi,
        rahul=room.rahul,
        meeting_id=UUID(started.json()["meeting"]["id"]),
        connection=started.json()["voice"],
    )

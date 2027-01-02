"""The voice worker, with a stand-in for Voqalize on the other end of the line.

The stand-in is the SDK's own: it speaks the real wire to a real socket, so
what these say about a call is what a call does, short of the audio.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import timedelta
from http import HTTPStatus
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from loguru import logger as loguru_logger
from sqlalchemy import Integer, cast, delete, func, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from voqalize.conformance.driver import VoqalizeDriver
from voqalize.conformance.host import brain_server
from voqalize.conformance.wire_voqalize import DirectConnection
from voqalize.sdk import Brain, Session, Speech, SpeechStart, UserMessage
from voqalize.sdk.wire import WIRE_VERSION, EndFrame, SessionStartFrame
from voqalize.sdk.wire.serializer import WireSerializer
from websockets.asyncio.server import ServerConnection, serve
from websockets.http11 import Request, Response

from app.auth.scopes import Scope
from app.auth.tokens import hash_token
from app.config import Settings
from app.core.clock import now
from app.db import Database
from app.models.api_token import ApiToken, TokenKind
from app.models.person import Person, PersonKind
from app.models.project import Project, ProjectMember
from app.models.voice import VoiceEndReason, VoiceKind, VoiceSession
from app.services.voice import sessions
from app.voice import calls as calls_module
from app.voice.calls import CallOverError, Calls, OpenCall
from app.voice.voqalize.board import BoardBrain
from app.voice.voqalize.meeting import MeetingBrain
from app.voice.voqalize.sdk_logging import forward_sdk_logs
from app.voice.voqalize.switchboard import BrainFor, Switchboard
from tests.voice import API_KEY, GEMINI_KEY
from tests.voice_model import ScriptedModel

SECRET_WORDS = "we are letting Rahul go on Tuesday"


@pytest.fixture
async def person_id(database: Database) -> UUID:
    async with database.session() as session:
        person = Person(
            name="Dhruva N", kind=PersonKind.TEAM, title="", responsibilities="", colour="#000000"
        )
        session.add(person)
        await session.flush()
        return person.id


async def open_session(
    database: Database, person_id: UUID, kind: VoiceKind = VoiceKind.BOARD
) -> VoiceSession:
    """A session as the app leaves it for the worker: asked for, not yet answered."""
    async with database.session() as session:
        token = ApiToken(
            name="Web session",
            kind=TokenKind.SESSION,
            token_hash=hash_token(str(uuid4())),
            scopes=["read", "write"],
            person_id=person_id,
        )
        project = Project(key="ATL", name="Atlas", colour="#000000")
        session.add_all([token, project] if kind is VoiceKind.MEETING else [token])
        await session.flush()
        if kind is VoiceKind.MEETING:
            session.add(ProjectMember(project_id=project.id, person_id=person_id))
        row = VoiceSession(
            person_id=person_id,
            token_id=token.id,
            kind=kind,
            project_id=project.id if kind is VoiceKind.MEETING else None,
            meeting_id=uuid4() if kind is VoiceKind.MEETING else None,
            voqalize_session_id=str(uuid4()),
            scopes=["read", "write"],
            tz="Asia/Kolkata",
        )
        session.add(row)
        return row


async def end_reason(database: Database, row: VoiceSession) -> VoiceEndReason | None:
    async with database.session() as session:
        return await session.scalar(
            select(VoiceSession.end_reason).where(VoiceSession.id == row.id)
        )


async def until(true: Callable[[], Awaitable[bool]]) -> None:
    """Wait for something another task does, for up to five seconds."""
    for _ in range(250):
        if await true():
            return
        await asyncio.sleep(0.02)
    pytest.fail("it never happened")


class Notebook:
    """A listener that keeps what it hears, for the test to read."""

    def __init__(self) -> None:
        self.lines: list[tuple[int, str]] = []
        self.finished = False

    def heard(self, ordinal: int, text: str) -> None:
        self.lines.append((ordinal, text))

    async def finish(self) -> None:
        self.finished = True


class Worker:
    """The brains of a worker, on a socket the stand-in can dial."""

    def __init__(self, database: Database) -> None:
        self.calls = Calls(database)
        self.notebook = Notebook()
        self.model = ScriptedModel()
        self.brains: Mapping[VoiceKind, BrainFor] = {
            VoiceKind.BOARD: lambda call: BoardBrain(
                call, client=self.model.client, model="gemini-2.5-flash"
            ),
            VoiceKind.MEETING: lambda call: MeetingBrain(call, lambda _: self.notebook),
        }

    @asynccontextmanager
    async def call(
        self, voqalize_session_id: str, init: dict[str, object], *, greeting: float = 0.2
    ) -> AsyncIterator[VoqalizeDriver]:
        try:
            async with brain_server(
                lambda: Switchboard(self.calls, self.brains), allow_unverified=True
            ) as server:
                driver = VoqalizeDriver(
                    DirectConnection(server.url, voqalize_session_id, token=None),
                    session_id=voqalize_session_id,
                )
                await driver.open()
                try:
                    assert await driver.start_session(init=init, greeting_timeout=greeting) is None
                    yield driver
                finally:
                    await driver.aclose()
        finally:
            # The server has closed, so every call has been let go of. What is
            # written after that is a task of the worker's own, which must not
            # still be running when the next test empties the tables.
            await self.calls.finished()

    @asynccontextmanager
    async def answering(self, row: VoiceSession) -> AsyncIterator[VoqalizeDriver]:
        assert row.voqalize_session_id is not None
        init: dict[str, object] = {"voice_session_id": str(row.id)}
        async with self.call(row.voqalize_session_id, init) as driver:
            yield driver


@pytest.fixture
def worker(database: Database) -> Worker:
    return Worker(database)


def hung_up(driver: VoqalizeDriver) -> bool:
    return any(isinstance(entry.frame, EndFrame) for entry in driver.log)


async def page_goes(driver: VoqalizeDriver) -> None:
    """End the call from the far side. On a socket of its own a brain leaves the
    closing to whoever dialled, so there is nothing to wait for."""
    await driver.end_session(timeout=0.1)


async def until_hung_up(driver: VoqalizeDriver) -> list[str]:
    """Wait for the hang-up; the notices that came before it."""

    async def ended() -> bool:
        return hung_up(driver)

    await until(ended)
    assert all(command["command"] == "notice" for command in driver.ui_commands)
    return [command["payload"]["code"] for command in driver.ui_commands]


class TestABoardCall:
    async def test_is_answered_aloud_and_closed_when_the_page_goes(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        row = await open_session(database, person_id)
        async with worker.answering(row) as driver:
            worker.model.then(["Hello there."])
            assert (await driver.user_says("Hello?")).text == "Hello there."
            assert len(worker.calls) == 1
            await page_goes(driver)

        async def closed() -> bool:
            return await end_reason(database, row) is VoiceEndReason.CLOSED

        await until(closed)
        assert len(worker.calls) == 0

    async def test_is_closed_by_the_time_the_harness_lets_go(
        self,
        database: Database,
        person_id: UUID,
        worker: Worker,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A write still running when a test returns deadlocks with the next
        test's emptying of the tables."""
        finish = sessions.finish

        async def slowly(session: AsyncSession, one: UUID, reason: VoiceEndReason) -> None:
            await asyncio.sleep(0.2)
            await finish(session, one, reason)

        monkeypatch.setattr(sessions, "finish", slowly)
        row = await open_session(database, person_id)
        async with worker.answering(row):
            pass

        assert await end_reason(database, row) is VoiceEndReason.CLOSED

    async def test_ends_after_two_minutes_of_nobody_speaking(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        row = await open_session(database, person_id)
        async with worker.answering(row) as driver:
            await driver.user_idle(timeout=0.3)
            assert await until_hung_up(driver) == ["idle"]
        assert await end_reason(database, row) is VoiceEndReason.IDLE


class TestAMeeting:
    async def test_hears_everything_and_says_nothing(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        row = await open_session(database, person_id, VoiceKind.MEETING)
        async with worker.answering(row) as driver:
            for words in ("Rahul will take the load test.", "By Tuesday."):
                await driver.user_says(words, timeout=0.1)
            await driver.user_idle(timeout=0.1)

            assert worker.notebook.lines == [
                (1, "Rahul will take the load test."),
                (2, "By Tuesday."),
            ]
            assert not any(turn.units for turn in driver.turns.values())
            assert not hung_up(driver)
            await page_goes(driver)

        async def finished() -> bool:
            return worker.notebook.finished

        await until(finished)


class Writer(Notebook):
    """A listener that gets to its lines only once the call is over."""

    def __init__(self, call: OpenCall) -> None:
        super().__init__()
        self.call = call
        self.written: list[str] = []
        self.refused = False

    async def finish(self) -> None:
        with pytest.raises(CallOverError):
            async with self.call.acting():
                pytest.fail("acted as though the call were still going")
        try:
            for _, words in self.lines:
                async with self.call.finishing() as (_, principal):
                    assert principal.person_id == self.call.facts.person_id
                    self.written.append(words)
        except CallOverError:
            self.refused = True
        await super().finish()


class TestFinishingWhatWasHeard:
    @pytest.fixture
    def writers(self, worker: Worker) -> list[Writer]:
        writers: list[Writer] = []

        def listener(call: OpenCall) -> Writer:
            writers.append(Writer(call))
            return writers[-1]

        worker.brains = {VoiceKind.MEETING: lambda call: MeetingBrain(call, listener)}
        return writers

    @pytest.mark.parametrize(
        "how",
        [
            VoiceEndReason.CLOSED,
            VoiceEndReason.USER,
            VoiceEndReason.REPLACED,
            VoiceEndReason.LIMIT,
            VoiceEndReason.WORKER_STOPPED,
        ],
    )
    async def test_a_line_heard_before_the_end_is_kept_however_it_ended(
        self,
        database: Database,
        person_id: UUID,
        worker: Worker,
        writers: list[Writer],
        how: VoiceEndReason,
    ) -> None:
        row = await open_session(database, person_id, VoiceKind.MEETING)
        async with worker.answering(row) as driver:
            await driver.user_says("Ship it on Tuesday.", timeout=0.1)
            match how:
                case VoiceEndReason.CLOSED:
                    await page_goes(driver)

                    async def let_go() -> bool:
                        return len(worker.calls) == 0

                    await until(let_go)
                case VoiceEndReason.WORKER_STOPPED:
                    await worker.calls.stop()
                case VoiceEndReason.LIMIT:
                    await worker.calls.look(row.started_at + calls_module.LIMIT)
                case _:
                    async with database.session() as session:
                        await session.execute(
                            update(VoiceSession).values(ended_at=now(), end_reason=how)
                        )
                    await worker.calls.look(now())
            await worker.calls.finished()

            assert await end_reason(database, row) is how
            assert writers[0].written == ["Ship it on Tuesday."]

            await driver.user_says("Are we off the air?", timeout=0.1)
            assert len(writers[0].lines) == 1

    @pytest.mark.parametrize("gone", ["signed out", "off the project", "account archived"])
    async def test_nothing_is_written_for_somebody_who_has_gone(
        self,
        database: Database,
        person_id: UUID,
        worker: Worker,
        writers: list[Writer],
        gone: str,
    ) -> None:
        row = await open_session(database, person_id, VoiceKind.MEETING)
        async with worker.answering(row) as driver:
            await driver.user_says("Ship it on Tuesday.", timeout=0.1)
            async with database.session() as session:
                if gone == "signed out":
                    await session.execute(update(ApiToken).values(revoked_at=now()))
                elif gone == "off the project":
                    await session.execute(delete(ProjectMember))
                else:
                    await session.execute(update(Person).values(archived_at=now()))
            await worker.calls.stop()
            await worker.calls.finished()
        assert writers[0].written == []
        assert writers[0].refused

    async def test_a_sign_out_stands_even_if_the_credential_does(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        call = await self._taken(database, person_id, worker)
        async with database.session() as session:
            await session.execute(
                update(VoiceSession).values(ended_at=now(), end_reason=VoiceEndReason.SIGNED_OUT)
            )
        assert not await self._may_finish(call)

    async def _taken(
        self,
        database: Database,
        person_id: UUID,
        worker: Worker,
        kind: VoiceKind = VoiceKind.MEETING,
    ) -> OpenCall:
        row = await open_session(database, person_id, kind)
        assert row.voqalize_session_id is not None
        call = await worker.calls.take(row.id, row.voqalize_session_id, Deaf())
        assert call is not None
        return call

    async def _may_finish(self, call: OpenCall) -> bool:
        try:
            async with call.finishing():
                return True
        except CallOverError:
            return False

    async def test_is_allowed_for_fifteen_seconds(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        call = await self._taken(database, person_id, worker)
        assert await self._may_finish(call)
        for ago, allowed in ((13, True), (16, False)):
            async with database.session() as session:
                await session.execute(
                    update(VoiceSession).values(
                        ended_at=now() - timedelta(seconds=ago), end_reason=VoiceEndReason.USER
                    )
                )
            assert await self._may_finish(call) is allowed

    async def test_has_only_the_scopes_still_held(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        call = await self._taken(database, person_id, worker)
        await call.end(VoiceEndReason.USER)
        async with database.session() as session:
            await session.execute(update(ApiToken).values(scopes=["read"]))
        async with call.finishing() as (_, principal):
            assert principal.scopes == {Scope.READ}

    async def test_board_voice_has_none_of_it(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        call = await self._taken(database, person_id, worker, VoiceKind.BOARD)
        assert not await self._may_finish(call)
        await call.end(VoiceEndReason.USER)
        assert not await self._may_finish(call)

    async def test_one_that_takes_too_long_is_told_in_time_and_then_cancelled(
        self,
        database: Database,
        person_id: UUID,
        worker: Worker,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr(calls_module, "FINISH_WITHIN", timedelta(seconds=0.6))
        monkeypatch.setattr(calls_module, "GIVE_UP_BEFORE", timedelta(seconds=0.4))
        call = await self._taken(database, person_id, worker)
        reached: list[str] = []

        async def finish() -> None:
            assert 0 < call.seconds_to_finish <= 0.2
            try:
                async with asyncio.timeout(call.seconds_to_finish):
                    await asyncio.Event().wait()
            except TimeoutError:
                async with call.finishing():
                    reached.append("marked the rest")
            await asyncio.Event().wait()

        call.when_over(finish)
        await call.end(VoiceEndReason.USER)
        async with asyncio.timeout(5):
            await worker.calls.finished()
        assert reached == ["marked the rest"]
        assert "did not finish what it had heard" in caplog.text


class TestWhoIsAnswered:
    @pytest.mark.parametrize("init", [{}, {"voice_session_id": "x"}, {"voice_session_id": 7}, None])
    async def test_a_call_that_names_no_session_is_hung_up_on(
        self, worker: Worker, init: dict[str, object] | None
    ) -> None:
        unknown: dict[str, object] = {"voice_session_id": str(uuid4())}
        async with worker.call(str(uuid4()), unknown if init is None else init) as driver:
            assert await until_hung_up(driver) == []
            # Said nothing about why, and says nothing to whoever is there.
            assert driver.errors == []
            assert (await driver.user_says("Hello?", timeout=0.1)).units == []
            await driver.user_idle(timeout=0.1)
        assert len(worker.calls) == 0

    async def test_an_ended_session_is_hung_up_on(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        row = await open_session(database, person_id)
        async with database.session() as session:
            await session.execute(
                update(VoiceSession).values(ended_at=now(), end_reason=VoiceEndReason.USER)
            )
        async with worker.answering(row) as driver:
            assert await until_hung_up(driver) == []
        assert await end_reason(database, row) is VoiceEndReason.USER

    async def test_another_call_naming_a_live_session_is_hung_up_on(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        """Knowing a session's id is not being the call it was started for."""
        row = await open_session(database, person_id)
        async with worker.call(str(uuid4()), {"voice_session_id": str(row.id)}) as driver:
            assert await until_hung_up(driver) == []
        assert await end_reason(database, row) is None


async def broken_statement(database: Database) -> None:
    """Fail as a query does: with the words it was given in its message."""
    async with database.session() as session:
        await session.execute(select(cast(literal(SECRET_WORDS), Integer)))


def as_printed(caplog: pytest.LogCaptureFixture) -> str:
    """The log with its tracebacks, and everything attached to each line."""
    formatter = logging.Formatter()
    return "\n".join(f"{formatter.format(line)} {line.__dict__}" for line in caplog.records)


class TestACallThatCannotBeOpened:
    """The SDK would send the page, and Voqalize, whatever was raised."""

    @pytest.mark.parametrize("where", ["take", "build", "start", "greet"])
    async def test_is_ended_as_failed_and_says_nothing_of_why(
        self,
        database: Database,
        person_id: UUID,
        worker: Worker,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        where: str,
    ) -> None:
        async def breaks(*_: object) -> None:
            await broken_statement(database)

        class Broken(BoardBrain):
            def __init__(self, call: OpenCall) -> None:
                if where == "build":
                    raise ValueError(SECRET_WORDS)
                super().__init__(call)

            async def on_session_start(self, session: Session) -> None:
                if where == "start":
                    await breaks()

            async def greet(self, session: Session) -> str | None:
                if where == "greet":
                    await breaks()
                return None

        if where == "take":
            monkeypatch.setattr(sessions, "answer", breaks)
        worker.brains = {VoiceKind.BOARD: Broken}
        row = await open_session(database, person_id)
        with caplog.at_level(logging.DEBUG):
            async with worker.answering(row) as driver:
                notices = await until_hung_up(driver)
                assert (await driver.user_says("Hello?", timeout=0.1)).units == []
            await worker.calls.finished()

        assert driver.errors == []
        assert notices == ["failed"]
        assert await end_reason(database, row) is VoiceEndReason.FAILED
        assert len(worker.calls) == 0
        assert "A voice call could not be opened" in caplog.text
        assert SECRET_WORDS not in as_printed(caplog)

    async def test_ends_nobody_elses_session(
        self,
        database: Database,
        person_id: UUID,
        worker: Worker,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A call that only names a session has no say in how it ends."""

        async def breaks(*_: object) -> None:
            await broken_statement(database)

        monkeypatch.setattr(sessions, "answer", breaks)
        row = await open_session(database, person_id)
        async with worker.call(str(uuid4()), {"voice_session_id": str(row.id)}) as driver:
            assert await until_hung_up(driver) == ["failed"]
        assert await end_reason(database, row) is None


class TestEndingACallFromElsewhere:
    async def _end(self, database: Database, how: VoiceEndReason) -> None:
        async with database.session() as session:
            if how is VoiceEndReason.SIGNED_OUT:
                await session.execute(update(ApiToken).values(revoked_at=func.now()))
            else:
                await session.execute(update(VoiceSession).values(ended_at=now(), end_reason=how))

    @pytest.mark.parametrize(
        "how", [VoiceEndReason.REPLACED, VoiceEndReason.USER, VoiceEndReason.SIGNED_OUT]
    )
    async def test_is_noticed_and_the_page_told_why(
        self, database: Database, person_id: UUID, worker: Worker, how: VoiceEndReason
    ) -> None:
        row = await open_session(database, person_id)
        watching = asyncio.create_task(worker.calls.watch())
        try:
            async with worker.answering(row) as driver:
                await self._end(database, how)
                assert await until_hung_up(driver) == [how.value]
        finally:
            await worker.calls.stop()
            await watching
        assert await end_reason(database, row) is how

    async def test_a_brain_at_work_can_do_nothing_more(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        """Felt at once by the next operation, not at the next look."""
        row = await open_session(database, person_id)
        assert row.voqalize_session_id is not None
        call = await worker.calls.take(row.id, row.voqalize_session_id, Deaf())
        assert call is not None
        async with call.acting() as (_, principal):
            assert principal.person_id == person_id

        await self._end(database, VoiceEndReason.SIGNED_OUT)

        with pytest.raises(CallOverError):
            async with call.acting():
                pytest.fail("acted after signing out")


class Deaf:
    """A line that only remembers what it was told."""

    def __init__(self) -> None:
        self.said: list[str] = []

    def notice(self, code: str) -> None:
        self.said.append(code)

    def hang_up(self) -> None:
        self.said.append("(hung up)")


class TestTheHour:
    async def test_warns_five_minutes_before_and_ends_just_short_of_it(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        row = await open_session(database, person_id)
        assert row.voqalize_session_id is not None
        line = Deaf()
        assert await worker.calls.take(row.id, row.voqalize_session_id, line) is not None
        began = row.started_at

        await worker.calls.look(began + timedelta(minutes=54, seconds=59))
        assert line.said == []
        for _ in range(2):
            await worker.calls.look(began + timedelta(minutes=55))
        assert line.said == ["ending_soon"]
        await worker.calls.look(began + calls_module.LIMIT - calls_module.LIMIT_MARGIN)
        assert line.said == ["ending_soon", "limit", "(hung up)"]
        assert await end_reason(database, row) is VoiceEndReason.LIMIT


class TestStopping:
    async def test_ends_its_calls_and_takes_no_more(
        self, database: Database, person_id: UUID, worker: Worker
    ) -> None:
        row = await open_session(database, person_id)
        assert row.voqalize_session_id is not None
        line = Deaf()
        await worker.calls.take(row.id, row.voqalize_session_id, line)

        await worker.calls.stop()

        assert line.said == ["worker_stopped", "(hung up)"]
        assert await end_reason(database, row) is VoiceEndReason.WORKER_STOPPED
        late = await open_session(database, person_id)
        assert late.voqalize_session_id is not None
        assert await worker.calls.take(late.id, late.voqalize_session_id, Deaf()) is None
        assert await end_reason(database, late) is VoiceEndReason.WORKER_STOPPED


class TestTheLog:
    @pytest.fixture(autouse=True)
    def _forwarding(self) -> object:
        forward_sdk_logs()
        yield
        loguru_logger.remove()

    async def test_has_no_words_in_it_even_when_a_brain_breaks(
        self,
        database: Database,
        person_id: UUID,
        worker: Worker,
        caplog: pytest.LogCaptureFixture,
        capfd: pytest.CaptureFixture[str],
    ) -> None:
        class Breaks(Brain):
            def __init__(self, _: OpenCall) -> None:
                pass

            def on_user_message(
                self, session: Session, msg: UserMessage
            ) -> AsyncGenerator[Speech, None]:
                return self._break(msg)

            async def _break(self, msg: UserMessage) -> AsyncGenerator[Speech, None]:
                yield SpeechStart()
                raise ValueError(f"cannot understand {msg.text}")

        worker.brains = {VoiceKind.BOARD: Breaks}
        row = await open_session(database, person_id)
        with caplog.at_level(logging.DEBUG):
            async with worker.answering(row) as driver:
                await driver.user_says(SECRET_WORDS, timeout=0.2)

        logged = "\n".join(f"{record.getMessage()} {record.__dict__}" for record in caplog.records)
        assert "turn failed" in logged
        assert "ValueError at" in logged
        assert SECRET_WORDS not in logged + "".join(capfd.readouterr())

    @pytest.mark.parametrize("where", ["finish", "session end", "watch"])
    async def test_has_no_words_in_it_when_a_statement_fails(
        self,
        database: Database,
        person_id: UUID,
        worker: Worker,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        where: str,
    ) -> None:
        async def breaks(*_: object) -> None:
            await broken_statement(database)

        class Careless(MeetingBrain):
            async def on_session_end(self, session: Session) -> None:
                if where == "session end":
                    await breaks()

        if where == "finish":
            monkeypatch.setattr(worker.notebook, "finish", breaks)
        if where == "watch":
            monkeypatch.setattr(worker.calls, "look", breaks)
        worker.brains = {VoiceKind.MEETING: lambda call: Careless(call, lambda _: worker.notebook)}
        row = await open_session(database, person_id, VoiceKind.MEETING)
        with caplog.at_level(logging.DEBUG):
            watching = asyncio.create_task(worker.calls.watch())
            async with worker.answering(row) as driver:
                await page_goes(driver)

                async def failed() -> bool:
                    return "DBAPIError at" in as_printed(caplog)

                await until(failed)
            await worker.calls.stop()
            await watching
            await worker.calls.finished()
        assert SECRET_WORDS not in as_printed(caplog)

    @pytest.mark.parametrize("library", ["httpcore", "httpcore2", "httpx2"])
    def test_never_lets_a_library_print_headers(
        self, library: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The model's own client is on the renamed pair, with its key in a header."""
        with caplog.at_level(logging.DEBUG):
            assert not logging.getLogger(f"{library}.http11").isEnabledFor(logging.DEBUG)

    def test_withholds_the_text_of_lines_that_may_quote_somebody(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        def from_module(name: str, function: str) -> None:
            loguru_logger.patch(lambda record: record.update(name=name, function=function)).warning(
                SECRET_WORDS
            )

        with caplog.at_level(logging.DEBUG):
            from_module("voqalize.sdk.voice", "_run_tool")
            from_module("voqalize.sdk.app_events", "parse")
            from_module("voqalize.sdk.voice", "_log_turn")

        texts = [record.getMessage() for record in caplog.records]
        assert [SECRET_WORDS in text for text in texts] == [False, False, True]
        assert "voqalize.sdk.voice._run_tool" in texts[0]


class Relay:
    """The far end of the worker's own connection, for the process test."""

    def __init__(self, status: HTTPStatus | None = None) -> None:
        self.refuse_with = status
        self.authorization: str | None = None
        self.connected: asyncio.Future[ServerConnection] = asyncio.Future()

    def check(self, connection: ServerConnection, request: Request) -> Response | None:
        self.authorization = request.headers.get("Authorization")
        if self.refuse_with is None:
            return None
        return connection.respond(self.refuse_with, "no")

    async def hold(self, connection: ServerConnection) -> None:
        self.connected.set_result(connection)
        await connection.wait_closed()


SLOW_TO_FINISH = """
import asyncio, sys
from app.models.person import Person, PersonKind
from app.models.voice import VoiceKind
from app.voice import worker
from app.voice.voqalize.meeting import MeetingBrain

class Slow:
    def __init__(self, call):
        self.call = call

    async def finish(self):
        await asyncio.sleep(worker.GOODBYE_SECONDS + 1)
        async with self.call.finishing() as (session, _):
            session.add(Person(name="Written at the last", kind=PersonKind.TEAM, title="",
                               responsibilities="", colour="#000000"))

worker.brains_for = lambda _: {VoiceKind.MEETING: lambda call: MeetingBrain(call, Slow)}
sys.exit(worker.main())
"""
"""The worker, with a meeting that needs longer than a goodbye to finish."""


class TestTheProcess:
    """``python -m app.voice.worker``, as a deployment runs it."""

    @asynccontextmanager
    async def _running(
        self,
        settings: Settings,
        tmp_path: Path,
        relay: Relay,
        *,
        program: tuple[str, str] = ("-m", "app.voice.worker"),
        **without: str,
    ) -> AsyncIterator[asyncio.subprocess.Process]:
        async with serve(relay.hold, "127.0.0.1", 0, process_request=relay.check) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            environment = {
                **{k: v for k, v in os.environ.items() if not k.startswith("CYLIST_")},
                "TMPDIR": str(tmp_path),
                "CYLIST_DATABASE_URL": settings.database_url,
                "CYLIST_LOG_FORMAT": "json",
                "CYLIST_LOG_LEVEL": "DEBUG",
                "CYLIST_VOQALIZE_API_KEY": API_KEY,
                "CYLIST_VOQALIZE_AGENT_ID": "agent-for-tests",
                "CYLIST_VOQALIZE_CORTEX_URL": f"ws://127.0.0.1:{port}/agent",
                "CYLIST_GEMINI_API_KEY": GEMINI_KEY,
                **without,
            }
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                *program,
                cwd=Path(__file__).parents[1],
                env=environment,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                yield process
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.communicate()

    async def _finished(self, process: asyncio.subprocess.Process) -> tuple[int | None, str]:
        async with asyncio.timeout(20):
            _, log = await process.communicate()
        for line in log.decode().splitlines():
            json.loads(line)  # everything it says goes through our formatter
        return process.returncode, log.decode()

    async def _place_call(self, database: Database, relay: Relay, row: VoiceSession) -> None:
        """Have the relay hand the worker this session's call, and see it taken."""
        assert row.voqalize_session_id is not None
        async with asyncio.timeout(20):
            connection = await relay.connected
        start = await WireSerializer().serialize(
            SessionStartFrame(
                session_id=row.voqalize_session_id,
                turn_id=1,
                init={"voice_session_id": str(row.id)},
                wire_version=WIRE_VERSION,
                capabilities=frozenset(),
            )
        )
        await connection.send(UUID(row.voqalize_session_id).bytes + start)

        async def answered() -> bool:
            async with database.session() as session:
                return await session.scalar(select(VoiceSession.seen_at)) is not None

        await until(answered)

    async def test_a_meeting_is_written_down_before_sigterm_stops_it(
        self, settings: Settings, database: Database, person_id: UUID, tmp_path: Path
    ) -> None:
        row = await open_session(database, person_id, VoiceKind.MEETING)
        relay = Relay()
        async with self._running(
            settings, tmp_path, relay, program=("-c", SLOW_TO_FINISH)
        ) as process:
            await self._place_call(database, relay, row)
            process.send_signal(signal.SIGTERM)
            status, log = await self._finished(process)

        assert status == 0, log
        assert await end_reason(database, row) is VoiceEndReason.WORKER_STOPPED
        async with database.session() as session:
            names = list(await session.scalars(select(Person.name)))
        assert "Written at the last" in names, log

    async def test_answers_a_call_and_leaves_cleanly_on_sigterm(
        self, settings: Settings, database: Database, person_id: UUID, tmp_path: Path
    ) -> None:
        row = await open_session(database, person_id)
        relay = Relay()
        async with self._running(settings, tmp_path, relay) as process:
            await self._place_call(database, relay, row)
            assert (tmp_path / "cylist-voice-worker.alive").exists()

            process.send_signal(signal.SIGTERM)
            status, log = await self._finished(process)

        assert status == 0, log
        assert await end_reason(database, row) is VoiceEndReason.WORKER_STOPPED
        assert not (tmp_path / "cylist-voice-worker.alive").exists()
        assert relay.authorization == f"Bearer {API_KEY}"
        assert API_KEY not in log
        assert GEMINI_KEY not in log

    async def test_gives_up_when_the_relay_refuses_its_key(
        self, settings: Settings, database: Database, tmp_path: Path
    ) -> None:
        relay = Relay(HTTPStatus.UNAUTHORIZED)
        async with self._running(settings, tmp_path, relay) as process:
            status, log = await self._finished(process)

        assert status == 1
        assert "AuthRejected" in log
        assert API_KEY not in log

    async def test_will_not_run_with_voice_off(self, settings: Settings, tmp_path: Path) -> None:
        relay = Relay()
        async with self._running(settings, tmp_path, relay, CYLIST_GEMINI_API_KEY="") as process:
            status, log = await self._finished(process)

        assert status == 1
        assert "Voice is off" in log
        assert not relay.connected.done()

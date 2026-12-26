"""The calls this worker is holding, and what a brain may do in one.

A brain is given an :class:`OpenCall` and nothing else of ours. It has no
principal to keep: :meth:`OpenCall.acting` opens a transaction and works out
who the person is, and what they may do, afresh each time, so that being taken
off a project or signing out is felt by the very next thing asked for.

A call ends in one of two ways, and both are written to its row. Either the
other end goes away, and the brain says so through :meth:`Calls.closed`; or it
has to stop — another tab took over, the person signed out, the hour is up —
which :meth:`Calls.watch` notices, looking every second at the rows it holds.

Either way a meeting may have heard more than it has written down. What it was
given to do about that, with :meth:`OpenCall.when_over`, is run once, by this
module and not by the connection, so that no way of ending skips it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.core.clock import now
from app.db import Database
from app.models.voice import VoiceEndReason, VoiceKind
from app.services.voice import sessions
from app.services.voice.gateway import LONGEST_SESSION
from app.services.voice.sessions import FINISH_WITHIN, Call
from app.voice.failures import described

logger = logging.getLogger(__name__)

LOOK_EVERY = timedelta(seconds=1)
"""How often the rows are checked, and so how long a call can outlive the
moment somebody ended it from another tab."""

SWEEP_EVERY = timedelta(seconds=60)

LIMIT = LONGEST_SESSION

LIMIT_MARGIN = timedelta(seconds=10)
"""How far short of :data:`LIMIT` we end it, so that the call is ended by us,
with a reason the page can show, and not cut off."""

WARN_BEFORE = timedelta(minutes=5)

GIVE_UP_BEFORE = timedelta(seconds=3)
"""How much of :data:`~app.services.voice.sessions.FINISH_WITHIN` is kept back
for saying what was not got to. It also covers the second or so that a session
ended from elsewhere has been over for when we notice."""

ENDING_SOON = "ending_soon"
"""The notice that says the hour is nearly up. Every other notice is the
:class:`~app.models.voice.VoiceEndReason` the call is ending for."""


class CallOverError(Exception):
    """The session ended, or its credential did, while a brain was working.

    Nothing was written: the transaction it is raised from is rolled back.
    """


class Line(Protocol):
    """The connection a call is on, as far as anything but the SDK cares."""

    def notice(self, code: str) -> None:
        """Send the page a ``notice``. Never blocks."""

    def hang_up(self) -> None:
        """End the call once what is already queued has gone out. Never blocks."""


class OpenCall:
    """One call in progress."""

    def __init__(self, calls: Calls, call: Call, line: Line) -> None:
        self._calls = calls
        self._call = call
        self.line = line
        self.warned = False
        self.is_over = False
        """Set as the call is let go of. Nothing heard after it counts."""
        self._finish: Callable[[], Awaitable[None]] | None = None
        self._finish_by = 0.0

    @property
    def id(self) -> UUID:
        return self._call.voice_session_id

    @property
    def kind(self) -> VoiceKind:
        return self._call.kind

    @property
    def database(self) -> Database:
        return self._calls.database

    @property
    def facts(self) -> Call:
        """Whose it is, which meeting, and the time zone they are in."""
        return self._call

    @property
    def zone(self) -> ZoneInfo:
        """The time zone "today" is read in."""
        return self._call.zone

    @property
    def person_id(self) -> UUID:
        return self._call.person_id

    @asynccontextmanager
    async def acting(self) -> AsyncIterator[tuple[AsyncSession, Principal]]:
        """A transaction, and who to do things as in it.

        Keep it short, and never hold one across a model call or while
        speaking: a pool is a handful of connections.

        Raises:
            CallOverError: if the session may do nothing more.
        """
        async with self._calls.database.session() as session:
            principal = await sessions.principal_for(session, self.id)
            if principal is None:
                raise CallOverError
            yield session, principal

    @asynccontextmanager
    async def finishing(self) -> AsyncIterator[tuple[AsyncSession, Principal]]:
        """:meth:`acting`, for writing down what a meeting heard before it ended.

        Allowed while the call runs and for
        :data:`~app.services.voice.sessions.FINISH_WITHIN` after, whoever
        ended it. Everything is still asked afresh each time.

        Raises:
            CallOverError: in a board call that is over or not; once that time
                is up; after a sign-out; or if they are off the project.
        """
        async with self.database.session() as session:
            yield session, await self.finishing_as(session)

    async def finishing_as(self, session: AsyncSession) -> Principal:
        """Who :meth:`finishing` acts as, for a service that opens transactions of
        its own and asks again in each.

        Raises:
            CallOverError: as :meth:`finishing` does.
        """
        principal = await sessions.principal_to_finish(session, self.id)
        if principal is None:
            raise CallOverError
        return principal

    def when_over(self, finish: Callable[[], Awaitable[None]]) -> None:
        """Have ``finish`` run once the call has ended, however it ends.

        It is cancelled if it outlasts
        :data:`~app.services.voice.sessions.FINISH_WITHIN`.
        """
        self._finish = finish

    @property
    def seconds_to_finish(self) -> float:
        """How long ``finish`` should go on working, for ``asyncio.timeout``.

        Reaches zero :data:`GIVE_UP_BEFORE` before :meth:`finishing` starts to
        refuse, which is the time there is to mark whatever is left.
        """
        return max(0.0, self._finish_by - asyncio.get_running_loop().time())

    def let_go(self) -> None:
        """Hear nothing more, and start the clock. For :class:`Calls` alone."""
        self.is_over = True
        budget = FINISH_WITHIN - GIVE_UP_BEFORE
        self._finish_by = asyncio.get_running_loop().time() + budget.total_seconds()

    async def finish(self) -> None:
        """Run what :meth:`when_over` was given. For :class:`Calls` alone."""
        if self._finish is not None:
            await self._finish()

    async def end(self, reason: VoiceEndReason) -> None:
        """Stop this call from our side, and tell the page why."""
        await self._calls.end([self], reason)

    def age(self, moment: datetime) -> timedelta:
        return moment - self._call.started_at


class Calls:
    """Every call this worker is holding."""

    def __init__(self, database: Database) -> None:
        self.database = database
        self._open: dict[UUID, OpenCall] = {}
        self._finishing: set[asyncio.Task[None]] = set()
        self._stopping = False

    def __len__(self) -> int:
        return len(self._open)

    async def take(
        self, voice_session_id: UUID, voqalize_session_id: str, line: Line
    ) -> OpenCall | None:
        """Answer a call, or None if it is not one to answer.

        See :func:`app.services.voice.sessions.answer` for what that takes.
        """
        async with self.database.session() as session:
            call = await sessions.answer(session, voice_session_id, voqalize_session_id)
        if call is None:
            logger.warning(
                "Refused a voice call that names no open session",
                extra={"context": {"voqalize_session_id": voqalize_session_id}},
            )
            return None
        if self._stopping:
            async with self.database.session() as session:
                await sessions.finish(session, voice_session_id, VoiceEndReason.WORKER_STOPPED)
            return None
        taken = OpenCall(self, call, line)
        self._open[taken.id] = taken
        logger.info(
            "Voice call taken",
            extra={"context": {"voice_session_id": str(taken.id), "kind": taken.kind.value}},
        )
        return taken

    async def not_opened(self, voice_session_id: UUID, voqalize_session_id: str) -> None:
        """Answering this call failed before there was an :class:`OpenCall`."""
        async with self.database.session() as session:
            await sessions.never_opened(session, voice_session_id, voqalize_session_id)

    def closed(self, call: OpenCall) -> None:
        """The connection has gone. If nobody had ended the call, that did.

        Returns at once: the rest is done by a task of ours, which the
        connection's own tidying up cannot cancel.
        """
        self._open.pop(call.id, None)
        self._let_go(call)

    async def end(self, calls: list[OpenCall], reason: VoiceEndReason) -> None:
        """End these calls: the rows first, so nothing can be confirmed in one
        that is on its way out, and then the lines."""
        async with self.database.session() as session:
            for call in calls:
                await sessions.finish(session, call.id, reason)
        for call in calls:
            self._drop(call, reason)

    def _drop(self, call: OpenCall, reason: VoiceEndReason) -> None:
        """Tell the page and let go. The row is already ended."""
        if self._open.pop(call.id, None) is not None:
            call.line.notice(reason.value)
            call.line.hang_up()
            self._let_go(call)

    def _let_go(self, call: OpenCall) -> None:
        if call.is_over:
            return
        call.let_go()
        task = asyncio.create_task(self._finish(call), name=f"cylist-voice-finish-{call.id}")
        self._finishing.add(task)
        task.add_done_callback(self._finishing.discard)

    async def _finish(self, call: OpenCall) -> None:
        """End the row if nothing has, and let a meeting write down the rest."""
        try:
            async with asyncio.timeout(FINISH_WITHIN.total_seconds()):
                try:
                    async with self.database.session() as session:
                        await sessions.finish(session, call.id, VoiceEndReason.CLOSED)
                except Exception as error:
                    # The sweep will end it, for want of anybody vouching for it.
                    self._failed("A finished voice call could not be recorded", call, error)
                await call.finish()
        except Exception as error:
            self._failed("A voice call did not finish what it had heard", call, error)

    def _failed(self, what: str, call: OpenCall, error: Exception) -> None:
        logger.error(
            what,
            extra={"context": {"voice_session_id": str(call.id), "error": described(error)}},
        )

    async def finished(self) -> None:
        """Wait for the calls let go of so far. None takes longer than
        :data:`~app.services.voice.sessions.FINISH_WITHIN`."""
        if self._finishing:
            await asyncio.wait(self._finishing)

    async def stop(self) -> None:
        """Take no more calls, and end the ones there are."""
        self._stopping = True
        await self.end(list(self._open.values()), VoiceEndReason.WORKER_STOPPED)

    async def watch(self) -> None:
        """Look after the calls until :meth:`stop`.

        Never dies of one bad pass: a database that is away for a minute must
        not leave calls that nothing can end.
        """
        vouched = swept = now() - SWEEP_EVERY
        while not self._stopping:
            try:
                moment = now()
                await self.look(moment)
                if moment - vouched >= sessions.STAMP_EVERY:
                    async with self.database.session() as session:
                        await sessions.vouch(session, list(self._open))
                    vouched = moment
                if moment - swept >= SWEEP_EVERY:
                    async with self.database.session() as session:
                        await sessions.sweep_lost(session)
                    swept = moment
            except Exception as error:
                logger.error(
                    "The voice worker failed to look over its calls",
                    extra={"context": {"error": described(error)}},
                )
            await asyncio.sleep(LOOK_EVERY.total_seconds())

    async def look(self, moment: datetime) -> None:
        """One pass: let go of what has been ended, and mind the hour."""
        if not self._open:
            return
        async with self.database.session() as session:
            over = await sessions.over(session, list(self._open))
        for voice_session_id, reason in over.items():
            call = self._open.get(voice_session_id)
            if call is not None:
                self._drop(call, reason)

        due = [c for c in self._open.values() if c.age(moment) >= LIMIT - LIMIT_MARGIN]
        if due:
            await self.end(due, VoiceEndReason.LIMIT)
        for call in self._open.values():
            if not call.warned and call.age(moment) >= LIMIT - WARN_BEFORE:
                call.warned = True
                call.line.notice(ENDING_SOON)

"""Writing down what is said, and having each line read.

Two things happen to a stretch of speech, and they are kept apart because one of them
waits on somebody else. It is **written down** at once, so the page has it within a
moment and nothing after that can lose it. Then it is **read**, one line at a time
and in order, since what one line did is what the next is read beside.

Neither is done in the turn. When anybody speaks Voqalize drops what the brain was
doing for the words before, so both are tasks of the listener's own, which outlive
the turn and, for as long as :attr:`~app.voice.calls.OpenCall.seconds_to_finish`
allows, the call.

A line that cannot be read says "Not checked", and none is left saying it is still
being checked: not when a model is away, not when a room talks faster than one
reads, and not when the call is over first.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from app.core.clock import now
from app.core.errors import AppError
from app.db import is_passing
from app.models.voice import VoiceEndReason
from app.services.meetings import hearing, surroundings
from app.services.meetings.hearing import Heard
from app.voice.calls import CallOverError, OpenCall
from app.voice.failures import described
from app.voice.meeting.deciding import Scene, decide
from app.voice.meeting.reading import PatientReader, Reader, ReaderFailedError, Reading
from app.voice.meeting.showing import page_of

logger = logging.getLogger(__name__)

BESIDE: Final = 6
"""How many lines one is read with, itself included."""

MAX_WAITING: Final = 40
"""How many lines may wait to be read. Past it the oldest is given up on: what was
decided a few minutes ago can be read by a person, and what is being decided now is
what the page is being watched for."""

WRITE_AGAIN_SECONDS: Final = 1.0
"""Between tries at writing a line down, while the database is away."""


@dataclass(frozen=True)
class _Said:
    ordinal: int
    text: str
    at: datetime


class MeetingListener:
    """The :class:`~app.voice.listening.Listener` of a meeting."""

    def __init__(self, call: OpenCall, reader: Reader | PatientReader) -> None:
        self._call = call
        self._reader = reader
        self._unwritten: asyncio.Queue[_Said | None] = asyncio.Queue()
        """Bounded by the hour a call may last, and by how fast people talk."""
        self._unread: deque[tuple[Heard, datetime]] = deque()
        self._something = asyncio.Event()
        """There is a line to read, or there will be no more."""
        self._all_written = False
        self._out_of_time = asyncio.Event()
        self._writing = asyncio.create_task(self._write(), name=f"cylist-meeting-write-{call.id}")
        self._reading = asyncio.create_task(self._read(), name=f"cylist-meeting-read-{call.id}")

    def heard(self, ordinal: int, text: str) -> None:
        text = text.replace("\x00", "")  # which no database column of text can hold
        if text.strip() and not self._call.is_over:
            self._unwritten.put_nowait(_Said(ordinal, text, now()))

    async def finish(self) -> None:
        self._unwritten.put_nowait(None)
        both = {self._writing, self._reading}
        try:
            _, late = await asyncio.wait(both, timeout=self._call.seconds_to_finish)
            if late:
                # Not cancelled: what is half-way through being done is done, and what
                # has not been begun is marked. The call allows a few seconds for that.
                self._out_of_time.set()
                await asyncio.wait(both)
        finally:
            for task in both:
                task.cancel()

    # --- Writing down ---

    async def _write(self) -> None:
        try:
            await self._write_all()
        except Exception as error:
            # Nobody should go on talking to a meeting that keeps nothing.
            self._log("A meeting stopped being written down", described(error))
            await self._end_call()
        finally:
            self._all_written = True
            self._something.set()

    async def _write_all(self) -> None:
        while (said := await self._unwritten.get()) is not None:
            heard = await self._write_down(said)
            if heard is None or heard.checked:
                continue
            if len(self._unread) >= MAX_WAITING:
                await self._give_up_on(self._unread.popleft()[0])
            self._unread.append((heard, said.at))
            self._something.set()

    async def _end_call(self) -> None:
        """End the call, however long the database takes to agree to it."""
        while not self._call.is_over:
            try:
                await self._call.end(VoiceEndReason.FAILED)
            except Exception as error:
                self._log("A meeting's call could not be ended", described(error))
                await asyncio.sleep(WRITE_AGAIN_SECONDS)

    async def _write_down(self, said: _Said) -> Heard | None:
        """One line, tried for as long as it is the database that is away."""
        meeting_id = self._call.facts.meeting_id
        if meeting_id is None:
            return None
        while True:
            try:
                async with self._call.finishing() as (session, principal):
                    return await hearing.record_line(
                        session,
                        principal,
                        meeting_id,
                        voice_session_id=self._call.id,
                        turn_key=str(said.ordinal),
                        text=said.text,
                        heard_at=said.at,
                    )
            except CallOverError:
                return None
            except AppError as refusal:
                # Whoever is listening may not write here any more.
                self._log("A meeting may not be written to", type(refusal).__name__)
                await self._end_call()
                return None
            except Exception as error:
                self._log("A meeting's line could not be written down", described(error))
                if self._out_of_time.is_set() or not is_passing(error):
                    return None  # lost, but not the ones behind it
                await asyncio.sleep(WRITE_AGAIN_SECONDS)

    # --- Reading ---

    async def _read(self) -> None:
        while True:
            while not self._unread:
                if self._all_written:
                    return
                self._something.clear()
                await self._something.wait()
            heard, at = self._unread.popleft()
            if self._out_of_time.is_set() or not await self._read_one(heard, at):
                await self._give_up_on(heard)

    async def _read_one(self, heard: Heard, at: datetime) -> bool:
        """Have a line read, and do what it leads to. False if it could not be."""
        try:
            scene = await self._look(heard, at)
            if scene is None:
                return True  # the line has gone, with its meeting
            reading = await self._unless_out_of_time(self._reader.read(page_of(scene)))
            await hearing.settle(
                self._call.database,
                self._call.finishing_as,
                heard.line_id,
                heard.revision,
                decide(scene, reading),
            )
        except ReaderFailedError as error:
            self._log("A meeting's line was not read", str(error))
        except (CallOverError, AppError) as refusal:
            self._log("A meeting's line may not be acted on", type(refusal).__name__)
        except Exception as error:
            self._log("A meeting's line could not be read", described(error))
        else:
            return True
        return False

    async def _look(self, heard: Heard, at: datetime) -> Scene | None:
        meeting_id = self._call.facts.meeting_id
        if meeting_id is None:
            return None
        async with self._call.finishing() as (session, principal):
            # Lines written down since this one was are in the way of the ones before it.
            since = len(self._unread)
            lately = await hearing.look_back(session, principal, meeting_id, lines=BESIDE + since)
            around = await surroundings.look_around(session, principal, meeting_id)
        found = [index for index, line in enumerate(lately.lines) if line.id == heard.line_id]
        if not found:
            return None
        return Scene(
            line=lately.lines[found[0]],
            lately=lately,
            around=around,
            today=at.astimezone(self._call.facts.zone).date(),
        )

    async def _unless_out_of_time(self, reading: Awaitable[Reading]) -> Reading:
        """Wait for a model, but not past the time there is."""
        asked = asyncio.ensure_future(reading)
        over = asyncio.create_task(self._out_of_time.wait())
        try:
            await asyncio.wait({asked, over}, return_when=asyncio.FIRST_COMPLETED)
            if asked.done():
                return asked.result()
            raise ReaderFailedError("the call was over first")
        finally:
            for task in (asked, over):
                task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await asked

    async def _give_up_on(self, heard: Heard) -> None:
        """Say that a line was not checked. Needs nobody's leave: it takes nothing
        from the meeting and gives it nothing but the truth."""
        try:
            async with self._call.database.session() as session:
                await hearing.mark_not_checked(session, heard.line_id, heard.revision)
        except AppError:
            pass  # the meeting has been deleted, and the line with it
        except Exception as error:
            self._log("A meeting's line could not be marked", described(error))

    def _log(self, what: str, why: str) -> None:
        logger.warning(
            what,
            extra={"context": {"voice_session_id": str(self._call.id), "why": why}},
        )

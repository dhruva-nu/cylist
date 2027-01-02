"""Which brain answers a call.

The SDK builds a brain per call before saying whose call it is; what the
session was started for only arrives with the call itself. So the brain it
builds is a :class:`Switchboard`, which looks the session up, refuses it if
it is not one to answer, and from then on hands everything to the brain for
its kind.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Callable, Mapping
from uuid import UUID

from voqalize.sdk import (
    Action,
    Brain,
    Error,
    Finalize,
    RTVIMessage,
    Session,
    Speech,
    UserIdle,
    UserMessage,
)

from app.models.voice import VoiceEndReason, VoiceKind
from app.voice.calls import Calls, OpenCall
from app.voice.failures import described
from app.voice.voqalize.silence import silence

logger = logging.getLogger(__name__)

type BrainFor = Callable[[OpenCall], Brain]


class Notice(Action):
    """Something the page has to say in words, by its code."""

    code: str


class SessionLine:
    """A :class:`~app.voice.calls.Line` over an SDK session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def notice(self, code: str) -> None:
        self._session.dispatch(Notice(code=code))

    def hang_up(self) -> None:
        self._session.end(reason="ended by Cylist")


def _named_in(session: Session) -> UUID | None:
    """The session of ours this call says it is, if it says so sensibly."""
    named = session.init.get("voice_session_id")
    try:
        return UUID(named) if isinstance(named, str) else None
    except ValueError:
        return None


def _context(session: Session, error: Exception) -> dict[str, object]:
    return {"context": {"voqalize_session_id": session.id, "error": described(error)}}


class Switchboard(Brain):
    """Answers one call by handing it to the brain for its kind."""

    def __init__(self, calls: Calls, brains: Mapping[VoiceKind, BrainFor]) -> None:
        self._calls = calls
        self._brains = brains
        self._call: OpenCall | None = None
        self._brain: Brain | None = None

    async def on_session_start(self, session: Session) -> None:
        # Nothing may be raised from here or from `greet`. The SDK sends its
        # message to Voqalize and to the page, and a database error's holds
        # the statement and everything it was given.
        try:
            await self._open(session)
        except Exception as error:
            await self._give_up(session, error)

    async def _open(self, session: Session) -> None:
        voice_session_id = _named_in(session)
        if voice_session_id is None:
            logger.warning(
                "Refused a voice call that names no session of ours",
                extra={"context": {"voqalize_session_id": session.id}},
            )
            call = None
        else:
            call = await self._calls.take(voice_session_id, session.id, SessionLine(session))
        if call is None:
            session.end(reason="not a session to answer")
            return
        self._call = call
        brain = self._brains[call.kind](call)
        # As the SDK does for the brain it built, which this one is not. A
        # model's tools have no other way to reach the call.
        brain._session = session
        self._brain = brain
        await brain.on_session_start(session)

    async def _give_up(self, session: Session, error: Exception) -> None:
        """End a call that could not be opened, as failed."""
        logger.error("A voice call could not be opened", extra=_context(session, error))
        self._brain = None
        voice_session_id = _named_in(session)
        try:
            if self._call is not None:
                await self._call.end(VoiceEndReason.FAILED)
            else:
                SessionLine(session).notice(VoiceEndReason.FAILED.value)
                if voice_session_id is not None:
                    await self._calls.not_opened(voice_session_id, session.id)
        except Exception as again:
            # What broke the call may well be the database. The row is then
            # ended by the sweep, for want of anybody vouching for it.
            logger.error(
                "A failed voice call could not be recorded", extra=_context(session, again)
            )
        session.end(reason="could not be opened")

    async def on_session_end(self, session: Session) -> None:
        # Said first, so that nothing the brain does on its way out can keep
        # the call open.
        if self._call is not None:
            self._calls.closed(self._call)
        try:
            if self._brain is not None:
                await self._brain.on_session_end(session)
        except Exception as error:
            # The SDK swallows what is raised here, so it is logged here.
            logger.error("A voice brain failed to finish", extra=_context(session, error))

    async def greet(self, session: Session) -> str | None:
        try:
            return None if self._brain is None else await self._brain.greet(session)
        except Exception as error:
            await self._give_up(session, error)
            return None

    def on_user_message(self, session: Session, msg: UserMessage) -> AsyncGenerator[Speech, None]:
        # Not a generator itself: a brain that must not lose a word takes it
        # in this call, before there is a turn for anybody to interrupt.
        return silence() if self._brain is None else self._brain.on_user_message(session, msg)

    def on_user_idle(self, session: Session, idle: UserIdle) -> AsyncGenerator[Speech, None]:
        return silence() if self._brain is None else self._brain.on_user_idle(session, idle)

    async def on_rtvi(self, session: Session, msg: RTVIMessage) -> None:
        if self._brain is not None:
            await self._brain.on_rtvi(session, msg)

    async def on_finalize(self, session: Session, fin: Finalize) -> None:
        if self._brain is not None:
            await self._brain.on_finalize(session, fin)

    async def on_error(self, session: Session, error: Error) -> None:
        logger.warning(
            "Voqalize reported an error in a call",
            extra={
                "context": {
                    "voqalize_session_id": session.id,
                    "code": str(error.code),
                    "fatal": error.fatal,
                }
            },
        )
        if self._brain is not None:
            await self._brain.on_error(session, error)

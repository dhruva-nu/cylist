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

from app.models.voice import VoiceKind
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
        call = await self._take(session)
        if call is None:
            # Hung up on quietly. Raising would do it too, but the SDK sends
            # what was raised to the browser.
            session.end(reason="not a session to answer")
            return
        self._call = call
        brain = self._brains[call.kind](call)
        # As the SDK does for the brain it built, which this one is not. A
        # model's tools have no other way to reach the call.
        brain._session = session
        self._brain = brain
        await brain.on_session_start(session)

    async def _take(self, session: Session) -> OpenCall | None:
        named = session.init.get("voice_session_id")
        try:
            voice_session_id = UUID(named) if isinstance(named, str) else None
        except ValueError:
            voice_session_id = None
        if voice_session_id is None:
            logger.warning(
                "Refused a voice call that names no session of ours",
                extra={"context": {"voqalize_session_id": session.id}},
            )
            return None
        return await self._calls.take(voice_session_id, session.id, SessionLine(session))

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
        return None if self._brain is None else await self._brain.greet(session)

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

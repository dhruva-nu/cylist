"""The one change waiting for a yes, and everything that can become of it.

**The model has no part in it after it has asked.** It names a change; from
there the plan, the words read back, whether what came next was a yes, the
write and the account of it are all code. :meth:`Changing.heard` is asked about
every sentence before the model is, and answers the ones that are about the
change itself.

**A yes counts only if the question was heard**, all of it, just before, in an
earlier turn. Voqalize reports what was played of each thing said, so a yes
spoken before the question, over it or long after it has it read out again
instead.

**The work outlives the turn that asked for it.** Speaking over the voice
cancels a turn wherever it stands, and a write cut off there would be one nobody
could account for. So each step is a task of its own, one after another, and the
turn only waits for what to say.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import Any, Final, Protocol
from uuid import UUID

from app.core.clock import today
from app.core.errors import AppError
from app.db import is_passing
from app.models.voice import VoiceDecider, VoiceProposal, VoiceProposalStatus
from app.services.voice import changes, proposals
from app.services.voice.changes import Change, Made, NothingToDoError, Planned
from app.services.voice.proposals import Decision
from app.voice.board import asking
from app.voice.board.answers import INFORMATION
from app.voice.board.assent import Reply, pressed_the_button, reply
from app.voice.board.facts import Asker
from app.voice.board.prompt import COULD_NOT
from app.voice.calls import CallOverError
from app.voice.failures import described

logger = logging.getLogger(__name__)

NOTHING_CHANGED: Final = "Nothing was changed."
DROPPED: Final = f"OK. {NOTHING_CHANGED}"
NOT_MADE: Final = f"I couldn't make that change. {NOTHING_CHANGED}"
UNSURE: Final = "I can't tell whether that was changed. Have a look at the card."
NOT_WAITING: Final = f"That isn't waiting any more. {NOTHING_CHANGED}"

YES_AFTER: Final = 0.3
"""Seconds after the question before which a yes cannot be to it: nobody answers
that fast, so they had begun to speak over it."""

YES_WITHIN: Final = 30.0
"""And until which it still is. Said later, it may well be to somebody in the
room, so the question is read out again instead."""

ASKING_PATIENCE: Final = 5.0
"""Seconds to work a change out in. Nothing is written by then, so giving up is safe."""

TRIES: Final = 3
"""How often a step is done again when the database got two of them in each
other's way, or was away for a moment."""


class Caller(Asker, Protocol):
    @property
    def id(self) -> UUID:
        """The voice session's."""


class Screen(Protocol):
    """The page, as far as a change waiting on it goes."""

    def propose(self, proposal_id: UUID, planned: Planned) -> None: ...

    def proposal_closed(self, proposal_id: UUID, outcome: str) -> None: ...


@dataclass(frozen=True)
class Said:
    """Something to say, and what it is about."""

    line: str
    card: str | None = None
    asks: UUID | None = None
    """The change this is the question of, which has to be heard for a yes to count."""


@dataclass
class _Held:
    id: UUID
    planned: Planned
    line: str
    heard_at: float | None = None
    """When the last of the question had been played to them, by the event loop."""

    agreed: bool = False
    """They have said yes, and it is being made. Too late to be dropped."""

    @property
    def card(self) -> str | None:
        return self.planned.card.reference if self.planned.card else None


type Answer = Callable[[], Awaitable[Said]]


class Changing:
    def __init__(
        self,
        call: Caller,
        screen: Screen,
        note: Callable[[str], None],
        *,
        yes_after: float,
        yes_within: float,
    ) -> None:
        self._yes_after = yes_after
        self._yes_within = yes_within
        self._call = call
        self._screen = screen
        self._note = note
        """Tells the model what it was not there for."""

        self._turn = 0
        self._held: _Held | None = None
        self._last: _Held | None = None
        """What was read back last, whether or not it is still waiting."""

        self._in_order = asyncio.Lock()
        self._working: set[asyncio.Task[Said]] = set()
        self._untold: asyncio.Task[Said] | None = None
        """The step the last turn began, until that turn waits for what to say."""

    # --- What is said ----------------------------------------------------------

    def heard(self, said: str) -> Answer | None:
        """A new turn began with this. What to do about it, if it is about the change
        that is waiting; ``None`` if it is for the model, in which case nothing is
        waiting any more.

        It is begun here, and only waited for by the turn: one they had already
        spoken past is never run, and what they answered would be lost with it.
        """
        self._turn += 1
        turn = self._turn
        if (untold := self._untold) is not None:
            self._untold = None
            self._tell_when_done(untold)
        if pressed_the_button(said) and (last := self._last) is not None:
            return self._begin(self._again(last, turn))
        held = self._held
        if held is None:
            return None
        match reply(said, held.planned.change.kind):
            case Reply.YES if self._just_heard(held) and not held.agreed:
                held.agreed = True
                return self._begin(self._yes(held, turn))
            case Reply.YES | Reply.AGAIN:
                return self._begin(self._again(held, turn))
            case Reply.NO:
                self._held = None
                return self._begin(self._no(held, turn))
            case Reply.SOMETHING_ELSE:
                self._held = None
                if not held.agreed:
                    self._note(f"(What you read back to them was dropped. {NOTHING_CHANGED})")
                    self._start(self._drop(held, by=None))
                return None

    def _just_heard(self, held: _Held) -> bool:
        if held.heard_at is None:
            return False
        since = asyncio.get_running_loop().time() - held.heard_at
        return self._yes_after <= since <= self._yes_within

    def question_heard(self, proposal_id: UUID) -> None:
        """The whole of a question has been played to them."""
        if self._held is not None and self._held.id == proposal_id:
            self._held.heard_at = asyncio.get_running_loop().time()

    async def ask(self, change: Change) -> Said:
        """Read a change back, to be said yes to in a later turn."""
        return await self._do(self._ask(change, self._turn))

    async def decided_on_the_page(self, proposal_id: str) -> None:
        """The page says a button was pressed. Which one, and whether, is the row's to say."""
        held = self._held
        if held is None or str(held.id) != proposal_id:
            return

        async def look() -> Said:
            status, _ = await self._stands(held)
            if status is not VoiceProposalStatus.WAITING:
                self._let_go(held)
            if status is VoiceProposalStatus.CANCELLED:
                self._note(f"(They cancelled what you read back. {NOTHING_CHANGED})")
            return Said("")

        await self._do(look())

    async def settle(self) -> None:
        """Wait out what is under way. A write half done is the one thing not to leave."""
        while self._working:
            await asyncio.gather(*self._working, return_exceptions=True)

    # --- The steps -------------------------------------------------------------

    async def _ask(self, change: Change, turn: int, *, since: Planned | None = None) -> Said:
        """``since`` is what was read back before, when this is because it changed."""
        try:
            async with asyncio.timeout(ASKING_PATIENCE):
                planned, proposal_id = await self._retried(lambda: self._propose(change, turn))
        except (NothingToDoError, AppError) as refused:
            words = refused.message if isinstance(refused, AppError) else str(refused)
            return Said(f"{words} {NOTHING_CHANGED}" if since else words)
        line = asking.question(planned, today(self._call.zone))
        if since is not None:
            line = f"{asking.what_changed(since.precondition, planned)} {line}"
        held = _Held(proposal_id, planned, line)
        if self._turn != turn:
            # They went on speaking while it was worked out, and never heard of it.
            await self._drop(held, by=None)
            return Said("")
        self._held = self._last = held
        self._screen.propose(proposal_id, planned)
        return Said(line, held.card, asks=proposal_id)

    async def _propose(self, change: Change, turn: int) -> tuple[Planned, UUID]:
        async with self._call.acting() as (session, principal):
            planned = await changes.plan(session, principal, change)
            row = await proposals.propose(
                session,
                self._call.id,
                planned.kind,
                payload=planned.payload,
                precondition=planned.precondition,
                read_back_turn=turn,
            )
            return planned, row.id

    async def _again(self, held: _Held, turn: int) -> Said:
        """Read it out once more, or say how it ended if a button has ended it."""
        held.heard_at = None
        try:
            status, _ = await self._stands(held)
        except CallOverError:
            raise
        except Exception as error:
            # A button may have made it, so this is not to say it was not.
            self._failed(error)
            return Said(UNSURE, held.card)
        if status is not VoiceProposalStatus.WAITING:
            return await self._over(held, status, turn)
        return Said(held.line, held.card, asks=held.id)

    async def _yes(self, held: _Held, turn: int) -> Said:
        async def confirm() -> Decision:
            async with self._call.acting() as (session, principal):
                return await proposals.confirm_aloud(
                    session, principal, held.id, turn=turn, apply=changes.apply
                )

        try:
            decision = await self._retried(confirm)
        except CallOverError:
            raise
        except Exception as error:
            self._failed(error)
            # The write may have landed with only the news of it lost, so nothing is
            # said about it that the row does not say.
            return await self._give_up(held, turn)
        return await self._over(held, decision.status, turn, decision.refusal)

    async def _give_up(self, held: _Held, turn: int) -> Said:
        try:
            status = await self._retried(lambda: self._cancel(held, by=None))
        except Exception as error:
            self._failed(error)
            held.agreed = False
            return Said(UNSURE, held.card)
        if status is VoiceProposalStatus.CANCELLED:
            self._let_go(held)
            self._screen.proposal_closed(held.id, status.value)
            return Said(NOT_MADE, held.card)
        return await self._over(held, status, turn)

    async def _no(self, held: _Held, turn: int) -> Said:
        status = await self._drop(held, by=VoiceDecider.VOICE)
        if status is VoiceProposalStatus.CANCELLED:
            return Said(DROPPED, held.card)
        return await self._over(held, status, turn)

    async def _drop(self, held: _Held, *, by: VoiceDecider | None) -> VoiceProposalStatus:
        """Let a change go, and tell the page how it ended: a button may have won."""
        status = await self._retried(lambda: self._cancel(held, by=by))
        self._screen.proposal_closed(held.id, status.value)
        if status is VoiceProposalStatus.CONFIRMED and by is None:
            done = await self._made(held)
            self._note(f"(They had already said yes with the button.) {INFORMATION}\n{_line(done)}")
        return status

    async def _over(
        self,
        held: _Held,
        status: VoiceProposalStatus,
        turn: int,
        refusal: AppError | None = None,
    ) -> Said:
        """What to say of a change that is over, whoever ended it."""
        self._let_go(held)
        self._screen.proposal_closed(held.id, status.value)
        if status is VoiceProposalStatus.CONFIRMED:
            done = await self._made(held)
            return Said(_line(done), done.card.reference if done else held.card)
        if status is VoiceProposalStatus.STALE:
            return await self._ask(held.planned.change, turn, since=held.planned)
        if refusal is not None:
            return Said(f"{refusal.message} {NOTHING_CHANGED}", held.card)
        return Said(NOT_WAITING, held.card)

    # --- The row ---------------------------------------------------------------

    async def _stands(self, held: _Held) -> tuple[VoiceProposalStatus, Made | None]:
        async def look() -> tuple[VoiceProposalStatus, Made | None]:
            async with self._call.acting() as (session, _):
                row = await session.get(VoiceProposal, held.id)
                if row is None:  # pragma: no cover - rows go only with their session
                    return VoiceProposalStatus.CANCELLED, None
                return row.status, changes.made(row)

        return await self._retried(look)

    async def _made(self, held: _Held) -> Made | None:
        """What came of a change that was made, or ``None`` if that cannot be read just
        now. Never a failure: told of one, they would ask for it a second time."""
        try:
            _, done = await self._stands(held)
        except Exception as error:
            self._failed(error)
            return None
        return done

    async def _cancel(self, held: _Held, *, by: VoiceDecider | None) -> VoiceProposalStatus:
        async with self._call.acting() as (session, principal):
            return (await proposals.cancel(session, principal, held.id, by)).status

    def _let_go(self, held: _Held) -> None:
        if self._held is held:
            self._held = None

    # --- Doing it --------------------------------------------------------------

    async def _do(self, step: Coroutine[Any, Any, Said]) -> Said:
        return await self._wait_for(self._start(step))

    def _begin(self, step: Coroutine[Any, Any, Said]) -> Answer:
        """Start a step now, for a turn that may or may not come to ask for it."""
        task = self._untold = self._start(step)

        async def told() -> Said:
            self._untold = None
            return await self._wait_for(task)

        return told

    async def _wait_for(self, task: asyncio.Task[Said]) -> Said:
        """Wait for a step, which goes on without whoever stops waiting."""
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            self._tell_when_done(task)
            raise

    def _tell_when_done(self, task: asyncio.Task[Said]) -> None:
        if task.done():
            # Now, and not on the next turn of the loop: the model may be asked first.
            self._tell_unsaid(task)
        else:
            task.add_done_callback(self._tell_unsaid)

    def _start(self, step: Coroutine[Any, Any, Any]) -> asyncio.Task[Said]:
        async def in_order() -> Said:
            async with self._in_order:
                try:
                    done = await step
                    return done if isinstance(done, Said) else Said("")
                except (TimeoutError, CallOverError):
                    return Said(COULD_NOT)
                except Exception as error:
                    self._failed(error)
                    return Said(COULD_NOT)

        task = asyncio.create_task(in_order(), name="cylist-voice-change")
        self._working.add(task)
        task.add_done_callback(self._working.discard)
        return task

    def _tell_unsaid(self, task: asyncio.Task[Said]) -> None:
        """They spoke before they could be told, so the model is, for when they ask."""
        if task.cancelled():
            return
        said = task.result()
        if said.line and said.asks is None:
            self._note(f"(They have not been told this yet.) {INFORMATION}\n{said.line}")

    async def _retried[T](self, step: Callable[[], Awaitable[T]]) -> T:
        """Do it again if the database could not do it just then. Each try is one
        transaction, which either happened or did not."""
        for left in reversed(range(TRIES)):
            try:
                return await step()
            except Exception as error:
                if not left or not is_passing(error):
                    raise
                await asyncio.sleep(0.05)
        raise AssertionError("unreachable")  # pragma: no cover

    def _failed(self, error: Exception) -> None:
        logger.warning(
            "A change asked for by voice failed",
            extra={"context": {"voice_session_id": str(self._call.id), "error": described(error)}},
        )


def _line(done: Made | None) -> str:
    return asking.outcome(done) if done else "Done."

"""The change read back aloud: made once, on one yes, or not at all."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.core.clock import now
from app.core.errors import AppError, ConflictError, ForbiddenError, NotFoundError
from app.db import Database, publish_into
from app.models.activity import Channel
from app.models.person import Person, PersonKind
from app.models.voice import (
    VoiceDecider,
    VoiceEndReason,
    VoiceKind,
    VoiceProposal,
    VoiceProposalKind,
    VoiceProposalStatus,
    VoiceSession,
)
from app.realtime.events import BoardChanged, Event
from app.services.voice import proposals, sessions
from app.services.voice.liveness import LOST_AFTER
from app.services.voice.proposals import Outcome

READ_BACK_TURN = 4
YES_TURN = 5
WORDS = {"body": "Waiting on the new certificate."}


class Board:
    """Where the changes land. Writes a title, so that a write which should not
    have happened is there to be found."""

    def __init__(self, person_id: UUID) -> None:
        self.person_id = person_id
        self.calls = 0
        self.still_true = True
        self.refusal: AppError | None = None
        self.hold: asyncio.Event | None = None
        self.reached = asyncio.Event()

    async def apply(
        self, session: AsyncSession, principal: Principal, proposal: VoiceProposal
    ) -> bool:
        assert proposal.payload == WORDS
        self.calls += 1
        self.reached.set()
        if self.hold is not None:
            await self.hold.wait()
        if not self.still_true:
            return False
        await session.execute(
            update(Person)
            .where(Person.id == self.person_id)
            .values(responsibilities=Person.responsibilities + "!")
        )
        publish_into(
            session,
            BoardChanged(project_id=uuid4(), entity_type="task", entity_id=None, verb="x"),
        )
        if self.refusal is not None:
            raise self.refusal
        return True

    async def written(self, database: Database) -> int:
        async with database.session() as session:
            text = await session.scalar(
                select(Person.responsibilities).where(Person.id == self.person_id)
            )
        assert text is not None
        return text.count("!")


async def add_person(database: Database, name: str) -> Principal:
    async with database.session() as session:
        person = Person(
            name=name, kind=PersonKind.TEAM, title="", responsibilities="", colour="#000000"
        )
        session.add(person)
        await session.flush()
        return Principal(None, person.id, name, frozenset(Scope), Channel.WEB)


@pytest.fixture
async def me(database: Database) -> Principal:
    return await add_person(database, "Dhruva N")


@pytest.fixture
def board(me: Principal) -> Board:
    assert me.person_id is not None
    return Board(me.person_id)


@pytest.fixture
async def news(database: Database) -> AsyncIterator[list[Event]]:
    told: list[Event] = []
    database.publish_to(told.append)
    yield told
    database.publish_to(None)


@pytest.fixture
async def voice_session_id(database: Database, me: Principal) -> UUID:
    async with database.session() as session:
        row = VoiceSession(person_id=me.person_id, kind=VoiceKind.BOARD, scopes=[], tz="UTC")
        session.add(row)
        await session.flush()
        return row.id


async def read_back(database: Database, voice_session_id: UUID) -> UUID:
    async with database.session() as session:
        proposal = await proposals.propose(
            session,
            voice_session_id,
            VoiceProposalKind.COMMENT,
            payload=WORDS,
            precondition={"column": "Doing"},
            read_back_turn=READ_BACK_TURN,
        )
        return proposal.id


@pytest.fixture
async def proposal_id(database: Database, voice_session_id: UUID) -> UUID:
    return await read_back(database, voice_session_id)


async def aloud(
    database: Database, who: Principal, proposal_id: UUID, board: Board, turn: int = YES_TURN
) -> proposals.Decision:
    async with database.session() as session:
        return await proposals.confirm_aloud(
            session, who, proposal_id, turn=turn, apply=board.apply
        )


async def button(
    database: Database, who: Principal, proposal_id: UUID, board: Board
) -> proposals.Decision:
    async with database.session() as session:
        return await proposals.confirm_with_button(session, who, proposal_id, apply=board.apply)


async def row(database: Database, proposal_id: UUID) -> VoiceProposal:
    async with database.session() as session:
        found = await session.get(VoiceProposal, proposal_id)
    assert found is not None
    return found


class TestAYes:
    async def test_makes_the_change_and_tells_of_it(
        self,
        database: Database,
        me: Principal,
        board: Board,
        proposal_id: UUID,
        news: list[Event],
    ) -> None:
        decision = await aloud(database, me, proposal_id, board)

        assert decision.outcome is Outcome.MADE
        assert (await board.written(database), len(news)) == (1, 1)
        made = await row(database, proposal_id)
        assert (made.status, made.decided_by) == (
            VoiceProposalStatus.CONFIRMED,
            VoiceDecider.VOICE,
        )

    @pytest.mark.parametrize("turn", [READ_BACK_TURN - 1, READ_BACK_TURN])
    async def test_in_the_same_breath_confirms_nothing(
        self, database: Database, me: Principal, board: Board, proposal_id: UUID, turn: int
    ) -> None:
        early = await aloud(database, me, proposal_id, board, turn)

        assert (early.outcome, board.calls) == (Outcome.TOO_SOON, 0)
        assert (await aloud(database, me, proposal_id, board)).outcome is Outcome.MADE

    async def test_the_button_needs_no_later_turn(
        self, database: Database, me: Principal, board: Board, proposal_id: UUID
    ) -> None:
        assert (await button(database, me, proposal_id, board)).outcome is Outcome.MADE
        assert (await row(database, proposal_id)).decided_by is VoiceDecider.BUTTON

    async def test_said_twice_makes_it_once(
        self, database: Database, me: Principal, board: Board, proposal_id: UUID
    ) -> None:
        await aloud(database, me, proposal_id, board)
        again = await aloud(database, me, proposal_id, board, YES_TURN + 1)

        assert again.outcome is Outcome.ALREADY_DECIDED
        assert again.status is VoiceProposalStatus.CONFIRMED
        assert await board.written(database) == 1


class TestVoiceAndButtonAtOnce:
    """Each on a connection of its own, the second arriving while the first is
    still writing: the order the claim exists for."""

    async def _race(
        self, database: Database, me: Principal, board: Board, proposal_id: UUID
    ) -> tuple[proposals.Decision, proposals.Decision]:
        board.hold = asyncio.Event()
        first = asyncio.create_task(aloud(database, me, proposal_id, board))
        await asyncio.wait_for(board.reached.wait(), 5)
        second = asyncio.create_task(button(database, me, proposal_id, board))
        # The second has to be waiting on the first one's row, not merely slow.
        done, _ = await asyncio.wait({second}, timeout=0.2)
        assert not done
        board.hold.set()
        return await first, await second

    async def test_one_makes_it_and_the_other_is_told(
        self, database: Database, me: Principal, board: Board, proposal_id: UUID
    ) -> None:
        first, second = await self._race(database, me, board, proposal_id)

        assert first.outcome is Outcome.MADE
        assert second == proposals.Decision(Outcome.ALREADY_DECIDED, VoiceProposalStatus.CONFIRMED)
        assert (board.calls, await board.written(database)) == (1, 1)

    async def test_the_second_does_not_retry_what_was_refused(
        self, database: Database, me: Principal, board: Board, proposal_id: UUID
    ) -> None:
        board.refusal = ForbiddenError("No.")
        first, second = await self._race(database, me, board, proposal_id)

        assert (first.outcome, second.outcome) == (Outcome.REFUSED, Outcome.ALREADY_DECIDED)
        assert board.calls == 1

    async def test_many_at_once(
        self, database: Database, me: Principal, board: Board, proposal_id: UUID
    ) -> None:
        decisions = await asyncio.gather(
            *(aloud(database, me, proposal_id, board) for _ in range(4)),
            *(button(database, me, proposal_id, board) for _ in range(4)),
        )

        assert [decision.outcome for decision in decisions].count(Outcome.MADE) == 1
        assert await board.written(database) == 1


class TestNotMade:
    async def test_when_the_card_changed_in_between(
        self, database: Database, me: Principal, board: Board, proposal_id: UUID
    ) -> None:
        board.still_true = False

        decision = await aloud(database, me, proposal_id, board)

        assert decision.outcome is Outcome.STALE
        stale = await row(database, proposal_id)
        assert (stale.status, stale.payload, stale.precondition) == (
            VoiceProposalStatus.STALE,
            {},
            {},
        )

    async def test_when_the_server_refuses_and_nothing_half_done_is_left(
        self,
        database: Database,
        me: Principal,
        board: Board,
        proposal_id: UUID,
        news: list[Event],
    ) -> None:
        """The refusal comes after a write and its news, and undoes both."""
        board.refusal = ForbiddenError("Only an admin can do that.")

        decision = await aloud(database, me, proposal_id, board)

        assert (decision.outcome, decision.refusal) == (Outcome.REFUSED, board.refusal)
        assert (await board.written(database), news) == (0, [])
        refused = await row(database, proposal_id)
        assert (refused.status, refused.payload) == (VoiceProposalStatus.CANCELLED, {})

    async def test_when_it_fails_unexpectedly_it_is_still_waiting(
        self, database: Database, me: Principal, board: Board, proposal_id: UUID
    ) -> None:
        async def broken(*_: object) -> bool:
            raise RuntimeError("a bug")

        with pytest.raises(RuntimeError):
            async with database.session() as session:
                await proposals.confirm_with_button(session, me, proposal_id, apply=broken)

        assert (await row(database, proposal_id)).status is VoiceProposalStatus.WAITING

    @pytest.mark.parametrize("answered", [True, False])
    async def test_when_nobody_is_holding_its_session(
        self,
        database: Database,
        me: Principal,
        board: Board,
        proposal_id: UUID,
        answered: bool,
    ) -> None:
        """The worker died and the sweep has not been round: the session is
        over already, and its button must not work for one minute more."""
        long_ago = now() - LOST_AFTER - timedelta(seconds=1)
        async with database.session() as session:
            await session.execute(
                update(VoiceSession).values(
                    started_at=long_ago, seen_at=long_ago if answered else None
                )
            )

        decision = await button(database, me, proposal_id, board)

        assert decision.outcome is Outcome.ALREADY_DECIDED
        assert decision.status is VoiceProposalStatus.CANCELLED
        assert await board.written(database) == 0
        dropped = await row(database, proposal_id)
        assert (dropped.status, dropped.payload) == (VoiceProposalStatus.CANCELLED, {})

    @pytest.mark.parametrize("by", list(VoiceDecider))
    async def test_when_cancelled(
        self,
        database: Database,
        me: Principal,
        board: Board,
        proposal_id: UUID,
        by: VoiceDecider,
    ) -> None:
        async with database.session() as session:
            decision = await proposals.cancel(session, me, proposal_id, by)
        assert decision.outcome is Outcome.CANCELLED
        cancelled = await row(database, proposal_id)
        assert (cancelled.decided_by, cancelled.payload) == (by, {})

        late = await button(database, me, proposal_id, board)

        assert (late.outcome, late.status) == (
            Outcome.ALREADY_DECIDED,
            VoiceProposalStatus.CANCELLED,
        )
        assert board.calls == 0

    async def test_when_another_request_took_its_place(
        self,
        database: Database,
        me: Principal,
        board: Board,
        voice_session_id: UUID,
        proposal_id: UUID,
    ) -> None:
        newer = await read_back(database, voice_session_id)

        assert (await button(database, me, proposal_id, board)).outcome is Outcome.ALREADY_DECIDED
        async with database.session() as session:
            waiting = await proposals.waiting(session, voice_session_id)
        assert waiting is not None and waiting.id == newer

    async def test_when_the_session_is_over(
        self,
        database: Database,
        me: Principal,
        board: Board,
        voice_session_id: UUID,
        proposal_id: UUID,
    ) -> None:
        async with database.session() as session:
            await sessions.finish(session, voice_session_id, VoiceEndReason.CLOSED)

        late = await button(database, me, proposal_id, board)

        assert (late.outcome, late.status) == (
            Outcome.ALREADY_DECIDED,
            VoiceProposalStatus.CANCELLED,
        )
        with pytest.raises(ConflictError):
            await read_back(database, voice_session_id)


class TestWhose:
    async def test_somebody_elses_does_not_exist(
        self, database: Database, board: Board, proposal_id: UUID
    ) -> None:
        aditi = await add_person(database, "Aditi K")

        with pytest.raises(NotFoundError) as theirs:
            await button(database, aditi, proposal_id, board)
        with pytest.raises(NotFoundError) as nobodys:
            await button(database, aditi, uuid4(), board)
        with pytest.raises(NotFoundError):
            async with database.session() as session:
                await proposals.cancel(session, aditi, proposal_id, VoiceDecider.BUTTON)

        assert theirs.value.message == nobodys.value.message
        assert board.calls == 0
        assert (await row(database, proposal_id)).status is VoiceProposalStatus.WAITING

"""The four changes a yes can make: what is read back, what is written, and when not.

Asked for as the worker asks and confirmed over HTTP, on a real database. What
is said about them, and the yes said aloud, are ``test_voice_board_writes.py``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select

from app.core.clock import now
from app.core.errors import AppError, ConflictError, ForbiddenError, NotFoundError
from app.db import Database
from app.models.activity import Activity, Verb
from app.models.agent_session import SessionKey
from app.models.person import Person
from app.models.project import Project
from app.models.task import Task
from app.models.voice import VoiceProposal, VoiceProposalStatus, VoiceSession
from app.services import agent_prompts, permissions, tasks
from app.services.voice import changes, proposals, sessions
from app.services.voice.changes import (
    AddComment,
    AnswerAgent,
    Change,
    CreateCard,
    FieldSet,
    MoveCard,
    NothingToDoError,
    Planned,
    UnblockCard,
)
from app.services.voice.proposals import Outcome
from tests.conftest import INVITEE_PASSWORD, open_account, put_members
from tests.test_voice_board import Board
from tests.test_voice_worker import open_session

TITLE = "Pager wiring"
REF = "CYL-4"


class Asked:
    """A person in a voice session, asking for changes and saying yes to them."""

    def __init__(self, database: Database, board: Board, who: UUID) -> None:
        self.database = database
        self.board = board
        self.who = who
        self.row: VoiceSession

    async def plan(self, change: Change) -> Planned:
        async with self.database.session() as session:
            principal = await sessions.principal_for(session, self.row.id)
            assert principal is not None
            return await changes.plan(session, principal, change)

    async def propose(self, change: Change) -> UUID:
        planned = await self.plan(change)
        async with self.database.session() as session:
            row = await proposals.propose(
                session,
                self.row.id,
                planned.kind,
                payload=planned.payload,
                precondition=planned.precondition,
                read_back_turn=1,
            )
            return row.id

    async def aloud(self, proposal_id: UUID) -> proposals.Decision:
        async with self.database.session() as session:
            principal = await sessions.principal_for(session, self.row.id)
            assert principal is not None
            return await proposals.confirm_aloud(
                session, principal, proposal_id, turn=2, apply=changes.apply
            )

    async def presses(self, proposal_id: UUID, button: str = "confirm") -> Response:
        return await self.board.client.post(f"/voice/proposals/{proposal_id}/{button}")

    async def columns(self) -> list[dict[str, Any]]:
        return await _columns(self.board.client)

    async def card(self, reference: str = REF) -> dict[str, Any]:
        found = await self.board.client.get(f"/tasks/{reference}")
        assert found.status_code == 200, found.text
        return dict(found.json())

    async def said_on(self, reference: str = REF) -> list[str]:
        listed = await self.board.client.get(f"/tasks/{reference}/comments")
        return [entry["body"] for entry in listed.json()["items"]]

    async def kept(self, proposal_id: UUID) -> VoiceProposal:
        async with self.database.session() as session:
            row = await session.get(VoiceProposal, proposal_id)
            assert row is not None
            return row

    async def history(self) -> list[Activity]:
        async with self.database.session() as session:
            return list(await session.scalars(select(Activity).order_by(Activity.occurred_at)))

    async def asks(self, reference: str = REF, *options: str) -> UUID:
        """An agent on the card asks its person something."""
        issued = await self.board.client.post(
            "/tokens", json={"name": f"agent-{uuid4()}", "scopes": ["read", "write"]}
        )
        agent = {"Authorization": f"Bearer {issued.json()['token']}"}
        await self.board.client.put(
            f"/tasks/{reference}/agent-sessions/s-{reference}",
            json={"state": "working", "client_name": "claude"},
            headers=agent,
        )
        asked = await self.board.client.post(
            f"/tasks/{reference}/agent-prompts",
            json={
                "question": "Page which channel?",
                "options": list(options),
                "session_id": f"s-{reference}",
            },
            headers=agent,
        )
        assert asked.status_code == 201, asked.text
        return UUID(asked.json()["id"])


async def with_four_columns(client: AsyncClient, owner: Person) -> Board:
    made = Board(client, owner.id)
    await made.fill()
    order = [column["id"] for column in await _columns(client)]
    for name in ("In progress", "In review"):
        added = await made.post(
            "/projects/CYL/columns", {"name": name, "description": "Under way."}
        )
        order.insert(-1, added["id"])
    done = await client.put("/projects/CYL/columns/order", json={"column_ids": order})
    assert done.status_code == 200, done.text
    return made


@pytest.fixture
async def board(signed_in: AsyncClient, owner: Person) -> Board:
    return await with_four_columns(signed_in, owner)


async def _columns(client: AsyncClient) -> list[dict[str, Any]]:
    return list((await client.get("/projects/CYL/columns")).json()["columns"])


async def _asking(database: Database, board: Board, who: UUID) -> Asked:
    asked = Asked(database, board, who)
    asked.row = await open_session(database, who)
    assert asked.row.voqalize_session_id is not None
    async with database.session() as session:
        await sessions.answer(session, asked.row.id, asked.row.voqalize_session_id)
    return asked


@pytest.fixture
async def asked(database: Database, board: Board) -> Asked:
    return await _asking(database, board, board.me)


async def every_kind(asked: Asked) -> dict[str, Change]:
    board = await asked.columns()
    project = (await asked.board.client.get("/projects/CYL")).json()
    return {
        "move": MoveCard(card=REF, column_id=UUID(board[1]["id"])),
        "comment": AddComment(card=REF, body="Waiting on the certificate."),
        "create_card": CreateCard(
            project_id=UUID(project["id"]),
            title="Rotate the certificate",
            description="Before it runs out.",
            assignee_id=asked.who,
            due_date=date(2030, 1, 2),
        ),
        "answer_agent": AnswerAgent(card=REF, prompt_id=await asked.asks(), text="Page ops"),
    }


KINDS = ["move", "comment", "create_card", "answer_agent"]


class TestWhatIsReadBack:
    """AC12: everything that would be written, and none of it written."""

    async def test_every_field_that_would_change(self, asked: Asked) -> None:
        fields = {
            kind: (await asked.plan(change)).fields
            for kind, change in (await every_kind(asked)).items()
        }
        assert fields == {
            "move": (FieldSet("Column", "In progress", "To do"),),
            "comment": (FieldSet("Comment", "Waiting on the certificate."),),
            "create_card": (
                FieldSet("Title", "Rotate the certificate"),
                FieldSet("Description", "Before it runs out."),
                FieldSet("Project", "Cylist"),
                FieldSet("Column", "To do"),
                FieldSet("Type", "Chore"),
                FieldSet("Priority", "P3"),
                FieldSet("Owner", "Dhruva N"),
                FieldSet("Due", "2030-01-02"),
            ),
            "answer_agent": (
                FieldSet("Question", "Page which channel?"),
                FieldSet("Answer", "Page ops"),
            ),
        }

    async def test_what_a_move_brings_with_it_is_said_too(self, asked: Asked) -> None:
        last = (await asked.columns())[-1]
        planned = await asked.plan(MoveCard(card=REF, column_id=UUID(last["id"])))
        assert FieldSet("Finished", "finished", "open") in planned.fields

    @pytest.mark.parametrize("kind", KINDS)
    async def test_planning_and_asking_write_nothing(self, asked: Asked, kind: str) -> None:
        change = (await every_kind(asked))[kind]
        history, card = len(await asked.history()), await asked.card()
        async with asked.database.session() as session:
            cards = await session.scalar(select(func.count()).select_from(Task))
            counter = await session.scalar(select(Project.task_counter).where(Project.key == "CYL"))
        told: list[object] = []
        asked.database.publish_to(told.append)

        await asked.propose(change)

        assert len(await asked.history()) == history
        assert await asked.card() == card
        assert await asked.said_on() == []
        assert told == []
        async with asked.database.session() as session:
            assert await session.scalar(select(func.count()).select_from(Task)) == cards
            assert (
                await session.scalar(select(Project.task_counter).where(Project.key == "CYL"))
                == counter
            )

    async def test_the_servers_own_reason_comes_before_any_question(self, asked: Asked) -> None:
        """CYL-1 has a tick box open, so it may not be moved to the last column."""
        last = (await asked.columns())[-1]
        with pytest.raises(AppError, match="CYL-1 still has 1 unfinished sub-task"):
            await asked.plan(MoveCard(card="CYL-1", column_id=UUID(last["id"])))

    async def test_there_already(self, asked: Asked) -> None:
        first = (await asked.columns())[0]
        with pytest.raises(NothingToDoError, match="“Pager wiring”, CYL-4, is already in To do"):
            await asked.plan(MoveCard(card=REF, column_id=UUID(first["id"])))

    async def test_what_a_route_would_not_take_is_refused_without_repeating_it(
        self, asked: Asked
    ) -> None:
        with pytest.raises(AppError) as refused:
            await asked.plan(AddComment(card=REF, body="secret " * 1000))
        assert "Body" in refused.value.message
        assert "secret" not in refused.value.message


class TestMakingIt:
    """AC12 and AC33: once, by either yes, and recorded as the person, by voice."""

    @pytest.mark.parametrize("by", ["voice", "button"])
    @pytest.mark.parametrize("kind", KINDS)
    async def test_made_once(self, asked: Asked, kind: str, by: str) -> None:
        change = (await every_kind(asked))[kind]
        before = len(await asked.history())
        waiting = await asked.propose(change)

        for _ in range(2):
            if by == "voice":
                await asked.aloud(waiting)
            else:
                answer = await asked.presses(waiting)
                assert answer.json() == {"id": str(waiting), "outcome": "confirmed"}

        [entry] = (await asked.history())[before:]
        assert (
            entry.verb
            == {
                "move": Verb.TASK_MOVED,
                "comment": Verb.TASK_COMMENTED,
                "create_card": Verb.TASK_CREATED,
                "answer_agent": Verb.AGENT_SESSION_ANSWERED,
            }[kind]
        )
        assert entry.actor_label == "Dhruva N"
        assert entry.payload["via"] == {"kind": "voice"}

        made = changes.made(await asked.kept(waiting))
        assert made is not None
        card = await asked.card(made.card.reference)
        match kind:
            case "move":
                assert made.column == "In progress"
                assert card["column_id"] == (await asked.columns())[1]["id"]
            case "comment":
                assert await asked.said_on() == ["Waiting on the certificate."]
            case "create_card":
                assert (made.card.reference, card["title"], card["due_date"]) == (
                    "CYL-5",
                    "Rotate the certificate",
                    "2030-01-02",
                )
                assert card["assignee"]["id"] == str(asked.who)
            case _:
                listed = await asked.board.client.get(f"/tasks/{REF}/agent-prompts")
                [prompt] = listed.json()["items"]
                assert (prompt["status"], prompt["answer"]) == ("answered", "Page ops")

    async def test_the_button_and_the_voice_at_the_same_moment(self, asked: Asked) -> None:
        waiting = await asked.propose((await every_kind(asked))["comment"])
        await asyncio.gather(
            asked.aloud(waiting),
            asked.presses(waiting),
            asked.aloud(waiting),
            asked.presses(waiting),
        )
        assert await asked.said_on() == ["Waiting on the certificate."]

    async def test_cancel_says_so_when_a_yes_got_there_first(self, asked: Asked) -> None:
        waiting = await asked.propose((await every_kind(asked))["comment"])
        await asked.aloud(waiting)
        answer = await asked.presses(waiting, "cancel")
        assert answer.json()["outcome"] == "confirmed"

    async def test_after_cancel_neither_yes_writes(self, asked: Asked) -> None:
        """AC14."""
        waiting = await asked.propose((await every_kind(asked))["comment"])
        assert (await asked.presses(waiting, "cancel")).json()["outcome"] == "cancelled"
        assert (await asked.presses(waiting)).json()["outcome"] == "cancelled"
        assert (await asked.aloud(waiting)).status is VoiceProposalStatus.CANCELLED
        assert await asked.said_on() == []
        assert (await asked.kept(waiting)).payload == {}

    async def test_after_the_session_ends_the_button_writes_nothing(self, asked: Asked) -> None:
        """AC14."""
        waiting = await asked.propose((await every_kind(asked))["comment"])
        await asked.board.client.delete(f"/voice/sessions/{asked.row.id}")
        assert (await asked.presses(waiting)).json()["outcome"] == "cancelled"
        assert await asked.said_on() == []

    async def test_nobody_else_can_decide_it(self, asked: Asked, other_client: AsyncClient) -> None:
        waiting = await asked.propose((await every_kind(asked))["comment"])
        for button in ("confirm", "cancel"):
            assert (
                await other_client.post(f"/voice/proposals/{waiting}/{button}")
            ).status_code == 401
        await _join(asked.board.client, other_client)
        for button in ("confirm", "cancel"):
            answer = await other_client.post(f"/voice/proposals/{waiting}/{button}")
            assert answer.status_code == 404
            unknown = await other_client.post(f"/voice/proposals/{uuid4()}/{button}")
            assert unknown.json()["error"]["message"] == answer.json()["error"]["message"]
        assert (await asked.kept(waiting)).status is VoiceProposalStatus.WAITING

    async def test_a_token_that_may_only_read_cannot_say_yes(self, asked: Asked) -> None:
        waiting = await asked.propose((await every_kind(asked))["comment"])
        issued = await asked.board.client.post("/tokens", json={"name": "r", "scopes": ["read"]})
        reader = {"Authorization": f"Bearer {issued.json()['token']}"}
        answer = await asked.board.client.post(
            f"/voice/proposals/{waiting}/confirm", headers=reader
        )
        assert answer.status_code == 403


type Meanwhile = Callable[[Asked], Awaitable[object]]


async def _moved(asked: Asked) -> None:
    third = (await asked.columns())[2]
    await asked.board.post(f"/tasks/{REF}/move", {"column_id": third["id"]})


async def _blocked(asked: Asked) -> None:
    await asked.board.post(f"/tasks/{REF}/status", {"status": "blocked", "reason": "No cable."})


async def _more_work(asked: Asked) -> None:
    await asked.board.post(f"/tasks/{REF}/checklist", {"title": "Buy a cable"})


async def _there_already(asked: Asked) -> None:
    second = (await asked.columns())[1]
    await asked.board.post(f"/tasks/{REF}/move", {"column_id": second["id"]})


async def _renamed(asked: Asked) -> None:
    done = await asked.board.client.patch(f"/tasks/{REF}", json={"title": "Something else"})
    assert done.status_code == 200, done.text


async def _column_renamed(asked: Asked) -> None:
    second = (await asked.columns())[1]
    done = await asked.board.client.patch(f"/columns/{second['id']}", json={"name": "Dropped"})
    assert done.status_code == 200, done.text


async def _column_made_the_last(asked: Asked) -> None:
    first, second, *rest = [column["id"] for column in await asked.columns()]
    done = await asked.board.client.put(
        "/projects/CYL/columns/order", json={"column_ids": [first, *rest, second]}
    )
    assert done.status_code == 200, done.text


class TestWhatChangedMeanwhile:
    """AC15."""

    @pytest.mark.parametrize("by", ["voice", "button"])
    @pytest.mark.parametrize(
        "meanwhile",
        [
            _moved,
            _blocked,
            _more_work,
            _there_already,
            _renamed,
            _column_renamed,
            _column_made_the_last,
        ],
    )
    async def test_a_move_is_not_made(self, asked: Asked, meanwhile: Meanwhile, by: str) -> None:
        waiting = await asked.propose((await every_kind(asked))["move"])
        await meanwhile(asked)
        card, history = await asked.card(), len(await asked.history())
        if by == "voice":
            assert (await asked.aloud(waiting)).outcome is Outcome.STALE
        else:
            assert (await asked.presses(waiting)).json()["outcome"] == "stale"
        assert await asked.card() == card
        assert len(await asked.history()) == history
        assert (await asked.kept(waiting)).payload == {}

    async def test_an_answer_to_a_question_somebody_has_answered(self, asked: Asked) -> None:
        change = (await every_kind(asked))["answer_agent"]
        assert isinstance(change, AnswerAgent)
        waiting = await asked.propose(change)
        await asked.board.post(
            f"/tasks/{REF}/agent-prompts/{change.prompt_id}/answer", {"text": "Page nobody"}
        )
        assert (await asked.presses(waiting)).json()["outcome"] == "stale"
        listed = await asked.board.client.get(f"/tasks/{REF}/agent-prompts")
        assert [prompt["answer"] for prompt in listed.json()["items"]] == ["Page nobody"]

    async def test_a_new_card_when_the_first_column_is_another(self, asked: Asked) -> None:
        waiting = await asked.propose((await every_kind(asked))["create_card"])
        order = [column["id"] for column in await asked.columns()]
        reordered = await asked.board.client.put(
            "/projects/CYL/columns/order", json={"column_ids": [order[1], order[0], *order[2:]]}
        )
        assert reordered.status_code == 200, reordered.text
        assert (await asked.presses(waiting)).json()["outcome"] == "stale"
        assert (await asked.board.client.get("/tasks/CYL-5")).status_code == 404

    @pytest.mark.parametrize("kind", ["move", "comment", "answer_agent"])
    async def test_a_card_that_is_gone(self, asked: Asked, kind: str) -> None:
        waiting = await asked.propose((await every_kind(asked))[kind])
        assert (await asked.board.client.delete(f"/tasks/{REF}")).status_code == 200
        assert (await asked.presses(waiting)).status_code == 404
        # The refusal is final: the change is over, not waiting to be tried again.
        assert (await asked.kept(waiting)).status is VoiceProposalStatus.CANCELLED

    async def test_a_card_put_away_in_cold_storage(self, asked: Asked) -> None:
        last = (await asked.columns())[-1]
        await asked.board.post(f"/tasks/{REF}/move", {"column_id": last["id"]})
        waiting = await asked.propose((await every_kind(asked))["move"])
        async with asked.database.session() as session:
            task = await tasks.resolve(session, REF)
            task.archived_at, task.column_id, task.position = now(), None, None
            task.outcome_index = None
        answer = await asked.presses(waiting)
        assert answer.json()["outcome"] == "stale"
        assert (await asked.card())["column_id"] is None


async def _join(admin: AsyncClient, other: AsyncClient) -> UUID:
    """Somebody on the project with whatever everyone else on it may do."""
    created, invitation = await open_account(
        admin,
        {"name": "Aditi K", "kind": "team", "title": "Engineer", "responsibilities": "Payments."},
        "aditi@example.com",
    )
    accepted = await other.post(
        "/auth/accept-invite", json={"token": invitation, "password": INVITEE_PASSWORD}
    )
    assert accepted.status_code == 200, accepted.text
    assert (await put_members(admin, "CYL", [created["id"]])).status_code == 200
    return UUID(created["id"])


async def _everyone_else_may(admin: AsyncClient, *permitted: str) -> None:
    done = await admin.put(
        "/projects/CYL/permissions/everyone-else", json={"permissions": list(permitted)}
    )
    assert done.status_code == 200, done.text


class TestWhoMay:
    """AC32: the server's reason, and no write."""

    @pytest.fixture
    async def aditi(self, database: Database, board: Board, other_client: AsyncClient) -> Asked:
        who = await _join(board.client, other_client)
        return await _asking(database, board, who)

    @pytest.mark.parametrize("kind", KINDS)
    async def test_nothing_is_proposed_that_they_may_not_do(self, aditi: Asked, kind: str) -> None:
        change = (await every_kind(aditi))[kind]
        await _everyone_else_may(aditi.board.client, *(["tasks"] if kind == "comment" else []))
        with pytest.raises(ForbiddenError, match="Your role on CYL does not let you"):
            await aditi.plan(change)

    async def test_unblocking_needs_the_tasks_permission(self, aditi: Asked) -> None:
        await _everyone_else_may(aditi.board.client, "comments")
        with pytest.raises(ForbiddenError, match="Your role on CYL does not let you"):
            await aditi.plan(UnblockCard(card="CYL-1"))

    async def test_a_new_card_with_a_comment_needs_both(self, aditi: Asked) -> None:
        plain = (await every_kind(aditi))["create_card"]
        assert isinstance(plain, CreateCard)
        commented = plain.model_copy(update={"comment": "Please look."})
        waiting = await aditi.propose(commented)
        await _everyone_else_may(aditi.board.client, "tasks")
        await aditi.plan(plain)
        with pytest.raises(ForbiddenError, match="Your role on CYL does not let you"):
            await aditi.plan(commented)
        decision = await aditi.aloud(waiting)
        assert isinstance(decision.refusal, ForbiddenError)

    async def test_a_column_they_are_kept_out_of(self, aditi: Asked) -> None:
        change = (await every_kind(aditi))["move"]
        assert isinstance(change, MoveCard)
        waiting = await aditi.propose(change)
        async with aditi.database.session() as session:
            project = await session.scalar(select(Project).where(Project.key == "CYL"))
            assert project is not None
            await permissions.set_column_rules(
                session, project, None, {change.column_id: (False, True)}
            )
        refusal = "Your role on CYL does not let you move cards into In progress."
        with pytest.raises(ForbiddenError, match=refusal):
            await aditi.plan(change)
        # And the same if the rule came after the question.
        decision = await aditi.aloud(waiting)
        assert decision.refusal is not None
        assert decision.refusal.message == refusal

    @pytest.mark.parametrize("kind", KINDS)
    async def test_permission_lost_between_the_read_back_and_the_yes(
        self, aditi: Asked, kind: str
    ) -> None:
        change = (await every_kind(aditi))[kind]
        waiting = await aditi.propose(change)
        await _everyone_else_may(aditi.board.client)
        history = len(await aditi.history())
        decision = await aditi.aloud(waiting)
        assert decision.outcome is Outcome.REFUSED
        assert isinstance(decision.refusal, ForbiddenError)
        assert len(await aditi.history()) == history

    async def test_taken_off_the_project_it_is_not_there(self, aditi: Asked) -> None:
        kinds = await every_kind(aditi)
        await put_members(aditi.board.client, "CYL", [])
        for change in kinds.values():
            with pytest.raises(NotFoundError):
                await aditi.plan(change)

    async def test_an_agents_permission_is_never_given(
        self, asked: Asked, database: Database
    ) -> None:
        """AC16. It is theirs to give, on the card, and still not here."""
        await asked.asks()
        async with database.session() as session:
            task = await tasks.resolve(session, REF)
            wanted = uuid4()
            await agent_prompts.open_permission(
                session,
                task,
                SessionKey(asked.who, f"s-{REF}"),
                wanted,
                "Run git push",
                "Bash",
            )
        for answer in ({"key": "allow_once"}, {"text": "yes"}):
            with pytest.raises(ForbiddenError, match="on the card, never by voice"):
                await asked.plan(AnswerAgent(card=REF, prompt_id=wanted, **answer))

    async def test_an_option_that_is_not_offered(self, asked: Asked) -> None:
        prompt_id = await asked.asks(REF, "#ops", "#dev")
        with pytest.raises(ConflictError):
            await asked.plan(AnswerAgent(card=REF, prompt_id=prompt_id, key="9"))
        planned = await asked.plan(AnswerAgent(card=REF, prompt_id=prompt_id, key="2"))
        assert planned.field("Answer") == FieldSet("Answer", "#dev")

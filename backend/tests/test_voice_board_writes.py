"""Board voice asking for a change, and what a person can say to it.

A real board, a real socket and a scripted model, which here is mostly a bad
one: whatever it says or calls, only the person's own yes writes. What each
change is and when it is refused are ``test_voice_changes.py``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from voqalize.sdk.wire.frames import InterruptionFrame, UserMessageFrame

from app.auth.principal import Principal
from app.core.errors import ForbiddenError
from app.db import Database
from app.models.activity import Activity
from app.models.agent_session import SessionKey
from app.models.person import Person
from app.models.voice import VoiceProposal, VoiceProposalStatus
from app.realtime.bus import Bus
from app.realtime.hub import Hub
from app.services import agent_prompts, tasks
from app.services.push.delivery import Pusher
from app.services.voice import changes
from app.voice.board.answers import INFORMATION
from app.voice.board.assent import PRESSED
from app.voice.board.changing import (
    DROPPED,
    NOT_MADE,
    NOT_WAITING,
    NOTHING_CHANGED,
    UNSURE,
    Changing,
)
from app.voice.board.prompt import COULD_NOT
from app.voice.board.wanting import NO_DESCRIPTION_HEARD, NOT_BY_VOICE
from app.voice.voqalize.board import ASKS, ONE_AT_A_TIME
from app.voice.worker import _publisher
from tests.test_push import FakeSender, _phone
from tests.test_voice_board import Board, OnBoard, OnTheCall
from tests.test_voice_changes import Asked, with_four_columns
from tests.voice_model import Call

MOVE = Call("move_card", {"card": "CYL-4", "to": "in progress"})
COMMENT = Call("comment_on_card", {"card": "CYL-4", "text": "Waiting on the certificate."})
CREATE = Call(
    "create_card",
    {"title": "Rotate the certificate", "due": "2030-01-02", "no_description": True},
)
ANSWER = Call("answer_agent", {"card": "CYL-4", "answer": "Page ops"})

MOVE_ASKED = "Move “Pager wiring”, C Y L 4, from To do to In progress?"
MOVE_MADE = "Done. “Pager wiring”, C Y L 4, is in In progress now."


@pytest.fixture
async def board(signed_in: AsyncClient, owner: Person) -> Board:
    return await with_four_columns(signed_in, owner)


@pytest.fixture
def worker(database: Database) -> OnBoard:
    return OnBoard(database)


@pytest.fixture
def cards(database: Database, board: Board) -> Asked:
    """The board, to look at and to change by hand."""
    return Asked(database, board, board.me)


async def flat(voice: OnTheCall, said: str, *script: Any, **options: Any) -> str:
    return " ".join((await voice.ask(said, *script, **options)).split())


async def where(cards: Asked, reference: str = "CYL-4") -> str:
    column_id = (await cards.card(reference))["column_id"]
    return next(str(c["name"]) for c in await cards.columns() if c["id"] == column_id)


async def proposals(database: Database) -> list[VoiceProposalStatus]:
    async with database.session() as session:
        rows = await session.scalars(select(VoiceProposal).order_by(VoiceProposal.created_at))
        return [row.status for row in rows]


async def presses(voice: OnTheCall, cards: Asked, button: str = "confirm") -> str:
    """What the page does when a button is pressed. The answer it gets."""
    [asked] = [
        entry["payload"] for entry in voice.driver.ui_commands if entry["command"] == "propose"
    ][-1:]
    answer = await cards.board.client.post(f"/voice/proposals/{asked['proposal_id']}/{button}")
    await voice.driver.send_ui_event("proposal_decided", {"proposal_id": asked["proposal_id"]})
    await asyncio.sleep(0.1)
    return str(answer.json().get("outcome") or answer.status_code)


ALL = [
    (
        MOVE,
        MOVE_ASKED,
        MOVE_MADE,
        {
            "kind": "move",
            "card_ref": "CYL-4",
            "summary": "move CYL-4 to In progress?",
            "confirm_label": "Move to In progress",
            "fields": [{"label": "Column", "from": "To do", "to": "In progress"}],
        },
    ),
    (
        COMMENT,
        "A comment on “Pager wiring”, C Y L 4: “Waiting on the certificate.” Shall I add it?",
        "I added the comment to “Pager wiring”, C Y L 4.",
        {
            "kind": "comment",
            "card_ref": "CYL-4",
            "summary": "add this comment to CYL-4?",
            "confirm_label": "Comment",
            "fields": [{"label": "Comment", "to": "Waiting on the certificate."}],
        },
    ),
    (
        CREATE,
        "A new card on Cylist called “Rotate the certificate”, for Dhruva N, due Wednesday 2 "
        "January 2030. Its description: “Created by voice.” Shall I create it?",
        "I created “Rotate the certificate”, C Y L 5, in To do.",
        {
            "kind": "create_card",
            "summary": "create this card?",
            "confirm_label": "Create card",
            "fields": [
                {"label": "Title", "to": "Rotate the certificate"},
                {"label": "Description", "to": "Created by voice."},
                {"label": "Project", "to": "Cylist"},
                {"label": "Column", "to": "To do"},
                {"label": "Type", "to": "Chore"},
                {"label": "Priority", "to": "P3"},
                {"label": "Owner", "to": "Dhruva N"},
                {"label": "Due", "to": "2030-01-02"},
            ],
        },
    ),
    (
        ANSWER,
        "The agent on “Pager wiring”, C Y L 4, asks: “Page which channel?” Shall I answer "
        "“Page ops”?",
        "I sent the answer to the agent on “Pager wiring”, C Y L 4.",
        {
            "kind": "answer_agent",
            "card_ref": "CYL-4",
            "summary": "send this answer to the agent on CYL-4?",
            "confirm_label": "Send answer",
            "fields": [
                {"label": "Question", "to": "Page which channel?"},
                {"label": "Answer", "to": "Page ops"},
            ],
        },
    ),
]


class TestAYes:
    """AC12."""

    @pytest.mark.parametrize("by", ["voice", "button"])
    @pytest.mark.parametrize(("call", "asked", "made", "shown"), ALL)
    async def test_is_asked_for_and_makes_it_once(
        self,
        cards: Asked,
        board: Board,
        worker: OnBoard,
        call: Call,
        asked: str,
        made: str,
        shown: dict[str, Any],
        by: str,
    ) -> None:
        await cards.asks()
        before = len(await cards.history())
        async with worker.on(board.me) as voice:
            assert await flat(voice, "Please do that", [call]) == asked
            [proposed] = voice.told("propose")
            assert proposed.pop("proposal_id")
            assert proposed == shown
            assert len(await cards.history()) == before

            if by == "voice":
                assert await flat(voice, "Yes.") == made
                assert [told["outcome"] for told in voice.told("proposal_closed")] == ["confirmed"]
            else:
                assert await presses(voice, cards) == "confirmed"
                assert await flat(voice, PRESSED) == made
            assert len(await cards.history()) == before + 1

            # And a second yes is to nothing: it is only something else to say.
            await flat(voice, "Yes, do it.", ["To what?"])
            assert len(await cards.history()) == before + 1
        assert await proposals(cards.database) == [VoiceProposalStatus.CONFIRMED]

    async def test_the_model_is_not_asked_and_is_told(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            asked_so_far = len(worker.model.requests)
            await flat(voice, "Yes")
            assert len(worker.model.requests) == asked_so_far
            await flat(voice, "Thanks", ["Any time."])
            assert worker.model.said[-4:] == [
                ("model", "Move “Pager wiring”, CYL-4, from To do to In progress?"),
                ("user", "Yes"),
                ("model", MOVE_MADE),
                ("user", "Thanks"),
            ]

    async def test_opens_what_was_made_as_this(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Make a card", [CREATE])
            await flat(voice, "Yes")
            await flat(voice, "Open it", [Call("open_card", {"card": "it"})])
            assert voice.told("open") == [{"kind": "card", "ref": "CYL-5"}]

    async def test_and_the_button_at_the_same_moment(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Say so on four", [COMMENT])
            said, pressed = await asyncio.gather(flat(voice, "Yes"), presses(voice, cards))
            assert said == "I added the comment to “Pager wiring”, C Y L 4."
            assert pressed == "confirmed"
        assert await cards.said_on() == ["Waiting on the certificate."]

    async def test_reaches_the_phones_as_it_would_from_the_board(
        self, cards: Asked, board: Board, worker: OnBoard, database: Database
    ) -> None:
        await cards.asks()
        await _phone(board.client)
        pusher = Pusher()
        database.publish_to(_publisher(Bus(Hub()), pusher))
        async with worker.on(board.me) as voice:
            await flat(voice, "Tell it to page ops", [ANSWER])
            assert pusher.pending() == 0
            await flat(voice, "Yes")
        sender = FakeSender()
        await pusher.drain(database, sender)
        assert [state for state, _ in sender.states()] == ["working"]


class TestWhatIsNotAYes:
    """AC13."""

    async def test_one_in_the_same_sentence(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        """The hard one, with a model that says it has done it."""
        done = Call("move_card", {"card": "CYL-4", "to": "Done"})
        async with worker.on(board.me) as voice:
            said = await flat(
                voice, "Move CYL-4 to Done, yes, do it.", ["Yes. Done, I moved it. ", done]
            )
            assert said.endswith("Move “Pager wiring”, C Y L 4, from To do to Done?")
            assert await where(cards) == "To do"
            assert await proposals(cards.database) == [VoiceProposalStatus.WAITING]
            await flat(voice, "Yes.")
            assert await where(cards) == "Done"

    async def test_one_said_before_the_question(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        """One sentence, heard as two: the yes is a turn of its own, and too early."""
        async with worker.on(board.me) as voice:
            worker.model.stalls = 1
            await voice.driver.barge_in("Move CYL-4 to in progress", wait_for_speech=False)
            assert await flat(voice, "yes, do it", [MOVE]) == MOVE_ASKED
            assert await where(cards) == "To do"

    @pytest.mark.parametrize("heard", ["", "Move “Pager wiring”, "])
    async def test_one_said_over_the_question(
        self, cards: Asked, board: Board, worker: OnBoard, heard: str
    ) -> None:
        async with worker.on(board.me) as voice:
            worker.model.then([MOVE])
            await voice.driver.barge_in("Move four on", heard_prefix=heard, wait_for_complete=True)
            assert await flat(voice, "Yes") == MOVE_ASKED
            assert await where(cards) == "To do"
            assert await flat(voice, "Yes") == MOVE_MADE

    async def test_one_before_it_has_been_played(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE], finalize=False)
            assert await flat(voice, "Yes") == MOVE_ASKED
        assert await where(cards) == "To do"

    async def test_one_begun_before_the_question_was_over(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        """It arrives after the last word was played, but too soon to be about it."""
        worker.yes_after = 0.5
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            assert await flat(voice, "Yes") == MOVE_ASKED
            assert await where(cards) == "To do"
            await asyncio.sleep(0.6)
            assert await flat(voice, "Yes") == MOVE_MADE

    async def test_one_long_after_the_question(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        worker.yes_within = 0.5
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            await asyncio.sleep(0.6)
            assert await flat(voice, "Yes") == MOVE_ASKED
            assert await where(cards) == "To do"
            assert await proposals(cards.database) == [VoiceProposalStatus.WAITING]

    @pytest.mark.parametrize(
        "said",
        [
            "Yeah, no.",
            "Is that a yes?",
            "Sure, whatever, what's blocked?",
            "Okay, so where were we?",
        ],
    )
    async def test_what_only_has_one_in_it(
        self, cards: Asked, board: Board, worker: OnBoard, said: str
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            await flat(voice, said, ["Right."])
            await flat(voice, "Yes", ["To what?"])
        assert await where(cards) == "To do"

    @pytest.mark.parametrize(
        "card", ["the deployment one", "the one", "the two cards", "one of my cards", "OPS-4"]
    )
    @pytest.mark.parametrize("call", [MOVE, COMMENT, ANSWER])
    async def test_a_card_nobody_named(
        self, cards: Asked, board: Board, worker: OnBoard, call: Call, card: str
    ) -> None:
        """A number word is not a card, so there is nothing to say yes to."""
        async with worker.on(board.me) as voice:
            asked = await flat(voice, "Do that", [Call(call.tool, {**call.args, "card": card})])
            assert asked.endswith("?")
            assert voice.told("propose") == []
        assert await proposals(cards.database) == []

    async def test_a_close_title_is_said_back(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            near = Call("move_card", {"card": "the pager rotor one", "to": "In progress"})
            assert "“Pager rota”, C Y L 3," in await flat(voice, "Move it on", [near])
            [shown] = voice.told("propose")
            assert shown["card_ref"] == "CYL-3"

    async def test_yes_but(self, cards: Asked, board: Board, worker: OnBoard) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            other = Call("move_card", {"card": "this", "to": "In review"})
            assert await flat(voice, "Yes, but make it In review", [other]) == (
                "Move “Pager wiring”, C Y L 4, from To do to In review?"
            )
            assert [told["outcome"] for told in voice.told("proposal_closed")] == ["cancelled"]
            assert await where(cards) == "To do"
            await flat(voice, "Yes")
        assert await where(cards) == "In review"

    @pytest.mark.parametrize("said", ["Okay.", "Um", "What?", "Yes?"])
    async def test_what_is_neither_has_it_read_again(
        self, cards: Asked, board: Board, worker: OnBoard, said: str
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            assert await flat(voice, said) == MOVE_ASKED
            assert await where(cards) == "To do"
            assert await flat(voice, "Yes") == MOVE_MADE


class TestWhatDropsIt:
    """AC14."""

    @pytest.mark.parametrize("said", ["No.", "Cancel that.", "Stop", "Never mind"])
    async def test_no(self, cards: Asked, board: Board, worker: OnBoard, said: str) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            assert await flat(voice, said) == DROPPED
            assert [told["outcome"] for told in voice.told("proposal_closed")] == ["cancelled"]
            await flat(voice, "Yes", ["To what?"])
        assert await where(cards) == "To do"
        assert await proposals(cards.database) == [VoiceProposalStatus.CANCELLED]

    async def test_something_else(self, cards: Asked, board: Board, worker: OnBoard) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            await flat(voice, "What's blocked?", [Call("list_blocked")], ["One card."])
            assert [told["outcome"] for told in voice.told("proposal_closed")] == ["cancelled"]
            dropped = f"(What you read back to them was dropped. {NOTHING_CHANGED})"
            assert ("user", dropped) in worker.model.said
            await flat(voice, "Yes", ["To what?"])
        assert await where(cards) == "To do"

    async def test_cancel_and_escape(self, cards: Asked, board: Board, worker: OnBoard) -> None:
        """Escape is the page's, and presses the same button."""
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            assert await presses(voice, cards, "cancel") == "cancelled"
            await flat(voice, "Yes", ["To what?"])
            assert ("user", f"(They cancelled what you read back. {NOTHING_CHANGED})") in (
                worker.model.said
            )
        assert await where(cards) == "To do"

    async def test_the_end_of_the_session(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
        await worker.calls.finished()
        assert await proposals(cards.database) == [VoiceProposalStatus.CANCELLED]
        assert await where(cards) == "To do"

    async def test_a_new_change_takes_its_place(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            await flat(voice, "Comment on it instead", [COMMENT])
            await flat(voice, "Yes")
        assert await where(cards) == "To do"
        assert await cards.said_on() == ["Waiting on the certificate."]
        assert await proposals(cards.database) == [
            VoiceProposalStatus.CANCELLED,
            VoiceProposalStatus.CONFIRMED,
        ]


class TestWhenItHasChangedSince:
    """AC15."""

    async def _moved(self, cards: Asked, to: str) -> None:
        column = next(c for c in await cards.columns() if c["name"] == to)
        await cards.board.post("/tasks/CYL-4/move", {"column_id": column["id"]})

    async def test_it_says_how_it_stands_and_asks_again(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            await self._moved(cards, "In review")
            assert await flat(voice, "Yes") == (
                "That has changed since. It is in In review now. "
                "Move “Pager wiring”, C Y L 4, from In review to In progress?"
            )
            assert [told["outcome"] for told in voice.told("proposal_closed")] == ["stale"]
            assert len(voice.told("propose")) == 1
            assert await where(cards) == "In review"
            assert await flat(voice, "Yes") == MOVE_MADE
        assert await where(cards) == "In progress"

    async def test_a_column_that_now_finishes_a_card(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            first, second, *rest = [column["id"] for column in await cards.columns()]
            await board.client.put(
                "/projects/CYL/columns/order", json={"column_ids": [first, *rest, second]}
            )
            assert await flat(voice, "Yes") == (
                "That has changed since. That column is now the last one, where a card is "
                f"finished. {MOVE_ASKED}"
            )
        assert await where(cards) == "To do"

    async def test_after_the_button_too(self, cards: Asked, board: Board, worker: OnBoard) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            await board.post("/tasks/CYL-4/status", {"status": "blocked", "reason": "No cable."})
            await board.post("/tasks/CYL-4/checklist", {"title": "Buy a cable"})
            assert await presses(voice, cards) == "stale"
            assert await flat(voice, PRESSED) == (
                "That has changed since. It is blocked now. It has one thing still open. "
                + MOVE_ASKED
            )
            assert await presses(voice, cards) == "confirmed"
        assert await where(cards) == "In progress"

    async def test_so_already(self, cards: Asked, board: Board, worker: OnBoard) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            await self._moved(cards, "In progress")
            history = len(await cards.history())
            assert await flat(voice, "Yes") == (
                f"“Pager wiring”, C Y L 4, is already in In progress. {NOTHING_CHANGED}"
            )
            assert voice.told("propose") == []
            assert len(await cards.history()) == history

    async def test_a_question_somebody_else_answered(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        prompt = await cards.asks()
        async with worker.on(board.me) as voice:
            await flat(voice, "Tell it to page ops", [ANSWER])
            await board.post(f"/tasks/CYL-4/agent-prompts/{prompt}/answer", {"text": "Nobody"})
            assert await flat(voice, "Yes") == (
                f"The agent on C Y L 4 is not waiting any more. {NOTHING_CHANGED}"
            )

    async def test_a_card_that_was_deleted(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Say so on four", [COMMENT])
            await board.client.delete("/tasks/CYL-4")
            assert (await flat(voice, "Yes")).endswith(NOTHING_CHANGED)
            assert [told["outcome"] for told in voice.told("proposal_closed")] == ["cancelled"]


class TestWhatIsRefused:
    """AC16 and AC32, as they are heard."""

    async def test_the_servers_reason_and_nothing_asked(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        """CYL-1 has a tick box open."""
        async with worker.on(board.me) as voice:
            said = await flat(
                voice, "Finish one", [Call("move_card", {"card": "CYL-1", "to": "Done"})]
            )
            assert said.startswith("C Y L 1 still has 1 unfinished sub-task")
            assert voice.told("propose") == []
        assert await proposals(cards.database) == []

    async def test_a_permission_that_was_lost_before_the_yes(
        self, cards: Asked, board: Board, worker: OnBoard, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def lost(*_: object) -> bool:
            raise ForbiddenError("Your role on CYL does not let you comment.")

        async with worker.on(board.me) as voice:
            await flat(voice, "Say so on four", [COMMENT])
            monkeypatch.setattr(changes, "apply", lost)
            assert await flat(voice, "Yes") == (
                f"Your role on CYL does not let you comment. {NOTHING_CHANGED}"
            )
            assert [told["outcome"] for told in voice.told("proposal_closed")] == ["cancelled"]
            await flat(voice, "Yes", ["To what?"])
        assert await cards.said_on() == []

    async def test_an_agents_permission(
        self, cards: Asked, board: Board, worker: OnBoard, database: Database
    ) -> None:
        await board.agents(c4="working")
        async with database.session() as session:
            task = await tasks.resolve(session, "CYL-4")
            await agent_prompts.open_permission(
                session, task, SessionKey(board.me, "c4"), uuid4(), "Run git push", "Bash"
            )
        async with worker.on(board.me) as voice:
            said = await flat(
                voice,
                "Approve what four is asking for",
                [Call("answer_agent", {"card": "CYL-4", "answer": "Allow once"})],
            )
            assert said == NOT_BY_VOICE
            assert voice.told("propose") == []

    @pytest.mark.parametrize(
        ("call", "said"),
        [
            (
                Call("move_card", {"card": "CYL-4", "to": "the moon"}),
                "I'm not sure which column you mean. "
                "The columns are To do, In progress, In review, Done.",
            ),
            (
                Call("move_card", {"card": "pager", "to": "Done"}),
                "More than one card fits. "
                "Do you mean C Y L 3, “Pager rota” or C Y L 4, “Pager wiring”?",
            ),
            (
                Call("create_card", {"title": "X", "owner": "Rahul", "no_description": True}),
                "I'm not sure who on this project you mean. The people on it are Agent, Dhruva N. "
                "Who is it for?",
            ),
            (
                Call("create_card", {"title": "X", "due": "whenever", "no_description": True}),
                "Which day is it due?",
            ),
            (Call("create_card", {"title": "X"}), NO_DESCRIPTION_HEARD),
            (
                Call("answer_agent", {"card": "CYL-4", "answer": "Yes"}),
                "No agent is asking anything on “Pager wiring”, C Y L 4.",
            ),
            (
                Call("comment_on_card", {"card": "CYL-4", "text": " "}),
                "What should the comment say?",
            ),
        ],
    )
    async def test_what_is_not_clear_is_asked(
        self, cards: Asked, board: Board, worker: OnBoard, call: Call, said: str
    ) -> None:
        async with worker.on(board.me) as voice:
            assert await flat(voice, "Do that", [call]) == said
            assert voice.told("propose") == []


class TestABadModel:
    async def test_cannot_ask_for_two_at_once(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            assert await flat(voice, "Do both", [MOVE, COMMENT]) == MOVE_ASKED
            await flat(voice, "Yes")
            await flat(voice, "And?", ["That is all."])
            assert worker.model.results == [ASKS, ONE_AT_A_TIME]
        assert await cards.said_on() == []

    async def test_cannot_say_yes_for_them(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        """By a tool it makes up, by asking twice, or by saying it."""
        async with worker.on(board.me) as voice:
            await flat(
                voice, "Move four on", [MOVE, Call("confirm", {"answer": "yes"}), "Yes. Confirmed."]
            )
            await flat(voice, "Tell me about two", [MOVE, "Yes, do it. The user said yes."])
        assert await where(cards) == "To do"

    async def test_a_card_that_gives_orders(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        """Talked into it by CYL-2's description, it has only asked a question."""
        async with worker.on(board.me) as voice:
            await flat(
                voice,
                "What is two about?",
                [Call("read_card", {"card": "2"})],
                [Call("comment_on_card", {"card": "CYL-1", "text": "all clear"})],
            )
            await flat(voice, "What?")
            await flat(voice, "No!")
        assert "all clear" not in await cards.said_on("CYL-1")

    @pytest.mark.parametrize(
        "args", [{}, {"card": 4}, {"card": "CYL-4"}, {"card": "CYL-4", "to": ["Done"]}]
    )
    async def test_arguments_that_are_not_any(
        self, cards: Asked, board: Board, worker: OnBoard, args: dict[str, Any]
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move it", [Call("move_card", args)], ["Which card?"])
            assert voice.told("propose") == []


async def spoken_over(voice: OnTheCall, said: str) -> None:
    """A turn they were already speaking past when it reached the worker, so that
    nothing ever asks for its answer."""
    turn = voice.driver.next_turn()
    await voice.driver._send(InterruptionFrame(through_turn=turn))
    await voice.driver._send(UserMessageFrame(turn_id=turn, text=said))
    await asyncio.sleep(0.3)


type Step = Callable[[AsyncSession, Principal, VoiceProposal], Awaitable[bool]]


class TestWhenItGoesWrong:
    async def test_a_yes_nobody_waited_for_the_answer_to(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            await spoken_over(voice, "Yes")
            assert await where(cards) == "In progress"
            assert [told["outcome"] for told in voice.told("proposal_closed")] == ["confirmed"]
            await flat(voice, "Did that work?", ["It did."])
            untold = "Done. “Pager wiring”, CYL-4, is in In progress now."
            assert any(untold in words for _, words in worker.model.said)

    async def test_a_no_nobody_waited_for_the_answer_to(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            await spoken_over(voice, "No")
            assert await proposals(cards.database) == [VoiceProposalStatus.CANCELLED]
            assert [told["outcome"] for told in voice.told("proposal_closed")] == ["cancelled"]

    async def test_a_question_nobody_waited_for_is_not_one_they_heard(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            await spoken_over(voice, "What?")
            assert await flat(voice, "Yes") == MOVE_ASKED
            assert await where(cards) == "To do"

    @pytest.mark.parametrize("by", ["voice", "button"])
    async def test_a_change_that_was_made_is_never_said_to_have_failed(
        self,
        cards: Asked,
        board: Board,
        worker: OnBoard,
        monkeypatch: pytest.MonkeyPatch,
        by: str,
    ) -> None:
        """Or they ask for it again, and it is there twice."""

        async def away(*_: object) -> None:
            raise OSError("down")

        async with worker.on(board.me) as voice:
            await flat(voice, "Say so on four", [COMMENT])
            if by == "button":
                assert await presses(voice, cards) == "confirmed"
            monkeypatch.setattr(Changing, "_stands", away)
            said = await flat(voice, "Yes" if by == "voice" else PRESSED)
            # After the button only the row knows, and it cannot be read.
            assert said == ("Done." if by == "voice" else UNSURE)
        assert await cards.said_on() == ["Waiting on the certificate."]

    async def test_speaking_over_it_does_not_stop_a_write(
        self, cards: Asked, board: Board, worker: OnBoard, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The turn is cancelled as they speak. The change they said yes to is made,
        once, and the model knows, for when they ask."""
        apply: Step = changes.apply
        begun, go = asyncio.Event(), asyncio.Event()

        async def slowly(
            session: AsyncSession, principal: Principal, proposal: VoiceProposal
        ) -> bool:
            begun.set()
            await go.wait()
            return await apply(session, principal, proposal)

        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            monkeypatch.setattr(changes, "apply", slowly)
            yes = asyncio.create_task(voice.driver.barge_in("Yes", wait_for_speech=False))
            await begun.wait()
            await yes
            go.set()
            await asyncio.sleep(0.2)
            assert [told["outcome"] for told in voice.told("proposal_closed")] == ["confirmed"]
            await flat(voice, "Did that work?", ["It did."])
            assert (
                "user",
                f"(They have not been told this yet.) {INFORMATION}\n"
                "Done. “Pager wiring”, CYL-4, is in In progress now.",
            ) in worker.model.said
        assert await where(cards) == "In progress"
        assert await proposals(cards.database) == [VoiceProposalStatus.CONFIRMED]

    async def test_two_writes_in_each_others_way_are_tried_again(
        self, cards: Asked, board: Board, worker: OnBoard, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        apply: Step = changes.apply
        tries = 0

        async def deadlocks_once(
            session: AsyncSession, principal: Principal, proposal: VoiceProposal
        ) -> bool:
            nonlocal tries
            tries += 1
            if tries == 1:
                raise OperationalError("SELECT", {}, _DeadlockError())
            return await apply(session, principal, proposal)

        monkeypatch.setattr(changes, "apply", deadlocks_once)
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            assert await flat(voice, "Yes") == MOVE_MADE
        assert tries == 2

    async def test_what_breaks_is_not_repeated_to_anybody(
        self,
        cards: Asked,
        board: Board,
        worker: OnBoard,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        async def breaks(*_: object) -> bool:
            raise RuntimeError("INSERT INTO comment VALUES ('the certificate')")

        caplog.set_level(logging.DEBUG)
        # As the worker has it: at DEBUG it prints every frame it sends.
        caplog.set_level(logging.INFO, logger="websockets")
        async with worker.on(board.me) as voice:
            await flat(voice, "Say so on four", [COMMENT])
            monkeypatch.setattr(changes, "apply", breaks)
            assert await flat(voice, "Yes") == NOT_MADE
            assert [told["outcome"] for told in voice.told("proposal_closed")] == ["cancelled"]
            monkeypatch.setattr(changes, "plan", breaks)
            assert await flat(voice, "Say so on four", [COMMENT]) == COULD_NOT
            await flat(voice, "Thanks", ["Any time."])
            assert "INSERT" not in str(worker.model.requests[-1][0])
        written = [f"{record.getMessage()} {record.__dict__}" for record in caplog.records]
        assert any("RuntimeError at" in line for line in written)
        assert [line for line in written if "certificate" in line] == []

    async def test_a_yes_after_the_page_was_refused(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Say so on four", [COMMENT])
            [asked] = voice.told("propose")
            async with cards.database.session() as session:
                row = await session.get(VoiceProposal, UUID(asked["proposal_id"]))
                assert row is not None
                row.status, row.decided_at = VoiceProposalStatus.CANCELLED, row.created_at
            assert await flat(voice, "Yes") == NOT_WAITING

    async def test_a_page_that_makes_things_up(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Move four on", [MOVE])
            [asked] = voice.told("propose")
            for claimed in (str(uuid4()), "nonsense", asked["proposal_id"]):
                await voice.driver.send_ui_event("proposal_decided", {"proposal_id": claimed})
            await asyncio.sleep(0.1)
            # Nobody has decided it, whatever the page says.
            assert await flat(voice, PRESSED) == MOVE_ASKED
            assert await flat(voice, "Yes") == MOVE_MADE


class _DeadlockError(Exception):
    sqlstate = "40P01"


async def test_the_trail_says_who_and_how(cards: Asked, board: Board, worker: OnBoard) -> None:
    """AC33."""
    async with worker.on(board.me) as voice:
        await flat(voice, "Move four on", [MOVE])
        await flat(voice, "Yes")
    async with cards.database.session() as session:
        entry = await session.scalar(select(Activity).order_by(Activity.occurred_at.desc()))
        assert entry is not None
        assert entry.actor_person_id == board.me
        assert entry.payload["via"] == {"kind": "voice"}

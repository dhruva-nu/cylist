"""Board voice unblocking a card, knowing who is speaking, and tagging people."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from app.db import Database
from app.models.person import Person
from app.voice.board.prompt import SYSTEM
from app.voice.board.wanting import NO_DESCRIPTION_HEARD
from tests.test_voice_board import Board, OnBoard, OnTheCall
from tests.test_voice_board_writes import flat, presses
from tests.test_voice_changes import Asked, with_four_columns
from tests.voice_model import Call

UNBLOCK = Call("unblock_card", {"card": "CYL-1"})


@pytest.fixture
async def board(signed_in: AsyncClient, owner: Person) -> Board:
    made = await with_four_columns(signed_in, owner)
    others = []
    for name, email in (("Rahul Sharma", "rahul@example.com"), ("Priya", "priya@example.com")):
        person = await made.post(
            "/people",
            {
                "name": name,
                "email": email,
                "kind": "team",
                "title": "Engineer",
                "responsibilities": "Builds it.",
            },
        )
        others.append(person["id"])
    listed = await signed_in.put(
        "/projects/CYL/members", json={"person_ids": [str(owner.id), *others]}
    )
    assert listed.status_code == 200, listed.text
    return made


@pytest.fixture
def worker(database: Database) -> OnBoard:
    return OnBoard(database)


@pytest.fixture
def cards(database: Database, board: Board) -> Asked:
    return Asked(database, board, board.me)


def asked_on_screen(voice: OnTheCall) -> dict[str, Any]:
    [asked] = voice.told("propose")
    return asked


class TestUnblocking:
    async def test_reads_back_why_it_is_stuck_and_writes_nothing_before_a_yes(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            said = await flat(voice, "Unblock one", [UNBLOCK])
            assert said == (
                "Unblock “Scrape interval”, C Y L 1? It is blocked, waiting on Dhruva N: "
                "“needs a firewall rule” Shall I?"
            )
            assert asked_on_screen(voice)["confirm_label"] == "Unblock"
            assert (await cards.card("CYL-1"))["status"] == "blocked"

            assert await flat(voice, "Yes") == "Done. “Scrape interval”, C Y L 1, is unblocked."
        card = await cards.card("CYL-1")
        assert card["status"] == "active"
        assert card["waiting_on"] == []

    async def test_the_button_makes_it_too(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Unblock one", [UNBLOCK])
            await presses(voice, cards)
        assert (await cards.card("CYL-1"))["status"] == "active"

    async def test_a_reason_changed_since_the_read_back_is_not_unblocked(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await flat(voice, "Unblock one", [UNBLOCK])
            await board.post("/tasks/CYL-1/status", {"status": "blocked", "reason": "no disk"})
            assert (await flat(voice, "Yes")).startswith("That has changed since.")
        assert (await cards.card("CYL-1"))["status"] == "blocked"

    @pytest.mark.parametrize(("status", "said"), [("active", "not blocked"), ("hold", "on hold")])
    async def test_only_a_blocked_card(
        self, cards: Asked, board: Board, worker: OnBoard, status: str, said: str
    ) -> None:
        await board.post("/tasks/CYL-1/status", {"status": status, "reason": "later"})
        async with worker.on(board.me) as voice:
            assert said in await flat(voice, "Unblock one", [UNBLOCK])
            assert voice.told("propose") == []
        assert (await cards.card("CYL-1"))["status"] == status


class TestWhoIsSpeaking:
    async def test_the_model_is_told_their_name_and_the_members_each_turn(
        self, board: Board, worker: OnBoard
    ) -> None:
        async with worker.on(board.me) as voice:
            await voice.ask("Who am I?", ["You are Dhruva N."])
            _, config = worker.model.requests[-1]
        told = str(config.system_instruction)
        assert told.startswith(SYSTEM)
        assert "Speaking to you: “Dhruva N”." in told
        assert "“Cylist”, the project they are on: “Dhruva N”, “Priya”, “Rahul Sharma”." in told

    async def test_who_is_on_the_team_can_be_asked(self, board: Board, worker: OnBoard) -> None:
        async with worker.on(board.me) as voice:
            await voice.ask("Who's on the team?", [Call("list_people")], ["Three of you."])
            [answer] = worker.model.results
        assert "3 people on Cylist: “Dhruva N”, “Priya”, “Rahul Sharma”." in answer


class TestANewCard:
    async def test_asks_for_a_description_and_then_uses_it(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        title = {"title": "Login loops"}
        async with worker.on(board.me) as voice:
            said = await flat(voice, "Add a card", [Call("create_card", title)])
            assert said == NO_DESCRIPTION_HEARD
            assert voice.told("propose") == []
            described = Call("create_card", {**title, "description": "It redirects forever."})
            assert "“It redirects forever.”" in await flat(voice, "It redirects", [described])
            await flat(voice, "Yes")
        assert (await cards.card("CYL-5"))["description"] == "It redirects forever."

    async def test_with_a_comment_tagging_somebody_is_one_yes(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        call = Call(
            "create_card",
            {
                "title": "Login loops",
                "description": "It redirects forever.",
                "owner": "me",
                "comment": "Can you reproduce this?",
                "tag": ["Rahul"],
            },
        )
        async with worker.on(board.me) as voice:
            said = await flat(voice, "Add it and tag Rahul", [call])
            assert "“Rahul Sharma Can you reproduce this?” Tagging Rahul Sharma." in said
            shown = {field["label"]: field["to"] for field in asked_on_screen(voice)["fields"]}
            assert shown["Comment"] == "@Rahul Sharma Can you reproduce this?"
            assert shown["Tags"] == "Rahul Sharma"
            await flat(voice, "Yes")
        assert await cards.said_on("CYL-5") == ["@Rahul Sharma Can you reproduce this?"]
        assert (await cards.card("CYL-5"))["assignee"]["id"] == str(board.me)


class TestTagging:
    async def test_somebody_who_left_since_the_read_back_is_not_tagged_unsaid(
        self, cards: Asked, board: Board, worker: OnBoard, signed_in: AsyncClient
    ) -> None:
        call = Call("comment_on_card", {"card": "CYL-4", "text": "Look.", "tag": ["Priya"]})
        async with worker.on(board.me) as voice:
            await flat(voice, "Tell Priya", [call])
            left = await signed_in.put(
                "/projects/CYL/members", json={"person_ids": [str(board.me)]}
            )
            assert left.status_code == 200, left.text
            assert (await flat(voice, "Yes")).startswith("That has changed since.")
        assert await cards.said_on() == []

    async def test_tags_members_by_their_full_names_once_each(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        call = Call(
            "comment_on_card",
            {"card": "CYL-4", "text": "@Priya please look.", "tag": ["priya", "rahul", "me"]},
        )
        async with worker.on(board.me) as voice:
            said = await flat(voice, "Tell them", [call])
            assert "Tagging Rahul Sharma, Dhruva N, Priya." in said
            await flat(voice, "Yes")
        assert await cards.said_on() == ["@Rahul Sharma @Dhruva N @Priya please look."]

    async def test_a_stranger_is_asked_about_and_nothing_is_written(
        self, cards: Asked, board: Board, worker: OnBoard
    ) -> None:
        call = Call("comment_on_card", {"card": "CYL-4", "text": "Look.", "tag": ["Zed"]})
        async with worker.on(board.me) as voice:
            said = await flat(voice, "Tag Zed", [call])
            assert said == (
                "I'm not sure who on this project you mean. The people on it are Dhruva N, "
                "Priya, Rahul Sharma. Who should I tag?"
            )
            assert voice.told("propose") == []
        assert await cards.said_on() == []

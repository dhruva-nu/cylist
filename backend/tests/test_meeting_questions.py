"""What Cylist asks instead of doing, and what the first answer does."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, event

from app.core.clock import now
from app.services.commands.meetings import AgentQuestion, CardQuestion, OwnerQuestion
from tests.meetings import Room, blocked, comment, due

YEAR = now().year


async def _nobody_took_it(room: Room) -> dict[str, Any]:
    await room.say(
        "Someone should check the staging certificate.",
        OwnerQuestion.model_validate(
            {
                "title": "Check the staging certificate",
                "due_date": f"{YEAR}-12-22",
                "quote": "check the staging certificate",
            }
        ),
    )
    return (await room.questions())[-1]


async def _which_card(room: Room, *refs: str) -> dict[str, Any]:
    await room.say(
        "That one's done by Friday.",
        CardQuestion(
            candidates=[await room.task_id(ref) for ref in refs],
            parts=[comment("Done by Friday."), due(f"{YEAR}-12-19")],
        ),
    )
    return (await room.questions())[-1]


async def _cards(room: Room) -> int:
    board = (await room.starter.get("/projects/ATL/tasks")).json()
    total: int = board["columns"][0]["total"]
    return total


class TestWhoseIsIt:
    async def test_it_is_asked_and_nothing_is_made(self, room: Room) -> None:
        question = await _nobody_took_it(room)

        assert question["kind"] == "owner"
        assert question["text"] == "Nobody took this one. Add 'Check the staging certificate'?"
        assert question["due_date"] == f"{YEAR}-12-22"
        assert question["quote"] == "check the staging certificate"
        assert [person["name"] for person in question["people"]] == ["Aditi K", "Dhruva N"]
        assert await _cards(room) == 0
        assert (await room.meeting())["open_question_count"] == 1

    async def test_picking_somebody_makes_the_card_theirs(self, room: Room) -> None:
        """AC23. Anybody on the project, whether or not they were in the room."""
        question = await _nobody_took_it(room)

        answered = room.body(
            await room.answer(question, by=room.member, choice="person", person_id=str(room.rahul))
        )

        assert (answered["status"], answered["answer"]) == ("answered", "Rahul")
        assert answered["answered_by"]["name"] == "Aditi K"
        [change] = await room.changes()
        assert change["id"] == answered["change_id"]
        assert (change["question_id"], change["quote"]) == (question["id"], question["quote"])
        assert change["heard_ms"] == question["heard_ms"]
        task = await room.task(change["task_reference"])
        assert (task["assignee"]["name"], task["due_date"]) == ("Rahul", f"{YEAR}-12-22")
        entry = (await room.history(change["task_reference"]))[0]
        assert (entry["actor_label"], entry["summary"]) == (
            "Aditi K",
            "Created this task in the meeting 'Platform sync'.",
        )
        assert (await room.undo(change)).status_code == 200

    async def test_not_a_task_makes_nothing_and_change_asks_again(self, room: Room) -> None:
        """AC23."""
        question = await _nobody_took_it(room)

        left = room.body(await room.answer(question, choice="leave_out"))
        assert (left["status"], left["answer"], left["change_id"]) == ("left_out", None, None)
        assert await _cards(room) == 0
        assert (await room.meeting())["open_question_count"] == 0

        again = room.body(await room.starter.post(f"/meeting-questions/{question['id']}/ask-again"))
        assert (again["status"], again["answered_by"]) == ("open", None)
        answered = await room.answer(question, choice="person", person_id=str(room.rahul))
        assert answered.json()["status"] == "answered"
        assert await _cards(room) == 1

    async def test_two_answers_at_once_make_one_card(self, room: Room) -> None:
        """AC23."""
        question = await _nobody_took_it(room)

        answers = await asyncio.gather(
            room.answer(question, choice="person", person_id=str(room.rahul)),
            room.answer(question, by=room.member, choice="person", person_id=str(room.aditi)),
            room.answer(question, by=room.member, choice="leave_out"),
        )

        assert sorted(answer.status_code for answer in answers) == [200, 409, 409]
        shown = (await room.questions())[0]
        made = 1 if shown["status"] == "answered" else 0
        assert (await _cards(room), len(await room.changes())) == (made, made)

    async def test_the_second_is_told_who_was_first_and_what_they_said(self, room: Room) -> None:
        question = await _nobody_took_it(room)
        await room.answer(question, by=room.member, choice="person", person_id=str(room.rahul))

        late = await room.answer(question, choice="leave_out")

        assert late.status_code == 409
        error = late.json()["error"]
        assert error["reason"] == "question_answered"
        assert error["message"] == "Already answered by Aditi K: Rahul."
        again = await room.starter.post(f"/meeting-questions/{question['id']}/ask-again")
        assert again.json()["error"]["reason"] == "question_answered"

    async def test_somebody_not_on_the_project_leaves_it_open(self, room: Room) -> None:
        question = await _nobody_took_it(room)

        response = await room.answer(question, choice="person", person_id=str(uuid4()))

        assert response.status_code == 422
        assert (await room.questions())[0]["status"] == "open"
        assert await _cards(room) == 0

    async def test_it_can_be_answered_after_the_end(self, room: Room) -> None:
        question = await _nobody_took_it(room)
        await room.starter.post(f"/meetings/{room.meeting_id}/end")

        response = await room.answer(question, choice="person", person_id=str(room.rahul))

        assert response.status_code == 200, response.text


class TestWhichCard:
    async def test_the_one_that_is_picked_gets_all_of_it(self, room: Room) -> None:
        """AC24's other half: two fit, so nothing is written until one is picked."""
        first, second = await room.card("One ingress"), await room.card("Another ingress")
        question = await _which_card(room, first, second)

        assert question["text"] == "Which card is this about?"
        assert [card["reference"] for card in question["cards"]] == [first, second]
        assert [part["kind"] for part in question["parts"]] == ["comment", "due_date"]
        assert (await room.task(second))["comment_count"] == 0

        answered = room.body(
            await room.answer(question, choice="card", task_id=question["cards"][1]["id"])
        )

        assert answered["answer"] == second
        assert (await room.task(second))["due_date"] == f"{YEAR}-12-19"
        assert (await room.task(first))["comment_count"] == 0
        assert (await room.task(second))["comments"][0]["author"]["name"] == "Dhruva N"

    async def test_none_of_these_writes_nothing(self, room: Room) -> None:
        ref = await room.card()
        question = await _which_card(room, ref)

        await room.answer(question, choice="leave_out")

        assert await room.changes() == []
        assert (await room.task(ref))["comment_count"] == 0

    async def test_a_card_that_was_not_offered_is_not_an_answer(self, room: Room) -> None:
        offered, other = await room.card("One"), await room.card("Two")
        question = await _which_card(room, offered)

        response = await room.answer(
            question, choice="card", task_id=str(await room.task_id(other))
        )

        assert response.status_code == 422
        assert (await room.questions())[0]["status"] == "open"

    async def test_a_card_deleted_since_is_not_offered(self, room: Room) -> None:
        first, second = await room.card("One"), await room.card("Two")
        await _which_card(room, first, second)
        await room.starter.delete(f"/tasks/{first}")

        [question] = await room.questions()

        assert [card["reference"] for card in question["cards"]] == [second]


async def test_a_page_of_questions_looks_people_up_once(room: Room) -> None:
    ref = await room.card()

    async def looked_up() -> int:
        """How many statements a read makes, whatever they are."""
        ran: list[str] = []

        def note(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
            ran.append(statement)

        event.listen(Engine, "before_cursor_execute", note)
        try:
            await room.questions()
        finally:
            event.remove(Engine, "before_cursor_execute", note)
        return len(ran)

    async def ask() -> None:
        stuck = blocked("No reply.", [room.aditi, room.rahul])
        await room.say(
            "It's stuck.", CardQuestion(candidates=[await room.task_id(ref)], parts=[stuck])
        )

    await ask()
    one = await looked_up()
    for _ in range(3):
        await ask()

    assert await looked_up() == one
    assert (await room.questions())[-1]["parts"][0]["waiting_on"] == ["Aditi K", "Rahul"]


class TestAnAgentThatIsWaiting:
    async def _asked(self, room: Room) -> tuple[str, dict[str, Any]]:
        """An agent on a card, waiting for the answer to a question."""
        ref = await room.card()
        issued = await room.starter.post(
            "/tokens", json={"name": "claude", "scopes": ["read", "write"]}
        )
        agent = {"Authorization": f"Bearer {issued.json()['token']}"}
        started = await room.starter.put(
            f"/tasks/{ref}/agent-sessions/sess-a",
            json={"state": "working", "client_name": ref},
            headers=agent,
        )
        assert started.status_code == 200, started.text
        prompt = await room.starter.post(
            f"/tasks/{ref}/agent-prompts",
            json={"question": "Page which channel?", "session_id": "sess-a"},
            headers=agent,
        )
        assert prompt.status_code == 201, prompt.text
        return ref, dict(prompt.json())

    async def _heard(self, room: Room, ref: str, prompt_id: str) -> None:
        await room.say(
            "Just page ops.",
            AgentQuestion(
                task_id=await room.task_id(ref), prompt_id=UUID(prompt_id), text="page #ops"
            ),
        )

    async def _prompt(self, room: Room, ref: str) -> dict[str, Any]:
        listed = await room.starter.get(f"/tasks/{ref}/agent-prompts")
        found: dict[str, Any] = listed.json()["items"][0]
        return found

    async def test_it_is_told_only_after_send(self, room: Room) -> None:
        """AC25."""
        ref, prompt = await self._asked(room)
        await self._heard(room, ref, prompt["id"])

        [question] = await room.questions()
        assert question["text"] == "Tell the agent: page #ops?"
        assert [card["reference"] for card in question["cards"]] == [ref]
        assert (await self._prompt(room, ref))["status"] == "open"

        sent = room.body(await room.answer(question, by=room.member, choice="send"))

        assert (sent["status"], sent["answer"], sent["change_id"]) == ("answered", "Sent", None)
        told = await self._prompt(room, ref)
        assert (told["status"], told["answer"]) == ("answered", "page #ops")
        entry = (await room.history(ref))[0]
        assert entry["actor_label"] == "Aditi K"
        assert entry["summary"].endswith(", in the meeting 'Platform sync'.")

    async def test_not_now_tells_it_nothing(self, room: Room) -> None:
        ref, prompt = await self._asked(room)
        await self._heard(room, ref, prompt["id"])

        await room.answer((await room.questions())[0], choice="leave_out")

        assert (await self._prompt(room, ref))["status"] == "open"

    async def test_one_that_has_stopped_waiting_is_said_to_have(self, room: Room) -> None:
        ref, prompt = await self._asked(room)
        await self._heard(room, ref, prompt["id"])
        await room.starter.post(
            f"/tasks/{ref}/agent-prompts/{prompt['id']}/answer", json={"text": "page #dev"}
        )

        response = await room.answer((await room.questions())[0], choice="send")

        assert response.status_code == 409
        assert response.json()["error"]["reason"] == "prompt_closed"
        assert (await self._prompt(room, ref))["answer"] == "page #dev"
        assert (await room.questions())[0]["status"] == "open"

    async def test_nothing_is_asked_about_one_that_is_not_waiting(self, room: Room) -> None:
        ref = await room.card()

        await self._heard(room, ref, str(uuid4()))

        assert await room.questions() == []


class TestWhoMay:
    async def test_a_role_that_may_not_change_cards_may_not_answer(self, room: Room) -> None:
        """AC32, on questions: turning a task away is a decision about the board too."""
        question = await _nobody_took_it(room)
        await room.starter.put(
            "/projects/ATL/permissions/everyone-else", json={"permissions": ["comments"]}
        )

        for body in (
            {"choice": "person", "person_id": str(room.rahul)},
            {"choice": "leave_out"},
        ):
            refused = await room.answer(question, by=room.member, **body)
            assert (refused.status_code, refused.json()["error"]["reason"]) == (
                403,
                "role_forbids",
            )
        assert (await room.questions())[0]["status"] == "open"
        assert await _cards(room) == 0

    async def test_nor_open_one_that_was_left_out(self, room: Room) -> None:
        question = await _nobody_took_it(room)
        await room.answer(question, choice="leave_out")
        await room.starter.put(
            "/projects/ATL/permissions/everyone-else", json={"permissions": ["comments"]}
        )

        refused = await room.member.post(f"/meeting-questions/{question['id']}/ask-again")

        assert refused.status_code == 403
        assert (await room.questions())[0]["status"] == "left_out"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"choice": "maybe"},
        {"choice": "person"},
        {"choice": "leave_out", "person_id": str(uuid4())},
        {"choice": "card"},
        {"choice": "card", "task_id": str(uuid4())},
        {"choice": "send"},
    ],
)
async def test_an_answer_that_does_not_fit_the_question(room: Room, body: dict[str, str]) -> None:
    question = await _nobody_took_it(room)

    assert (await room.answer(question, **body)).status_code == 422
    assert (await room.questions())[0]["status"] == "open"

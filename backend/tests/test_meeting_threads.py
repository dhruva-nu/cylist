"""What is decided over several lines: "Someone should check the certificate." "Rahul will."

A sentence that goes on after a breath arrives as a line of its own, holding only the
new words, so the line that settles a question is usually not the one that raised it.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.core.clock import now
from app.core.errors import NotFoundError
from app.services.commands.meetings import AgentQuestion, CardQuestion, OwnerQuestion
from app.services.meetings import hearing
from tests.conftest import put_members
from tests.meetings import Room, acting_as, comment, due, new_card, settling

YEAR = now().year
CERT = "Check the certificate"


async def _somebody_should(room: Room) -> dict[str, Any]:
    await room.say("Someone should check the certificate.", OwnerQuestion(title=CERT), turn="q")
    return (await room.questions())[-1]


async def _which(room: Room, *refs: str) -> dict[str, Any]:
    ids = [await room.task_id(ref) for ref in refs]
    await room.say(
        "The ingress works.", CardQuestion(candidates=ids, parts=[comment("It works.")]), turn="q"
    )
    return (await room.questions())[-1]


async def _cards(room: Room) -> int:
    board = (await room.starter.get("/projects/ATL/tasks")).json()
    total: int = board["columns"][0]["total"]
    return total


class TestSettling:
    async def test_whose_it_is(self, room: Room) -> None:
        question = await _somebody_should(room)

        await room.say("Rahul will.", settling(new_card(CERT, room.rahul), question), turn="a")

        [settled] = await room.questions()
        [change] = await room.changes()
        assert (settled["status"], settled["answer"]) == ("settled", "Rahul")
        assert (settled["change_id"], change["question_id"]) == (change["id"], settled["id"])
        # Nobody pressed anything, and nothing says that somebody did.
        assert settled["answered_by"] is None
        assert settled["answered_at"] is not None
        assert change["line_id"] != settled["line_id"]
        assert (await room.meeting())["open_question_count"] == 0
        assert await _cards(room) == 1

    async def test_which_card_it_was(self, room: Room) -> None:
        first, second = await room.card("One ingress"), await room.card("Another ingress")
        question = await _which(room, first, second)

        said = await room.change(second, comment("It works."), due(f"{YEAR}-12-09"))
        await room.say("The second one, by the ninth.", settling(said, question))

        [settled] = await room.questions()
        assert (settled["status"], settled["answer"]) == ("settled", second)
        assert (await room.task(second))["due_date"] == f"{YEAR}-12-09"

    async def test_a_card_that_says_so_already_settles_it_with_no_change(self, room: Room) -> None:
        ref = await room.card(due_date=f"{YEAR}-12-09")
        question = await _which(room, ref)

        await room.say(
            "It's due on the ninth.",
            settling(await room.change(ref, due(f"{YEAR}-12-09")), question),
        )

        [settled] = await room.questions()
        assert (settled["status"], settled["answer"]) == ("settled", ref)
        assert settled["change_id"] is None

    async def test_an_agent_is_never_told_by_it(self, room: Room) -> None:
        """AC25 still: a later line can change what would be sent, and only Send sends."""
        ref = await room.card()
        issued = await room.starter.post(
            "/tokens", json={"name": "claude", "scopes": ["read", "write"]}
        )
        agent = {"Authorization": f"Bearer {issued.json()['token']}"}
        await room.starter.put(
            f"/tasks/{ref}/agent-sessions/sess-a",
            json={"state": "working", "client_name": ref},
            headers=agent,
        )
        prompt = await room.starter.post(
            f"/tasks/{ref}/agent-prompts",
            json={"question": "Page which channel?", "session_id": "sess-a"},
            headers=agent,
        )

        async def tell(text: str) -> AgentQuestion:
            return AgentQuestion(
                task_id=await room.task_id(ref), prompt_id=UUID(prompt.json()["id"]), text=text
            )

        async def waiting() -> str:
            listed = await room.starter.get(f"/tasks/{ref}/agent-prompts")
            return str(listed.json()["items"][0]["status"])

        await room.say("Page ops.", await tell("page #ops"))
        [first] = await room.questions()
        await room.say("No, dev.", settling(await tell("page #dev"), first))

        old, new = await room.questions()
        assert (old["status"], old["answer"], old["replaced_by"]) == ("settled", None, new["id"])
        assert (new["status"], new["text"]) == ("open", "Tell the agent: page #dev?")
        assert await waiting() == "open"

        note = await room.change(ref, comment("Page dev."))
        await room.say("Put it on the card instead.", settling(note, new))

        assert (await room.questions())[1]["status"] == "settled"
        assert (await room.questions())[1]["answer"] == ref
        assert await waiting() == "open"

    async def test_a_later_line_can_ask_it_better(self, room: Room) -> None:
        question = await _somebody_should(room)
        better = OwnerQuestion.model_validate({"title": CERT, "due_date": f"{YEAR}-12-09"})

        await room.say("By the ninth.", settling(better, question))

        old, new = await room.questions()
        assert (old["status"], old["replaced_by"]) == ("settled", new["id"])
        assert (new["status"], new["due_date"]) == ("open", f"{YEAR}-12-09")
        assert (await room.meeting())["open_question_count"] == 1

    async def test_two_cards_can_settle_one_question(self, room: Room) -> None:
        first, second = await room.card("One ingress"), await room.card("Another ingress")
        question = await _which(room, first, second)

        await room.say(
            "Both of them.",
            settling(await room.change(first, comment("It works.")), question),
            settling(await room.change(second, comment("It works.")), question),
        )

        assert [change["task_reference"] for change in await room.changes()] == [first, second]
        assert (await room.questions())[0]["answer"] == first

    async def test_it_cannot_be_answered_or_asked_again_afterwards(self, room: Room) -> None:
        question = await _somebody_should(room)
        await room.say("Rahul will.", settling(new_card(CERT, room.rahul), question))

        late = await room.answer(question, choice="person", person_id=str(room.aditi))
        again = await room.starter.post(f"/meeting-questions/{question['id']}/ask-again")

        for refused in (late, again):
            assert refused.status_code == 409
            assert refused.json()["error"]["reason"] == "question_answered"
            assert refused.json()["error"]["message"] == (
                "Already settled by what was said later: Rahul."
            )
        assert await _cards(room) == 1


class TestTheFirstWins:
    async def test_somebody_answered_before_it_was_read(self, room: Room) -> None:
        question = await _somebody_should(room)
        await room.answer(question, choice="person", person_id=str(room.aditi))

        await room.say("Rahul will.", settling(new_card(CERT, room.rahul), question))

        [answered] = await room.questions()
        assert (answered["status"], answered["answer"]) == ("answered", "Aditi K")
        assert await _cards(room) == 1
        assert (await room.lines())[-1]["state"] == "checked"

    async def test_an_answer_and_a_line_at_the_same_moment(self, room: Room) -> None:
        for turn in range(5):
            await room.say("Someone should.", OwnerQuestion(title=f"Card {turn}"))
            question = (await room.questions())[-1]
            before = await _cards(room)

            pressed, _ = await asyncio.gather(
                room.answer(question, choice="person", person_id=str(room.aditi)),
                room.say("Rahul will.", settling(new_card(f"Card {turn}", room.rahul), question)),
            )

            shown = (await room.questions())[-1]
            assert (pressed.status_code, shown["status"], shown["answer"]) in (
                (200, "answered", "Aditi K"),
                (409, "settled", "Rahul"),
            )
            assert await _cards(room) == before + 1

    async def test_a_question_left_out_stays_left_out(self, room: Room) -> None:
        question = await _somebody_should(room)
        await room.answer(question, choice="leave_out")

        await room.say("Rahul will.", settling(new_card(CERT, room.rahul), question))

        assert (await room.questions())[0]["status"] == "left_out"
        assert await _cards(room) == 0


class TestAfterwards:
    async def test_undoing_the_change_leaves_it_settled(self, room: Room) -> None:
        """As with a change that came of an answer. Asked again beside a change that
        can be put back, it would be one press from a second card."""
        question = await _somebody_should(room)
        await room.say("Rahul will.", settling(new_card(CERT, room.rahul), question))
        [change] = await room.changes()

        room.body(await room.undo(change))

        [settled] = await room.questions()
        assert (settled["status"], settled["change_id"]) == ("settled", change["id"])
        assert await _cards(room) == 0
        room.body(await room.put_back(change))
        assert await _cards(room) == 1

    async def test_a_longer_line_that_takes_it_back_opens_it_again(self, room: Room) -> None:
        question = await _somebody_should(room)
        await room.say("Rahul will.", settling(new_card(CERT, room.rahul), question), turn="a")

        await room.say("Rahul will be away.", turn="a")

        [asked] = await room.questions()
        assert (asked["status"], asked["answer"], asked["answered_at"]) == ("open", None, None)
        assert await _cards(room) == 0

    async def test_a_longer_line_that_names_somebody_else_corrects_it(self, room: Room) -> None:
        """Whether or not the reading says again which question it settles, which by
        then is not an open one."""
        question = await _somebody_should(room)
        await room.say("Rahul will.", settling(new_card(CERT, room.rahul), question), turn="a")

        await room.say("Rahul will. No, Aditi.", new_card(CERT, room.aditi), turn="a")

        [settled] = await room.questions()
        assert (settled["status"], settled["answer"]) == ("settled", "Aditi K")
        assert await _cards(room) == 1

    async def test_a_longer_line_can_notice_the_question_late(self, room: Room) -> None:
        question = await _somebody_should(room)
        await room.say("Rahul will.", new_card(CERT, room.rahul), turn="a")

        await room.say(
            "Rahul will check it.", settling(new_card(CERT, room.rahul), question), turn="a"
        )

        assert (await room.questions())[0]["status"] == "settled"
        assert await _cards(room) == 1

    async def test_a_better_question_that_is_taken_back_leaves_the_first(self, room: Room) -> None:
        question = await _somebody_should(room)
        better = OwnerQuestion.model_validate({"title": CERT, "due_date": f"{YEAR}-12-09"})
        await room.say("By the ninth.", settling(better, question), turn="a")

        await room.say("By the ninth floor lift.", turn="a")

        [asked] = await room.questions()
        assert (asked["id"], asked["status"], asked["replaced_by"]) == (
            question["id"],
            "open",
            None,
        )

    async def test_the_line_that_asked_does_not_do_it_again(self, room: Room) -> None:
        question = await _somebody_should(room)
        await room.say("Rahul will.", settling(new_card(CERT, room.rahul), question), turn="a")

        await room.say(
            "Someone should check the certificate. Rahul?", new_card(CERT, room.rahul), turn="q"
        )

        assert await _cards(room) == 1
        assert [asked["status"] for asked in await room.questions()] == ["settled"]

    async def test_a_line_can_settle_the_question_it_asked_itself(self, room: Room) -> None:
        question = await _somebody_should(room)

        for more in ("Rahul will.", "Rahul will. Thanks."):
            await room.say(
                f"Someone should check the certificate. {more}",
                settling(new_card(CERT, room.rahul), question),
                turn="q",
            )

        assert await _cards(room) == 1
        assert [asked["status"] for asked in await room.questions()] == ["settled"]

        await room.say("Someone should check the certificate. Rahul will not.", turn="q")

        assert await _cards(room) == 0
        assert await room.questions() == []

    async def test_a_reading_cut_off_half_way_is_finished_and_not_repeated(
        self, room: Room, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        question = await _somebody_should(room)
        said = [
            settling(new_card(CERT, room.rahul), question),
            new_card("Load test", room.rahul),
        ]
        real, made = hearing.changes.apply_new_card, 0

        async def killed(*args: Any, **how: Any) -> Any:
            nonlocal made
            made += 1
            if made > 1:
                raise RuntimeError("the process went away")
            return await real(*args, **how)

        monkeypatch.setattr(hearing.changes, "apply_new_card", killed)
        with pytest.raises(RuntimeError):
            await room.say("Rahul will do both.", *said, turn="a")
        monkeypatch.setattr(hearing.changes, "apply_new_card", real)
        await room.say("Rahul will do both.", *said, turn="a")

        assert await _cards(room) == 2
        assert (await room.questions())[0]["status"] == "settled"


class TestRefused:
    async def test_a_question_from_another_meeting(self, room: Room) -> None:
        question = await _somebody_should(room)
        hers = await room.run_by_the_member("Aditi's sync")

        await hers.say("Rahul will.", settling(new_card(CERT, room.rahul), question))

        [change] = await hers.changes()
        assert (change["status"], change["question_id"]) == ("not_changed", None)
        assert change["reason"] == "The question this settles is not in this meeting any more."
        assert (await room.questions())[0]["status"] == "open"
        assert await _cards(room) == 0

    async def test_a_question_asked_instead_of_one_elsewhere_is_only_asked(
        self, room: Room
    ) -> None:
        question = await _somebody_should(room)
        hers = await room.run_by_the_member("Aditi's sync")

        await hers.say("By the ninth.", settling(OwnerQuestion(title=CERT), question))

        assert [asked["status"] for asked in await hers.questions()] == ["open"]
        assert (await room.questions())[0]["status"] == "open"

    async def test_a_change_the_server_refuses_leaves_it_open(self, room: Room) -> None:
        question = await _somebody_should(room)

        await room.say("Meera will.", settling(new_card(CERT, uuid4()), question))

        assert (await room.changes())[0]["status"] == "not_changed"
        assert (await room.questions())[0]["status"] == "open"


class TestOnlyWhatStandsSettles:
    """A line that goes on may name a question it did not name before. If what it led
    to is closed itself, or undone, closing the question with it would leave the thing
    asked by nobody and on no card."""

    async def test_two_questions_do_not_close_each_other(self, room: Room) -> None:
        await room.say("Someone should test it.", OwnerQuestion(title="Test it"), turn="1")
        [first] = await room.questions()
        await room.say("Or try it.", settling(OwnerQuestion(title="Try it"), first), turn="2")
        second = (await room.questions())[-1]

        await room.say(
            "Someone should test it now.",
            settling(OwnerQuestion(title="Test it"), second),
            turn="1",
        )

        assert [q["status"] for q in await room.questions()] == ["settled", "open"]

    async def test_a_question_left_out_does_not(self, room: Room) -> None:
        await room.say("Someone should test it.", OwnerQuestion(title="Test it"), turn="1")
        [first] = await room.questions()
        await room.say("Or try it.", OwnerQuestion(title="Try it"), turn="2")
        await room.answer((await room.questions())[-1], choice="leave_out")

        await room.say("Or try it out.", settling(OwnerQuestion(title="Try it"), first), turn="2")

        assert [q["status"] for q in await room.questions()] == ["open", "left_out"]

    async def test_nor_a_change_somebody_has_undone(self, room: Room) -> None:
        await room.say("Someone should test it.", OwnerQuestion(title="Test it"), turn="1")
        [first] = await room.questions()
        await room.say("Rahul will.", new_card("Test it", room.rahul), turn="2")
        await room.undo((await room.changes())[0])

        await room.say(
            "Rahul will do that.", settling(new_card("Test it", room.rahul), first), turn="2"
        )

        [question] = await room.questions()
        assert question["status"] == "open"


class TestLookingBack:
    async def test_the_last_lines_with_what_they_led_to_and_what_is_still_open(
        self, room: Room
    ) -> None:
        first = await _somebody_should(room)
        ref = await room.card()
        await room.say("It works.", await room.change(ref, comment("It works.")))
        await room.say("Someone should test it.", OwnerQuestion(title="Load test"))
        second = (await room.questions())[-1]
        await room.answer(second, choice="leave_out")
        await room.say("Coffee?")

        async with room.database.session() as session:
            principal = await acting_as(room.started_by)(session)
            back = await hearing.look_back(session, principal, room.meeting_id, lines=3)

        assert [line.text for line in back.lines] == [
            "It works.",
            "Someone should test it.",
            "Coffee?",
        ]
        assert [change.task_reference for change in back.changes] == [ref]
        # An open one however old, and what became of those the lines asked.
        assert [(str(asked.id), asked.status.value) for asked in back.questions] == [
            (first["id"], "open"),
            (second["id"], "left_out"),
        ]

    async def test_only_the_newest_open_questions(self, room: Room) -> None:
        """What a reader is given cannot grow with the length of the meeting."""
        for number in range(hearing.MAX_OPEN_QUESTIONS + 2):
            await room.say(f"Someone should do {number}.", OwnerQuestion(title=f"Task {number}"))
        await room.say("Coffee?")

        async with room.database.session() as session:
            principal = await acting_as(room.started_by)(session)
            back = await hearing.look_back(session, principal, room.meeting_id, lines=1)

        titles = [question.title for question in back.questions]
        assert titles == [f"Task {n}" for n in range(2, hearing.MAX_OPEN_QUESTIONS + 2)]
        assert set(back.asked) == {question.id for question in back.questions}

    async def test_not_for_somebody_who_is_no_longer_on_the_project(self, room: Room) -> None:
        hers = await room.run_by_the_member("Aditi's sync")
        await put_members(room.starter, "ATL", [])

        async with room.database.session() as session:
            principal = await acting_as(hers.started_by)(session)
            with pytest.raises(NotFoundError):
                await hearing.look_back(session, principal, hers.meeting_id)

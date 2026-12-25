"""What was heard, and what it did: the interface the meeting brain writes through."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from datetime import timedelta
from itertools import count
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.core.clock import now
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.models import HookDelivery
from app.services import hooks
from app.services.commands.meetings import (
    CardChange,
    CardQuestion,
    CommentPart,
    NewCard,
    OwnerQuestion,
)
from app.services.meetings import hearing, parts, questions
from tests.conftest import put_members
from tests.meetings import (
    Room,
    acting_as,
    assign,
    blocked,
    checklist,
    comment,
    due,
    new_card,
    unblocked,
)

YEAR = now().year


class TestLines:
    async def test_lines_say_when_and_what_and_never_who(self, room: Room) -> None:
        """AC18."""
        await room.say("First thing.")
        await room.say("Second thing.")

        lines = await room.lines()

        assert [line["text"] for line in lines] == ["First thing.", "Second thing."]
        assert [set(line) for line in lines] == [{"id", "heard_ms", "text", "state"}] * 2
        assert lines[0]["heard_ms"] <= lines[1]["heard_ms"]

    async def test_the_same_words_twice_are_one_line(self, room: Room) -> None:
        """AC20: the voice service may deliver a turn again."""
        first = await room.hear("It works.", turn="one")
        again = await room.hear("It works.", turn="one")

        assert first == again
        assert len(await room.lines()) == 1

    async def test_the_same_words_twice_at_once_are_one_line(self, room: Room) -> None:
        heard = await asyncio.gather(*(room.hear("It works.", turn="one") for _ in range(4)))

        assert len({one.line_id for one in heard if one}) == 1
        assert len(await room.lines()) == 1

    async def test_more_words_replace_the_line_where_it_stands(self, room: Room) -> None:
        await room.hear("Rahul will", turn="one")
        await room.hear("Fine.", turn="two")
        await room.hear("Rahul will take it.", turn="one")

        assert [line["text"] for line in await room.lines()] == ["Rahul will take it.", "Fine."]

    async def test_the_last_words_before_a_pause_are_kept_and_later_ones_are_not(
        self, room: Room
    ) -> None:
        begun = now()
        await room.starter.post(f"/meetings/{room.meeting_id}/pause")

        kept = await room.hear("One more thing.", at=begun)
        dropped = await room.hear("Coffee?", at=now() + timedelta(seconds=5))

        assert kept is not None
        assert dropped is None
        assert [line["text"] for line in await room.lines()] == ["One more thing."]

    async def test_words_from_a_session_that_is_not_the_meetings_are_dropped(
        self, room: Room
    ) -> None:
        assert await room.hear("Hello?", through=uuid4()) is None
        assert await room.lines() == []

    async def test_a_line_nobody_could_read_is_kept_and_says_so(self, room: Room) -> None:
        heard = await room.hear("It works.")
        assert heard is not None
        assert (await room.lines())[0]["state"] == "checking"

        async with room.database.session() as session:
            await hearing.mark_not_checked(session, heard.line_id, heard.revision)

        [line] = await room.lines()
        assert (line["text"], line["state"]) == ("It works.", "not_checked")


class TestDoing:
    async def test_a_named_person_gets_a_card_in_the_first_column(self, room: Room) -> None:
        """AC21, from the brain's side of the door."""
        said = "Rahul will take the load test, Tuesday."

        await room.say(
            said, new_card("Load test", room.rahul, due_date=f"{YEAR}-12-22", quote=said[:30])
        )

        [change] = await room.changes()
        assert (change["status"], change["is_new_card"]) == ("applied", True)
        assert change["quote"] == said[:30]
        assert [(part["kind"], part["after"]) for part in change["parts"]] == [
            ("assignee", "Rahul"),
            ("due_date", f"{YEAR}-12-22"),
        ]
        task = await room.task(change["task_reference"])
        first = (await room.starter.get("/projects/ATL/columns")).json()["columns"][0]
        assert task["title"] == "Load test"
        assert task["column_id"] == first["id"]
        assert task["assignee"]["name"] == "Rahul"
        assert task["due_date"] == f"{YEAR}-12-22"
        assert task["description"] == "From the meeting 'Platform sync'."

    async def test_a_card_cannot_be_asked_for_without_saying_whose(self) -> None:
        """AC22: there is no default to fall into."""
        with pytest.raises(ValidationError):
            NewCard.model_validate({"title": "Load test"})

    async def test_one_block_writes_everything_said_about_a_card(self, room: Room) -> None:
        ref = await room.card(due_date=f"{YEAR}-12-01")

        await room.say(
            "It's stuck on finance.",
            await room.change(
                ref,
                comment("Finance has not replied."),
                checklist("Chase finance"),
                due(f"{YEAR}-12-20"),
                assign(room.rahul),
                blocked("Finance has not replied.", [room.aditi]),
            ),
        )

        task = await room.task(ref)
        assert (task["status"], task["due_date"]) == ("blocked", f"{YEAR}-12-20")
        assert task["assignee"]["name"] == "Rahul"
        assert [person["name"] for person in task["waiting_on"]] == ["Aditi K"]
        assert [item["title"] for item in task["checklist"]] == ["Chase finance"]
        said = next(entry for entry in task["comments"] if entry["kind"] == "comment")
        assert said["body"] == "From the meeting 'Platform sync': Finance has not replied."
        assert said["author"]["name"] == "Dhruva N"
        [change] = await room.changes()
        assert [(part["kind"], part["before"], part["after"]) for part in change["parts"]] == [
            ("comment", None, None),
            ("checklist", None, None),
            ("due_date", f"{YEAR}-12-01", f"{YEAR}-12-20"),
            ("assignee", "Dhruva N", "Rahul"),
            ("status", "active", "blocked"),
        ]
        assert change["parts"][-1]["waiting_on"] == ["Aditi K"]

    async def test_saying_what_is_already_so_is_not_a_change(self, room: Room) -> None:
        ref = await room.card(due_date=f"{YEAR}-12-01")
        before = len(await room.history(ref))

        await room.say(
            "It's due on the first, and it's moving.",
            await room.change(ref, due(f"{YEAR}-12-01"), unblocked()),
        )

        assert await room.changes() == []
        assert len(await room.history(ref)) == before
        assert (await room.lines())[0]["state"] == "checked"

    async def test_the_history_names_the_person_and_the_meeting(self, room: Room) -> None:
        """AC33."""
        ref = await room.card()
        await room.say(
            "Due on the twentieth, and it's stuck.",
            await room.change(ref, comment("Stuck."), due(f"{YEAR}-12-20"), blocked("No reply.")),
        )

        history = await room.history(ref)

        assert {entry["actor_label"] for entry in history} == {"Dhruva N"}
        # One block is one moment, and the trail keeps no order within a moment.
        assert {entry["summary"] for entry in history[:-1]} == {
            "Status blocked — No reply, in the meeting 'Platform sync'.",
            "Commented: “From the meeting 'Platform sync': Stuck.”, "
            "in the meeting 'Platform sync'.",
            "Changed the due date in the meeting 'Platform sync'.",
        }
        assert (len(history), history[-1]["summary"]) == (4, "Created this task.")
        assert history[0]["payload"]["via"] == {
            "kind": "meeting",
            "meeting_id": str(room.meeting_id),
            "title": "Platform sync",
        }

    def test_a_block_cannot_set_one_thing_twice(self) -> None:
        with pytest.raises(ValidationError):
            CardChange(task_id=uuid4(), parts=[due(f"{YEAR}-12-01"), due(f"{YEAR}-12-02")])
        with pytest.raises(ValidationError):
            CardChange(task_id=uuid4(), parts=[blocked("No reply."), unblocked()])


class TestRefused:
    async def test_a_role_that_may_not_is_shown_the_servers_reason(self, room: Room) -> None:
        """AC32: nothing is written, nothing is retried, and the rest still happens."""
        ref = await room.card()
        theirs = await _aditis_meeting(room, permissions=["comments"])

        await theirs.say(
            "Rahul will test it. It works.",
            new_card("Load test", room.rahul),
            await room.change(ref, comment("It works.")),
        )

        refused, done = await theirs.changes()
        assert refused["status"] == "not_changed"
        assert refused["reason"] == "Your role on ATL does not let you change cards."
        assert (refused["task_id"], refused["task_title"]) == (None, "Load test")
        assert done["status"] == "applied"
        assert (await theirs.meeting())["change_count"] == 1
        board = (await room.starter.get("/projects/ATL/tasks")).json()
        assert board["columns"][0]["total"] == 1

    async def test_without_comments_a_comment_is_refused_and_the_card_untouched(
        self, room: Room
    ) -> None:
        ref = await room.card()
        theirs = await _aditis_meeting(room, permissions=["tasks"])

        await theirs.say(
            "It works, by Friday.",
            await room.change(ref, due(f"{YEAR}-12-20"), comment("It works.")),
        )

        [change] = await theirs.changes()
        assert change["status"] == "not_changed"
        assert (await room.task(ref))["due_date"] is None

    async def test_a_cancelled_card_is_not_brought_back_by_talking_about_it(
        self, room: Room
    ) -> None:
        ref = await room.card()
        await room.starter.post(
            f"/tasks/{ref}/status", json={"status": "cancelled", "reason": "Not needed."}
        )

        await room.say("That one is moving again.", await room.change(ref, unblocked()))

        [change] = await room.changes()
        assert change["status"] == "not_changed"
        assert "is cancelled" in change["reason"]
        assert (await room.task(ref))["status"] == "cancelled"

    async def test_a_card_that_has_gone_and_an_assignee_who_is_not_here(self, room: Room) -> None:
        ref = await room.card()
        gone = await room.change(ref, comment("It works."))
        await room.starter.delete(f"/tasks/{ref}")

        await room.say("It works. Meera will test.", gone, new_card("Load test", uuid4()))

        assert [change["status"] for change in await room.changes()] == ["not_changed"] * 2

    async def test_somebody_taken_off_the_project_stops_there(self, room: Room) -> None:
        """AC31: even with a line of theirs already being read."""
        ref = await room.card()
        theirs = await _aditis_meeting(room)
        await theirs.say("It works.", await room.change(ref, comment("It works.")))
        heard = await theirs.hear("And Rahul will test it.")
        assert heard is not None
        await put_members(room.starter, "ATL", [str(room.rahul)])

        with pytest.raises(NotFoundError):
            await theirs.hear("Hello?")
        with pytest.raises(NotFoundError):
            await hearing.settle(
                room.database,
                acting_as(theirs.started_by),
                heard.line_id,
                heard.revision,
                [new_card("Load test", room.rahul)],
            )

        board = (await room.starter.get("/projects/ATL/tasks")).json()
        assert board["columns"][0]["total"] == 1

    async def test_a_session_that_ends_between_two_changes_stops_there(self, room: Room) -> None:
        """Its ending is not something the server would not do to the board."""
        ref = await room.card()
        heard = await room.hear("One. Two.")
        assert heard is not None
        usual, asked = acting_as(room.started_by), count(1)

        async def acting(session: AsyncSession) -> Principal:
            if next(asked) > 2:
                raise ConflictError("That voice session is over.")
            return await usual(session)

        with pytest.raises(ConflictError, match="is over"):
            await hearing.settle(
                room.database,
                acting,
                heard.line_id,
                heard.revision,
                [
                    await room.change(ref, comment("One.")),
                    await room.change(ref, comment("Two.")),
                ],
            )

        assert [change["status"] for change in await room.changes()] == ["applied"]
        assert (await room.lines())[0]["state"] == "checking"

    async def test_a_session_that_may_only_read_writes_nothing(self, room: Room) -> None:
        reader = acting_as(room.started_by, frozenset({Scope.READ}))

        with pytest.raises(ForbiddenError):
            await room.say("It works.", by=reader)

        assert await room.lines() == []


class TestTheSameWordsAgain:
    """AC20: one line, and one set of changes, whatever arrives and however often."""

    async def test_settling_a_line_twice_does_it_once(self, room: Room) -> None:
        ref = await room.card()
        said = [await room.change(ref, comment("It works.")), new_card("Load test", room.rahul)]

        await room.say("It works. Rahul will test it.", *said, turn="one")
        await room.say("It works. Rahul will test it.", *said, turn="one")

        assert len(await room.changes()) == 2
        assert (await room.task(ref))["comment_count"] == 1

    async def test_settling_it_twice_at_once_does_it_once(self, room: Room) -> None:
        heard = await room.hear("Rahul will test it.")
        assert heard is not None

        await asyncio.gather(
            *(
                hearing.settle(
                    room.database,
                    acting_as(room.started_by),
                    heard.line_id,
                    heard.revision,
                    [new_card("Load test", room.rahul)],
                )
                for _ in range(3)
            )
        )

        assert len(await room.changes()) == 1
        board = (await room.starter.get("/projects/ATL/tasks")).json()
        assert board["columns"][0]["total"] == 1

    async def test_a_reading_cut_off_half_way_is_finished_and_not_repeated(
        self, room: Room, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ref = await room.card()
        said = [await room.change(ref, comment("It works.")), new_card("Load test", room.rahul)]
        real = hearing.changes.apply_new_card

        async def killed(*_: object, **__: object) -> None:
            raise RuntimeError("the process went away")

        monkeypatch.setattr(hearing.changes, "apply_new_card", killed)
        with pytest.raises(RuntimeError):
            await room.say("It works. Rahul will test it.", *said, turn="one")
        assert (await room.lines())[0]["state"] == "checking"

        monkeypatch.setattr(hearing.changes, "apply_new_card", real)
        await room.say("It works. Rahul will test it.", *said, turn="one")

        assert [change["is_new_card"] for change in await room.changes()] == [False, True]
        assert (await room.task(ref))["comment_count"] == 1
        assert (await room.lines())[0]["state"] == "checked"

    async def test_the_rest_of_the_sentence_goes_on_the_same_card(self, room: Room) -> None:
        await room.say("Rahul will test it.", new_card("Load test", room.rahul), turn="one")
        [short] = await room.changes()

        await room.say(
            "Rahul will test it, Tuesday.",
            new_card("Load test", room.rahul, due_date=f"{YEAR}-12-22", quote="Tuesday"),
            turn="one",
        )

        [longer] = await room.changes()
        assert longer["task_reference"] == short["task_reference"]
        assert (await room.task(longer["task_reference"]))["due_date"] == f"{YEAR}-12-22"
        assert longer["quote"] == "Tuesday"
        assert (await room.undo(longer)).status_code == 200

    async def test_what_the_longer_version_says_differently_replaces_what_was_done(
        self, room: Room
    ) -> None:
        ref = await room.card(due_date=f"{YEAR}-12-01")
        await room.say(
            "Due on the fifth.",
            await room.change(ref, due(f"{YEAR}-12-05"), comment("Due on the fifth.")),
            turn="one",
        )

        await room.say(
            "Due on the fifth, no, the ninth.",
            await room.change(ref, due(f"{YEAR}-12-09"), comment("Due on the ninth.")),
            turn="one",
        )

        [change] = await room.changes()
        due_date = next(part for part in change["parts"] if part["kind"] == "due_date")
        assert (due_date["before"], due_date["after"]) == (f"{YEAR}-12-01", f"{YEAR}-12-09")
        task = await room.task(ref)
        assert task["comment_count"] == 1
        assert "ninth" in task["comments"][0]["body"]

    async def test_what_the_longer_version_does_not_say_is_taken_back(self, room: Room) -> None:
        ref = await room.card()
        await room.say("Let's block it.", await room.change(ref, blocked("On hold.")), turn="one")

        await room.say("Let's block it? No.", turn="one")

        assert await room.changes() == []
        assert (await room.task(ref))["status"] == "active"

    async def test_a_name_that_comes_later_turns_the_question_into_a_card(self, room: Room) -> None:
        await room.say("Someone should test it.", OwnerQuestion(title="Load test"), turn="one")
        assert len(await room.questions()) == 1

        await room.say(
            "Someone should test it. Rahul, can you?",
            new_card("Load test", room.rahul),
            turn="one",
        )

        assert await room.questions() == []
        assert len(await room.changes()) == 1

    @pytest.mark.parametrize("choice", ["person", "leave_out"])
    async def test_a_name_that_comes_after_the_answer_changes_nothing(
        self, room: Room, choice: str
    ) -> None:
        """The question was settled by somebody, and still says what it asked."""
        asked = OwnerQuestion(title="Load test")
        await room.say("Someone should test it.", asked, turn="one")
        [question] = await room.questions()
        picked = {"person_id": str(room.aditi)} if choice == "person" else {}
        answered = room.body(await room.answer(question, choice=choice, **picked))
        made = len(await room.changes())

        for more in ("Rahul, can you?", "Rahul, can you? Thanks."):
            await room.say(
                f"Someone should test it. {more}", new_card("Load test", room.rahul), turn="one"
            )

        [shown] = await room.questions()
        assert (shown["status"], shown["text"]) == (answered["status"], question["text"])
        assert len(await room.changes()) == made

    async def test_naming_the_card_after_it_was_picked_writes_it_once(self, room: Room) -> None:
        first, second = await room.card("One ingress"), await room.card("Another ingress")
        await _which(room, "It works.", first, second)
        [question] = await room.questions()
        picked = str(await room.task_id(second))
        room.body(await room.answer(question, choice="card", task_id=picked))

        for more in ("The second one.", "The second one, I mean."):
            await room.say(
                f"It works. {more}", await room.change(second, comment("It works.")), turn="one"
            )

        assert (await room.task(second))["comment_count"] == 1
        assert len(await room.changes()) == 1
        assert (await room.questions())[0]["answer"] == second

    async def test_more_said_about_the_picked_card_adds_only_what_is_new(self, room: Room) -> None:
        first, second = await room.card("One ingress"), await room.card("Another ingress")
        await _which(room, "It works.", first, second)
        picked = str(await room.task_id(first))
        await room.answer((await room.questions())[0], choice="card", task_id=picked)

        # Three times over: what is left to do has to come out the same each time.
        for more in ("By the ninth.", "By the ninth, I mean.", "By the ninth. Yes."):
            await room.say(
                f"It works. {more}",
                await room.change(first, comment("It works."), due(f"{YEAR}-12-09")),
                turn="one",
            )

        task = await room.task(first)
        assert (task["comment_count"], task["due_date"]) == (1, f"{YEAR}-12-09")
        assert [[part["kind"] for part in change["parts"]] for change in await room.changes()] == [
            ["comment"],
            ["due_date"],
        ]

    async def test_none_of_these_holds_when_the_card_is_named_later(self, room: Room) -> None:
        first, second = await room.card("One ingress"), await room.card("Another ingress")
        await _which(room, "It works.", first, second)
        await room.answer((await room.questions())[0], choice="leave_out")

        await room.say(
            "It works. The second one.",
            await room.change(second, comment("It works.")),
            turn="one",
        )

        assert await room.changes() == []
        assert (await room.questions())[0]["status"] == "left_out"

    async def test_each_answer_stands_for_the_card_it_picked(self, room: Room) -> None:
        """Two questions about the same words, and the cards named in the other order."""
        first, second = await room.card("One ingress"), await room.card("Another ingress")
        ids = [await room.task_id(first), await room.task_id(second)]
        ask = CardQuestion(candidates=ids, parts=[comment("It works.")])
        await room.say("It works. It works.", ask, ask, turn="one")
        for question, card in zip(await room.questions(), ids, strict=True):
            room.body(await room.answer(question, choice="card", task_id=str(card)))

        await room.say(
            "It works. It works. And a third.",
            await room.change(second, comment("It works.")),
            await room.change(first, comment("It works.")),
            await room.change(first, comment("A third.")),
            turn="one",
        )

        assert (await room.task(first))["comment_count"] == 2
        assert (await room.task(second))["comment_count"] == 1

    async def test_an_answer_does_not_swallow_something_else_about_the_card(
        self, room: Room
    ) -> None:
        first, second = await room.card("One ingress"), await room.card("Another ingress")
        await _which(room, "It works.", first, second)
        picked = str(await room.task_id(first))
        await room.answer((await room.questions())[0], choice="card", task_id=picked)

        await room.say(
            "It works. Due on the ninth.",
            await room.change(first, due(f"{YEAR}-12-09")),
            turn="one",
        )

        task = await room.task(first)
        assert (task["comment_count"], task["due_date"]) == (1, f"{YEAR}-12-09")

    async def test_a_question_left_open_is_still_asked_beside_a_settled_one(
        self, room: Room
    ) -> None:
        first, second = await room.card("One ingress"), await room.card("Another ingress")
        ids = [await room.task_id(first), await room.task_id(second)]
        works = CardQuestion(candidates=ids, parts=[comment("It works.")])
        late = CardQuestion(candidates=ids, parts=[due(f"{YEAR}-12-09")])
        await room.say("It works. By the ninth.", works, late, turn="one")
        await room.answer((await room.questions())[0], choice="card", task_id=str(ids[0]))

        await room.say(
            "It works. By the ninth. The first.",
            late,
            await room.change(first, comment("It works.")),
            turn="one",
        )

        assert [question["status"] for question in await room.questions()] == ["answered", "open"]
        assert (await room.task(first))["comment_count"] == 1

    async def test_what_somebody_has_undone_is_not_done_again(self, room: Room) -> None:
        ref = await room.card()
        said = await room.change(ref, comment("It works."))
        await room.say("It works.", said, turn="one")
        await room.undo((await room.changes())[0])

        await room.say("It works. I think.", said, turn="one")

        [change] = await room.changes()
        assert change["status"] == "undone"
        assert (await room.task(ref))["comment_count"] == 0

    async def test_what_somebody_has_changed_since_is_left_alone(self, room: Room) -> None:
        ref = await room.card()
        await room.say("Due on the fifth.", await room.change(ref, due(f"{YEAR}-12-05")), turn="1")
        await room.member.patch(f"/tasks/{ref}", json={"due_date": f"{YEAR}-12-24"})

        await room.say(
            "Due on the fifth or sixth.", await room.change(ref, due(f"{YEAR}-12-06")), turn="1"
        )

        assert (await room.task(ref))["due_date"] == f"{YEAR}-12-24"
        assert len(await room.changes()) == 1

    async def test_an_older_version_stops_when_a_longer_one_arrives(self, room: Room) -> None:
        short = await room.hear("Rahul will test it.", turn="one")
        await room.hear("Rahul will test it. Or not.", turn="one")
        assert short is not None

        settled = await hearing.settle(
            room.database,
            acting_as(room.started_by),
            short.line_id,
            short.revision,
            [new_card("Load test", room.rahul)],
        )

        assert settled is False
        assert await room.changes() == []


async def test_hooks_fire_as_for_any_write_and_again_for_an_undo(room: Room) -> None:
    created = await room.starter.post(
        "/projects/ATL/hooks", json={"name": "Hook", "url": "https://ci.example.com/cylist"}
    )
    assert created.status_code == 201, created.text
    ref = await room.card()

    async def delivered() -> list[str]:
        """What the hook has been queued, in no order: one pass queues a whole
        commit at the same moment. Matching is the courier's, after the commit."""
        while await hooks.match_pending(room.database) >= hooks.MATCH_BATCH:
            pass
        async with room.database.session() as session:
            return sorted(await session.scalars(select(HookDelivery.event)))

    async def added(before: list[str]) -> Counter[str]:
        return Counter(await delivered()) - Counter(before)

    before = await delivered()
    await room.say(
        "It's stuck, and Rahul will test it.",
        await room.change(ref, comment("It works."), blocked("No reply.")),
        new_card("Test", room.rahul),
    )
    assert await added(before) == Counter(["task.commented", "task.status_changed", "task.created"])

    before = await delivered()
    await room.undo((await room.changes())[0])
    assert "task.status_changed" in await added(before)


@pytest.mark.parametrize(
    "broken",
    [
        lambda: CommentPart.model_validate({"text": ["pineapple"]}),
        lambda: NewCard.model_validate({"title": "pineapple"}),
        lambda: CardChange.model_validate(
            {"task_id": str(uuid4()), "parts": [{"kind": "due_date", "due_date": "pineapple"}]}
        ),
        lambda: parts.load([{"kind": "comment", "text": ["pineapple"]}]),
        lambda: questions.asked_in({"outcome": "new_card", "title": "pineapple"}),
        lambda: questions.asked_in({"outcome": "owner_question", "title": ["pineapple"]}),
    ],
)
def test_words_that_do_not_fit_are_not_in_the_error(broken: Callable[[], object]) -> None:
    """AC34: an error is logged as it prints, and logs are kept by other rules."""
    with pytest.raises(ValidationError) as refused:
        broken()

    assert "pineapple" not in str(refused.value)


async def test_words_the_database_will_not_take_are_not_in_the_error(room: Room) -> None:
    with pytest.raises(DBAPIError) as refused:
        await room.hear("pineapple \x00")

    assert "pineapple" not in str(refused.value)


async def _which(room: Room, said: str, *refs: str) -> None:
    await room.say(
        said,
        CardQuestion(candidates=[await room.task_id(ref) for ref in refs], parts=[comment(said)]),
        turn="one",
    )


async def _aditis_meeting(room: Room, *, permissions: list[str] | None = None) -> Room:
    """A meeting Aditi is running, who has no role, on a board where that allows this."""
    if permissions is not None:
        response = await room.starter.put(
            "/projects/ATL/permissions/everyone-else", json={"permissions": permissions}
        )
        assert response.status_code == 200, response.text
    return await room.run_by_the_member("Aditi's sync")

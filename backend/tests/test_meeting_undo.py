"""Undo and Put back: each row of the spec's table, its refusal, and what is counted.

AC27 and AC28. A refusal is asserted three ways every time: it names who and what,
the board is as it was, and the change still stands.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select, update

from app.core.clock import now
from app.models import Activity, ActivityArchive
from app.models.task import ChecklistState, TaskChecklistItem
from app.services import retention
from app.services.commands.meetings import Part
from app.services.commands.tasks import ChecklistItemUpdate
from app.services.tasks import acts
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


async def _said(room: Room, ref: str, *parts: Part) -> dict[str, Any]:
    """Something said about a card, and the block it became."""
    before = {change["id"] for change in await room.changes()}
    await room.say("Something about it.", await room.change(ref, *parts))
    [made] = [change for change in await room.changes() if change["id"] not in before]
    assert made["status"] == "applied", made["reason"]
    return made


async def _new_card(room: Room, title: str = "Load test") -> dict[str, Any]:
    await room.say("Rahul will.", new_card(title, room.rahul, due_date=f"{YEAR}-12-22"))
    return (await room.changes())[-1]


def _state(task: dict[str, Any]) -> dict[str, Any]:
    """What is on a card, less the clock and the history."""
    return {
        "due_date": task["due_date"],
        "assignee": task["assignee"]["name"],
        "status": task["status"],
        "waiting_on": [person["name"] for person in task["waiting_on"]],
        "checklist": [(item["title"], item["state"]) for item in task["checklist"]],
        "comments": [entry["body"] for entry in task["comments"] if entry["kind"] == "comment"],
    }


async def _refused(room: Room, response: Response, change: dict[str, Any], message: str) -> None:
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["message"] == message
    assert error["reason"] == "changed_since"
    now_shown = next(one for one in await room.changes() if one["id"] == change["id"])
    assert now_shown["status"] == "applied"


class TestEachRow:
    @pytest.mark.parametrize(
        "parts",
        [
            lambda room: [comment("It works.")],
            lambda room: [checklist("Chase finance")],
            lambda room: [due(f"{YEAR}-12-20")],
            lambda room: [assign(room.rahul)],
            lambda room: [blocked("No reply.", [room.aditi])],
            lambda room: [
                comment("It works."),
                checklist("Chase finance"),
                due(f"{YEAR}-12-20"),
                assign(room.rahul),
                blocked("No reply.", [room.aditi]),
            ],
        ],
        ids=["comment", "checklist", "due date", "assignee", "blocked", "all of them"],
    )
    async def test_undone_and_put_back(
        self, room: Room, parts: Callable[[Room], list[Part]]
    ) -> None:
        ref = await room.card(due_date=f"{YEAR}-12-01")
        untouched = _state(await room.task(ref))
        change = await _said(room, ref, *parts(room))
        changed = _state(await room.task(ref))
        assert changed != untouched

        undone = room.body(await room.undo(change))
        assert (undone["status"], undone["undone_by"]["name"]) == ("undone", "Dhruva N")
        assert _state(await room.task(ref)) == untouched

        back = room.body(await room.put_back(change))
        assert (back["status"], back["undone_by"], back["undone_at"]) == ("applied", None, None)
        assert _state(await room.task(ref)) == changed

        # And again: putting back left everything undoing needs.
        assert (await room.undo(change)).status_code == 200
        assert _state(await room.task(ref)) == untouched

    async def test_unblocking_goes_back_to_why_it_was_blocked_and_on_whom(self, room: Room) -> None:
        ref = await room.card()
        await room.starter.post(
            f"/tasks/{ref}/status",
            json={
                "status": "hold",
                "reason": "Waiting on the auditors",
                "waiting_on": [str(room.aditi)],
            },
        )
        change = await _said(room, ref, unblocked())
        assert (await room.task(ref))["status"] == "active"

        room.body(await room.undo(change))

        task = await room.task(ref)
        assert (task["status"], task["status_reason"]) == ("hold", "Waiting on the auditors")
        assert [person["name"] for person in task["waiting_on"]] == ["Aditi K"]

    async def test_going_back_leaves_out_whoever_has_left(self, room: Room) -> None:
        ref = await room.card()
        await room.starter.post(
            f"/tasks/{ref}/status",
            json={"status": "blocked", "reason": "Rahul", "waiting_on": [str(room.rahul)]},
        )
        change = await _said(room, ref, unblocked())
        await put_members(room.starter, "ATL", [str(room.aditi)])

        room.body(await room.undo(change))

        task = await room.task(ref)
        assert (task["status"], task["waiting_on"]) == ("blocked", [])

    async def test_a_new_card_goes_with_what_was_said_about_it_later(self, room: Room) -> None:
        made = await _new_card(room)
        later = await _said(room, made["task_reference"], due(f"{YEAR}-12-24"))
        alone = await _said(room, made["task_reference"], comment("Not this one."))
        await room.undo(alone)

        room.body(await room.undo(made))

        assert (await room.starter.get(f"/tasks/{made['task_reference']}")).status_code == 404
        shown = {change["id"]: change for change in await room.changes()}
        assert shown[made["id"]]["task_id"] is None
        assert shown[later["id"]]["status"] == "undone"
        assert shown[later["id"]]["undone_with"] == made["id"]
        assert shown[alone["id"]]["undone_with"] is None
        assert (await room.meeting())["change_count"] == 0

        back = room.body(await room.put_back(made))

        # A reference is never used twice, so it is another card, as it was.
        assert back["task_reference"] != made["task_reference"]
        task = await room.task(back["task_reference"])
        assert (task["title"], task["due_date"]) == ("Load test", f"{YEAR}-12-24")
        assert task["comment_count"] == 0
        shown = {change["id"]: change for change in await room.changes()}
        assert shown[later["id"]]["status"] == "applied"
        assert shown[later["id"]]["task_reference"] == back["task_reference"]
        # The one undone by hand stays undone, and can still be put back, here.
        assert shown[alone["id"]]["status"] == "undone"
        room.body(await room.put_back(alone))
        assert (await room.task(back["task_reference"]))["comment_count"] == 1

    async def test_what_followed_a_card_that_is_undone_cannot_go_back_without_it(
        self, room: Room
    ) -> None:
        made = await _new_card(room)
        later = await _said(room, made["task_reference"], comment("It works."))
        await room.undo(made)

        response = await room.put_back(later)

        assert response.status_code == 409
        assert response.json()["error"]["reason"] == "card_gone"
        assert response.json()["error"]["message"] == ("Its card is undone. Put that back first.")

    async def test_the_change_and_its_undo_are_both_in_the_history(self, room: Room) -> None:
        ref = await room.card()
        change = await _said(room, ref, comment("It works."))

        room.body(await room.undo(change))

        said = [entry["summary"] for entry in await room.history(ref)]
        assert said[:2] == [
            "Deleted the comment “From the meeting 'Platform sync': It works.” "
            "in the meeting 'Platform sync'.",
            "Commented: “From the meeting 'Platform sync': It works.”, "
            "in the meeting 'Platform sync'.",
        ]


class TestRefusals:
    async def test_a_due_date_somebody_has_set_since(self, room: Room) -> None:
        ref = await room.card()
        change = await _said(room, ref, due(f"{YEAR}-12-20"))
        await room.member.patch(f"/tasks/{ref}", json={"due_date": f"{YEAR}-01-05"})

        response = await room.undo(change)

        await _refused(
            room, response, change, "Not undone. Aditi K set the due date to 5 Jan since."
        )
        assert (await room.task(ref))["due_date"] == f"{YEAR}-01-05"

    async def test_the_year_is_said_when_it_is_another(self, room: Room) -> None:
        ref = await room.card()
        change = await _said(room, ref, due(f"{YEAR}-12-20"))
        await room.member.patch(f"/tasks/{ref}", json={"due_date": f"{YEAR + 1}-01-05"})

        await _refused(
            room,
            await room.undo(change),
            change,
            f"Not undone. Aditi K set the due date to 5 Jan {YEAR + 1} since.",
        )

    @pytest.mark.parametrize(
        ("part", "since", "message"),
        [
            (
                lambda room: due(f"{YEAR}-12-20"),
                lambda room, ref: room.member.patch(f"/tasks/{ref}", json={"due_date": None}),
                "Aditi K took the due date off",
            ),
            (
                lambda room: assign(room.rahul),
                lambda room, ref: room.member.patch(
                    f"/tasks/{ref}", json={"assignee_id": str(room.aditi)}
                ),
                "Aditi K gave the card to Aditi K",
            ),
            (
                lambda room: blocked("No reply."),
                lambda room, ref: room.member.post(
                    f"/tasks/{ref}/status", json={"status": "active"}
                ),
                "Aditi K changed the status to active",
            ),
            (
                lambda room: blocked("No reply."),
                lambda room, ref: room.member.post(
                    f"/tasks/{ref}/status", json={"status": "blocked", "reason": "Another."}
                ),
                "Aditi K changed why it is blocked",
            ),
            (
                lambda room: blocked("No reply."),
                lambda room, ref: room.member.post(
                    f"/tasks/{ref}/status",
                    json={
                        "status": "blocked",
                        "reason": "No reply.",
                        "waiting_on": [str(room.rahul)],
                    },
                ),
                "Aditi K changed why it is blocked",
            ),
        ],
        ids=["date taken off", "assignee", "status", "reason", "people waited on"],
    )
    async def test_a_value_that_is_not_the_one_it_set(
        self,
        room: Room,
        part: Callable[[Room], Part],
        since: Callable[[Room, str], Awaitable[Response]],
        message: str,
    ) -> None:
        ref = await room.card()
        # With a comment beside it, which could be undone: all of it or none of it.
        change = await _said(room, ref, part(room), comment("It works."))
        assert (await since(room, ref)).status_code == 200
        board = _state(await room.task(ref))

        await _refused(room, await room.undo(change), change, f"Not undone. {message} since.")

        assert _state(await room.task(ref)) == board

    @pytest.mark.parametrize(
        ("body", "did"),
        [
            ({"state": "done"}, "ticked off 'Chase finance'"),
            ({"state": "cancelled"}, "cancelled 'Chase finance'"),
            ({"title": "Chase legal"}, "renamed 'Chase finance'"),
        ],
    )
    async def test_a_checklist_item_somebody_has_got_to(
        self, room: Room, body: dict[str, str], did: str
    ) -> None:
        ref = await room.card()
        change = await _said(room, ref, checklist("Chase finance"))
        [item] = (await room.task(ref))["checklist"]
        await room.member.patch(f"/checklist/{item['id']}", json=body)

        await _refused(room, await room.undo(change), change, f"Not undone. Aditi K {did} since.")
        assert len((await room.task(ref))["checklist"]) == 1

    @pytest.mark.parametrize("on_a_new_card", [False, True])
    async def test_a_box_being_ticked_as_undo_is_pressed(
        self, room: Room, on_a_new_card: bool
    ) -> None:
        """Undo waits to see how the tick comes out. Reading past it would delete the
        box with the tick in it."""
        made = await _new_card(room) if on_a_new_card else None
        ref = made["task_reference"] if made else await room.card()
        box = await _said(room, ref, checklist("Chase finance"))
        change = made or box

        async with room.database.session() as session:
            item = await session.scalar(select(TaskChecklistItem))
            assert item is not None
            await acts.update_checklist_item(
                session,
                await acting_as(room.started_by)(session),
                item,
                ChecklistItemUpdate(state=ChecklistState.DONE),
            )
            undone = asyncio.create_task(room.undo(change))
            waited, _ = await asyncio.wait({undone}, timeout=0.5)
            assert waited == set()

        did = f"changed {ref}" if on_a_new_card else "ticked off 'Chase finance'"
        await _refused(room, await undone, change, f"Not undone. Dhruva N {did} since.")
        assert (await room.task(ref))["checklist"][0]["state"] == "done"

    async def test_an_assignee_whose_predecessor_has_left(self, room: Room) -> None:
        """There is nobody to give it back to, so none of the block goes back."""
        ref = await room.card(assignee_id=str(room.aditi))
        change = await _said(room, ref, assign(room.rahul), comment("Rahul has it."))
        await put_members(room.starter, "ATL", [str(room.rahul)])
        board = _state(await room.task(ref))

        response = await room.undo(change)

        assert response.status_code == 409, response.text
        error = response.json()["error"]
        assert error["message"] == "Not undone. Aditi K is no longer on this project."
        assert error["reason"] == "assignee_gone"
        assert _state(await room.task(ref)) == board
        assert (await room.changes())[0]["status"] == "applied"

    async def test_a_value_changed_and_changed_back_is_still_the_one_it_set(
        self, room: Room
    ) -> None:
        ref = await room.card()
        change = await _said(room, ref, due(f"{YEAR}-12-20"))
        for day in (f"{YEAR}-12-24", f"{YEAR}-12-20"):
            await room.member.patch(f"/tasks/{ref}", json={"due_date": day})

        assert (await room.undo(change)).status_code == 200
        assert (await room.task(ref))["due_date"] is None

    @pytest.mark.parametrize(
        ("touch", "did"),
        [
            (
                lambda client, ref: client.post(f"/tasks/{ref}/comments", json={"body": "Hm."}),
                "commented on",
            ),
            (
                lambda client, ref: client.patch(f"/tasks/{ref}", json={"title": "Other"}),
                "changed",
            ),
            (
                lambda client, ref: client.post(
                    f"/tasks/{ref}/subtasks",
                    json={"title": "Half", "description": "Of it.", "type": "chore"},
                ),
                "split",
            ),
        ],
        ids=["comment", "edit", "sub-task"],
    )
    async def test_a_new_card_somebody_outside_the_meeting_has_touched(
        self,
        room: Room,
        touch: Callable[[AsyncClient, str], Awaitable[Response]],
        did: str,
    ) -> None:
        made = await _new_card(room)
        ref = made["task_reference"]
        assert (await touch(room.member, ref)).status_code in (200, 201)

        await _refused(room, await room.undo(made), made, f"Not undone. Aditi K {did} {ref} since.")
        assert (await room.starter.get(f"/tasks/{ref}")).status_code == 200

    async def test_even_the_starter_counts_when_it_was_by_hand(self, room: Room) -> None:
        made = await _new_card(room)
        await room.starter.patch(f"/tasks/{made['task_reference']}", json={"title": "Other"})

        assert (await room.undo(made)).status_code == 409

    async def test_a_touch_too_old_for_the_trail_still_counts(self, room: Room) -> None:
        """The trail is archived after a year, and what it showed is still true."""
        made = await _new_card(room)
        await room.member.patch(f"/tasks/{made['task_reference']}", json={"title": "Other"})
        async with room.database.session() as session:
            await session.execute(update(Activity).values(occurred_at=now() - timedelta(days=500)))
        await retention.archive_activity(room.database, now() - timedelta(days=365))
        async with room.database.session() as session:
            assert (await session.scalars(select(ActivityArchive))).first() is not None

        ref = made["task_reference"]
        await _refused(
            room, await room.undo(made), made, f"Not undone. Somebody changed {ref} since."
        )


class TestPuttingBackAfterSomebodyLeft:
    """Rahul has left the project by the time the change is put back."""

    async def _left(self, room: Room) -> None:
        await put_members(room.starter, "ATL", [str(room.aditi)])

    async def _not_put_back(self, room: Room, change: dict[str, Any]) -> None:
        before = await room.changes()
        response = await room.put_back(change)

        assert response.status_code == 409, response.text
        error = response.json()["error"]
        assert error["message"] == "Not put back. Rahul is no longer on this project."
        assert error["reason"] == "assignee_gone"
        assert await room.changes() == before

    async def test_a_card_cannot_be_given_to_them(self, room: Room) -> None:
        ref = await room.card()
        change = await _said(room, ref, comment("Rahul has it."), assign(room.rahul))
        await room.undo(change)
        await self._left(room)
        board = _state(await room.task(ref))

        await self._not_put_back(room, change)

        assert _state(await room.task(ref)) == board

    async def test_nor_made_for_them(self, room: Room) -> None:
        made = await _new_card(room)
        await room.undo(made)
        await self._left(room)

        await self._not_put_back(room, made)

        assert (await room.starter.get("/projects/ATL/tasks")).json()["columns"][0]["total"] == 0

    async def test_nor_made_and_then_given_to_them(self, room: Room) -> None:
        """What was struck through with a card is looked at before the card is made."""
        await room.say("Aditi will.", new_card("Load test", room.aditi))
        [made] = await room.changes()
        await _said(room, made["task_reference"], assign(room.rahul))
        await room.undo(made)
        await self._left(room)

        await self._not_put_back(room, made)

        assert (await room.starter.get("/projects/ATL/tasks")).json()["columns"][0]["total"] == 0

    async def test_a_card_can_wait_on_everybody_else(self, room: Room) -> None:
        ref = await room.card()
        change = await _said(room, ref, blocked("No reply.", [room.aditi, room.rahul]))
        await room.undo(change)
        await self._left(room)

        back = room.body(await room.put_back(change))

        assert back["parts"][0]["waiting_on"] == ["Aditi K"]
        task = await room.task(ref)
        assert (task["status"], [person["name"] for person in task["waiting_on"]]) == (
            "blocked",
            ["Aditi K"],
        )
        assert (await room.undo(change)).status_code == 200


class TestTheOrderInOneMeeting:
    async def test_the_later_change_to_the_same_thing_is_undone_first(self, room: Room) -> None:
        ref = await room.card(due_date=f"{YEAR}-12-01")
        first = await _said(room, ref, due(f"{YEAR}-12-05"))
        second = await _said(room, ref, due(f"{YEAR}-12-09"))

        response = await room.undo(first)

        assert response.status_code == 409
        error = response.json()["error"]
        assert error["reason"] == "later_change_first"
        assert error["details"]["later_change_id"] == second["id"]
        assert (await room.task(ref))["due_date"] == f"{YEAR}-12-09"

        for change in (second, first):
            assert (await room.undo(change)).status_code == 200
        assert (await room.task(ref))["due_date"] == f"{YEAR}-12-01"

    async def test_later_is_when_it_was_applied_and_not_when_it_was_said(self, room: Room) -> None:
        ref = await room.card(due_date=f"{YEAR}-12-01")
        first = await _said(room, ref, due(f"{YEAR}-12-05"))
        second = await _said(room, ref, due(f"{YEAR}-12-09"))
        await room.undo(second)
        await room.undo(first)
        await room.put_back(second)
        await room.put_back(first)

        assert (await room.task(ref))["due_date"] == f"{YEAR}-12-05"
        assert (await room.undo(second)).status_code == 409
        assert (await room.undo(first)).status_code == 200
        assert (await room.task(ref))["due_date"] == f"{YEAR}-12-09"

    async def test_changes_to_different_things_do_not_wait_for_each_other(self, room: Room) -> None:
        ref = await room.card()
        first = await _said(room, ref, due(f"{YEAR}-12-05"))
        await _said(room, ref, assign(room.rahul), comment("It works."))

        assert (await room.undo(first)).status_code == 200


class TestWhatHasGone:
    async def test_a_comment_or_a_box_already_removed_is_simply_undone(self, room: Room) -> None:
        ref = await room.card()
        change = await _said(room, ref, comment("It works."), checklist("Chase finance"))
        task = await room.task(ref)
        await room.starter.delete(f"/comments/{task['comments'][0]['id']}")
        await room.starter.delete(f"/checklist/{task['checklist'][0]['id']}")
        before = len(await room.history(ref))

        assert room.body(await room.undo(change))["status"] == "undone"
        assert len(await room.history(ref)) == before

    async def test_a_deleted_card_is_simply_undone_and_cannot_be_put_back(self, room: Room) -> None:
        ref = await room.card()
        change = await _said(room, ref, due(f"{YEAR}-12-20"))
        await room.member.delete(f"/tasks/{ref}")

        [shown] = await room.changes()
        assert (shown["task_id"], shown["task_reference"]) == (None, ref)
        assert room.body(await room.undo(change))["status"] == "undone"

        response = await room.put_back(change)
        assert response.status_code == 409
        assert response.json()["error"]["reason"] == "card_gone"
        assert response.json()["error"]["message"] == (
            f"Not put back. Aditi K deleted {ref} since."
        )

    async def test_a_new_card_deleted_by_hand_can_still_be_put_back(self, room: Room) -> None:
        made = await _new_card(room)
        await room.member.delete(f"/tasks/{made['task_reference']}")

        assert (await room.undo(made)).status_code == 200
        back = room.body(await room.put_back(made))

        assert (await room.task(back["task_reference"]))["title"] == "Load test"


class TestWhoMay:
    async def test_anybody_whose_role_allows_the_change_may_undo_it(self, room: Room) -> None:
        ref = await room.card()
        change = await _said(room, ref, due(f"{YEAR}-12-20"))

        undone = room.body(await room.undo(change, by=room.member))

        assert undone["undone_by"]["name"] == "Aditi K"
        entry = (await room.history(ref))[0]
        assert (entry["actor_label"], entry["summary"]) == (
            "Aditi K",
            "Changed the due date in the meeting 'Platform sync'.",
        )

    async def test_a_role_that_may_not_is_told_so_and_nothing_moves(self, room: Room) -> None:
        """AC32, on Undo and on Put back."""
        ref = await room.card()
        change = await _said(room, ref, due(f"{YEAR}-12-20"))
        await room.starter.put(
            "/projects/ATL/permissions/everyone-else", json={"permissions": ["comments"]}
        )

        refused = await room.undo(change, by=room.member)
        assert (refused.status_code, refused.json()["error"]["reason"]) == (403, "role_forbids")
        assert (await room.task(ref))["due_date"] == f"{YEAR}-12-20"

        await room.undo(change)
        assert (await room.put_back(change, by=room.member)).status_code == 403
        assert (await room.task(ref))["due_date"] is None

    async def test_somebody_elses_comment_is_its_authors_or_an_admins(self, room: Room) -> None:
        ref = await room.card()
        change = await _said(room, ref, comment("It works."))

        refused = await room.undo(change, by=room.member)

        assert refused.status_code == 403
        assert "delete a comment somebody else wrote" in refused.json()["error"]["message"]
        assert (await room.task(ref))["comment_count"] == 1

    async def test_there_is_nothing_to_undo_in_what_was_refused(self, room: Room) -> None:
        ref = await room.card()
        said = await room.change(ref, comment("It works."))
        await room.starter.delete(f"/tasks/{ref}")
        await room.say("It works.", said)
        [change] = await room.changes()
        assert change["status"] == "not_changed"

        assert (await room.undo(change)).status_code == 409
        assert (await room.put_back(change)).status_code == 409


class TestAtTheSameMoment:
    async def test_two_people_press_undo(self, room: Room) -> None:
        ref = await room.card(due_date=f"{YEAR}-12-01")
        change = await _said(room, ref, due(f"{YEAR}-12-20"))
        before = len(await room.history(ref))

        answers = await asyncio.gather(
            room.undo(change), room.undo(change, by=room.member), room.undo(change)
        )

        assert [answer.status_code for answer in answers] == [200] * 3
        assert len({answer.json()["undone_by"]["name"] for answer in answers}) == 1
        assert len(await room.history(ref)) == before + 1

    async def test_two_people_put_back_a_new_card(self, room: Room) -> None:
        made = await _new_card(room)
        await room.undo(made)

        answers = await asyncio.gather(room.put_back(made), room.put_back(made, by=room.member))

        assert [answer.status_code for answer in answers] == [200] * 2
        assert len({answer.json()["task_reference"] for answer in answers}) == 1
        board = (await room.starter.get("/projects/ATL/tasks")).json()
        assert board["columns"][0]["total"] == 1

    async def test_an_undo_and_an_edit_of_the_same_card(self, room: Room) -> None:
        """Whichever is first, the edit is never lost and the two never deadlock."""
        ref = await room.card()
        change = await _said(room, ref, due(f"{YEAR}-12-20"))

        undone, edited = await asyncio.gather(
            room.undo(change),
            room.member.patch(f"/tasks/{ref}", json={"due_date": f"{YEAR}-12-24"}),
        )

        assert edited.status_code == 200, edited.text
        assert undone.status_code in (200, 409), undone.text
        assert (await room.task(ref))["due_date"] == f"{YEAR}-12-24"

    async def test_new_cards_undos_and_pauses_all_at_once(self, room: Room) -> None:
        """The order the locks are taken in, tried from every side."""
        made = [await _new_card(room, f"Card {number}") for number in range(3)]

        answers = await asyncio.gather(
            *(room.undo(change) for change in made),
            room.say("Rahul will.", new_card("One more", room.rahul)),
            room.say("And Aditi.", new_card("And another", room.aditi)),
            room.card("By hand"),
            room.starter.patch("/projects/ATL", json={"name": "Atlas II"}),
            room.starter.post(f"/meetings/{room.meeting_id}/pause"),
        )

        assert [answer.status_code for answer in answers[:3]] == [200] * 3
        assert (await room.meeting())["phase"] == "paused"


class TestTheRecap:
    async def test_it_counts_what_stands_and_follows_every_press(self, room: Room) -> None:
        """AC28."""
        one, two = await room.card("One"), await room.card("Two")
        first = await _said(room, one, comment("It works."), due(f"{YEAR}-12-20"))
        await _said(room, two, checklist("Chase finance"))
        made = await _new_card(room)
        await _said(room, made["task_reference"], comment("With the new ingress."))
        await room.starter.post(f"/meetings/{room.meeting_id}/end")

        async def counted() -> tuple[int, int]:
            meeting = await room.meeting()
            return meeting["change_count"], meeting["card_count"]

        assert await counted() == (5, 3)
        await room.undo(made)
        assert await counted() == (3, 2)
        await room.undo(first)
        assert await counted() == (1, 1)
        await room.put_back(made)
        assert await counted() == (3, 2)
        await room.put_back(first)
        assert await counted() == (5, 3)

        [listed] = (await room.member.get("/projects/ATL/meetings")).json()["items"]
        assert (listed["change_count"], listed["card_count"]) == (5, 3)

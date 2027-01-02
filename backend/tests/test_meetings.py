"""Meetings: starting one, stopping it, who may, and what everybody else sees.

What a meeting does to the board is in ``test_meeting_hearing``,
``test_meeting_undo`` and ``test_meeting_questions``.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.config import Settings
from app.core.clock import now
from app.db import Database
from app.main import create_app
from app.models import Activity, Meeting, MeetingChange, MeetingLine, PauseReason, Person
from app.services import activity
from app.services.commands.meetings import OwnerQuestion
from app.services.meetings import meetings
from tests.conftest import INVITEE_PASSWORD, bootstrap_sign_in, client_on, open_account, put_members
from tests.meetings import PretendVoice, Room, comment, new_card
from tests.test_realtime import cookie_of
from tests.ws import RECEIVE_TIMEOUT, WebSocketSession, connect

SECOND = 1000


async def _rewind(database: Database, meeting_id: UUID, by: timedelta) -> None:
    """Have a live meeting be one that has been listened to for this long."""
    async with database.session() as session:
        await session.execute(
            update(Meeting)
            .where(Meeting.id == meeting_id)
            .values(
                listening_since=Meeting.listening_since - by, started_at=Meeting.started_at - by
            )
        )


async def _outsider(admin: AsyncClient, client: AsyncClient) -> AsyncClient:
    """Somebody with an account, on none of these projects."""
    _, invitation = await open_account(
        admin,
        {"name": "Meera", "kind": "team", "title": "Designer", "responsibilities": "Screens."},
        "meera@cylist.dev",
    )
    joined = await client.post(
        "/auth/accept-invite", json={"token": invitation, "password": INVITEE_PASSWORD}
    )
    assert joined.status_code == 200, joined.text
    return client


class TestStarting:
    async def test_a_meeting_is_live_as_soon_as_it_exists(self, room: Room) -> None:
        meeting = await room.meeting()

        assert meeting["phase"] == "live"
        assert meeting["title"] == "Platform sync"
        assert meeting["started_by"]["name"] == "Dhruva N"
        assert [person["name"] for person in meeting["people"]] == ["Aditi K", "Dhruva N"]
        assert (meeting["change_count"], meeting["card_count"]) == (0, 0)
        assert meeting["pause_reason"] is None

    async def test_it_comes_with_a_way_to_connect(
        self, signed_in: AsyncClient, voice: PretendVoice
    ) -> None:
        await signed_in.post("/projects", json={"key": "ATL", "name": "Atlas"})

        response = await signed_in.post(
            "/projects/ATL/meetings", json={"title": " Sync ", "timezone": "asia/kolkata"}
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["voice"] == {
            "voice_session_id": str(voice.opened[0]),
            "connection": {"token": "short-lived"},
        }
        assert (body["meeting"]["title"], body["meeting"]["timezone"]) == ("Sync", "Asia/Kolkata")

    async def test_with_voice_off_nothing_starts_and_nothing_is_left_behind(
        self, signed_in: AsyncClient
    ) -> None:
        """The deployment as it is without keys: no fake voice here."""
        await signed_in.post("/projects", json={"key": "ATL", "name": "Atlas"})

        response = await signed_in.post("/projects/ATL/meetings", json={"title": "Sync"})

        assert response.status_code == 503, response.text
        assert response.json()["error"]["reason"] == "voice_off"
        listed = await signed_in.get("/projects/ATL/meetings")
        assert listed.json()["items"] == []

    async def test_somebody_not_on_the_project_cannot_be_here(
        self, signed_in: AsyncClient, voice: PretendVoice
    ) -> None:
        await signed_in.post("/projects", json={"key": "ATL", "name": "Atlas"})

        response = await signed_in.post(
            "/projects/ATL/meetings", json={"title": "Sync", "people": [str(uuid4())]}
        )

        assert response.status_code == 422
        assert voice.opened == []

    @pytest.mark.parametrize(
        "body", [{}, {"title": "  "}, {"title": "x" * 201}, {"title": "S", "timezone": "Mars"}]
    )
    async def test_a_body_that_makes_no_sense(
        self, signed_in: AsyncClient, voice: PretendVoice, body: dict[str, Any]
    ) -> None:
        await signed_in.post("/projects", json={"key": "ATL", "name": "Atlas"})

        assert (await signed_in.post("/projects/ATL/meetings", json=body)).status_code == 422
        assert voice.opened == []

    async def test_a_second_one_is_refused_by_the_name_of_the_first(self, room: Room) -> None:
        response = await room.starter.post("/projects/ATL/meetings", json={"title": "Another"})

        assert response.status_code == 409
        error = response.json()["error"]
        assert error["reason"] == "meeting_live"
        assert error["message"] == "'Platform sync' is still listening. Pause or end it first."
        assert error["details"]["meeting_id"] == str(room.meeting_id)

    async def test_two_starts_at_once_make_one_meeting(
        self, signed_in: AsyncClient, voice: PretendVoice
    ) -> None:
        await signed_in.post("/projects", json={"key": "ATL", "name": "Atlas"})
        both = asyncio.Barrier(2)
        voice.meanwhile = both.wait

        answers = await asyncio.gather(
            *(signed_in.post("/projects/ATL/meetings", json={"title": "Sync"}) for _ in range(2))
        )

        assert sorted(answer.status_code for answer in answers) == [201, 409]
        loser = next(answer for answer in answers if answer.status_code == 409)
        assert loser.json()["error"]["reason"] == "meeting_live"
        assert len((await signed_in.get("/projects/ATL/meetings")).json()["items"]) == 1
        # And the voice session the loser had opened is not left listening.
        won = next(answer for answer in answers if answer.status_code == 201).json()
        assert voice.closed == [
            opened for opened in voice.opened if str(opened) != won["voice"]["voice_session_id"]
        ]

    async def test_the_bootstrap_session_is_nobody_and_is_refused(
        self, client: AsyncClient, voice: PretendVoice
    ) -> None:
        await bootstrap_sign_in(client)
        await client.post("/projects", json={"key": "ATL", "name": "Atlas"})

        response = await client.post("/projects/ATL/meetings", json={"title": "Sync"})

        assert response.status_code == 403, response.text
        assert voice.opened == []

    async def test_a_token_that_may_only_read_cannot_start_one(
        self, signed_in: AsyncClient, other_client: AsyncClient, voice: PretendVoice
    ) -> None:
        await signed_in.post("/projects", json={"key": "ATL", "name": "Atlas"})
        token = (
            await signed_in.post("/tokens", json={"name": "reader", "scopes": ["read"]})
        ).json()["token"]

        response = await other_client.post(
            "/projects/ATL/meetings",
            json={"title": "Sync"},
            headers={"Authorization": f"Bearer {token}"},
        )

        assert response.status_code == 403


class TestPausingAndResuming:
    async def test_the_clock_counts_only_listening(self, room: Room) -> None:
        await _rewind(room.database, room.meeting_id, timedelta(seconds=125))

        paused = room.body(await room.starter.post(f"/meetings/{room.meeting_id}/pause"))

        assert (paused["phase"], paused["pause_reason"]) == ("paused", "pressed")
        assert 125 * SECOND <= paused["listened_ms"] < 135 * SECOND
        assert (await room.meeting())["listened_ms"] == paused["listened_ms"]
        assert room.voice.closed == [room.voice.opened[0]]

        resumed = room.body(await room.starter.post(f"/meetings/{room.meeting_id}/resume"))

        assert resumed["meeting"]["phase"] == "live"
        assert resumed["meeting"]["listened_ms"] >= paused["listened_ms"]
        assert resumed["voice"]["voice_session_id"] == str(room.voice.opened[1])

    async def test_a_line_is_placed_on_the_clock_and_not_the_wall(self, room: Room) -> None:
        await _rewind(room.database, room.meeting_id, timedelta(seconds=60))
        await room.starter.post(f"/meetings/{room.meeting_id}/pause")
        async with room.database.session() as session:
            # Paused for an hour, which the meeting does not count.
            await session.execute(
                update(Meeting)
                .where(Meeting.id == room.meeting_id)
                .values(
                    paused_at=Meeting.paused_at - timedelta(hours=1),
                    stopped_at=Meeting.stopped_at - timedelta(hours=1),
                )
            )
        await room.starter.post(f"/meetings/{room.meeting_id}/resume")

        await room.say("Where were we?")

        [line] = await room.lines()
        assert 60 * SECOND <= line["heard_ms"] < 70 * SECOND

    async def test_pausing_twice_changes_nothing(self, room: Room) -> None:
        first = room.body(await room.starter.post(f"/meetings/{room.meeting_id}/pause"))
        second = room.body(await room.starter.post(f"/meetings/{room.meeting_id}/pause"))

        assert first == second
        assert len(room.voice.closed) == 1

    async def test_resuming_a_live_or_ended_one_is_refused(self, room: Room) -> None:
        live = await room.starter.post(f"/meetings/{room.meeting_id}/resume")
        await room.starter.post(f"/meetings/{room.meeting_id}/end")
        ended = await room.starter.post(f"/meetings/{room.meeting_id}/resume")

        assert (live.status_code, live.json()["error"]["reason"]) == (409, "meeting_live")
        assert (ended.status_code, ended.json()["error"]["reason"]) == (409, "meeting_ended")

    async def test_a_meeting_ended_while_voice_was_connecting_stays_ended(self, room: Room) -> None:
        await room.starter.post(f"/meetings/{room.meeting_id}/pause")

        async def an_admin_ends_it() -> None:
            await room.starter.post(f"/meetings/{room.meeting_id}/end")

        room.voice.meanwhile = an_admin_ends_it
        response = await room.starter.post(f"/meetings/{room.meeting_id}/resume")

        assert response.json()["error"]["reason"] == "meeting_ended"
        assert (await room.meeting())["phase"] == "ended"
        assert room.voice.closed[-1] == room.voice.opened[-1]

    async def test_a_paused_one_makes_way_for_another(self, room: Room) -> None:
        await room.starter.post(f"/meetings/{room.meeting_id}/pause")

        other = await room.starter.post("/projects/ATL/meetings", json={"title": "Retro"})
        back = await room.starter.post(f"/meetings/{room.meeting_id}/resume")

        assert other.status_code == 201
        assert back.status_code == 409
        assert "'Retro' is still listening" in back.json()["error"]["message"]

    @pytest.mark.parametrize("reason", [PauseReason.CONNECTION_LOST, PauseReason.TIME_LIMIT])
    async def test_a_voice_session_that_ends_pauses_its_meeting(
        self, room: Room, reason: PauseReason
    ) -> None:
        await room.say("Before the line dropped.")

        async with room.database.session() as session:
            await meetings.voice_ended(session, room.voice.opened[0], reason)

        meeting = await room.meeting()
        assert (meeting["phase"], meeting["pause_reason"]) == ("paused", reason.value)
        assert len(await room.lines()) == 1

    async def test_an_old_voice_session_ending_late_does_not_pause_the_new_one(
        self, room: Room
    ) -> None:
        await room.starter.post(f"/meetings/{room.meeting_id}/pause")
        await room.starter.post(f"/meetings/{room.meeting_id}/resume")

        async with room.database.session() as session:
            await meetings.voice_ended(session, room.voice.opened[0], PauseReason.CONNECTION_LOST)

        assert (await room.meeting())["phase"] == "live"


class TestEnding:
    async def test_ending_a_live_one_closes_the_voice_session(self, room: Room) -> None:
        ended = room.body(await room.starter.post(f"/meetings/{room.meeting_id}/end"))

        assert (ended["phase"], ended["pause_reason"]) == ("ended", None)
        assert ended["ended_at"] is not None
        assert room.voice.closed == room.voice.opened
        assert room.body(await room.starter.post(f"/meetings/{room.meeting_id}/end")) == ended

    async def test_one_paused_for_twelve_hours_ends_itself(self, room: Room) -> None:
        await room.starter.post(f"/meetings/{room.meeting_id}/pause")

        early = await meetings.end_forgotten(room.database, at=now() + timedelta(hours=11))
        late = await meetings.end_forgotten(
            room.database, at=now() + timedelta(hours=12, minutes=1)
        )

        assert (early, late) == (0, 1)
        assert (await room.meeting())["phase"] == "ended"
        feed = room.items(await room.starter.get("/activity?project=ATL"))
        assert feed[0]["verb"] == "meeting.ended"
        assert feed[0]["actor_label"] == "Dhruva N"

    async def test_a_live_one_is_never_forgotten(self, room: Room) -> None:
        assert await meetings.end_forgotten(room.database, at=now() + timedelta(days=9)) == 0

    async def test_one_that_cannot_be_ended_does_not_keep_the_rest(
        self, room: Room, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        hers = await room.run_by_the_member("Aditi's sync")
        for meeting in (room, hers):
            await meeting.starter.post(f"/meetings/{meeting.meeting_id}/pause")
        real = meetings._end

        async def stuck(
            session: AsyncSession, principal: Principal, meeting: Meeting, *, forgotten: bool
        ) -> None:
            if meeting.id == room.meeting_id:
                raise RuntimeError("no")
            await real(session, principal, meeting, forgotten=forgotten)

        monkeypatch.setattr(meetings, "_end", stuck)
        ended = await meetings.end_forgotten(room.database, at=now() + timedelta(hours=13))

        assert ended == 1
        assert (await hers.meeting())["phase"] == "ended"
        assert (await room.meeting())["phase"] == "paused"


class TestLeftListening:
    """A process that dies says nothing, and its meeting would be live for good."""

    async def test_one_past_the_hour_is_paused_with_an_hour_on_its_clock(self, room: Room) -> None:
        await _rewind(room.database, room.meeting_id, timedelta(days=26))

        assert await meetings.pause_overdue(room.database) == 1

        meeting = await room.meeting()
        assert (meeting["phase"], meeting["pause_reason"]) == ("paused", "time_limit")
        assert meeting["listened_ms"] == 3600 * SECOND
        assert await meetings.pause_overdue(room.database) == 0

    async def test_one_that_is_only_just_past_it_is_left_to_the_voice_service(
        self, room: Room
    ) -> None:
        await _rewind(room.database, room.meeting_id, timedelta(minutes=62))

        assert await meetings.pause_overdue(room.database) == 0
        assert (await room.meeting())["phase"] == "live"

    async def test_one_resumed_since_it_was_noticed_is_let_be(
        self, room: Room, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await _rewind(room.database, room.meeting_id, timedelta(hours=2))
        real = meetings.lock

        async def after_a_resume(session: AsyncSession, meeting_id: UUID) -> Meeting:
            monkeypatch.setattr(meetings, "lock", real)
            await room.starter.post(f"/meetings/{meeting_id}/pause")
            await room.starter.post(f"/meetings/{meeting_id}/resume")
            return await real(session, meeting_id)

        monkeypatch.setattr(meetings, "lock", after_a_resume)

        assert await meetings.pause_overdue(room.database) == 0
        assert (await room.meeting())["phase"] == "live"

    @pytest.mark.parametrize("act", ["pause", "end"])
    async def test_it_can_still_be_stopped_by_hand(self, room: Room, act: str) -> None:
        await _rewind(room.database, room.meeting_id, timedelta(days=26))

        stopped = room.body(await room.starter.post(f"/meetings/{room.meeting_id}/{act}"))

        assert stopped["listened_ms"] == 3600 * SECOND


async def test_a_running_app_sees_to_both(room: Room, settings: Settings) -> None:
    """The one left live, and the one paused and walked away from."""
    hers = await room.run_by_the_member("Aditi's sync")
    await hers.starter.post(f"/meetings/{hers.meeting_id}/pause")
    await _rewind(room.database, room.meeting_id, timedelta(hours=2))
    async with room.database.session() as session:
        await session.execute(
            update(Meeting)
            .where(Meeting.id == hers.meeting_id)
            .values(paused_at=now() - timedelta(hours=13))
        )

    async def phases() -> tuple[str, str]:
        return (await room.meeting())["phase"], (await hers.meeting())["phase"]

    running = create_app(settings.model_copy(update={"agent_reap_every_seconds": 0.2}))
    async with running.router.lifespan_context(running):
        for _ in range(200):
            if await phases() == ("paused", "ended"):
                break
            await asyncio.sleep(0.05)

    assert await phases() == ("paused", "ended")


class TestTakenOffTheProject:
    async def _removed(self, room: Room) -> Room:
        """Aditi's live meeting, on a project she is not on any more. She is on another."""
        hers = await room.run_by_the_member("Aditi's sync")
        other = await room.starter.post("/projects", json={"key": "OTH", "name": "Other"})
        assert other.status_code == 201, other.text
        await put_members(room.starter, "OTH", [str(room.aditi)])
        await put_members(room.starter, "ATL", [])
        return hers

    async def test_they_can_start_elsewhere_at_once(self, room: Room) -> None:
        hers = await self._removed(room)
        through = room.voice.opened[-1]

        started = await room.member.post("/projects/OTH/meetings", json={"title": "New"})

        assert started.status_code == 201, started.text
        assert room.voice.closed == [through]
        left = room.body(await room.starter.get(f"/meetings/{hers.meeting_id}"))
        assert (left["phase"], left["pause_reason"]) == ("paused", "connection_lost")

    async def test_and_resume_elsewhere(self, room: Room) -> None:
        other = await room.starter.post("/projects", json={"key": "OTH", "name": "Other"})
        assert other.status_code == 201, other.text
        await put_members(room.starter, "OTH", [str(room.aditi)])
        begun = await room.member.post("/projects/OTH/meetings", json={"title": "New"})
        waiting = begun.json()["meeting"]["id"]
        await room.member.post(f"/meetings/{waiting}/pause")
        await room.run_by_the_member("Aditi's sync")
        await put_members(room.starter, "ATL", [])

        assert (await room.member.post(f"/meetings/{waiting}/resume")).status_code == 200

    async def test_nothing_else_is_told_of_it(self, room: Room) -> None:
        await self._removed(room)

        async with room.database.session() as session:
            assert await meetings.live_for(session, room.aditi) is None


class TestWhoMay:
    """The starter pauses and resumes. They or an admin end and delete. The rest watch."""

    async def test_another_member_reads_everything_and_controls_nothing(self, room: Room) -> None:
        await room.say("Hello.")
        path = f"/meetings/{room.meeting_id}"

        for read in (path, f"{path}/lines", f"{path}/changes", f"{path}/questions"):
            assert (await room.member.get(read)).status_code == 200, read
        for act in ("pause", "resume", "end"):
            refused = await room.member.post(f"{path}/{act}")
            assert refused.status_code == 403, act
            assert "Dhruva N" in refused.json()["error"]["message"]
        assert (await room.member.delete(path)).status_code == 403
        assert (await room.meeting())["phase"] == "live"

    async def test_an_admin_may_end_and_delete_but_not_pause_somebody_elses(
        self, room: Room
    ) -> None:
        theirs = (
            await room.member.post("/projects/ATL/meetings", json={"title": "Aditi's"})
        ).json()["meeting"]["id"]

        paused = await room.starter.post(f"/meetings/{theirs}/pause")
        ended = await room.starter.post(f"/meetings/{theirs}/end")
        deleted = await room.starter.delete(f"/meetings/{theirs}")

        assert paused.status_code == 403
        assert paused.json()["error"]["message"] == "Only Aditi K can pause this meeting."
        assert (ended.status_code, deleted.status_code) == (200, 200)


class TestOutsiders:
    async def test_every_route_answers_as_if_it_were_not_there(
        self, room: Room, app: FastAPI
    ) -> None:
        """AC31: on a meeting that exists, what a non-member is told is word for word
        what anybody is told about one that does not."""
        await room.say("Rahul will.", new_card("Load test", room.rahul))
        [change] = await room.changes()
        await room.say("Somebody.", OwnerQuestion(title="Check"))
        [question] = await room.questions()
        nowhere = uuid4()

        def routes(meeting: Any, change: Any, question: Any, project: str) -> list[tuple[Any, ...]]:
            return [
                ("GET", f"/projects/{project}/meetings", None),
                ("POST", f"/projects/{project}/meetings", {"title": "Mine"}),
                ("GET", f"/meetings/{meeting}", None),
                ("DELETE", f"/meetings/{meeting}", None),
                ("POST", f"/meetings/{meeting}/pause", None),
                ("POST", f"/meetings/{meeting}/resume", None),
                ("POST", f"/meetings/{meeting}/end", None),
                ("GET", f"/meetings/{meeting}/lines", None),
                ("GET", f"/meetings/{meeting}/changes", None),
                ("GET", f"/meetings/{meeting}/questions", None),
                ("POST", f"/meeting-changes/{change}/undo", None),
                ("POST", f"/meeting-changes/{change}/put-back", None),
                ("POST", f"/meeting-questions/{question}/answer", {"choice": "leave_out"}),
                ("POST", f"/meeting-questions/{question}/ask-again", None),
            ]

        declared = {
            (method.upper(), path)
            for path, operations in app.openapi()["paths"].items()
            if "/meeting" in path
            for method in operations
        }
        real = routes(room.meeting_id, change["id"], question["id"], "ATL")
        unreal = routes(nowhere, nowhere, nowhere, "NOPE")
        assert len(real) == len(declared), "a meeting route has no fence test"

        async with client_on(app) as browser:
            outsider = await _outsider(room.starter, browser)
            for (method, path, body), (_, elsewhere, _) in zip(real, unreal, strict=True):
                refused = await outsider.request(method, path, json=body)
                missing = await outsider.request(method, elsewhere, json=body)
                assert refused.status_code == 404, (method, path, refused.text)
                assert refused.json()["error"]["message"] == missing.json()["error"][
                    "message"
                ].replace("NOPE", "ATL")

        assert (await room.meeting())["phase"] == "live"

    async def test_nobody_signed_in(self, room: Room, app: FastAPI) -> None:
        async with client_on(app) as stranger:
            assert (await stranger.get(f"/meetings/{room.meeting_id}")).status_code == 401


class TestListing:
    async def test_newest_first_a_page_at_a_time_with_what_came_of_each(self, room: Room) -> None:
        ref = await room.card()
        await room.say("It works.", await room.change(ref, comment("It works.")))
        await room.starter.post(f"/meetings/{room.meeting_id}/end")
        for title in ("Retro", "Planning"):
            started = await room.starter.post("/projects/ATL/meetings", json={"title": title})
            await room.starter.post(f"/meetings/{started.json()['meeting']['id']}/end")

        first = (await room.member.get("/projects/ATL/meetings?limit=2")).json()
        rest = (
            await room.member.get(f"/projects/ATL/meetings?limit=2&after={first['next']}")
        ).json()

        assert [meeting["title"] for meeting in first["items"]] == ["Planning", "Retro"]
        assert [meeting["title"] for meeting in rest["items"]] == ["Platform sync"]
        assert rest["next"] is None
        assert (rest["items"][0]["change_count"], rest["items"][0]["card_count"]) == (1, 1)

    async def test_what_is_said_is_read_on_from_the_last_line(self, room: Room) -> None:
        for words in ("One.", "Two.", "Three."):
            await room.say(words)
        path = f"/meetings/{room.meeting_id}/lines"

        first = (await room.member.get(f"{path}?limit=2")).json()
        rest = (await room.member.get(f"{path}?after={first['next']}")).json()

        assert [line["text"] for line in first["items"] + rest["items"]] == [
            "One.",
            "Two.",
            "Three.",
        ]


class TestDeleting:
    async def test_the_words_and_the_changes_go_and_the_cards_stay(
        self, room: Room, database: Database
    ) -> None:
        """AC35, second half."""
        ref = await room.card()
        await room.say(
            "It works, and Rahul will test it.",
            await room.change(ref, comment("It works.")),
            new_card("Load test", room.rahul),
        )
        made = (await room.changes())[1]["task_reference"]

        response = await room.starter.delete(f"/meetings/{room.meeting_id}")

        assert response.json() == {"ok": True}
        assert room.voice.closed == room.voice.opened
        assert (await room.starter.get(f"/meetings/{room.meeting_id}")).status_code == 404
        async with database.session() as session:
            for model in (Meeting, MeetingLine, MeetingChange):
                assert (await session.scalars(select(model))).all() == []
        assert (await room.task(made))["title"] == "Load test"
        summaries = [entry["summary"] for entry in await room.history(ref)]
        assert summaries[0].endswith(", in the meeting 'Platform sync'.")


class TestTheTrail:
    async def test_starting_ending_and_deleting_are_sentences(self, room: Room) -> None:
        """AC33, for the verbs that are the meeting's own. Pauses are not recorded."""
        await room.starter.post(f"/meetings/{room.meeting_id}/pause")
        await room.starter.post(f"/meetings/{room.meeting_id}/resume")
        await room.starter.post(f"/meetings/{room.meeting_id}/end")
        await room.starter.delete(f"/meetings/{room.meeting_id}")

        async with room.database.session() as session:
            entries = await session.scalars(
                select(Activity)
                .where(Activity.entity_type == "meeting")
                .order_by(Activity.occurred_at)
            )
            said = [(entry.actor_label, activity.describe(entry)) for entry in entries]

        assert said == [
            ("Dhruva N", "Started the meeting “Platform sync”."),
            ("Dhruva N", "Ended the meeting “Platform sync”."),
            ("Dhruva N", "Deleted the meeting “Platform sync”."),
        ]

    async def test_what_was_said_is_in_none_of_it(self, room: Room, owner: Person) -> None:
        """The part of AC34 that is here: no spoken word reaches the trail, except as
        the text of a comment or a card, which is the change itself."""
        phrase = "purple rhinoceros"
        ref = await room.card()
        await room.say(f"My {phrase} is late. It works.", await room.change(ref, comment("Works.")))
        await room.say(f"A {phrase}, again.")
        await room.starter.post(f"/meetings/{room.meeting_id}/end")

        async with room.database.session() as session:
            payloads = (await session.scalars(select(Activity.payload))).all()

        assert payloads
        assert all(phrase not in str(payload) for payload in payloads)


class TestWatching:
    async def test_a_second_member_is_told_of_lines_and_changes_within_a_moment(
        self, room: Room, app: FastAPI
    ) -> None:
        """AC30: the socket the board already has rings for the meeting, and what it
        rings about can be read as soon as it does."""
        ref = await room.card()

        async with connect(
            app, "/api/v1/projects/ATL/board/ws", cookies=cookie_of(room.member)
        ) as socket:
            assert (await socket.receive_json())["type"] == "ready"
            await room.hear("It works.", turn="one")
            nudge = await _until(socket, "meeting.changed")
            assert nudge["meeting_id"] == str(room.meeting_id)
            assert "It works." not in str(nudge)
            lines = await room.member.get(f"/meetings/{room.meeting_id}/lines")
            assert lines.json()["items"][0]["state"] == "checking"

            await room.say("It works.", await room.change(ref, comment("It works.")), turn="one")
            await _until(socket, "meeting.changed")
            changes = await room.member.get(f"/meetings/{room.meeting_id}/changes")
            assert [change["task_reference"] for change in changes.json()["items"]] == [ref]

    async def test_a_board_elsewhere_hears_nothing_of_it(self, room: Room, app: FastAPI) -> None:
        await room.starter.post("/projects", json={"key": "ORB", "name": "Orbit"})

        async with connect(
            app, "/api/v1/projects/ORB/board/ws", cookies=cookie_of(room.starter)
        ) as socket:
            assert (await socket.receive_json())["type"] == "ready"
            await room.say("Nothing to do with Orbit.")
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(socket.receive_json(), RECEIVE_TIMEOUT / 4)


async def _until(socket: WebSocketSession, kind: str) -> dict[str, Any]:
    while True:
        message: dict[str, Any] = await socket.receive_json()
        if message["type"] == kind:
            return message

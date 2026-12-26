"""Meetings heard through real voice sessions: whichever of the two stops first,
the other one knows.

``tests/test_meetings.py`` has meetings with a pretend voice, and
``tests/test_voice_sessions.py`` sessions with no meeting. Here is the join, with
only Voqalize itself answered for.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.config import Settings
from app.core.clock import now
from app.db import Database
from app.models import Meeting
from app.models.api_token import ApiToken
from app.models.voice import VoiceEndReason, VoiceSession
from app.services.voice import sessions
from app.voice.calls import CallOverError, Calls, OpenCall
from tests.conftest import (
    INVITEE_PASSWORD,
    as_new,
    client_on,
    create_app,
    open_account,
    put_members,
)
from tests.voice import FakeVoqalize, refusal, voice_client, with_voice

START = {"title": "Platform sync", "timezone": "Asia/Kolkata"}


@dataclass
class Line:
    """The far end of a call, which only remembers what it was told."""

    said: list[str] = field(default_factory=list)

    def notice(self, code: str) -> None:
        self.said.append(code)

    def hang_up(self) -> None:
        self.said.append("(hung up)")


@dataclass
class Office:
    """Two people on ``ATL``, a deployment with voice, and its worker."""

    database: Database
    voqalize: FakeVoqalize
    admin: AsyncClient
    aditi: AsyncClient
    aditi_id: str
    calls: Calls

    async def start(self, by: AsyncClient | None = None, project: str = "ATL") -> dict[str, Any]:
        response = await (by or self.aditi).post(f"/projects/{project}/meetings", json=START)
        assert response.status_code == 201, response.text
        started: dict[str, Any] = response.json()
        return started

    async def take(self, started: dict[str, Any]) -> tuple[OpenCall, Line]:
        """The worker answers the call the page has made with what it was given."""
        line = Line()
        voice = started["voice"]
        call = await self.calls.take(
            UUID(voice["voice_session_id"]), voice["connection"]["session_id"], line
        )
        assert call is not None
        return call, line

    async def goes(self, call: OpenCall) -> None:
        """The page, or its connection, goes away."""
        self.calls.closed(call)
        await self.calls.finished()

    async def meeting(self, started: dict[str, Any]) -> tuple[str, str | None]:
        response = await self.admin.get(f"/meetings/{started['meeting']['id']}")
        assert response.status_code == 200, response.text
        return response.json()["phase"], response.json()["pause_reason"]

    async def session(self, started: dict[str, Any]) -> VoiceSession:
        async with self.database.session() as session:
            return await session.get_one(VoiceSession, UUID(started["voice"]["voice_session_id"]))

    async def why_over(self, started: dict[str, Any]) -> VoiceEndReason | None:
        return (await self.session(started)).end_reason

    async def forget(self, started: dict[str, Any]) -> None:
        """Nobody has vouched for the session in a while: its worker has died."""
        async with self.database.session() as session:
            await session.execute(
                update(VoiceSession)
                .where(VoiceSession.id == UUID(started["voice"]["voice_session_id"]))
                .values(started_at=now() - timedelta(minutes=5), seen_at=None)
            )


@pytest.fixture
async def office(settings: Settings, database: Database) -> AsyncIterator[Office]:
    voqalize = FakeVoqalize()
    async with voice_client(settings, database, voqalize) as admin:
        for key, name in (("ATL", "Atlas"), ("OTH", "Other")):
            made = await admin.post("/projects", json={"key": key, "name": name})
            assert made.status_code == 201, made.text
        aditi, invitation = await open_account(
            admin,
            {"name": "Aditi K", "kind": "team", "title": "Engineer", "responsibilities": "All."},
            "aditi@cylist.dev",
        )
        for key in ("ATL", "OTH"):
            await put_members(admin, key, [aditi["id"]])
        app = as_new(create_app(with_voice(settings)), with_voice(settings), database)
        app.state.voqalize = voqalize.gateway()
        async with client_on(app) as client:
            joined = await client.post(
                "/auth/accept-invite", json={"token": invitation, "password": INVITEE_PASSWORD}
            )
            assert joined.status_code == 200, joined.text
            yield Office(database, voqalize, admin, client, aditi["id"], Calls(database))


class TestStarting:
    async def test_opens_a_silent_session_for_that_meeting(self, office: Office) -> None:
        response = await office.aditi.post("/projects/ATL/meetings", json=START)

        started = response.json()
        row = await office.session(started)
        assert response.headers["Cache-Control"] == "no-store"
        assert started["voice"]["connection"]["webrtc_request_params"]["endpoint"]
        assert (str(row.meeting_id), str(row.project_id)) == (
            started["meeting"]["id"],
            started["meeting"]["project_id"],
        )
        assert (row.kind.value, row.tz) == ("meeting", "Asia/Kolkata")
        [body] = office.voqalize.bodies
        assert body["init"] == {"voice_session_id": str(row.id)}
        assert body["config"]["ack"] == body["config"]["late"] == {"enabled": False}
        call, _ = await office.take(started)
        assert call.facts.meeting_id == row.meeting_id

    async def test_voqalize_refusing_leaves_no_meeting(self, office: Office) -> None:
        office.voqalize.answer = lambda _: refusal(503, "down")

        refused = await office.aditi.post("/projects/ATL/meetings", json=START)

        assert refused.status_code == 503
        assert refused.json()["error"]["reason"] == "voice_unavailable"
        assert (await office.aditi.get("/projects/ATL/meetings")).json()["items"] == []
        # And the next try is not told that a meeting is already on.
        office.voqalize.answer = office.voqalize.opens
        await office.start()

    async def test_takes_over_from_board_voice(self, office: Office) -> None:
        board = (await office.aditi.post("/voice/sessions", json={"tz": "UTC"})).json()["id"]

        await office.start()

        async with office.database.session() as session:
            old = await session.get_one(VoiceSession, UUID(board))
        assert old.end_reason is VoiceEndReason.REPLACED

    async def test_two_starts_at_once_make_one_meeting(self, office: Office) -> None:
        answers = await asyncio.gather(
            *(office.aditi.post("/projects/ATL/meetings", json=START) for _ in range(3))
        )

        assert sorted(answer.status_code for answer in answers) == [201, 409, 409]
        assert {a.json()["error"]["reason"] for a in answers if a.status_code == 409} == {
            "meeting_live"
        }
        assert len((await office.aditi.get("/projects/ATL/meetings")).json()["items"]) == 1


class TestStoppingFromThePage:
    @pytest.mark.parametrize(
        ("act", "left"), [("pause", ("paused", "pressed")), ("end", ("ended", None))]
    )
    async def test_ends_the_call(
        self, office: Office, act: str, left: tuple[str, str | None]
    ) -> None:
        started = await office.start()
        call, line = await office.take(started)

        stopped = await office.aditi.post(f"/meetings/{started['meeting']['id']}/{act}")

        assert stopped.status_code == 200, stopped.text
        assert await office.meeting(started) == left
        assert await office.why_over(started) is VoiceEndReason.USER
        with pytest.raises(CallOverError):
            async with call.acting():
                pytest.fail("acted in a call that is over")
        await office.calls.look(now())
        assert line.said == ["user", "(hung up)"]
        # The far end then goes away, which is not news.
        await office.goes(call)
        assert await office.meeting(started) == left

    async def test_deleting_it_ends_the_call_too(self, office: Office) -> None:
        started = await office.start()

        deleted = await office.aditi.delete(f"/meetings/{started['meeting']['id']}")

        assert deleted.status_code == 200, deleted.text
        assert await office.why_over(started) is VoiceEndReason.USER

    async def test_resuming_is_a_new_call_on_the_same_meeting(self, office: Office) -> None:
        started = await office.start()
        first, _ = await office.take(started)
        await office.aditi.post(f"/meetings/{started['meeting']['id']}/pause")

        response = await office.aditi.post(f"/meetings/{started['meeting']['id']}/resume")

        assert response.status_code == 200, response.text
        resumed = response.json()
        assert resumed["voice"]["voice_session_id"] != started["voice"]["voice_session_id"]
        second, _ = await office.take(resumed)
        assert second.facts.meeting_id == first.facts.meeting_id
        # The old one going away late does not stop the new one.
        await office.goes(first)
        assert await office.meeting(started) == ("live", None)

    async def test_resuming_while_voice_is_away_leaves_it_paused(self, office: Office) -> None:
        started = await office.start()
        await office.aditi.post(f"/meetings/{started['meeting']['id']}/pause")
        office.voqalize.answer = lambda _: httpx.Response(500)

        refused = await office.aditi.post(f"/meetings/{started['meeting']['id']}/resume")

        assert refused.status_code == 503
        assert await office.meeting(started) == ("paused", "pressed")

    async def test_pausing_while_the_line_drops_agree_on_one_ending(self, office: Office) -> None:
        """Both take the meeting before the session, so neither waits on the other
        for something it holds."""
        for _ in range(8):
            started = await office.start()
            call, _ = await office.take(started)
            paused, _ = await asyncio.gather(
                office.aditi.post(f"/meetings/{started['meeting']['id']}/pause"),
                office.goes(call),
            )
            assert paused.status_code == 200, paused.text
            assert (await office.meeting(started))[0] == "paused"

    async def test_a_press_is_a_press_though_the_line_was_seen_to_close_first(
        self, office: Office
    ) -> None:
        """The page lets go of the microphone before it says Pause, so the worker
        often sees the call close first. Nothing was lost."""
        started = await office.start()
        call, _ = await office.take(started)
        await office.goes(call)
        assert await office.meeting(started) == ("paused", "connection_lost")

        paused = await office.aditi.post(f"/meetings/{started['meeting']['id']}/pause")

        assert paused.json()["pause_reason"] == "pressed"
        assert await office.meeting(started) == ("paused", "pressed")


class TestTheCallEnding:
    @pytest.mark.parametrize(
        ("how", "reason"),
        [("closed", "connection_lost"), ("worker stopped", "connection_lost"), ("the hour", None)],
    )
    async def test_pauses_the_meeting_and_says_why(
        self, office: Office, how: str, reason: str | None
    ) -> None:
        started = await office.start()
        call, _ = await office.take(started)

        if how == "closed":
            office.calls.closed(call)
        elif how == "worker stopped":
            await office.calls.stop()
        else:
            await office.calls.look(call.facts.started_at + timedelta(hours=1))
        await office.calls.finished()

        assert await office.meeting(started) == ("paused", reason or "time_limit")
        # Nothing is in the way of what comes next.
        assert (await office.aditi.post("/voice/sessions", json={"tz": "UTC"})).status_code == 201

    async def test_signing_out_pauses_it(self, office: Office) -> None:
        started = await office.start()
        _, line = await office.take(started)
        assert (await office.aditi.post("/auth/logout")).status_code == 200

        await office.calls.look(now())

        assert line.said == ["signed_out", "(hung up)"]
        assert await office.meeting(started) == ("paused", "connection_lost")

    async def test_ending_the_voice_session_by_itself_is_a_pause(self, office: Office) -> None:
        started = await office.start()

        await office.aditi.delete(f"/voice/sessions/{started['voice']['voice_session_id']}")

        assert await office.meeting(started) == ("paused", "pressed")

    async def test_a_worker_that_died_is_noticed(self, office: Office) -> None:
        started = await office.start()
        await office.forget(started)

        async with office.database.session() as session:
            assert await sessions.sweep_lost(session) == 1

        assert await office.meeting(started) == ("paused", "connection_lost")

    async def test_by_the_app_when_there_is_no_worker_to(
        self, office: Office, settings: Settings
    ) -> None:
        started = await office.start()
        await office.forget(started)

        running = create_app(settings.model_copy(update={"agent_reap_every_seconds": 0.2}))
        async with running.router.lifespan_context(running):
            for _ in range(200):
                if await office.meeting(started) == ("paused", "connection_lost"):
                    break
                await asyncio.sleep(0.05)

        assert await office.meeting(started) == ("paused", "connection_lost")

    async def test_and_by_whoever_starts_the_next_thing(self, office: Office) -> None:
        started = await office.start()
        await office.forget(started)

        assert (await office.aditi.post("/voice/sessions", json={"tz": "UTC"})).status_code == 201

        assert await office.meeting(started) == ("paused", "connection_lost")


class TestBoardVoiceDuringAMeeting:
    async def test_is_refused_by_the_name_of_the_meeting(self, office: Office) -> None:
        started = await office.start()

        refused = await office.aditi.post("/voice/sessions", json={"tz": "UTC"})

        assert refused.status_code == 409
        error = refused.json()["error"]
        assert error["reason"] == "meeting_live"
        assert error["message"] == "'Platform sync' is still listening. Pause or end it first."
        assert error["details"] == {
            "meeting_id": started["meeting"]["id"],
            "title": "Platform sync",
            "project_key": "ATL",
        }
        assert (await office.aditi.get("/voice")).json()["live"]["meeting"] == {
            "id": started["meeting"]["id"],
            "title": "Platform sync",
        }
        assert await office.meeting(started) == ("live", None)

    async def test_is_there_again_once_it_is_paused(self, office: Office) -> None:
        started = await office.start()
        await office.aditi.post(f"/meetings/{started['meeting']['id']}/pause")

        assert (await office.aditi.get("/voice")).json()["live"] is None
        assert (await office.aditi.post("/voice/sessions", json={"tz": "UTC"})).status_code == 201

    async def test_somebody_elses_is_nothing_to_do_with_it(self, office: Office) -> None:
        await office.start()

        assert (await office.admin.post("/voice/sessions", json={"tz": "UTC"})).status_code == 201


class TestTakenOffTheProject:
    async def test_the_call_is_ended_and_the_meeting_paused(self, office: Office) -> None:
        started = await office.start()
        _, line = await office.take(started)
        await put_members(office.admin, "ATL", [])

        await office.calls.look(now())

        assert line.said == ["failed", "(hung up)"]
        assert await office.meeting(started) == ("paused", "connection_lost")

    async def test_it_is_no_bar_to_board_voice_and_is_not_named(self, office: Office) -> None:
        started = await office.start()
        await put_members(office.admin, "ATL", [])

        seen = await office.aditi.get("/voice")
        opened = await office.aditi.post("/voice/sessions", json={"tz": "UTC"})

        assert seen.json()["live"] is None
        assert opened.status_code == 201, opened.text
        assert await office.meeting(started) == ("paused", "connection_lost")
        assert await office.why_over(started) is VoiceEndReason.REPLACED

    async def test_nor_to_a_meeting_on_another_project(self, office: Office) -> None:
        started = await office.start()
        await put_members(office.admin, "ATL", [])

        await office.start(project="OTH")

        assert await office.meeting(started) == ("paused", "connection_lost")

    async def test_a_board_session_goes_on(self, office: Office) -> None:
        """It reaches whatever they are still on."""
        board = (await office.aditi.post("/voice/sessions", json={"tz": "UTC"})).json()["id"]
        await put_members(office.admin, "ATL", [])

        async with office.database.session() as session:
            assert await sessions.over(session, [UUID(board)]) == {}


async def test_turning_voice_off_still_lets_a_running_meeting_be_ended(
    office: Office, settings: Settings
) -> None:
    started = await office.start()
    off = as_new(create_app(settings), settings, office.database)
    async with client_on(off) as client:
        client.cookies = office.aditi.cookies
        client.headers.update(office.aditi.headers)
        ended = await client.post(f"/meetings/{started['meeting']['id']}/end")

    assert ended.status_code == 200, ended.text
    assert await office.why_over(started) is VoiceEndReason.USER
    async with office.database.session() as session:
        assert (await session.scalar(select(Meeting.phase))) == "ended"
        assert await session.scalar(select(ApiToken.id)) is not None

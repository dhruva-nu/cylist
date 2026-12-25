"""Starting and ending a voice session, and when it is refused."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update

from app.config import Settings
from app.core.clock import now
from app.core.errors import ConflictError
from app.db import Database
from app.models.api_token import ApiToken
from app.models.person import Person
from app.models.voice import (
    VoiceEndReason,
    VoiceKind,
    VoiceProposal,
    VoiceProposalKind,
    VoiceProposalStatus,
    VoiceSession,
)
from app.services.voice import proposals, sessions
from tests.conftest import (
    INVITEE_PASSWORD,
    bootstrap_sign_in,
    client_for,
    client_on,
    open_account,
    sign_in,
)
from tests.voice import (
    API_KEY,
    GEMINI_KEY,
    SESSION_TOKEN,
    VOICE_KEYS,
    FakeVoqalize,
    refusal,
    voice_client,
    with_voice,
)

START = {"tz": "Asia/Kolkata"}
SORRY = "Voice isn't available right now. Try again in a minute."


@pytest.fixture
def voqalize() -> FakeVoqalize:
    return FakeVoqalize()


@pytest.fixture
async def caller(
    settings: Settings, database: Database, voqalize: FakeVoqalize
) -> AsyncIterator[AsyncClient]:
    async with voice_client(settings, database, voqalize) as client:
        yield client


async def rows(database: Database) -> list[VoiceSession]:
    async with database.session() as session:
        return list(await session.scalars(select(VoiceSession).order_by(VoiceSession.started_at)))


async def start(client: AsyncClient) -> str:
    response = await client.post("/voice/sessions", json=START)
    assert response.status_code == 201, response.text
    started: str = response.json()["id"]
    return started


async def set_seen(database: Database, voice_session_id: str, ago: timedelta) -> None:
    async with database.session() as session:
        await session.execute(
            update(VoiceSession)
            .where(VoiceSession.id == UUID(voice_session_id))
            .values(started_at=now() - ago, seen_at=now() - ago)
        )


async def turn_into_meeting(database: Database, voice_session_id: str) -> UUID:
    meeting_id = uuid4()
    async with database.session() as session:
        await session.execute(
            update(VoiceSession)
            .where(VoiceSession.id == UUID(voice_session_id))
            .values(kind=VoiceKind.MEETING, meeting_id=meeting_id)
        )
    return meeting_id


class TestWithVoiceOff:
    @pytest.mark.parametrize("missing", sorted(VOICE_KEYS))
    async def test_any_missing_key_turns_it_off(
        self, settings: Settings, database: Database, missing: str
    ) -> None:
        """AC1: the app runs, says there is no voice, and starts none."""
        off = with_voice(settings, **{missing: ""})
        async with client_for(off, database) as client:
            await sign_in(client)

            status = await client.get("/voice")
            refused = await client.post("/voice/sessions", json=START)

        assert status.json() == {"enabled": False, "live": None}
        assert refused.status_code == 503
        assert refused.json()["error"]["reason"] == "voice_off"
        assert await rows(database) == []

    async def test_a_session_can_still_be_ended(
        self, caller: AsyncClient, settings: Settings, database: Database
    ) -> None:
        """Turning voice off must not strand what was running."""
        started = await start(caller)
        async with client_for(settings, database) as client:
            await sign_in(client)
            assert (await client.delete(f"/voice/sessions/{started}")).status_code == 200


class TestStarting:
    async def test_hands_over_voqalizes_answer_and_keeps_only_ids(
        self, caller: AsyncClient, database: Database, voqalize: FakeVoqalize
    ) -> None:
        response = await caller.post("/voice/sessions", json=START)

        assert response.status_code == 201
        assert response.headers["Cache-Control"] == "no-store"
        body = response.json()
        assert body["kind"] == "board"
        assert body["connect"]["session_id"] == "voqalize-session-1"
        assert (
            body["connect"]["webrtc_request_params"]["headers"]["Authorization"]
            == f"Bearer {SESSION_TOKEN}"
        )
        [row] = await rows(database)
        assert (str(row.id), row.voqalize_session_id) == (body["id"], "voqalize-session-1")
        assert row.tz == "Asia/Kolkata"
        assert {"read", "write"} <= set(row.scopes)

    async def test_asks_for_no_recording_and_attaches_only_an_id(
        self, caller: AsyncClient, voqalize: FakeVoqalize
    ) -> None:
        """AC4, for board voice. The whole request, so nothing can be added unseen."""
        started = await start(caller)

        assert voqalize.bodies == [
            {
                "agent_id": "agent-for-tests",
                "init": {"voice_session_id": started},
                "config": {"record": False, "idle": {"timeout_ms": 120_000}},
            }
        ]

    async def test_a_meeting_is_silent_and_not_recorded(self, voqalize: FakeVoqalize) -> None:
        """AC4, for a meeting; its routes start one through the same gateway."""
        voice_session_id = uuid4()

        await voqalize.gateway().connect(voice_session_id, VoiceKind.MEETING)

        assert voqalize.bodies == [
            {
                "agent_id": "agent-for-tests",
                "init": {"voice_session_id": str(voice_session_id)},
                "config": {
                    "record": False,
                    "idle": {"timeout_ms": 0},
                    "ack": {"enabled": False},
                    "late": {"enabled": False},
                },
            }
        ]

    async def test_no_key_leaves_the_server(
        self, caller: AsyncClient, voqalize: FakeVoqalize, caplog: pytest.LogCaptureFixture
    ) -> None:
        """AC3: not in an answer, a refusal or the log; nor is the browser's token."""
        with caplog.at_level(logging.DEBUG):
            answers = [
                await caller.post("/voice/sessions", json=START),
                await caller.get("/voice"),
            ]
            voqalize.answer = lambda _: refusal(401, "not_authenticated")
            answers.append(await caller.post("/voice/sessions", json=START))

        logged = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
        for key in (API_KEY, GEMINI_KEY):
            assert all(key not in answer.text for answer in answers)
            assert key not in logged
        assert SESSION_TOKEN not in logged

    async def test_a_zone_nobody_knows_is_refused_before_anything_starts(
        self, caller: AsyncClient, database: Database, voqalize: FakeVoqalize
    ) -> None:
        response = await caller.post("/voice/sessions", json={"tz": "IST"})

        assert response.status_code == 422
        assert (await rows(database), voqalize.requests) == ([], [])

    async def test_the_bootstrap_session_is_refused(
        self, settings: Settings, database: Database, voqalize: FakeVoqalize
    ) -> None:
        async with client_for(with_voice(settings), database) as client:
            client.app.state.voqalize = voqalize.gateway()  # type: ignore[attr-defined]
            await bootstrap_sign_in(client)

            status = await client.get("/voice")
            refused = await client.post("/voice/sessions", json=START)

        assert status.json() == {"enabled": False, "live": None}
        assert refused.status_code == 403
        assert voqalize.requests == []

    async def test_signed_out_is_refused(self, settings: Settings, database: Database) -> None:
        async with client_for(with_voice(settings), database) as client:
            assert (await client.get("/voice")).status_code == 401
            assert (await client.post("/voice/sessions", json=START)).status_code == 401

    async def test_a_read_only_token_may_look_and_not_start(self, caller: AsyncClient) -> None:
        token = (await caller.post("/tokens", json={"name": "r", "scopes": ["read"]})).json()
        headers = {"Authorization": f"Bearer {token['token']}"}
        async with client_on(caller.app) as reader:  # type: ignore[attr-defined]
            assert (await reader.get("/voice", headers=headers)).json()["enabled"] is True
            refused = await reader.post("/voice/sessions", json=START, headers=headers)
        assert refused.status_code == 403


class TestVoqalizeSaysNo:
    @pytest.mark.parametrize(
        ("status", "code", "cause", "level"),
        [
            (401, "not_authenticated", "refused", logging.ERROR),
            (402, "out_of_credit", "refused", logging.ERROR),
            (403, "not_authorized", "refused", logging.ERROR),
            (409, "agent_archived", "refused", logging.ERROR),
            (429, "rate_limited", "rate_limited", logging.WARNING),
            (500, "internal", "unreachable", logging.WARNING),
        ],
    )
    async def test_one_sentence_for_the_person_and_the_cause_beside_it(
        self,
        caller: AsyncClient,
        database: Database,
        voqalize: FakeVoqalize,
        caplog: pytest.LogCaptureFixture,
        status: int,
        code: str,
        cause: str,
        level: int,
    ) -> None:
        voqalize.answer = lambda _: refusal(status, code)

        response = await caller.post("/voice/sessions", json=START)

        assert response.status_code == 503
        error = response.json()["error"]
        assert (error["reason"], error["message"]) == ("voice_unavailable", SORRY)
        assert error["details"] == {"cause": cause}
        [line] = [r for r in caplog.records if "did not open" in r.getMessage()]
        assert line.levelno == level
        assert line.__dict__["context"]["code"] == code
        assert line.__dict__["context"]["correlation_id"] == "corr-1"
        # And it is not reported a second time as a bug of ours.
        assert not [r for r in caplog.records if r.exc_info]
        [row] = await rows(database)
        assert row.end_reason is VoiceEndReason.FAILED

    @pytest.mark.parametrize(
        ("raised", "cause"),
        [
            (httpx.ReadTimeout("slow"), "timeout"),
            (httpx.ConnectTimeout("slow"), "timeout"),
            (httpx.ConnectError("no route"), "unreachable"),
        ],
    )
    async def test_no_answer(
        self, caller: AsyncClient, voqalize: FakeVoqalize, raised: Exception, cause: str
    ) -> None:
        def answer(_: httpx.Request) -> httpx.Response:
            raise raised

        voqalize.answer = answer

        response = await caller.post("/voice/sessions", json=START)

        assert response.status_code == 503
        assert response.json()["error"]["details"] == {"cause": cause}

    async def test_a_rate_limit_says_how_long(
        self, caller: AsyncClient, voqalize: FakeVoqalize
    ) -> None:
        voqalize.answer = lambda _: refusal(429, "rate_limited", {"Retry-After": "7"})

        response = await caller.post("/voice/sessions", json=START)

        assert response.headers["Retry-After"] == "7"
        assert response.json()["error"]["details"] == {"cause": "rate_limited", "retry_after": 7}

    @pytest.mark.parametrize(
        "answer",
        [
            httpx.Response(200, text="<html>"),
            httpx.Response(200, json=[]),
            httpx.Response(200, json={"session_id": "x"}),
            httpx.Response(200, json={"webrtc_request_params": {"endpoint": "https://x"}}),
        ],
    )
    async def test_an_answer_that_is_not_one(
        self, caller: AsyncClient, voqalize: FakeVoqalize, answer: httpx.Response
    ) -> None:
        voqalize.answer = lambda _: answer

        response = await caller.post("/voice/sessions", json=START)

        assert response.json()["error"]["details"] == {"cause": "unreachable"}

    async def test_the_next_try_is_not_held_up_by_the_failed_one(
        self, caller: AsyncClient, voqalize: FakeVoqalize
    ) -> None:
        voqalize.answer = lambda _: refusal(500, "internal")
        await caller.post("/voice/sessions", json=START)
        assert (await caller.get("/voice")).json()["live"] is None

        voqalize.answer = voqalize.opens
        await start(caller)


class TestOnePerPerson:
    async def test_a_second_tab_takes_over(self, caller: AsyncClient, database: Database) -> None:
        first = await start(caller)
        second = await start(caller)

        assert (await caller.get("/voice")).json()["live"]["id"] == second
        ended, live = await rows(database)
        assert (str(ended.id), ended.end_reason) == (first, VoiceEndReason.REPLACED)
        assert (str(live.id), live.ended_at) == (second, None)

    async def test_two_tabs_at_once_leave_one_live(
        self, caller: AsyncClient, database: Database
    ) -> None:
        answers = await asyncio.gather(
            *(caller.post("/voice/sessions", json=START) for _ in range(4))
        )

        # Each either has its session or was told another tab took it.
        assert {answer.status_code for answer in answers} <= {201, 409}
        assert [row.ended_at for row in await rows(database)].count(None) == 1

    async def test_a_live_meeting_is_not_replaced(
        self, caller: AsyncClient, database: Database
    ) -> None:
        meeting_id = await turn_into_meeting(database, await start(caller))

        refused = await caller.post("/voice/sessions", json=START)
        live = (await caller.get("/voice")).json()["live"]

        assert refused.status_code == 409
        error = refused.json()["error"]
        assert error["reason"] == "meeting_live"
        assert error["details"]["meeting_id"] == str(meeting_id)
        assert (live["kind"], live["meeting"]["id"]) == ("meeting", str(meeting_id))

    async def test_the_refusal_names_the_meeting(
        self, caller: AsyncClient, database: Database, voqalize: FakeVoqalize
    ) -> None:
        voice_session_id = await start(caller)
        await turn_into_meeting(database, voice_session_id)

        async def title_of(_session: object, _meeting_id: UUID) -> str:
            return "Platform sync"

        async with database.session() as session:
            principal = await sessions.principal_for(session, UUID(voice_session_id))
            assert principal is not None
            with pytest.raises(ConflictError) as refused:
                await sessions.start(
                    database,
                    session,
                    principal,
                    voqalize.gateway(),
                    kind=VoiceKind.BOARD,
                    tz="UTC",
                    title_of=title_of,
                )
            live = await sessions.live_for(session, principal, title_of)

        assert refused.value.message == "“Platform sync” is live. Pause or end it first."
        assert "Platform" not in refused.value.log_message
        assert live is not None and live.meeting_title == "Platform sync"

    async def test_a_session_nobody_vouches_for_does_not_lock_its_person_out(
        self, caller: AsyncClient, database: Database
    ) -> None:
        """A worker that died during a meeting cannot say it is over."""
        dead = await start(caller)
        await turn_into_meeting(database, dead)
        await set_seen(database, dead, sessions.LOST_AFTER + timedelta(seconds=1))

        assert (await caller.get("/voice")).json()["live"] is None
        await start(caller)

        assert (await rows(database))[0].end_reason is VoiceEndReason.LOST


class TestEnding:
    async def test_ends_and_may_be_repeated(self, caller: AsyncClient, database: Database) -> None:
        started = await start(caller)

        for _ in range(2):
            assert (await caller.delete(f"/voice/sessions/{started}")).status_code == 200

        assert (await caller.get("/voice")).json()["live"] is None
        assert [row.end_reason for row in await rows(database)] == [VoiceEndReason.USER]

    async def test_drops_the_waiting_change_and_its_words(
        self, caller: AsyncClient, database: Database
    ) -> None:
        started = await start(caller)
        async with database.session() as session:
            await proposals.propose(
                session,
                UUID(started),
                VoiceProposalKind.COMMENT,
                payload={"body": "words"},
                precondition={"card": 1},
                read_back_turn=1,
            )

        await caller.delete(f"/voice/sessions/{started}")

        async with database.session() as session:
            dropped = await session.scalar(select(VoiceProposal))
        assert dropped is not None
        assert dropped.status is VoiceProposalStatus.CANCELLED
        assert (dropped.payload, dropped.precondition, dropped.decided_by) == ({}, {}, None)

    async def test_somebody_elses_does_not_exist(
        self, caller: AsyncClient, database: Database
    ) -> None:
        started = await start(caller)
        _, invitation = await open_account(
            caller,
            {"name": "Aditi K", "kind": "team", "title": "Engineer", "responsibilities": "All."},
            "aditi@cylist.dev",
        )
        async with client_on(caller.app) as aditi:  # type: ignore[attr-defined]
            accepted = await aditi.post(
                "/auth/accept-invite",
                json={"token": invitation, "password": INVITEE_PASSWORD},
            )
            assert accepted.status_code == 200, accepted.text

            theirs = await aditi.delete(f"/voice/sessions/{started}")
            nobodys = await aditi.delete(f"/voice/sessions/{uuid4()}")
            seen = await aditi.get("/voice")

        assert theirs.status_code == nobodys.status_code == 404
        assert theirs.json() == nobodys.json()
        assert seen.json()["live"] is None
        assert (await rows(database))[0].ended_at is None


class TestTheWorkersSide:
    """What :mod:`app.voice` asks of a session it has been handed."""

    async def _answer(
        self, database: Database, voice_session_id: str, voqalize_id: str = "voqalize-session-1"
    ) -> sessions.Call | None:
        async with database.session() as session:
            return await sessions.answer(session, UUID(voice_session_id), voqalize_id)

    async def _principal(self, database: Database, voice_session_id: str) -> object:
        async with database.session() as session:
            return await sessions.principal_for(session, UUID(voice_session_id))

    async def test_takes_a_live_call(self, caller: AsyncClient, database: Database) -> None:
        started = await start(caller)

        call = await self._answer(database, started)

        assert call is not None
        assert (call.kind, call.zone.key) == (VoiceKind.BOARD, "Asia/Kolkata")
        assert (await rows(database))[0].seen_at is not None

    async def test_refuses_one_that_is_not(self, caller: AsyncClient, database: Database) -> None:
        started = await start(caller)

        assert await self._answer(database, started, "another-call") is None
        assert await self._answer(database, str(uuid4())) is None
        await caller.delete(f"/voice/sessions/{started}")
        assert await self._answer(database, started) is None

    async def test_acts_with_the_scopes_it_started_with_and_no_more(
        self, caller: AsyncClient, database: Database
    ) -> None:
        started = await start(caller)
        async with database.session() as session:
            await session.execute(update(VoiceSession).values(scopes=["read", "write"]))
            await session.execute(update(ApiToken).values(scopes=["read", "admin"]))
            principal = await sessions.principal_for(session, UUID(started))

        assert principal is not None
        assert {scope.value for scope in principal.scopes} == {"read"}
        assert principal.label == "Dhruva N"

    @pytest.mark.parametrize("how", ["signed out", "archived", "expired"])
    async def test_is_nobody_once_the_credential_is_no_good(
        self, caller: AsyncClient, database: Database, how: str
    ) -> None:
        started = await start(caller)
        assert await self._principal(database, started) is not None

        async with database.session() as session:
            if how == "archived":
                await session.execute(update(Person).values(archived_at=func.now()))
            elif how == "expired":
                await session.execute(update(ApiToken).values(expires_at=now()))
        if how == "signed out":
            assert (await caller.post("/auth/logout")).status_code == 200

        assert await self._principal(database, started) is None
        assert await self._answer(database, started) is None
        async with database.session() as session:
            assert await sessions.over(session, [UUID(started)]) == {
                UUID(started): VoiceEndReason.SIGNED_OUT
            }

    async def test_hears_that_one_is_over(self, caller: AsyncClient, database: Database) -> None:
        first = UUID(await start(caller))
        second = UUID(await start(caller))
        gone = uuid4()

        async with database.session() as session:
            assert await sessions.over(session, []) == {}
            assert await sessions.over(session, [first, second, gone]) == {
                first: VoiceEndReason.REPLACED,
                gone: VoiceEndReason.SIGNED_OUT,
            }

    async def test_the_sweep_ends_only_what_nobody_vouches_for(
        self, caller: AsyncClient, database: Database
    ) -> None:
        started = await start(caller)
        await set_seen(database, started, timedelta(minutes=5))
        async with database.session() as session:
            await sessions.vouch(session, [UUID(started)])
            assert await sessions.sweep_lost(session) == 0
        await set_seen(database, started, timedelta(minutes=5))
        async with database.session() as session:
            assert await sessions.sweep_lost(session) == 1
        assert (await rows(database))[0].end_reason is VoiceEndReason.LOST

    async def test_the_first_reason_for_ending_stands(
        self, caller: AsyncClient, database: Database
    ) -> None:
        started = await start(caller)
        await caller.delete(f"/voice/sessions/{started}")
        async with database.session() as session:
            await sessions.finish(session, UUID(started), VoiceEndReason.CLOSED)
        assert (await rows(database))[0].end_reason is VoiceEndReason.USER

"""Voice control's one route: starting a Voqalize session (CYLIST-G14)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
from httpx import AsyncClient

from app.config import Settings
from app.db import Database
from app.routers import voice
from tests.conftest import client_for, ensure_owner, sign_in

CONNECT_PARAMS = {
    "webrtc_request_params": {
        "endpoint": "https://m1.example/webrtc",
        "headers": {"Authorization": "Bearer st_session"},
    },
    "session_id": "sess_1",
}


class FakeVoqalize:
    """Answers sessions.connect in Voqalize's place and keeps what it was sent."""

    def __init__(self, status: int = 200, body: dict[str, Any] | None = None) -> None:
        self.status = status
        self.body = CONNECT_PARAMS if body is None else body
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, json=self.body)

    @property
    def sent(self) -> dict[str, Any]:
        result: dict[str, Any] = json.loads(self.requests[-1].content)
        return result


@pytest.fixture
def fake() -> Iterator[FakeVoqalize]:
    answering = FakeVoqalize()
    voice.transport = httpx.MockTransport(answering)
    try:
        yield answering
    finally:
        voice.transport = None


@pytest.fixture
async def voiced(settings: Settings, database: Database) -> AsyncIterator[AsyncClient]:
    """A signed-in client on a deployment with a voice agent."""
    configured = settings.model_copy(
        update={"voqalize_api_key": "sk_test_secret", "voqalize_agent_id": "agent_1"}
    )
    async with client_for(configured, database) as http:
        yield await sign_in(http)


class TestOff:
    async def test_status_says_off_without_a_key(self, signed_in: AsyncClient) -> None:
        response = await signed_in.get("/voice")

        assert response.status_code == 200
        assert response.json() == {"enabled": False}

    async def test_no_session_without_a_key(
        self, signed_in: AsyncClient, fake: FakeVoqalize
    ) -> None:
        response = await signed_in.post("/voice/session")

        assert response.status_code == 404
        assert fake.requests == []


class TestStartingASession:
    async def test_status_says_on(self, voiced: AsyncClient) -> None:
        assert (await voiced.get("/voice")).json() == {"enabled": True}

    async def test_needs_a_sign_in(self, client: AsyncClient, fake: FakeVoqalize) -> None:
        response = await client.post("/voice/session")

        assert response.status_code == 401
        assert fake.requests == []

    async def test_relays_the_connect_params_unread(
        self, voiced: AsyncClient, fake: FakeVoqalize
    ) -> None:
        response = await voiced.post("/voice/session")

        assert response.status_code == 200, response.text
        assert response.json() == CONNECT_PARAMS

    async def test_signs_with_the_secret_key_on_the_server(
        self, voiced: AsyncClient, fake: FakeVoqalize
    ) -> None:
        await voiced.post("/voice/session")

        request = fake.requests[-1]
        assert request.url == "https://signal.voqalize.com/api/v1/sessions.connect"
        assert request.headers["authorization"] == "Bearer sk_test_secret"
        assert fake.sent["agent_id"] == "agent_1"

    async def test_recording_is_off(self, voiced: AsyncClient, fake: FakeVoqalize) -> None:
        await voiced.post("/voice/session")

        assert fake.sent["config"] == {"record": False}

    async def test_tells_the_brain_who_and_which_projects(
        self, voiced: AsyncClient, fake: FakeVoqalize
    ) -> None:
        me = await ensure_owner(voiced)
        await voiced.post("/projects", json={"key": "ATL", "name": "Atlas"})
        await voiced.post("/projects", json={"key": "OLD", "name": "Old one"})
        await voiced.patch("/projects/OLD", json={"archived": True})

        await voiced.post("/voice/session")

        init = fake.sent["init"]
        assert init["person_id"] == str(me.id)
        assert init["projects"] == [{"key": "ATL", "name": "Atlas"}]

    async def test_a_refusal_is_a_bad_gateway_without_the_key(
        self, voiced: AsyncClient, fake: FakeVoqalize
    ) -> None:
        fake.status = 409
        fake.body = {
            "error": {"code": "agent_not_configured", "message": "not built"},
            "correlation_id": "c1",
        }

        response = await voiced.post("/voice/session")

        assert response.status_code == 502
        assert response.json()["error"]["details"]["voqalize_code"] == "agent_not_configured"
        assert "sk_test_secret" not in response.text

    async def test_unreachable_is_a_bad_gateway(self, voiced: AsyncClient) -> None:
        def down(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down", request=request)

        voice.transport = httpx.MockTransport(down)
        try:
            response = await voiced.post("/voice/session")
        finally:
            voice.transport = None

        assert response.status_code == 502

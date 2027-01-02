"""Voqalize as the voice tests need it: configured, and answered in its place."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
from httpx import AsyncClient

from app.config import Settings
from app.db import Database
from app.services.voice.gateway import Voqalize
from tests.conftest import as_new, client_on, create_app, sign_in

API_KEY = "sk_voqalize-key-for-tests"
GEMINI_KEY = "gemini-key-for-tests"
SESSION_TOKEN = "the-short-lived-session-token"

VOICE_KEYS = {
    "voqalize_api_key": API_KEY,
    "voqalize_agent_id": "agent-for-tests",
    "voqalize_cortex_url": "wss://relay.example.test/agent",
    "gemini_api_key": GEMINI_KEY,
}


def with_voice(settings: Settings, **update: object) -> Settings:
    return settings.model_copy(update={**VOICE_KEYS, **update})


class FakeVoqalize:
    """``sessions.connect``, answering the way the real one was seen to."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.answer: Callable[[httpx.Request], httpx.Response] = self.opens

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answer(request)

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]

    def opens(self, _: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "webrtc_request_params": {
                    "endpoint": "https://signal.voqalize.com/webrtc/a",
                    "headers": {"Authorization": f"Bearer {SESSION_TOKEN}"},
                },
                "session_id": f"voqalize-session-{len(self.requests)}",
                "ice_config": {"iceServers": []},
            },
        )

    def gateway(self) -> Voqalize:
        return Voqalize(API_KEY, "agent-for-tests", transport=httpx.MockTransport(self))


def refusal(status: int, code: str, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status,
        headers=headers,
        json={
            "error": {"code": code, "message": f"about {API_KEY}", "details": {}},
            "correlation_id": "corr-1",
        },
    )


@asynccontextmanager
async def voice_client(
    settings: Settings, database: Database, voqalize: FakeVoqalize
) -> AsyncIterator[AsyncClient]:
    """Somebody signed in to a deployment that has voice."""
    app = as_new(create_app(with_voice(settings)), with_voice(settings), database)
    app.state.voqalize = voqalize.gateway()
    async with client_on(app) as client:
        yield await sign_in(client)

"""The brain over Voqalize's real wire, in text, with a scripted model.

The driver is the SDK's stand-in for Voqalize: it opens the session, says what
the user said, and records what the brain spoke and sent the page. The model is
scripted, so these check the plumbing — init to prompt, tool to action, page
event to state — and not what a real model would choose.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from voqalize.conformance import (
    DirectConnection,
    VoqalizeDriver,
    brain_server,
    generate_keypair,
    mint_voqalize_token,
)

from cylist_voice import voqalize_adapter as adapter

INIT = {
    "person_id": "p-1",
    "projects": [{"key": "ATL", "name": "Atlas"}, {"key": "CYLIST", "name": "Cylist"}],
}

Step = tuple[str, ...]


def _text(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="response.output_text.delta", delta=text)


def _call(name: str, args: dict[str, Any], n: int) -> SimpleNamespace:
    item = SimpleNamespace(
        type="function_call", call_id=f"call_{n}", name=name, arguments=json.dumps(args)
    )
    return SimpleNamespace(type="response.output_item.done", item=item)


DONE = SimpleNamespace(type="response.completed", response=SimpleNamespace(usage=None))


class ScriptedModel:
    """Stands in for ``AsyncOpenAI``: each request gets the next scripted reply
    and is kept, so a test can read what the model was sent."""

    def __init__(self, replies: list[list[SimpleNamespace]]) -> None:
        self.replies = list(replies)
        self.sent: list[dict[str, Any]] = []
        self.responses = self

    async def create(self, **kwargs: Any) -> AsyncIterator[SimpleNamespace]:
        self.sent.append(kwargs)
        reply = self.replies.pop(0) if self.replies else [_text("Okay.")]

        async def stream() -> AsyncIterator[SimpleNamespace]:
            for event in [*reply, DONE]:
                yield event

        return stream()


def brain_with(model: ScriptedModel) -> Callable[[], Any]:
    cls = adapter.brain_class("openai")
    return lambda: cls(client=model, system_instruction="", model="scripted")


@pytest.fixture
async def talk() -> AsyncIterator[Callable[[ScriptedModel], Any]]:
    """Open a session on a brain driven by the given model."""
    opened: list[Any] = []
    keypair = generate_keypair()

    async def start(model: ScriptedModel) -> VoqalizeDriver:
        server_cm = brain_server(brain_with(model), public_keys=keypair.public_pem)
        server = await server_cm.__aenter__()
        token = mint_voqalize_token(
            private_key_pem=keypair.private_pem, session_id="s1", agent_id="agent_test"
        )
        driver = VoqalizeDriver(
            DirectConnection(server.url, "s1", token=token), session_id="s1", default_timeout=10.0
        )
        await driver.open()
        opened.append((server_cm, driver))
        await driver.start_session(init=INIT)
        return driver

    yield start
    for server_cm, driver in reversed(opened):
        await driver.aclose()
        await server_cm.__aexit__(None, None, None)


async def test_greets_with_a_fixed_line() -> None:
    keypair = generate_keypair()
    async with brain_server(brain_with(ScriptedModel([])), public_keys=keypair.public_pem) as s:
        token = mint_voqalize_token(
            private_key_pem=keypair.private_pem, session_id="s1", agent_id="agent_test"
        )
        driver = VoqalizeDriver(
            DirectConnection(s.url, "s1", token=token), session_id="s1", default_timeout=10.0
        )
        await driver.open()
        greeting = await driver.start_session(init=INIT)
        await driver.aclose()

    assert greeting is not None
    assert greeting.text == adapter.GREETING


async def test_the_prompt_names_their_projects(talk: Any) -> None:
    model = ScriptedModel([[_text("Hello.")]])
    driver = await talk(model)

    await driver.user_says("hi")

    assert "Atlas (key ATL)" in model.sent[0]["instructions"]
    assert "Cylist (key CYLIST)" in model.sent[0]["instructions"]


async def test_open_the_board_navigates_the_page(talk: Any) -> None:
    model = ScriptedModel(
        [
            [
                _text("Opening the Atlas board."),
                _call("open_page", {"area": "board", "project": "atlas"}, 1),
            ]
        ]
    )
    driver = await talk(model)

    turn = await driver.user_says("open the atlas board")
    commands = await driver.collect_ui_commands(min_count=1)

    assert turn.completed
    assert "Atlas board" in turn.text
    assert commands == [{"command": "navigate", "payload": {"path": "/p/ATL/board"}}]


async def test_open_a_card_sends_it_to_the_page(talk: Any) -> None:
    model = ScriptedModel(
        [[_text("Opening A T L 41."), _call("open_card", {"reference": "atl 41"}, 1)]]
    )
    driver = await talk(model)

    await driver.user_says("open ATL 41")
    commands = await driver.collect_ui_commands(min_count=1)

    assert commands == [
        {"command": "open_card", "payload": {"project": "ATL", "reference": "ATL-41"}}
    ]


async def test_a_refused_command_sends_nothing(talk: Any) -> None:
    model = ScriptedModel(
        [[_text("Opening it."), _call("open_page", {"area": "board", "project": "zebra"}, 1)]]
    )
    driver = await talk(model)

    await driver.user_says("open the zebra board")
    await asyncio.sleep(0.2)

    assert driver.ui_commands == []


async def test_a_silent_action_still_says_what_it_did(talk: Any) -> None:
    model = ScriptedModel([[_call("open_page", {"area": "goals", "project": "cylist"}, 1)]])
    driver = await talk(model)

    turn = await driver.user_says("goals on cylist")

    assert turn.completed
    assert "goals of Cylist" in turn.text


async def test_the_page_says_where_it_is(talk: Any) -> None:
    model = ScriptedModel(
        [
            [_call("where_am_i", {}, 1)],
            [_text("You're on the Cylist docs.")],
        ]
    )
    driver = await talk(model)

    await driver.send_ui_event("page_changed", {"path": "/p/CYLIST/docs"})
    await asyncio.sleep(0.1)
    await driver.user_says("where am I")

    results = [
        item["output"]
        for item in model.sent[-1]["input"]
        if isinstance(item, dict) and item.get("type") == "function_call_output"
    ]
    assert any("/p/CYLIST/docs" in result for result in results)

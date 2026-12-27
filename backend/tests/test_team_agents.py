"""The agents a team shares, and putting one on a card."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import now
from app.models import AgentRun, Person
from app.services import agent_progress
from tests.conftest import open_account, put_members

UX = {
    "name": "UX",
    "instructions": "You design the screen before anybody builds it.",
    "handover": "The design's link.",
    "abilities": ["edit_files"],
}

ADITI: dict[str, object] = {
    "name": "Aditi K",
    "kind": "team",
    "title": "Backend engineer",
    "responsibilities": "Payments and webhooks.",
}


@pytest.fixture
async def card(signed_in: AsyncClient, owner: Person) -> str:
    await signed_in.post("/projects", json={"key": "ATL", "name": "Atlas"})
    return await _card(signed_in, owner)


async def _card(client: AsyncClient, owner: Person) -> str:
    made = await client.post(
        "/projects/ATL/tasks",
        json={
            "title": "Settings page",
            "description": "Somewhere to change your name.",
            "type": "feature",
            "assignee_id": str(owner.id),
        },
    )
    assert made.status_code == 201, made.text
    return str(made.json()["reference"])


async def _agent(client: AsyncClient, **fields: Any) -> dict[str, Any]:
    made = await client.post("/projects/ATL/agents", json={**UX, **fields})
    assert made.status_code == 201, made.text
    return dict(made.json())


async def _queue(client: AsyncClient, card: str, agent: dict[str, Any]) -> dict[str, Any]:
    made = await client.post(f"/tasks/{card}/agent-runs", json={"agent_id": agent["id"]})
    assert made.status_code == 201, made.text
    return dict(made.json())


async def _claim(client: AsyncClient, **body: Any) -> dict[str, Any] | None:
    answer = await client.post(
        "/projects/ATL/agent-runs/claim", json={"harnesses": ["claude"], **body}
    )
    assert answer.status_code == 200, answer.text
    claimed: dict[str, Any] | None = answer.json()["claimed"]
    return claimed


class TestAgents:
    async def test_made_listed_changed_and_deleted(self, signed_in: AsyncClient, card: str) -> None:
        agent = await _agent(signed_in)
        assert agent["abilities"] == ["edit_files"]

        changed = await signed_in.patch(
            f"/agents/{agent['id']}", json={"handover": None, "abilities": []}
        )
        assert changed.json()["handover"] is None
        assert changed.json()["abilities"] == []
        assert changed.json()["instructions"] == UX["instructions"]

        listed = await signed_in.get("/projects/ATL/agents")
        assert [row["name"] for row in listed.json()["items"]] == ["UX"]

        assert (await signed_in.delete(f"/agents/{agent['id']}")).status_code == 200
        assert (await signed_in.get(f"/agents/{agent['id']}")).status_code == 404

    async def test_a_taken_name_is_refused(self, signed_in: AsyncClient, card: str) -> None:
        await _agent(signed_in)
        again = await signed_in.post("/projects/ATL/agents", json=UX)
        assert again.status_code == 409
        assert again.json()["error"]["reason"] == "duplicate_name"

    async def test_a_skill_from_elsewhere_is_refused(
        self, signed_in: AsyncClient, card: str
    ) -> None:
        stray = "00000000-0000-7000-8000-000000000000"
        made = await signed_in.post("/projects/ATL/agents", json={**UX, "skill_ids": [stray]})
        assert made.status_code == 422
        assert made.json()["error"]["details"]["skill_ids"] == [stray]


class TestRuns:
    async def test_a_run_is_queued_claimed_and_handed_over(
        self, signed_in: AsyncClient, card: str
    ) -> None:
        agent = await _agent(signed_in)
        run = await _queue(signed_in, card, agent)
        assert run["state"] == "queued"

        claimed = await _claim(signed_in)
        assert claimed is not None
        assert claimed["run"]["id"] == run["id"]
        assert claimed["run"]["state"] == "running"
        assert claimed["run"]["harness"] == "claude"
        assert claimed["agent"]["instructions"] == UX["instructions"]
        assert claimed["handovers"] == []
        assert await _claim(signed_in) is None

        done = await signed_in.post(
            f"/agent-runs/{run['id']}/finish", json={"state": "done", "handover": "See the canvas."}
        )
        assert done.json()["state"] == "done"

        await _queue(signed_in, card, await _agent(signed_in, name="Coding"))
        following = await _claim(signed_in)
        assert following is not None
        assert following["handovers"] == [{"agent_name": "UX", "handover": "See the canvas."}]

    async def test_a_card_has_one_agent_at_a_time(self, signed_in: AsyncClient, card: str) -> None:
        agent = await _agent(signed_in)
        run = await _queue(signed_in, card, agent)
        again = await signed_in.post(f"/tasks/{card}/agent-runs", json={"agent_id": agent["id"]})
        assert again.status_code == 409
        assert again.json()["error"]["reason"] == "agent_run_open"

        await signed_in.post(f"/agent-runs/{run['id']}/cancel")
        await _queue(signed_in, card, agent)

    async def test_a_runner_is_given_only_what_it_can_play(
        self, signed_in: AsyncClient, card: str
    ) -> None:
        await _queue(signed_in, card, await _agent(signed_in, harness="codex"))
        assert await _claim(signed_in) is None
        claimed = await _claim(signed_in, harnesses=["claude", "codex"])
        assert claimed is not None
        assert claimed["run"]["harness"] == "codex"

    async def test_cancelling_reaches_the_runner_and_keeps_its_handover(
        self, signed_in: AsyncClient, card: str
    ) -> None:
        run = await _queue(signed_in, card, await _agent(signed_in))
        await _claim(signed_in)
        await signed_in.post(f"/agent-runs/{run['id']}/cancel")

        beat = await signed_in.post(f"/agent-runs/{run['id']}/beat")
        assert beat.json()["state"] == "cancelled"
        done = await signed_in.post(
            f"/agent-runs/{run['id']}/finish", json={"state": "done", "handover": "Half of it."}
        )
        assert (done.json()["state"], done.json()["handover"]) == ("cancelled", "Half of it.")

    async def test_a_silent_runner_loses_its_run(
        self, signed_in: AsyncClient, card: str, session: AsyncSession
    ) -> None:
        agent = await _agent(signed_in)
        await _queue(signed_in, card, agent)
        await _claim(signed_in)
        await session.execute(
            update(AgentRun).values(
                beat_at=now() - agent_progress.SILENT_AFTER - timedelta(seconds=1)
            )
        )
        await session.commit()

        await _queue(signed_in, card, agent)
        runs = (await signed_in.get(f"/tasks/{card}/agent-runs")).json()["items"]
        assert [run["state"] for run in runs] == ["queued", "failed"]

    async def test_deleting_an_agent_cancels_what_is_waiting(
        self, signed_in: AsyncClient, card: str
    ) -> None:
        agent = await _agent(signed_in)
        await _queue(signed_in, card, agent)
        await signed_in.delete(f"/agents/{agent['id']}")
        [run] = (await signed_in.get(f"/tasks/{card}/agent-runs")).json()["items"]
        assert (run["state"], run["agent_id"], run["agent_name"]) == ("cancelled", None, "UX")

    async def test_the_card_says_so_in_its_history(self, signed_in: AsyncClient, card: str) -> None:
        await _queue(signed_in, card, await _agent(signed_in))
        history = (await signed_in.get(f"/tasks/{card}/history")).text
        assert "Put the agent" in history


class TestWhoseMachine:
    async def test_a_colleagues_run_is_taken_only_by_a_runner_that_offers(
        self, signed_in: AsyncClient, other_client: AsyncClient, owner: Person, card: str
    ) -> None:
        """A run is instructions somebody else wrote, carried out on your machine."""
        colleague, token = await open_account(signed_in, ADITI, "aditi@example.com")
        accepted = await other_client.post(
            "/auth/accept-invite", json={"token": token, "password": "a-long-enough-password"}
        )
        assert accepted.status_code == 200, accepted.text
        await put_members(signed_in, "ATL", [colleague["id"]])
        run = await _queue(signed_in, card, await _agent(signed_in))

        assert await _claim(other_client) is None
        claimed = await _claim(other_client, anyone=True)
        assert claimed is not None

        refused = await signed_in.post(f"/agent-runs/{run['id']}/finish", json={"state": "done"})
        assert refused.status_code == 403

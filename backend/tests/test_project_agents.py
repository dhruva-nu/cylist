"""The agents written down on a project, and the cards each is given."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from tests.conftest import INVITEE_PASSWORD, open_account, put_members

ATLAS = {"key": "ATL", "name": "Atlas Billing Migration"}
HERMES = {"key": "HRM", "name": "Hermes Notifications"}
REVIEWER = {
    "name": "Reviewer",
    "prompt": "Read the diff. Comment on what is wrong. Change nothing.",
    "actions": ["read_files", "comment"],
}
ADITI = {
    "name": "Aditi K",
    "kind": "team",
    "title": "Backend engineer",
    "responsibilities": "Payments and webhooks.",
}
UNKNOWN_ID = "00000000-0000-7000-8000-000000000000"


async def made(client: AsyncClient, path: str, body: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(path, json=body)
    assert response.status_code == 201, response.text
    return dict(response.json())


async def card(client: AsyncClient, project: str = "ATL", **fields: Any) -> dict[str, Any]:
    body = {"title": "Dedupe webhooks", "description": "Once each.", "type": "bug", **fields}
    return await made(client, f"/projects/{project}/tasks", body)


@pytest.fixture
async def atlas(signed_in: AsyncClient) -> AsyncClient:
    await made(signed_in, "/projects", ATLAS)
    return signed_in


@pytest.fixture
async def reviewer(atlas: AsyncClient) -> dict[str, Any]:
    return await made(atlas, "/projects/ATL/agents", REVIEWER)


class TestDefining:
    async def test_an_agent_is_read_back_as_it_was_written(
        self, atlas: AsyncClient, reviewer: dict[str, Any]
    ) -> None:
        assert {key: reviewer[key] for key in REVIEWER} == REVIEWER
        assert reviewer["open_task_count"] == 0
        assert (await atlas.get(f"/agents/{reviewer['id']}")).json() == reviewer
        assert (await atlas.get("/projects/ATL/agents")).json() == {
            "items": [reviewer],
            "next": None,
        }

    async def test_actions_are_kept_once_each_in_the_vocabularys_order(
        self, atlas: AsyncClient
    ) -> None:
        sent = {**REVIEWER, "actions": ["comment", "read_files", "comment"]}
        agent = await made(atlas, "/projects/ATL/agents", sent)
        assert agent["actions"] == ["read_files", "comment"]

    async def test_an_agent_need_not_be_allowed_anything(self, atlas: AsyncClient) -> None:
        agent = await made(atlas, "/projects/ATL/agents", {"name": "Reader", "prompt": "Read."})
        assert agent["actions"] == []

    @pytest.mark.parametrize(
        "wrong", [{"name": "  "}, {"prompt": " "}, {"actions": ["launch_rockets"]}, {"name": None}]
    )
    async def test_a_malformed_agent_is_refused(
        self, atlas: AsyncClient, wrong: dict[str, Any]
    ) -> None:
        response = await atlas.post("/projects/ATL/agents", json={**REVIEWER, **wrong})
        assert response.status_code == 422

    async def test_a_name_is_taken_whatever_its_case(
        self, atlas: AsyncClient, reviewer: dict[str, Any]
    ) -> None:
        response = await atlas.post("/projects/ATL/agents", json={**REVIEWER, "name": "REVIEWER"})
        assert response.status_code == 409
        other = await made(atlas, "/projects/ATL/agents", {**REVIEWER, "name": "Coder"})
        response = await atlas.patch(f"/agents/{other['id']}", json={"name": "reviewer"})
        assert response.status_code == 409

    async def test_another_project_may_use_the_same_name(
        self, atlas: AsyncClient, reviewer: dict[str, Any]
    ) -> None:
        await made(atlas, "/projects", HERMES)
        await made(atlas, "/projects/HRM/agents", REVIEWER)

    async def test_an_edit_changes_only_what_it_sends(
        self, atlas: AsyncClient, reviewer: dict[str, Any]
    ) -> None:
        path = f"/agents/{reviewer['id']}"
        changed = (await atlas.patch(path, json={"actions": [], "name": "reviewer"})).json()
        assert changed == {**reviewer, "actions": [], "name": "reviewer"}

    async def test_the_trail_says_what_was_done(
        self, atlas: AsyncClient, reviewer: dict[str, Any]
    ) -> None:
        path = f"/agents/{reviewer['id']}"
        await atlas.patch(path, json={"prompt": "Be kinder."})
        await atlas.patch(path, json={"prompt": "Be kinder."})  # changes nothing, says nothing
        await atlas.delete(path)
        trail = (await atlas.get("/activity", params={"project": "ATL"})).json()["items"]
        verbs = [entry["verb"] for entry in trail if entry["entity_type"] == "agent"]
        assert verbs == ["agent.deleted", "agent.updated", "agent.created"]


class TestGivingItCards:
    async def test_a_card_given_to_an_agent_carries_its_definition(
        self, atlas: AsyncClient, reviewer: dict[str, Any]
    ) -> None:
        task = await card(atlas)
        assert (task["agent_id"], task["agent_name"], task["agent"]) == (None, None, None)

        response = await atlas.patch(
            f"/tasks/{task['reference']}", json={"agent_id": reviewer["id"]}
        )
        given = response.json()

        assert given["agent"] == {"id": reviewer["id"], **REVIEWER}
        assert given["agent_name"] == "Reviewer"
        assert given["assignee"] == task["assignee"]
        history = (await atlas.get(f"/tasks/{task['reference']}/history")).json()["entries"]
        assert history[0]["changes"] == [
            {"field": "agent", "label": "agent", "from": None, "to": "Reviewer"}
        ]

    async def test_a_new_card_and_a_sub_task_can_start_with_one(
        self, atlas: AsyncClient, reviewer: dict[str, Any]
    ) -> None:
        task = await card(atlas, agent_id=reviewer["id"])
        sub = await made(
            atlas,
            f"/tasks/{task['reference']}/subtasks",
            {"title": "Part", "description": "Of it.", "type": "bug", "agent_id": reviewer["id"]},
        )
        assert task["agent_name"] == sub["agent_name"] == "Reviewer"

    async def test_null_takes_it_off_and_silence_leaves_it(
        self, atlas: AsyncClient, reviewer: dict[str, Any]
    ) -> None:
        task = await card(atlas, agent_id=reviewer["id"])
        path = f"/tasks/{task['reference']}"
        assert (await atlas.patch(path, json={"title": "Other"})).json()["agent_name"] == "Reviewer"
        assert (await atlas.patch(path, json={"agent_id": None})).json()["agent"] is None

    async def test_another_projects_agent_is_refused(
        self, atlas: AsyncClient, reviewer: dict[str, Any]
    ) -> None:
        await made(atlas, "/projects", HERMES)
        task = await card(atlas, "HRM")
        for agent_id in (reviewer["id"], UNKNOWN_ID):
            response = await atlas.patch(f"/tasks/{task['id']}", json={"agent_id": agent_id})
            assert response.status_code == 422

    async def test_its_list_is_the_open_work_oldest_first(
        self, atlas: AsyncClient, reviewer: dict[str, Any]
    ) -> None:
        first, second, dropped, done = [
            await card(atlas, title=title, agent_id=reviewer["id"])
            for title in ("First", "Second", "Dropped", "Done")
        ]
        await card(atlas, title="Nobody's")
        await atlas.post(
            f"/tasks/{dropped['id']}/status", json={"status": "cancelled", "reason": "No."}
        )
        board = (await atlas.get("/projects/ATL/columns")).json()["columns"]
        moved = await atlas.post(f"/tasks/{done['id']}/move", json={"column_id": board[-1]["id"]})
        assert moved.status_code == 200, moved.text

        path = f"/agents/{reviewer['id']}/tasks"
        page = (await atlas.get(path, params={"limit": 1})).json()
        rest = (await atlas.get(path, params={"after": page["next"]})).json()
        listed = [task["id"] for task in [*page["items"], *rest["items"]]]
        assert listed == [first["id"], second["id"]]
        assert (await atlas.get(f"/agents/{reviewer['id']}")).json()["open_task_count"] == 2

    async def test_deleting_an_agent_leaves_its_cards(
        self, atlas: AsyncClient, reviewer: dict[str, Any]
    ) -> None:
        task = await card(atlas, agent_id=reviewer["id"])
        assert (await atlas.delete(f"/agents/{reviewer['id']}")).status_code == 200
        assert (await atlas.get(f"/agents/{reviewer['id']}")).status_code == 404
        assert (await atlas.get(f"/tasks/{task['reference']}")).json()["agent"] is None


class TestWhoMay:
    @pytest.fixture
    async def aditi(self, atlas: AsyncClient, other_client: AsyncClient) -> AsyncClient:
        """Signed in as somebody who is on no project."""
        person, token = await open_account(atlas, ADITI, "aditi@cylist.dev")
        accepted = await other_client.post(
            "/auth/accept-invite", json={"token": token, "password": INVITEE_PASSWORD}
        )
        assert accepted.is_success, accepted.text
        self.person_id = person["id"]
        return other_client

    async def test_somebody_off_the_project_is_told_nothing_is_there(
        self, reviewer: dict[str, Any], aditi: AsyncClient
    ) -> None:
        path = f"/agents/{reviewer['id']}"
        assert (await aditi.get("/projects/ATL/agents")).status_code == 404
        assert (await aditi.get(path)).status_code == 404
        assert (await aditi.get(f"{path}/tasks")).status_code == 404
        assert (await aditi.patch(path, json={"name": "Mine"})).status_code == 404
        assert (await aditi.delete(path)).status_code == 404

    async def test_without_the_permission_agents_are_read_only_but_cards_can_be_given(
        self, atlas: AsyncClient, reviewer: dict[str, Any], aditi: AsyncClient
    ) -> None:
        await put_members(atlas, "ATL", [self.person_id])
        narrowed = await atlas.put(
            "/projects/ATL/permissions/everyone-else", json={"permissions": ["tasks"]}
        )
        assert narrowed.status_code == 200, narrowed.text
        path = f"/agents/{reviewer['id']}"
        assert (await aditi.get(path)).status_code == 200
        assert (await aditi.post("/projects/ATL/agents", json=REVIEWER)).status_code == 403
        assert (await aditi.patch(path, json={"actions": []})).status_code == 403
        assert (await aditi.delete(path)).status_code == 403

        task = await card(aditi)
        given = await aditi.patch(f"/tasks/{task['id']}", json={"agent_id": reviewer["id"]})
        assert given.status_code == 200

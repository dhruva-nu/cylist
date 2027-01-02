"""Workflows of agents, the people who move them on, and what triggers them."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import now
from app.db import Database
from app.models import AgentRun, Person
from app.services import agent_flows, agent_progress, hooks

PR = {"url": "https://github.com/acme/atlas/pull/7", "state": "raised"}


@pytest.fixture
async def agents(signed_in: AsyncClient, owner: Person) -> dict[str, str]:
    """A project with a PM, a UX and a Coding agent on it, by name."""
    await signed_in.post("/projects", json={"key": "ATL", "name": "Atlas"})
    ids = {}
    for name in ("PM", "UX", "Coding"):
        made = await signed_in.post(
            "/projects/ATL/agents", json={"name": name, "instructions": f"You are {name}."}
        )
        ids[name] = made.json()["id"]
    return ids


async def _card(client: AsyncClient, **fields: Any) -> str:
    made = await client.post(
        "/projects/ATL/tasks",
        json={"title": "Settings", "description": "A page.", "type": "feature", **fields},
    )
    assert made.status_code == 201, made.text
    return str(made.json()["reference"])


def _steps(agents: dict[str, str], *names: str, approve: str = "") -> list[dict[str, Any]]:
    return [{"agent_id": agents[name], "approve": name == approve} for name in names]


async def _start(client: AsyncClient, card: str, **body: Any) -> dict[str, Any]:
    made = await client.post(f"/tasks/{card}/agent-flows", json=body)
    assert made.status_code == 201, made.text
    return dict(made.json())


async def _flows(client: AsyncClient, card: str) -> list[dict[str, Any]]:
    return list((await client.get(f"/tasks/{card}/agent-flows")).json()["items"])


async def _flow(client: AsyncClient, card: str) -> dict[str, Any]:
    return (await _flows(client, card))[0]


async def _claim(client: AsyncClient) -> dict[str, Any] | None:
    answer = await client.post("/projects/ATL/agent-runs/claim", json={"harnesses": ["claude"]})
    assert answer.status_code == 200, answer.text
    return cast("dict[str, Any] | None", answer.json()["claimed"])


async def _play(client: AsyncClient, state: str = "done", **body: Any) -> dict[str, Any]:
    """Take the next run and end it. Returns what the runner was given."""
    claimed = await _claim(client)
    assert claimed is not None
    name = claimed["run"]["agent_name"]
    ended = await client.post(
        f"/agent-runs/{claimed['run']['id']}/finish",
        json={"state": state, "handover": f"From {name}.", **body},
    )
    assert ended.status_code == 200, ended.text
    return claimed


def _states(flow: dict[str, Any]) -> list[str]:
    """Where each agent and check is, in the order they are drawn."""

    def walk(steps: list[dict[str, Any]]) -> list[str]:
        out = []
        for step in steps:
            if step["kind"] == "parallel":
                out += [state for branch in step["branches"] for state in walk(branch)]
            else:
                out.append(step["state"])
        return out

    return walk(flow["steps"])


async def _resume(client: AsyncClient, flow: dict[str, Any], **body: Any) -> Any:
    return await client.post(f"/agent-flows/{flow['id']}/resume", json=body)


class TestWorkflows:
    async def test_made_changed_listed_and_deleted(
        self, signed_in: AsyncClient, agents: dict[str, str]
    ) -> None:
        made = await signed_in.post(
            "/projects/ATL/agent-workflows",
            json={"name": "Feature", "steps": _steps(agents, "PM", "Coding", approve="PM")},
        )
        assert made.status_code == 201, made.text
        steps = made.json()["steps"]
        assert [(step["kind"], step["name"]) for step in steps] == [
            ("agent", "PM"),
            ("human", None),
            ("agent", "Coding"),
        ]
        url = f"/agent-workflows/{made.json()['id']}"
        changed = await signed_in.patch(url, json={"steps": _steps(agents, "UX")})
        assert changed.json()["name"] == "Feature"
        listed = (await signed_in.get("/projects/ATL/agent-workflows")).json()["items"]
        assert [step["name"] for step in listed[0]["steps"]] == ["UX"]
        assert (await signed_in.delete(url)).status_code == 200
        assert (await signed_in.get("/projects/ATL/agent-workflows")).json()["items"] == []

    async def test_an_agent_from_elsewhere_and_a_taken_name_are_refused(
        self, signed_in: AsyncClient, agents: dict[str, str]
    ) -> None:
        stray = [{"agent_id": "00000000-0000-7000-8000-000000000000"}]
        body = {"name": "Feature", "steps": stray}
        refused = await signed_in.post("/projects/ATL/agent-workflows", json=body)
        assert refused.status_code == 422
        body["steps"] = _steps(agents, "PM")
        assert (await signed_in.post("/projects/ATL/agent-workflows", json=body)).status_code == 201
        assert (await signed_in.post("/projects/ATL/agent-workflows", json=body)).status_code == 409

    async def test_an_agent_in_a_workflow_cannot_be_deleted(
        self, signed_in: AsyncClient, agents: dict[str, str]
    ) -> None:
        await signed_in.post(
            "/projects/ATL/agent-workflows",
            json={"name": "Feature", "steps": _steps(agents, "PM")},
        )
        refused = await signed_in.delete(f"/agents/{agents['PM']}")
        assert refused.status_code == 409
        assert refused.json()["error"]["details"]["used_by"] == ["Feature"]
        assert (await signed_in.delete(f"/agents/{agents['UX']}")).status_code == 200


class TestACardsWayThrough:
    async def test_each_step_starts_after_the_last_and_gets_what_came_before(
        self, signed_in: AsyncClient, agents: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        await _start(signed_in, card, steps=_steps(agents, "PM", "UX", "Coding"))

        assert (await _play(signed_in))["run"]["agent_name"] == "PM"
        assert _states(await _flow(signed_in, card)) == ["done", "running", "ahead"]
        assert (await _play(signed_in))["run"]["agent_name"] == "UX"
        last = await _play(signed_in)
        assert last["run"]["agent_name"] == "Coding"
        assert [prior["agent_name"] for prior in last["handovers"]] == ["PM", "UX"]
        assert (await _flow(signed_in, card))["state"] == "done"
        assert await _claim(signed_in) is None

    async def test_a_step_to_approve_waits_and_the_note_reaches_the_next_agent(
        self, signed_in: AsyncClient, agents: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        await _start(signed_in, card, steps=_steps(agents, "PM", "Coding", approve="PM"))
        await _play(signed_in)
        flow = await _flow(signed_in, card)
        assert (flow["state"], _states(flow)) == ("waiting", ["done", "waiting", "ahead"])
        assert await _claim(signed_in) is None
        busy = await signed_in.post(f"/tasks/{card}/agent-runs", json={"agent_id": agents["UX"]})
        assert busy.status_code == 409

        assert (await _resume(signed_in, flow, note="Keep it small.")).status_code == 200
        following = await _play(signed_in)
        assert following["run"]["agent_name"] == "Coding"
        assert following["run"]["note"] == "Keep it small."

    async def test_a_step_can_be_sent_back(
        self, signed_in: AsyncClient, agents: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        await _start(signed_in, card, steps=_steps(agents, "PM", "Coding", approve="PM"))
        await _play(signed_in)
        await _resume(signed_in, await _flow(signed_in, card), again=True, note="No scope.")
        again = await _play(signed_in)
        assert (again["run"]["agent_name"], again["run"]["note"]) == ("PM", "No scope.")
        assert (await _flow(signed_in, card))["state"] == "waiting"

    async def test_a_failure_blocks_the_card_and_trying_again_unblocks_it(
        self, signed_in: AsyncClient, agents: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        await _start(signed_in, card, steps=_steps(agents, "PM", "Coding"))
        await _play(signed_in, "failed", error="No tokens left.")
        flow = await _flow(signed_in, card)
        assert flow["state"] == "failed"
        blocked = (await signed_in.get(f"/tasks/{card}")).json()
        assert blocked["status"] == "blocked"
        comments = await signed_in.get(f"/tasks/{card}/comments")
        assert "No tokens left." in comments.text
        assert await _claim(signed_in) is None

        assert (await _resume(signed_in, flow)).status_code == 409
        assert (await _resume(signed_in, flow, again=True)).status_code == 200
        assert (await signed_in.get(f"/tasks/{card}")).json()["status"] == "active"
        assert (await _play(signed_in))["run"]["agent_name"] == "PM"
        assert _states(await _flow(signed_in, card)) == ["done", "running"]

    async def test_a_runner_going_quiet_fails_the_workflow_too(
        self, signed_in: AsyncClient, agents: dict[str, str], session: AsyncSession
    ) -> None:
        card = await _card(signed_in)
        await _start(signed_in, card, steps=_steps(agents, "PM", "Coding"))
        await _claim(signed_in)
        long_ago = now() - agent_progress.SILENT_AFTER - timedelta(seconds=1)
        await session.execute(update(AgentRun).values(beat_at=long_ago))
        await session.commit()
        assert await _claim(signed_in) is None
        assert (await _flow(signed_in, card))["state"] == "failed"

    async def test_cancelling_either_way_stops_both(
        self, signed_in: AsyncClient, agents: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        flow = await _start(signed_in, card, steps=_steps(agents, "PM", "Coding"))
        ended = await signed_in.post(f"/agent-flows/{flow['id']}/cancel")
        assert ended.json()["state"] == "cancelled"
        assert await _claim(signed_in) is None

        await _start(signed_in, card, steps=_steps(agents, "PM", "Coding"))
        claimed = await _claim(signed_in)
        assert claimed is not None
        await signed_in.post(f"/agent-runs/{claimed['run']['id']}/cancel")
        assert (await _flow(signed_in, card))["state"] == "cancelled"
        assert (await signed_in.get(f"/tasks/{card}")).json()["status"] == "active"

    async def test_an_agent_deleted_mid_way_stops_it(
        self, signed_in: AsyncClient, agents: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        await _start(signed_in, card, steps=_steps(agents, "PM", "Coding"))
        await signed_in.delete(f"/agents/{agents['Coding']}")
        await _play(signed_in)
        assert (await _flow(signed_in, card))["state"] == "failed"

    async def test_one_or_the_other_has_to_be_given(
        self, signed_in: AsyncClient, agents: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        assert (await signed_in.post(f"/tasks/{card}/agent-flows", json={})).status_code == 422


def _agent(agents: dict[str, str], name: str, **more: Any) -> dict[str, Any]:
    return {"kind": "agent", "agent_id": agents[name], **more}


def _parallel(*branches: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "parallel", "branches": list(branches)}


HUMAN = {"kind": "human"}


class TestTrees:
    @pytest.fixture
    async def writer(self, signed_in: AsyncClient, agents: dict[str, str]) -> dict[str, str]:
        """Coding may edit files, and Tester run commands. PM and UX only read."""
        await signed_in.patch(f"/agents/{agents['Coding']}", json={"abilities": ["edit_files"]})
        made = await signed_in.post(
            "/projects/ATL/agents",
            json={"name": "Tester", "instructions": "Test.", "abilities": ["run_commands"]},
        )
        return {**agents, "Tester": made.json()["id"]}

    async def _finish(
        self, client: AsyncClient, claimed: dict[str, Any], state: str = "done"
    ) -> None:
        ended = await client.post(
            f"/agent-runs/{claimed['run']['id']}/finish", json={"state": state, "handover": "Ok."}
        )
        assert ended.status_code == 200, ended.text

    async def _claims(self, client: AsyncClient) -> dict[str, dict[str, Any]]:
        """Everything there is to claim, by agent."""
        found = {}
        while claimed := await _claim(client):
            found[claimed["run"]["agent_name"]] = claimed
        return found

    async def test_branches_go_on_at_once_and_the_step_after_waits_for_all(
        self, signed_in: AsyncClient, writer: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        both = _parallel([_agent(writer, "UX")], [_agent(writer, "Coding")])
        await _start(signed_in, card, steps=[both, _agent(writer, "PM")])
        on = await self._claims(signed_in)
        assert sorted(on) == ["Coding", "UX"]
        await self._finish(signed_in, on["UX"])
        assert await self._claims(signed_in) == {}
        await self._finish(signed_in, on["Coding"])
        assert list(await self._claims(signed_in)) == ["PM"]

    async def test_agents_that_change_files_take_turns(
        self, signed_in: AsyncClient, writer: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        both = _parallel([_agent(writer, "Coding")], [_agent(writer, "Tester", note="On Firefox.")])
        await _start(signed_in, card, steps=[both])
        on = await self._claims(signed_in)
        assert list(on) == ["Coding"]
        assert _states(await _flow(signed_in, card)) == ["running", "ahead"]
        await self._finish(signed_in, on["Coding"])
        on = await self._claims(signed_in)
        assert on["Tester"]["run"]["note"] == "On Firefox."
        await self._finish(signed_in, on["Tester"])
        assert (await _flow(signed_in, card))["state"] == "done"

    async def test_one_beside_a_writer_is_not_given_the_ability_later(
        self, signed_in: AsyncClient, writer: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        both = _parallel([_agent(writer, "UX")], [_agent(writer, "Coding")])
        await _start(signed_in, card, steps=[both])
        await signed_in.patch(
            f"/agents/{writer['UX']}", json={"abilities": ["edit_files", "move_cards"]}
        )
        on = await self._claims(signed_in)
        assert on["UX"]["agent"]["abilities"] == ["move_cards"]
        assert on["Coding"]["agent"]["abilities"] == ["edit_files"]

    async def test_one_branch_failing_stops_the_others_and_both_start_over(
        self, signed_in: AsyncClient, writer: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        both = _parallel(
            [_agent(writer, "UX")], [_agent(writer, "Coding"), _agent(writer, "Tester")]
        )
        await _start(signed_in, card, steps=[_agent(writer, "PM"), both])
        await _play(signed_in)
        on = await self._claims(signed_in)
        await self._finish(signed_in, on["UX"], "failed")
        beat = await signed_in.post(f"/agent-runs/{on['Coding']['run']['id']}/beat")
        assert beat.json()["state"] == "cancelled"
        flow = await _flow(signed_in, card)
        assert flow["state"] == "failed"
        assert _states(flow) == ["done", "failed", "stopped", "ahead"]
        assert (await signed_in.get(f"/tasks/{card}")).json()["status"] == "blocked"
        assert await self._claims(signed_in) == {}
        # Its runner reporting late changes nothing.
        await self._finish(signed_in, on["Coding"])
        assert (await _flow(signed_in, card))["state"] == "failed"

        assert (await _resume(signed_in, flow, again=True, note="Try.")).status_code == 200
        on = await self._claims(signed_in)
        assert on["UX"]["run"]["note"] == "Try."
        assert on["Coding"]["run"]["note"] is None

    async def test_cancelling_one_run_stops_every_branch(
        self, signed_in: AsyncClient, writer: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        both = _parallel([_agent(writer, "UX")], [_agent(writer, "Coding")])
        await _start(signed_in, card, steps=[both])
        on = await self._claims(signed_in)
        await signed_in.post(f"/agent-runs/{on['UX']['run']['id']}/cancel")
        assert (await _flow(signed_in, card))["state"] == "cancelled"
        runs = (await signed_in.get(f"/tasks/{card}/agent-runs")).json()["items"]
        assert {run["state"] for run in runs} == {"cancelled"}

    async def test_checks_in_two_branches_are_answered_by_number(
        self, signed_in: AsyncClient, writer: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        both = _parallel([_agent(writer, "UX"), HUMAN], [_agent(writer, "Coding"), HUMAN])
        await _start(signed_in, card, steps=[both, _agent(writer, "PM")])
        on = await self._claims(signed_in)
        await self._finish(signed_in, on["UX"])
        flow = await _flow(signed_in, card)
        # The other branch is still going, and this check can be answered meanwhile.
        assert (flow["state"], _states(flow)[1]) == ("running", "waiting")
        await self._finish(signed_in, on["Coding"])
        assert (await _resume(signed_in, flow)).status_code == 422
        assert (await _resume(signed_in, flow, step=1, note="Blue.")).status_code == 200
        assert await _claim(signed_in) is None
        assert (await _resume(signed_in, flow, step=1)).status_code == 409
        assert (await _resume(signed_in, flow, step=3, note="Small.")).status_code == 200
        assert (await _play(signed_in))["run"]["note"] == "Blue.\n\nSmall."

    async def test_a_check_after_branches_sends_back_the_last_of_each(
        self, signed_in: AsyncClient, writer: dict[str, str]
    ) -> None:
        card = await _card(signed_in)
        both = _parallel(
            [_agent(writer, "UX")], [_agent(writer, "Coding"), _agent(writer, "Tester")]
        )
        await _start(signed_in, card, steps=[HUMAN, both, HUMAN])
        flow = await _flow(signed_in, card)
        assert (await _resume(signed_in, flow, again=True)).status_code == 409
        await _resume(signed_in, flow)
        while claimed := await self._claims(signed_in):
            for each in claimed.values():
                await self._finish(signed_in, each)
        flow = await _flow(signed_in, card)
        assert (flow["state"], _states(flow)[-1]) == ("waiting", "waiting")
        await _resume(signed_in, flow, again=True, note="Wider.")
        on = await self._claims(signed_in)
        assert {name: each["run"]["note"] for name, each in on.items()} == {
            "UX": "Wider.",
            "Tester": "Wider.",
        }
        for each in on.values():
            await self._finish(signed_in, each)
        await _resume(signed_in, await _flow(signed_in, card))
        assert (await _flow(signed_in, card))["state"] == "done"

    async def test_a_workflow_within_another_is_written_out_when_a_card_starts(
        self, signed_in: AsyncClient, writer: dict[str, str]
    ) -> None:
        async def save(name: str, steps: list[dict[str, Any]], code: int = 201) -> dict[str, Any]:
            made = await signed_in.post(
                "/projects/ATL/agent-workflows", json={"name": name, "steps": steps}
            )
            assert made.status_code == code, made.text
            return dict(made.json())

        inner = await save("Review", [_agent(writer, "UX"), HUMAN])
        within = {"kind": "workflow", "workflow_id": inner["id"]}
        outer = await save("Feature", [_agent(writer, "PM"), within])
        assert outer["steps"][1]["name"] == "Review"

        # Neither itself, nor too long, nor taken away from under the other.
        url = f"/agent-workflows/{inner['id']}"
        loop = [_agent(writer, "UX"), {"kind": "workflow", "workflow_id": outer["id"]}]
        assert (await signed_in.patch(url, json={"steps": loop})).status_code == 422
        long = [_agent(writer, "UX")] * 30
        assert (await signed_in.patch(url, json={"steps": long})).status_code == 422
        refused = await signed_in.delete(url)
        assert refused.json()["error"]["details"]["used_by"] == ["Feature"]
        await save("Nobody", [HUMAN], 422)
        await save("One branch", [_parallel([_agent(writer, "UX")])], 422)
        assert (await signed_in.get("/projects/ATL/agent-workflows")).json()["items"][1][
            "steps"
        ] == inner["steps"]

        card = await _card(signed_in)
        flow = await _start(signed_in, card, workflow_id=outer["id"])
        assert [step["name"] for step in flow["steps"]] == ["PM", "UX", None]

    async def test_an_agent_in_a_branch_cannot_be_deleted(
        self, signed_in: AsyncClient, writer: dict[str, str]
    ) -> None:
        both = _parallel([_agent(writer, "UX")], [_agent(writer, "Coding")])
        await signed_in.post(
            "/projects/ATL/agent-workflows", json={"name": "Both", "steps": [both]}
        )
        assert (await signed_in.delete(f"/agents/{writer['UX']}")).status_code == 409

    async def test_a_runner_can_ask_for_one_cards_runs_only(
        self, signed_in: AsyncClient, writer: dict[str, str]
    ) -> None:
        first, second = await _card(signed_in), await _card(signed_in)
        for card in (first, second):
            await _start(signed_in, card, steps=[_agent(writer, "PM")])
        wanted = (await signed_in.get(f"/tasks/{second}")).json()["id"]
        offer = {"harnesses": ["claude"], "task_id": wanted}
        answer = await signed_in.post("/projects/ATL/agent-runs/claim", json=offer)
        assert answer.json()["claimed"]["run"]["task_reference"] == second


def _database(client: AsyncClient) -> Database:
    transport = client._transport
    assert isinstance(transport, ASGITransport)
    return cast("Database", transport.app.state.database)  # type: ignore[attr-defined]


async def _matched(client: AsyncClient) -> None:
    await hooks.match_pending(_database(client))


class TestTriggers:
    @pytest.fixture
    async def columns(self, signed_in: AsyncClient, agents: dict[str, str]) -> list[str]:
        found = (await signed_in.get("/projects/ATL/columns")).json()
        return [str(row["id"]) for row in found["columns"]]

    async def _trigger(self, client: AsyncClient, **body: Any) -> dict[str, Any]:
        made = await client.post("/projects/ATL/agent-triggers", json={"name": "On review", **body})
        assert made.status_code == 201, made.text
        await _matched(client)
        return dict(made.json())

    async def _move(self, client: AsyncClient, card: str, column: str) -> None:
        moved = await client.post(f"/tasks/{card}/move", json={"column_id": column, "position": 0})
        assert moved.status_code == 200, moved.text
        await _matched(client)

    async def test_arriving_with_a_pull_request_starts_the_agent(
        self, signed_in: AsyncClient, agents: dict[str, str], columns: list[str]
    ) -> None:
        await self._trigger(
            signed_in, to_column_id=columns[1], needs_pr=True, agent_id=agents["UX"]
        )
        without, with_one = await _card(signed_in), await _card(signed_in, pr_refs=[PR])
        await self._move(signed_in, without, columns[1])
        await self._move(signed_in, with_one, columns[1])
        assert await _flows(signed_in, without) == []
        [flow] = await _flows(signed_in, with_one)
        assert (flow["name"], flow["state"], flow["triggered"]) == ("On review", "running", True)

        # The pull request may come second. A later edit is not a second arrival.
        await signed_in.patch(f"/tasks/{without}", json={"pr_refs": [PR]})
        await _matched(signed_in)
        assert len(await _flows(signed_in, without)) == 1
        await _play(signed_in)
        await _play(signed_in)
        await signed_in.patch(f"/tasks/{without}", json={"title": "Renamed"})
        await _matched(signed_in)
        assert len(await _flows(signed_in, without)) == 1

    async def test_it_waits_for_the_agent_that_moved_the_card(
        self, signed_in: AsyncClient, agents: dict[str, str], columns: list[str]
    ) -> None:
        await self._trigger(signed_in, to_column_id=columns[1], agent_id=agents["UX"])
        card = await _card(signed_in)
        await signed_in.post(f"/tasks/{card}/agent-runs", json={"agent_id": agents["Coding"]})
        claimed = await _claim(signed_in)
        assert claimed is not None
        await self._move(signed_in, card, columns[1])
        assert (await _flow(signed_in, card))["state"] == "pending"

        await signed_in.post(f"/agent-runs/{claimed['run']['id']}/finish", json={"state": "done"})
        assert (await _flow(signed_in, card))["state"] == "running"
        assert (await _play(signed_in))["run"]["agent_name"] == "UX"

    async def test_its_own_agents_move_does_not_start_it_again(
        self, signed_in: AsyncClient, agents: dict[str, str], columns: list[str]
    ) -> None:
        await self._trigger(signed_in, to_column_id=columns[1], agent_id=agents["UX"])
        card = await _card(signed_in)
        await self._move(signed_in, card, columns[1])
        await self._move(signed_in, card, columns[0])
        await self._move(signed_in, card, columns[1])
        assert len(await _flows(signed_in, card)) == 1

    async def test_a_card_is_given_only_so_many_in_a_day(
        self, signed_in: AsyncClient, agents: dict[str, str], columns: list[str]
    ) -> None:
        await self._trigger(signed_in, to_column_id=columns[1], agent_id=agents["UX"])
        card = await _card(signed_in)
        for _ in range(agent_flows.TRIGGERED_PER_DAY + 1):
            await self._move(signed_in, card, columns[1])
            while await _claim(signed_in):
                [run] = (await signed_in.get(f"/tasks/{card}/agent-runs?limit=1")).json()["items"]
                await signed_in.post(f"/agent-runs/{run['id']}/finish", json={"state": "done"})
            await self._move(signed_in, card, columns[0])
        assert len(await _flows(signed_in, card)) == agent_flows.TRIGGERED_PER_DAY

    async def test_a_workflow_starts_on_a_new_card_and_off_means_off(
        self, signed_in: AsyncClient, agents: dict[str, str], columns: list[str]
    ) -> None:
        workflow = await signed_in.post(
            "/projects/ATL/agent-workflows",
            json={"name": "Feature", "steps": _steps(agents, "PM", "Coding")},
        )
        trigger = await self._trigger(
            signed_in, to_column_id=columns[0], workflow_id=workflow.json()["id"]
        )
        card = await _card(signed_in)
        await _matched(signed_in)
        assert (await _flow(signed_in, card))["name"] == "Feature"

        in_use = await signed_in.delete(f"/agent-workflows/{workflow.json()['id']}")
        assert in_use.status_code == 409
        await signed_in.patch(f"/agent-triggers/{trigger['id']}", json={"enabled": False})
        quiet = await _card(signed_in)
        await _matched(signed_in)
        assert await _flows(signed_in, quiet) == []

    async def test_it_starts_one_thing_in_a_column_that_exists(
        self, signed_in: AsyncClient, agents: dict[str, str], columns: list[str]
    ) -> None:
        for body in (
            {"to_column_id": columns[0]},
            {"to_column_id": agents["UX"], "agent_id": agents["UX"]},
        ):
            refused = await signed_in.post(
                "/projects/ATL/agent-triggers", json={"name": "Bad", **body}
            )
            assert refused.status_code == 422

    async def test_changing_the_target_replaces_the_other_kind(
        self, signed_in: AsyncClient, agents: dict[str, str], columns: list[str]
    ) -> None:
        workflow = await signed_in.post(
            "/projects/ATL/agent-workflows", json={"name": "F", "steps": _steps(agents, "PM")}
        )
        trigger = await self._trigger(signed_in, to_column_id=columns[1], agent_id=agents["UX"])
        changed = await signed_in.patch(
            f"/agent-triggers/{trigger['id']}", json={"workflow_id": workflow.json()["id"]}
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["agent_id"] is None

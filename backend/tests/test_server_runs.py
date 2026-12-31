"""Team agents on our own servers: whose key, which repository, and what the
agent's token can reach."""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from pydantic import SecretStr, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import run_tokens
from app.config import Settings
from app.core.clock import now
from app.core.crypto import cipher_for
from app.db import Database
from app.models import AgentCredential, AgentRun, ApiToken, ProjectServer
from app.realtime import auth
from app.services import agent_progress
from app.services.reseal import reseal
from tests import ws
from tests.conftest import client_for, client_on, open_account, put_members, sign_in

DISPATCHER = "dispatcher-token-of-at-least-32-characters"
CLAUDE_KEY = "sk-ant-api03-aditi-own-key-0001"
COLLEAGUE_KEY = "sk-ant-api03-a-colleagues-key-0004"
SHARED_KEY = "sk-ant-api03-the-projects-key-0005"
CODEX_KEY = "sk-proj-aditi-own-key-000000002"
REPO_TOKEN = "github_pat_atlas_only_00000003"
SERVER = {"repo_url": "https://github.com/acme/atlas", "repo_token": REPO_TOKEN}
ADITI: dict[str, object] = {
    "name": "Aditi K",
    "kind": "team",
    "title": "Backend engineer",
    "responsibilities": "Payments.",
}


@pytest.fixture
async def web(settings: Settings, database: Database) -> AsyncIterator[AsyncClient]:
    """Somebody signed in where a dispatcher is set up."""
    configured = settings.model_copy(update={"dispatcher_token": SecretStr(DISPATCHER)})
    async with client_for(configured, database) as http:
        yield await sign_in(http)


@pytest.fixture
async def bare(web: AsyncClient) -> AsyncIterator[AsyncClient]:
    """The same deployment, with no credential of its own."""
    app: FastAPI = web.app  # type: ignore[attr-defined]
    async with client_on(app) as http:
        yield http


@pytest.fixture
async def card(web: AsyncClient) -> str:
    await web.post("/projects", json={"key": "ATL", "name": "Atlas"})
    return await _card(web)


async def _card(web: AsyncClient, project: str = "ATL") -> str:
    me = (await web.get("/me")).json()["person"]["id"]
    made = await web.post(
        f"/projects/{project}/tasks",
        json={"title": "Settings", "description": "A page.", "type": "feature", "assignee_id": me},
    )
    assert made.status_code == 201, made.text
    return str(made.json()["reference"])


async def _agent(web: AsyncClient, name: str = "Coding", **fields: Any) -> str:
    made = await web.post(
        "/projects/ATL/agents", json={"name": name, "instructions": "Build it.", **fields}
    )
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


async def _set_up(web: AsyncClient) -> None:
    saved = await web.put("/projects/ATL/server", json=SERVER)
    assert saved.status_code == 200, saved.text
    saved = await web.put("/me/agent-credentials/claude", json={"api_key": CLAUDE_KEY})
    assert saved.status_code == 200, saved.text


async def _queue(web: AsyncClient, card: str, agent: str) -> Response:
    return await web.post(f"/tasks/{card}/agent-runs", json={"agent_id": agent, "place": "server"})


async def _claim(bare: AsyncClient) -> dict[str, Any] | None:
    answer = await bare.post("/dispatcher/claim", headers=_bearer(DISPATCHER))
    assert answer.status_code == 200, answer.text
    claimed: dict[str, Any] | None = answer.json()["claimed"]
    return claimed


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _runs(web: AsyncClient, card: str) -> list[dict[str, Any]]:
    return list((await web.get(f"/tasks/{card}/agent-runs")).json()["items"])


async def _started(web: AsyncClient, bare: AsyncClient, card: str) -> dict[str, Any]:
    await _set_up(web)
    assert (await _queue(web, card, await _agent(web))).status_code == 201
    job = await _claim(bare)
    assert job is not None
    return job


class TestProjectServer:
    async def test_the_token_is_kept_sealed_and_never_returned(
        self, web: AsyncClient, card: str, session: AsyncSession
    ) -> None:
        before = (await web.get("/projects/ATL/server")).json()
        assert (before["available"], before["enabled"]) == (True, False)
        saved = await web.put("/projects/ATL/server", json=SERVER)
        assert (saved.json()["enabled"], saved.json()["token_hint"]) == (True, "0003")
        assert REPO_TOKEN not in saved.text
        assert REPO_TOKEN not in (await web.get("/projects/ATL/server")).text
        row = await session.scalar(select(ProjectServer))
        assert row is not None
        assert REPO_TOKEN.encode() not in row.token_ciphertext

    async def test_a_saved_token_is_not_carried_to_another_repository(
        self, web: AsyncClient, card: str
    ) -> None:
        await web.put("/projects/ATL/server", json=SERVER)
        same = await web.put(
            "/projects/ATL/server",
            json={"repo_url": SERVER["repo_url"], "enabled": False, "base_branch": "staging"},
        )
        assert (same.json()["enabled"], same.json()["base_branch"]) == (False, "staging")
        other = await web.put(
            "/projects/ATL/server", json={"repo_url": "https://github.com/acme/other"}
        )
        assert other.status_code == 422

    @pytest.mark.parametrize(
        "change",
        [
            {"repo_url": "https://evil.example/acme/atlas"},
            {"repo_url": "https://github.com@evil.example/acme/atlas"},
            {"repo_url": "http://github.com/acme/atlas"},
            {"repo_url": "https://github.com/acme/atlas\n"},
            {"base_branch": "--upload-pack=x"},
        ],
    )
    async def test_an_address_that_is_not_a_github_repository_is_refused(
        self, web: AsyncClient, card: str, change: dict[str, str]
    ) -> None:
        saved = await web.put("/projects/ATL/server", json={**SERVER, **change})
        if change.get("repo_url", "").endswith("\n"):
            assert saved.json()["repo_url"] == SERVER["repo_url"]
        else:
            assert saved.status_code == 422
            assert REPO_TOKEN not in saved.text

    async def test_only_an_admin_sets_it(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await _join(web, bare)
        assert (await bare.get("/projects/ATL/server")).status_code == 200
        assert (await bare.put("/projects/ATL/server", json=SERVER)).status_code == 403
        assert (await bare.delete("/projects/ATL/server")).status_code == 403

    async def test_it_cannot_be_on_where_nothing_would_start_a_run(
        self, signed_in: AsyncClient
    ) -> None:
        await signed_in.post("/projects", json={"key": "ATL", "name": "Atlas"})
        assert (await signed_in.get("/projects/ATL/server")).json()["available"] is False
        refused = await signed_in.put("/projects/ATL/server", json=SERVER)
        assert refused.json()["error"]["reason"] == "server_runs_off"
        assert (await signed_in.post("/dispatcher/claim")).status_code == 404


async def _join(web: AsyncClient, bare: AsyncClient) -> None:
    """Sign ``bare`` in as Aditi, a member of ATL who does not administer it."""
    person, token = await open_account(web, ADITI, "aditi@example.com")
    accepted = await bare.post(
        "/auth/accept-invite", json={"token": token, "password": "a-long-enough-password"}
    )
    assert accepted.status_code == 200, accepted.text
    await put_members(web, "ATL", [person["id"]])


class TestKeys:
    async def test_a_key_is_replaced_hinted_at_and_deleted(
        self, web: AsyncClient, session: AsyncSession
    ) -> None:
        await web.put("/me/agent-credentials/claude", json={"api_key": CLAUDE_KEY + "old"})
        saved = await web.put("/me/agent-credentials/claude", json={"api_key": CLAUDE_KEY})
        assert CLAUDE_KEY not in saved.text
        [listed] = (await web.get("/me/agent-credentials")).json()
        assert (listed["harness"], listed["secret_hint"]) == ("claude", "0001")
        row = await session.scalar(select(AgentCredential))
        assert row is not None
        assert CLAUDE_KEY.encode() not in row.secret_ciphertext
        assert (await web.delete("/me/agent-credentials/claude")).status_code == 200
        assert (await web.get("/me/agent-credentials")).json() == []
        assert (await web.delete("/me/agent-credentials/claude")).status_code == 404

    @pytest.mark.parametrize(
        ("harness", "key"),
        [
            ("claude", "sk-ant-oat01-a-subscription-token"),
            ("claude", CODEX_KEY),
            ("codex", CLAUDE_KEY),
            ("gemini", "AIza-something-long-enough"),
            ("claude", "sk-ant-short"),
        ],
    )
    async def test_what_is_not_a_key_for_it_is_refused(
        self, web: AsyncClient, harness: str, key: str
    ) -> None:
        refused = await web.put(f"/me/agent-credentials/{harness}", json={"api_key": key})
        assert refused.status_code == 422
        assert key not in refused.text

    async def test_a_colleague_sees_only_their_own(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await _set_up(web)
        await _join(web, bare)
        assert (await bare.get("/me/agent-credentials")).json() == []

    async def test_an_api_token_cannot_change_them(
        self, web: AsyncClient, bare: AsyncClient
    ) -> None:
        minted = await web.post("/tokens", json={"name": "bot", "scopes": ["read", "write"]})
        refused = await bare.put(
            "/me/agent-credentials/claude",
            json={"api_key": CLAUDE_KEY},
            headers=_bearer(minted.json()["token"]),
        )
        assert refused.status_code == 403


class TestSharedKeys:
    """One key for the whole project, given by its admin."""

    URL = "/projects/ATL/agent-credentials/claude"

    async def test_it_runs_a_member_who_has_none(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await web.put("/projects/ATL/server", json=SERVER)
        saved = await web.put(self.URL, json={"api_key": SHARED_KEY})
        assert (saved.status_code, saved.json()["secret_hint"]) == (200, "0005")
        await _join(web, bare)
        listed = await bare.get("/projects/ATL/agent-credentials")
        assert [found["harness"] for found in listed.json()] == ["claude"]
        assert SHARED_KEY not in saved.text + listed.text
        assert (await bare.get("/me/agent-credentials")).json() == []
        assert (await _queue(bare, card, await _agent(web))).status_code == 201
        job = await _claim(bare)
        assert job is not None
        assert job["api_key"] == SHARED_KEY

    async def test_somebodys_own_key_comes_first(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await web.put(self.URL, json={"api_key": SHARED_KEY})
        await web.put("/projects/ATL/server", json=SERVER)
        await web.put("/me/agent-credentials/codex", json={"api_key": CODEX_KEY})
        await _queue(web, card, await _agent(web))
        job = await _claim(bare)
        assert job is not None
        # Claude is tried first, but only among keys of the same owner.
        assert (job["run"]["harness"], job["api_key"]) == ("codex", CODEX_KEY)

    async def test_it_is_for_that_project_alone(self, web: AsyncClient, card: str) -> None:
        await web.post("/projects", json={"key": "OTH", "name": "Other"})
        await web.put("/projects/OTH/agent-credentials/claude", json={"api_key": SHARED_KEY})
        await web.put("/projects/ATL/server", json=SERVER)
        refused = await _queue(web, card, await _agent(web))
        assert refused.json()["error"]["reason"] == "agent_key_missing"

    async def test_only_an_admin_in_the_web_app_changes_it(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        minted = await web.post("/tokens", json={"name": "CLI", "scopes": ["read", "write"]})
        bare.headers.update(_bearer(minted.json()["token"]))
        assert (await bare.put(self.URL, json={"api_key": SHARED_KEY})).status_code == 403
        del bare.headers["Authorization"]
        await _join(web, bare)
        assert (await bare.put(self.URL, json={"api_key": SHARED_KEY})).status_code == 403
        await web.put(self.URL, json={"api_key": SHARED_KEY})
        assert (await bare.delete(self.URL)).status_code == 403
        assert (await web.delete(self.URL)).status_code == 200
        assert (await web.delete(self.URL)).status_code == 404


class TestQueueing:
    async def test_what_is_missing_is_said_at_once(self, web: AsyncClient, card: str) -> None:
        agent = await _agent(web)
        assert (await _queue(web, card, agent)).json()["error"]["reason"] == "server_runs_off"
        await web.put("/projects/ATL/server", json=SERVER)
        assert (await _queue(web, card, agent)).json()["error"]["reason"] == "agent_key_missing"
        await web.put("/me/agent-credentials/codex", json={"api_key": CODEX_KEY})
        only_claude = await _agent(web, "Claude only", harness="claude")
        refused = await _queue(web, card, only_claude)
        assert refused.json()["error"]["details"]["harnesses"] == ["claude"]
        elsewhere = await _agent(web, "Gemini", harness="gemini")
        assert (await _queue(web, card, elsewhere)).status_code == 422
        assert (await _queue(web, card, agent)).json()["place"] == "server"

    async def test_a_laptop_and_the_server_never_take_each_others(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await _set_up(web)
        agent = await _agent(web)
        await _queue(web, card, agent)
        laptop = await web.post(
            "/projects/ATL/agent-runs/claim", json={"harnesses": ["claude"], "anyone": True}
        )
        assert laptop.json()["claimed"] is None
        [waiting] = (await web.get("/projects/ATL/server/runs")).json()["items"]
        await web.post(f"/agent-runs/{waiting['id']}/cancel")
        own = await web.post(f"/tasks/{card}/agent-runs", json={"agent_id": agent})
        assert own.json()["place"] == "machine"
        assert await _claim(bare) is None
        assert (await web.get("/projects/ATL/server/runs")).json()["items"] == []


class TestDispatcher:
    async def test_it_alone_is_let_in(self, web: AsyncClient, bare: AsyncClient) -> None:
        assert (await web.post("/dispatcher/claim")).status_code == 401
        assert (await bare.post("/dispatcher/claim")).status_code == 401
        wrong = await bare.post("/dispatcher/claim", headers=_bearer(DISPATCHER + "x"))
        assert wrong.status_code == 401

    async def test_a_run_is_handed_over_with_all_it_needs(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        job = await _started(web, bare, card)
        assert (job["run"]["state"], job["run"]["harness"]) == ("running", "claude")
        assert job["api_key"] == CLAUDE_KEY
        assert job["repo"] == {
            "url": SERVER["repo_url"],
            "base_branch": "main",
            "token": REPO_TOKEN,
        }
        assert job["time_limit_seconds"] == 7200
        assert await _claim(bare) is None

    async def test_no_more_run_at_once_than_there_are_slots(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await _set_up(web)
        agent = await _agent(web)
        for reference in (card, await _card(web), await _card(web)):
            assert (await _queue(web, reference, agent)).status_code == 201
        first, second = await _claim(bare), await _claim(bare)
        assert first is not None
        assert second is not None
        assert await _claim(bare) is None
        await bare.post(
            f"/dispatcher/runs/{first['run']['id']}/fail",
            json={"error": "Out of memory."},
            headers=_bearer(DISPATCHER),
        )
        assert await _claim(bare) is not None

    async def test_one_that_can_no_longer_start_fails_with_the_reason(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await _set_up(web)
        await _queue(web, card, await _agent(web))
        await web.delete("/me/agent-credentials/claude")
        assert await _claim(bare) is None
        [run] = await _runs(web, card)
        assert run["state"] == "failed"
        assert "needs an API key" in run["error"]

    async def test_somebody_taken_off_the_project_has_nothing_started(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await web.put("/projects/ATL/server", json=SERVER)
        await _join(web, bare)
        await bare.put("/me/agent-credentials/claude", json={"api_key": CLAUDE_KEY})
        assert (await _queue(bare, card, await _agent(web))).status_code == 201
        await put_members(web, "ATL", [])
        assert await _claim(bare) is None
        [run] = await _runs(web, card)
        assert (run["state"], run["requested_by_name"]) == ("failed", "Aditi K")

    async def test_a_container_that_vanished_gives_its_slot_back(
        self, web: AsyncClient, bare: AsyncClient, card: str, session: AsyncSession
    ) -> None:
        job = await _started(web, bare, card)
        await session.execute(
            update(AgentRun).values(
                beat_at=now() - agent_progress.SILENT_AFTER - timedelta(seconds=1)
            )
        )
        await session.commit()
        kept = await bare.post(
            f"/dispatcher/runs/{job['run']['id']}/beat", headers=_bearer(DISPATCHER)
        )
        assert kept.json()["state"] == "running"
        await session.execute(
            update(AgentRun).values(
                beat_at=now() - agent_progress.SILENT_AFTER - timedelta(seconds=1)
            )
        )
        await session.commit()
        assert await _claim(bare) is None
        assert (await _runs(web, card))[0]["state"] == "failed"

    async def test_it_does_not_overrule_how_the_agent_said_it_went(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        job = await _started(web, bare, card)
        run = job["run"]["id"]
        done = await bare.post(
            f"/agent-runs/{run}/finish", json={"state": "done"}, headers=_bearer(job["run_token"])
        )
        assert done.json()["state"] == "done"
        late = await bare.post(
            f"/dispatcher/runs/{run}/fail",
            json={"error": "Exited."},
            headers=_bearer(DISPATCHER),
        )
        assert late.json()["state"] == "done"


class TestLineups:
    async def test_every_step_runs_on_the_server(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await _set_up(web)
        steps = [{"agent_id": await _agent(web, name)} for name in ("UX", "Coding")]
        started = await web.post(
            f"/tasks/{card}/agent-flows", json={"steps": steps, "place": "server"}
        )
        assert started.json()["place"] == "server"
        first = await _claim(bare)
        assert first is not None
        await bare.post(
            f"/agent-runs/{first['run']['id']}/finish",
            json={"state": "done", "handover": "A design."},
            headers=_bearer(first["run_token"]),
        )
        second = await _claim(bare)
        assert second is not None
        assert second["run"]["agent_name"] == "Coding"
        assert second["handovers"] == [{"agent_name": "UX", "handover": "A design."}]

    async def test_a_step_without_a_key_stops_it_before_it_starts(
        self, web: AsyncClient, card: str
    ) -> None:
        await _set_up(web)
        steps = [
            {"agent_id": await _agent(web, "UX")},
            {"agent_id": await _agent(web, "Coding", harness="codex")},
        ]
        refused = await web.post(
            f"/tasks/{card}/agent-flows", json={"steps": steps, "place": "server"}
        )
        assert refused.json()["error"]["reason"] == "agent_key_missing"

    async def test_a_step_done_again_is_paid_for_by_whoever_asked(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await _set_up(web)
        await _join(web, bare)
        steps = [
            {"agent_id": await _agent(web, "UX"), "approve": True},
            {"agent_id": await _agent(web, "Coding")},
        ]
        flow = (
            await web.post(f"/tasks/{card}/agent-flows", json={"steps": steps, "place": "server"})
        ).json()
        again = f"/agent-flows/{flow['id']}/resume"
        assert await self._done(bare) == CLAUDE_KEY

        refused = await bare.post(again, json={"again": True})
        assert refused.json()["error"]["reason"] == "agent_key_missing"
        await bare.put("/me/agent-credentials/claude", json={"api_key": COLLEAGUE_KEY})
        assert (await bare.post(again, json={"again": True})).status_code == 200
        assert await self._done(bare) == COLLEAGUE_KEY

        # Approving it is not asking for it: what follows is the starter's.
        assert (await bare.post(again, json={})).status_code == 200
        assert await self._done(bare) == CLAUDE_KEY

    async def test_a_failed_step_done_again_is_too(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await _set_up(web)
        await _join(web, bare)
        await bare.put("/me/agent-credentials/claude", json={"api_key": COLLEAGUE_KEY})
        steps = [{"agent_id": await _agent(web, "UX")}, {"agent_id": await _agent(web, "Coding")}]
        flow = (
            await web.post(f"/tasks/{card}/agent-flows", json={"steps": steps, "place": "server"})
        ).json()
        assert await self._done(bare, state="failed", error="No.") == CLAUDE_KEY
        await bare.post(f"/agent-flows/{flow['id']}/resume", json={"again": True})
        assert await self._done(bare) == COLLEAGUE_KEY
        assert await self._done(bare) == CLAUDE_KEY

    async def test_on_a_laptop_it_stays_with_the_starter(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await _join(web, bare)
        me = (await web.get("/me")).json()["person"]["id"]
        flow = (
            await web.post(
                f"/tasks/{card}/agent-flows",
                json={"steps": [{"agent_id": await _agent(web)}]},
            )
        ).json()
        [run] = await _runs(web, card)
        claimed = await web.post("/projects/ATL/agent-runs/claim", json={"harnesses": ["claude"]})
        assert claimed.status_code == 200, claimed.text
        await web.post(f"/agent-runs/{run['id']}/finish", json={"state": "failed", "error": "No."})
        done = await bare.post(f"/agent-flows/{flow['id']}/resume", json={"again": True})
        assert done.status_code == 200, done.text
        assert (await _runs(web, card))[0]["requested_by"] == me

    @staticmethod
    async def _done(bare: AsyncClient, **how: str) -> str:
        """Play the run whose turn it is, and say whose key it was given."""
        job = await _claim(bare)
        assert job is not None
        ended = await bare.post(
            f"/agent-runs/{job['run']['id']}/finish",
            json={"state": "done", **how},
            headers=_bearer(job["run_token"]),
        )
        assert ended.status_code == 200, ended.text
        return str(job["api_key"])

    async def test_a_rule_is_saved_only_by_somebody_whose_key_it_can_use(
        self, web: AsyncClient, card: str
    ) -> None:
        column = (await web.get(f"/tasks/{card}")).json()["column_id"]
        rule = {
            "name": "Build it",
            "to_column_id": column,
            "agent_id": await _agent(web),
            "place": "server",
        }
        refused = await web.post("/projects/ATL/agent-triggers", json=rule)
        assert refused.json()["error"]["reason"] == "server_runs_off"
        await _set_up(web)
        saved = await web.post("/projects/ATL/agent-triggers", json=rule)
        assert saved.json()["place"] == "server"
        await web.delete("/me/agent-credentials/claude")
        off = await web.patch(f"/agent-triggers/{saved.json()['id']}", json={"enabled": False})
        assert off.status_code == 200


class TestRunToken:
    async def test_it_works_the_card(self, web: AsyncClient, bare: AsyncClient, card: str) -> None:
        bare.headers.update(_bearer((await _started(web, bare, card))["run_token"]))
        assert (await bare.get(f"/tasks/{card}")).status_code == 200
        assert (await bare.get("/me")).status_code == 200
        said = await bare.post(f"/tasks/{card}/comments", json={"body": "On it."})
        assert said.status_code == 201, said.text

    async def test_it_reaches_no_other_project(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        await web.post("/projects", json={"key": "SEC", "name": "Secret"})
        other = await _card(web, "SEC")
        bare.headers.update(_bearer((await _started(web, bare, card))["run_token"]))
        assert (await bare.get("/projects/SEC")).status_code == 404
        assert (await bare.get(f"/tasks/{other}")).status_code == 404
        assert [found["key"] for found in (await bare.get("/projects")).json()["items"]] == ["ATL"]
        assert other not in (await bare.get("/activity")).text

    async def test_it_can_neither_approve_nor_widen_itself(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        """Its person administers the project, and that must not help it."""
        job = await _started(web, bare, card)
        bare.headers.update(_bearer(job["run_token"]))
        nothing = "00000000-0000-7000-8000-000000000000"
        for method, path in (
            ("GET", "/people"),
            ("GET", "/tokens"),
            ("POST", "/tokens"),
            ("GET", "/projects/ATL/vault/trees"),
            ("GET", "/projects/ATL/hooks"),
            ("PUT", "/projects/ATL/server"),
            ("GET", "/me/agent-credentials"),
            ("POST", f"/tasks/{card}/agent-runs"),
            ("POST", f"/tasks/{card}/agent-flows"),
            ("POST", f"/agent-flows/{nothing}/resume"),
            ("PATCH", f"/agents/{job['agent']['id']}"),
            ("POST", f"/tasks/{card}/agent-prompts/{nothing}/answer"),
            ("DELETE", f"/tasks/{card}"),
        ):
            answer = await bare.request(method, path, json={} if method != "GET" else None)
            assert answer.status_code == 403, (method, path, answer.text)

    async def test_it_holds_its_agents_socket_and_no_board_s(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        job = await _started(web, bare, card)
        headers = [(b"authorization", f"Bearer {job['run_token']}".encode())]
        app = web.app  # type: ignore[attr-defined]
        async with ws.connect(
            app, "/api/v1/agent-sessions/a-session-of-its-own/ws", headers=headers
        ) as socket:
            assert (await socket.receive_json())["type"] == "ready"
        async with ws.connect(app, "/api/v1/projects/ATL/board/ws", headers=headers) as socket:
            assert await socket.expect_close() == auth.FORBIDDEN

    async def test_only_it_reports_on_its_run(
        self, web: AsyncClient, bare: AsyncClient, card: str
    ) -> None:
        job = await _started(web, bare, card)
        path = f"/agent-runs/{job['run']['id']}/finish"
        assert (await web.post(path, json={"state": "done"})).status_code == 403
        await _queue(web, await _card(web), job["agent"]["id"])
        other = await _claim(bare)
        assert other is not None
        crossed = await bare.post(path, json={"state": "done"}, headers=_bearer(other["run_token"]))
        assert crossed.status_code == 403

    async def test_it_ends_shortly_after_its_run(
        self, web: AsyncClient, bare: AsyncClient, card: str, session: AsyncSession
    ) -> None:
        job = await _started(web, bare, card)
        await web.post(f"/agent-runs/{job['run']['id']}/cancel")
        bare.headers.update(_bearer(job["run_token"]))
        beat = await bare.post(f"/agent-runs/{job['run']['id']}/beat")
        assert beat.json()["state"] == "cancelled"
        token = await session.scalar(select(ApiToken).where(ApiToken.run_id.is_not(None)))
        assert token is not None
        assert token.expires_at is not None
        assert token.expires_at < now() + timedelta(minutes=6)
        assert (await web.get("/tokens")).json()["items"] == []

    def test_every_route_open_to_it_exists(self, app: FastAPI) -> None:
        paths = app.openapi()["paths"]
        for method, path in run_tokens.ALLOWED:
            if method != run_tokens.SOCKET:
                assert method.lower() in paths[f"/api/v1{path}"], (method, path)


async def test_the_keys_move_with_a_rotation(
    web: AsyncClient, bare: AsyncClient, card: str, settings: Settings, database: Database
) -> None:
    await _set_up(web)
    new = base64.urlsafe_b64encode(b"n" * 32).decode()
    report = await reseal(database, cipher_for((*settings.vault_keyring, (2, new))))
    assert (report.resealed["agent_credential"], report.resealed["project_server"]) == (1, 1)
    assert not report.unreadable
    assert report.retirable == (1,)


def test_a_guessable_dispatcher_token_is_refused() -> None:
    with pytest.raises(ValidationError):
        Settings(dispatcher_token=SecretStr("short"))

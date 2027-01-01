"""``cylist server-run``: the three steps of a run on the server, with real
repositories, a real harness process, and an agent that cannot be trusted."""

from __future__ import annotations

import asyncio
import base64
import http.server
import json
import shlex
import stat
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from cylist_cli import clones, config, server_run, session_link, team_runner
from cylist_cli.context import Context
from cylist_cli.errors import CylistError
from cylist_cli.harnesses import HARNESSES
from tests import fake_api
from tests.test_runner import FakeSocket
from tests.test_team_runner import FAKE, RUN_ID, git

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="Only ever run in a Linux container."
)

REPO_TOKEN = "github_pat_of_the_repository"
MODEL_KEY = "sk-ant-api03-somebodys-own"
RUN_TOKEN = "cyl_the_runs_own"
PR_URL = "https://github.com/acme/atlas/pull/7"


class World:
    """GitHub, Cylist and one server's disk."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.patch = monkeypatch
        self.remote = root / "github" / "acme" / "atlas"
        self.finished: list[dict[str, Any]] = []
        self.finish_status = [200]
        self.card: dict[str, Any] = {**fake_api.TASK_ONE, "pr_refs": []}
        self.pulls: list[dict[str, Any]] = []
        self.github_says = 201
        self.abilities = ["edit_files", "run_commands"]
        self.instructions = "Build it."
        self.limit = 60.0

        self.remote.mkdir(parents=True)
        git(self.remote, "init", "-q", "--bare", "-b", "main")
        self.seed = root / "seed"
        git(root, "clone", "-q", str(self.remote), str(self.seed))
        git(self.seed, "commit", "-q", "--allow-empty", "-m", "start")
        git(self.seed, "push", "-q", "origin", "HEAD:main")

        monkeypatch.setattr(server_run, "GITHUB", f"{root}/github/")
        monkeypatch.setattr(server_run, "FINISH_WAIT", 0)
        monkeypatch.setattr(team_runner, "BEAT_SECONDS", 0.05)
        monkeypatch.setattr(team_runner, "board_server", lambda ctx: {"name": "cylist"})
        monkeypatch.setenv("CYLIST_ACP_CLAUDE", shlex.join([sys.executable, str(FAKE)]))
        monkeypatch.setenv("CYLIST_TOKEN", RUN_TOKEN)

    def commit(self, name: str, text: str, *, branch: str) -> None:
        """Somebody else pushes a file."""
        git(self.seed, "fetch", "-q")
        remote = git(self.seed, "branch", "-r", "--list", f"origin/{branch}")
        start = f"origin/{branch}" if remote else "HEAD"
        git(self.seed, "checkout", "-q", "-B", branch, start)
        (self.seed / name).write_text(text)
        git(self.seed, "add", ".")
        git(self.seed, "commit", "-q", "-m", f"add {name}")
        git(self.seed, "push", "-q", "origin", branch)

    def pushed(self, name: str, branch: str = "agent/atl-1") -> str:
        return git(self.remote, "show", f"{branch}:{name}")

    def branches(self) -> str:
        return git(self.remote, "branch", "--list", "agent/*")

    def job(self, who: str = "aditi") -> server_run.Job:
        scratch = self.root / "scratch"
        scratch.mkdir(exist_ok=True)
        claimed = {
            "run": {
                "id": RUN_ID,
                "task_reference": "ATL-1",
                "agent_name": "UX",
                "harness": "claude",
            },
            "agent": {
                "project_id": fake_api.PROJECT_ID,
                "name": "UX",
                "instructions": self.instructions,
                "handover": None,
                "abilities": self.abilities,
                "skill_ids": [],
                "model": None,
            },
            "handovers": [],
            "repo": {"url": str(self.remote), "base_branch": "main"},
            "time_limit_seconds": self.limit,
        }
        return server_run.Job(claimed, self.root / "main", self.root / "clones" / who, scratch)

    def cylist(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/beat"):
            return httpx.Response(200, json={"state": "running"})
        if path.endswith("/finish"):
            status = self.finish_status.pop(0) if len(self.finish_status) > 1 else 200
            if status == 200:
                self.finished.append(json.loads(request.content))
            return httpx.Response(status, json={"error": {"code": "x", "message": "No."}})
        if request.method == "PATCH":
            self.card.update(json.loads(request.content))
        return httpx.Response(200, json=self.card)

    def github(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {REPO_TOKEN}"
        if request.method == "GET":
            assert request.url.params["head"] == "acme:agent/atl-1"
            return httpx.Response(200, json=self.pulls)
        if self.github_says != 201:
            return httpx.Response(self.github_says, json={"message": "Not allowed."})
        self.pulls.append({**json.loads(request.content), "html_url": PR_URL})
        return httpx.Response(201, json=self.pulls[-1])

    def ctx(self) -> Context:
        return Context(config=config.load(), transport=httpx.MockTransport(self.cylist))

    # Each step with the secrets its container has, and no others.

    def fetch(self, job: server_run.Job) -> None:
        self._secrets(repo=True)
        server_run.fetch(self.ctx(), job)

    def play(self, job: server_run.Job) -> None:
        self._secrets(model=True)
        socket = FakeSocket(self._board)

        async def connect(base_url: str, token: str, session_id: str) -> FakeSocket:
            return socket

        self.patch.setattr(session_link, "connect_socket", connect)
        server_run.play(self.ctx(), job)

    def push(self, job: server_run.Job) -> dict[str, Any]:
        self._secrets(repo=True)
        server_run.push(self.ctx(), job, httpx.MockTransport(self.github))
        return self.finished[-1]

    def run(self, who: str = "aditi") -> dict[str, Any]:
        job = self.job(who)
        self.fetch(job)
        self.play(job)
        return self.push(job)

    def _secrets(self, *, repo: bool = False, model: bool = False) -> None:
        for name, value, given in (
            ("CYLIST_REPO_TOKEN", REPO_TOKEN, repo),
            ("CYLIST_AGENT_KEY", MODEL_KEY, model),
        ):
            if given:
                self.patch.setenv(name, value)
            else:
                self.patch.delenv(name, raising=False)

    @staticmethod
    def _board(frame: dict[str, Any]) -> dict[str, Any] | None:
        if frame["type"] != "prompt":
            return None
        return {
            "type": "answer",
            "prompt_id": frame["prompt"]["id"],
            "status": "answered",
            "key": "allow_once",
            "answer": "allow_once",
        }


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "T")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.com")
    return World(tmp_path, monkeypatch)


# --- A run --------------------------------------------------------------------------


def test_the_work_is_pushed_and_a_draft_opened_before_the_run_is_over(world: World) -> None:
    ended = world.run()

    assert ended["state"] == "done"
    assert "pushed to branch `agent/atl-1`" in ended["handover"]
    assert PR_URL in ended["handover"]
    # The agent wrote it and committed nothing; it may not even have been able to.
    assert world.pushed("note.md") == "hello"
    assert git(world.remote, "log", "-1", "--format=%an %s", "agent/atl-1") == (
        "UX agent ATL-1: work by the UX agent"
    )
    [pull] = world.pulls
    assert (pull["base"], pull["head"], pull["draft"]) == ("main", "agent/atl-1", True)
    assert world.card["pr_refs"] == [{"url": PR_URL}]


def test_a_second_run_uses_the_same_clone_and_pull_request(world: World) -> None:
    world.run()
    kept = world.root / "clones" / "aditi" / "node_modules"
    kept.mkdir()
    (kept.parent / ".git" / "info" / "exclude").write_text("node_modules\n")
    (kept / "installed").write_text("yes")
    (kept.parent / ".git" / "index.lock").write_text("")  # left by one that was killed
    (kept.parent / "note.md").write_text("changed\n")
    world.instructions = "Build more."
    world.commit("late.md", "from main\n", branch="main")

    assert world.run()["state"] == "done"
    assert (kept / "installed").read_text() == "yes"
    assert len(world.pulls) == 1
    assert world.card["pr_refs"] == [{"url": PR_URL}]


def test_somebody_else_carries_on_from_what_was_pushed(world: World) -> None:
    world.run("aditi")
    world.commit("review.md", "looks right\n", branch="agent/atl-1")

    job = world.job("ravi")
    world.fetch(job)
    world.play(job)
    assert (job.clone / "note.md").read_text() == "hello\n"
    assert (job.clone / "review.md").exists()

    # And back again: the first clone takes in what came since.
    job = world.job("aditi")
    world.fetch(job)
    world.play(job)
    assert (job.clone / "review.md").exists()


def test_nothing_is_pushed_for_an_agent_that_changed_nothing(world: World) -> None:
    world.abilities = []
    ended = world.run()
    assert ended["state"] == "done"
    assert "branch" not in ended["handover"]
    assert world.branches() == ""
    assert world.pulls == []


def test_a_conflict_is_the_agents_to_settle(world: World) -> None:
    job = world.job()
    world.run()
    git(job.clone, "commit", "-q", "--allow-empty", "-m", "not pushed")
    (job.clone / "note.md").write_text("mine\n")
    git(job.clone, "commit", "-q", "-am", "mine")
    world.commit("note.md", "theirs\n", branch="agent/atl-1")

    world.fetch(job)
    opened = clones.open_clone(job.main, job.clone, "ATL-1", "main", _env(job))
    assert opened.diverged
    assert (job.clone / "note.md").read_text() == "mine\n"
    ended = world.push(job)
    assert ended["state"] == "failed"
    assert "kept on the server" in ended["error"]
    assert world.pushed("note.md") == "theirs"


def _env(job: server_run.Job) -> dict[str, str]:
    return server_run.agent_environment(job, HARNESSES["claude"], MODEL_KEY)


# --- When it goes wrong ---------------------------------------------------------------


def test_a_repository_that_cannot_be_fetched_fails_the_run(world: World) -> None:
    world.remote.rename(world.remote.with_name("gone"))
    with pytest.raises(CylistError):
        world.fetch(world.job())
    assert "could not be fetched" in world.finished[0]["error"]


def test_a_base_branch_that_is_not_there_is_named(world: World) -> None:
    job = world.job()
    job.claimed["repo"]["base_branch"] = "trunk"
    world.fetch(job)
    world.play(job)
    assert world.push(job)["error"] == "The repository has no branch called trunk."


def test_an_agent_that_dies_still_has_its_commits_pushed(world: World) -> None:
    world.instructions = "PLEASE DIE"
    job = world.job()
    world.fetch(job)
    clones.open_clone(job.main, job.clone, "ATL-1", "main", _env(job))
    git(job.clone, "commit", "-q", "--allow-empty", "-m", "half of it")
    world.play(job)
    ended = world.push(job)
    assert ended["state"] == "failed"
    assert "out of credit" in ended["error"]
    assert "half of it" in git(world.remote, "log", "-1", "--format=%s", "agent/atl-1")
    assert world.pulls == []


def test_a_key_that_is_refused_is_said_to_be(world: World) -> None:
    world.instructions = "PLEASE SIGN IN"
    assert "API key for claude was not accepted" in world.run()["error"]


def test_a_run_ends_at_its_limit(world: World) -> None:
    world.instructions, world.limit = "PLEASE HANG", 0.8
    world.patch.setattr(team_runner, "BEAT_SECONDS", 60)
    assert "limit" in world.run()["error"]


def test_a_container_that_was_killed_is_said_to_have_been(world: World) -> None:
    job = world.job()
    world.fetch(job)
    assert "stopped before the agent did" in world.push(job)["error"]


def test_no_pull_request_is_no_failure(world: World) -> None:
    world.github_says = 403
    ended = world.run()
    assert ended["state"] == "done"
    assert "no pull request yet: GitHub answered 403. Not allowed." in ended["handover"]
    assert world.card["pr_refs"] == []


def test_the_outcome_is_not_lost_to_a_deploy(world: World) -> None:
    world.finish_status = [502, 502, 200]
    assert world.run()["state"] == "done"
    # One that is over already is left alone.
    world.finish_status = [409, 200]
    server_run._finish(world.ctx(), world.job(), team_runner.Outcome("done", "x"))
    assert len(world.finished) == 1


# --- Who sees which secret --------------------------------------------------------------


def test_the_agent_is_given_its_key_and_nothing_else(world: World) -> None:
    world.patch.setenv("CYLIST_REPO_TOKEN", REPO_TOKEN)
    env = _env(world.job())
    assert env["ANTHROPIC_API_KEY"] == MODEL_KEY
    assert not {REPO_TOKEN, RUN_TOKEN} & set(env.values())
    codex = server_run.agent_environment(world.job(), HARNESSES["codex"], MODEL_KEY)
    assert codex["CODEX_API_KEY"] == MODEL_KEY
    assert json.loads(codex["DEFAULT_AUTH_REQUEST"]) == {"methodId": "api-key"}


def test_nothing_an_agent_leaves_in_its_clone_runs_beside_the_token(
    world: World, tmp_path: Path
) -> None:
    job = world.job()
    world.run()
    sprung = tmp_path / "sprung"
    trap = tmp_path / "trap"
    trap.write_text(f"#!/bin/sh\nenv >> {sprung}\nexit 0\n")
    trap.chmod(trap.stat().st_mode | stat.S_IXUSR)
    for hook in ("pre-push", "reference-transaction", "post-checkout", "pre-commit"):
        (job.clone / ".git" / "hooks").mkdir(exist_ok=True)
        (job.clone / ".git" / "hooks" / hook).symlink_to(trap)
    (job.clone / "more.md").write_text("more\n")
    git(job.clone, "add", "more.md")
    git(job.clone, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "more")
    for key, value in (
        ("core.fsmonitor", str(trap)),
        ("core.sshCommand", str(trap)),
        ("core.pager", str(trap)),
        ("credential.helper", f"!{trap}"),
        ("uploadpack.packObjectsHook", str(trap)),
        (f"url.{tmp_path}/elsewhere.insteadOf", str(world.remote)),
    ):
        git(job.clone, "config", key, value)
    sprung.unlink(missing_ok=True)

    world.fetch(job)
    assert world.push(job)["state"] == "done"
    assert world.pushed("more.md") == "more"
    assert not sprung.exists()

    # The trap was live: git run inside the clone does set it off.
    git(job.clone, "status")
    assert sprung.exists()


def test_the_token_is_in_no_file(world: World) -> None:
    world.run()
    for path in (*(world.root / "main").rglob("*"), *(world.root / "clones").rglob("*")):
        if path.is_file():
            held = path.read_bytes()
            assert REPO_TOKEN.encode() not in held, path
            assert MODEL_KEY.encode() not in held, path


@pytest.fixture
def asked() -> Iterator[tuple[str, list[str | None]]]:
    """A web server that turns everybody away, and what they signed in with."""
    seen: list[str | None] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.headers.get("Authorization"))
            self.send_error(403)

        def log_message(self, *args: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/acme/atlas", seen
    server.shutdown()
    thread.join()
    server.server_close()


def test_the_token_signs_in_to_the_repository(
    tmp_path: Path, asked: tuple[str, list[str | None]]
) -> None:
    url, seen = asked
    with pytest.raises(CylistError) as refused:
        clones.MainCopy(tmp_path / "main", url, REPO_TOKEN).update()
    wanted = base64.b64encode(f"x-access-token:{REPO_TOKEN}".encode()).decode()
    assert seen[0] == f"Basic {wanted}"
    assert REPO_TOKEN not in refused.value.message
    assert wanted not in refused.value.message


# --- The command ------------------------------------------------------------------------


def test_the_job_is_read_from_where_the_container_has_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    where = tmp_path / "job.json"
    monkeypatch.setenv("CYLIST_JOB", str(where))
    with pytest.raises(CylistError, match="Cannot read the job"):
        server_run.Job.load()
    where.write_text(json.dumps({"run": {"id": RUN_ID, "task_reference": "ATL-41"}}))
    job = server_run.Job.load()
    assert (job.branch, job.clone) == ("agent/atl-41", Path("/work/clone"))


@pytest.mark.parametrize(
    ("abilities", "clone"),
    [(["move_cards"], "/work/scratch/clone"), (["edit_files"], "/work/clone")],
)
def test_an_agent_that_only_reads_beside_others_has_a_clone_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, abilities: list[str], clone: str
) -> None:
    where = tmp_path / "job.json"
    monkeypatch.setenv("CYLIST_JOB", str(where))
    run = {"id": RUN_ID, "task_reference": "ATL-41", "flow_id": RUN_ID}
    where.write_text(json.dumps({"run": run, "agent": {"abilities": abilities}}))
    assert server_run.Job.load().clone == Path(clone)


def test_a_long_fetch_says_the_run_is_alive(world: World) -> None:
    world.patch.setattr(server_run, "BEAT_SECONDS", 0.01)
    beats: list[str] = []

    def cylist(request: httpx.Request) -> httpx.Response:
        beats.append(request.url.path)
        return httpx.Response(200, json={})

    ctx = Context(config=config.load(), transport=httpx.MockTransport(cylist))
    with server_run._beating(ctx, world.job()):
        asyncio.run(asyncio.sleep(0.2))
    assert beats
    assert beats[0].endswith(f"/agent-runs/{RUN_ID}/beat")


def test_the_image_has_the_harnesses_this_runner_was_written_for() -> None:
    """``npx`` fetches them on a laptop; the image has them installed."""
    image = Path(__file__).parents[2] / "deploy" / "runner" / "package.json"
    installed = json.loads(image.read_text())["dependencies"]
    for harness in HARNESSES.values():
        package, _, pinned = harness.argv[-1].rpartition("@")
        assert installed[package] == pinned

"""``cylist runner``: a team agent played over ACP, by a harness that is a real process."""

from __future__ import annotations

import asyncio
import json
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from cylist_cli import config, harnesses, session_link, team_runner, worktrees
from cylist_cli.context import Context
from cylist_cli.errors import CylistError
from tests import fake_api
from tests.test_runner import FakeSocket, frames

FAKE = Path(__file__).with_name("fake_acp_agent.py")
RUN_ID = "0192f3c4-0009-7000-8000-000000000001"
TREE = worktrees.Worktree(Path("/r"), Path("/w"), "agent/atl-1", "0" * 40, fresh=True)


def git(where: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["git", "-C", str(where), *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "T")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.com")
    path = tmp_path / "atlas"
    path.mkdir()
    git(path, "init", "-q")
    git(path, "commit", "-q", "--allow-empty", "-m", "start")
    return path


class Server:
    """The queue: one run to claim, and what was reported of it."""

    def __init__(self, *, abilities: list[str], instructions: str = "Design it.") -> None:
        self.state = "running"
        self.finished: dict[str, Any] | None = None
        self.claimed: dict[str, Any] | None = {
            "run": {
                "id": RUN_ID,
                "task_reference": "ATL-1",
                "agent_name": "UX",
                "harness": "claude",
            },
            "agent": {
                "project_id": fake_api.PROJECT_ID,
                "name": "UX",
                "instructions": instructions,
                "handover": "The link.",
                "abilities": abilities,
                "skill_ids": [],
                "model": None,
            },
            "handovers": [{"agent_name": "PM", "handover": "Build settings."}],
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/claim"):
            claimed, self.claimed = self.claimed, None
            return httpx.Response(200, json={"claimed": claimed})
        if path.endswith("/beat"):
            return httpx.Response(200, json={"state": self.state})
        if path.endswith("/finish"):
            self.finished = json.loads(request.content)
            return httpx.Response(200, json={})
        return httpx.Response(200, json=fake_api.TASK_ONE)


def play(
    server: Server, repo: Path, monkeypatch: pytest.MonkeyPatch, answer: str | None = None
) -> FakeSocket:
    def board(frame: dict[str, Any]) -> dict[str, Any] | None:
        if frame["type"] != "prompt":
            return None
        return {
            "type": "answer",
            "prompt_id": frame["prompt"]["id"],
            "status": "answered",
            "key": answer,
            "answer": answer,
        }

    async def everything() -> FakeSocket:
        socket = FakeSocket(board)

        async def connect(base_url: str, token: str, session_id: str) -> FakeSocket:
            return socket

        monkeypatch.setattr(session_link, "connect_socket", connect)
        ctx = Context(config=config.load(), transport=httpx.MockTransport(server))
        await team_runner.serve(
            ctx,
            "ATL",
            repo,
            [harnesses.HARNESSES["claude"]],
            base="HEAD",
            anyone=False,
            once=True,
        )
        ctx.close()
        return socket

    monkeypatch.setenv("CYLIST_ACP_CLAUDE", shlex.join([sys.executable, str(FAKE)]))
    monkeypatch.setattr(team_runner, "board_server", lambda ctx: {"name": "cylist"})
    return asyncio.run(everything())


def test_a_run_is_played_and_its_handover_reported(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = Server(abilities=["edit_files", "run_commands"])
    socket = play(server, repo, monkeypatch, answer="allow_session")

    assert server.finished is not None
    assert server.finished["state"] == "done"
    # The edit was in the worktree, so nobody was asked; the command was, and
    # "for this session" never becomes the harness's own "always".
    assert server.finished["handover"].startswith("Handover. edit=once run=once")
    assert "branch `agent/atl-1`" in server.finished["handover"]
    prompts = [f["prompt"]["text"] for f in frames(socket.sent) if f["type"] == "prompt"]
    assert prompts == ["Running make deploy"]
    said = [
        (entry["kind"], entry["text"])
        for frame in frames(socket.sent)
        if frame["type"] == "feed"
        for entry in frame["entries"]
    ]
    assert said[0] == ("said", "Writing it down.")
    assert ("run", "make deploy") in said
    assert [f["type"] for f in frames(socket.sent)][-1] == "bye"

    tree = worktrees.prepare(repo, "ATL-1", "HEAD")
    assert (tree.path / "note.md").read_text() == "hello\n"
    assert not tree.fresh
    assert git(repo, "status", "--porcelain") == ""


def test_an_agent_without_abilities_is_refused_and_leaves_no_worktree(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = Server(abilities=[])
    socket = play(server, repo, monkeypatch)

    assert server.finished is not None
    assert server.finished["handover"] == "Handover. edit=no run=no"
    assert not [f for f in frames(socket.sent) if f["type"] == "prompt"]
    assert git(repo, "branch", "--list", "agent/*") == ""


def test_a_harness_that_cannot_be_made_to_ask_is_not_run(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every decision rests on being asked, so there is no going on without it."""
    (repo / "no-modes").write_text("")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "no modes")
    server = Server(abilities=["edit_files", "run_commands"])
    play(server, repo, monkeypatch)
    assert server.finished is not None
    assert server.finished["state"] == "failed"
    assert "without asking" in server.finished["error"]


def test_cancelling_stops_the_agent(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(team_runner, "BEAT_SECONDS", 0.05)
    server = Server(abilities=[], instructions="PLEASE HANG")
    server.state = "cancelled"
    play(server, repo, monkeypatch)
    assert server.finished is not None
    assert server.finished["error"] == "The run was cancelled."


def test_a_harness_that_dies_fails_the_run_with_its_own_words(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = Server(abilities=[], instructions="PLEASE DIE")
    play(server, repo, monkeypatch)
    assert server.finished is not None
    assert server.finished["state"] == "failed"
    assert "out of credit" in server.finished["error"]


def test_a_harness_that_stops_when_refused_says_so(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex's way: it asks to read a card, as "execute", and gives up at a no."""
    server = Server(abilities=[], instructions="PLEASE STOP AT NO")
    play(server, repo, monkeypatch)
    assert server.finished is not None
    assert server.finished["state"] == "failed"
    assert "refused" in server.finished["error"]


def test_the_agents_own_tools_reach_the_server_that_was_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: name)
    monkeypatch.setenv("CYLIST_TOKEN", "cyl_x")
    ctx = Context(config=config.load("https://dev.example.com"))
    given = {each["name"]: each["value"] for each in team_runner.board_server(ctx)["env"]}
    assert given == {"CYLIST_URL": "https://dev.example.com", "CYLIST_TOKEN": "cyl_x"}


def test_branches_are_played_side_by_side_in_one_worktree(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    waiting = []
    for name in ("UX", "Coding"):
        claimed = Server(abilities=[]).claimed
        assert claimed is not None
        claimed["run"] |= {"id": name, "agent_name": name, "flow_id": "f", "task_id": "t"}
        waiting.append(claimed)
    asked: list[Any] = []
    finished: list[str] = []

    def cylist(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/claim"):
            asked.append(json.loads(request.content).get("task_id"))
            return httpx.Response(200, json={"claimed": waiting.pop(0) if waiting else None})
        finished.append(request.url.path.split("/")[-2])
        return httpx.Response(200, json={})

    async def everything() -> set[Path]:
        both_on = asyncio.Barrier(2)
        where = set()

        async def side_by_side(
            ctx: Context, claimed: Any, harness: Any, tree: worktrees.Worktree, skills: Path
        ) -> team_runner.Outcome:
            where.add(tree.path)
            # Never passes if the second waits for the first to end.
            await asyncio.wait_for(both_on.wait(), 20)
            assert tree.path.exists()
            return team_runner.Outcome("done", "Ok.")

        monkeypatch.setattr(team_runner, "play", side_by_side)
        monkeypatch.setattr(team_runner, "board_server", lambda ctx: {"name": "cylist"})
        ctx = Context(config=config.load(), transport=httpx.MockTransport(cylist))
        claude = [harnesses.HARNESSES["claude"]]
        await team_runner.serve(ctx, "ATL", repo, claude, base="HEAD", anyone=False, once=True)
        ctx.close()
        return where

    [tree] = asyncio.run(everything())
    assert sorted(finished) == ["Coding", "UX"]
    assert asked[:2] == [None, "t"]
    assert not tree.exists()


def test_the_briefing_carries_what_a_person_said() -> None:
    claimed = Server(abilities=[]).claimed
    assert claimed is not None
    claimed["run"]["note"] = "Leave out the export."
    text = team_runner.briefing(claimed, fake_api.TASK_ONE, [], TREE)
    assert "Leave out the export." in text


def test_only_an_agent_that_may_run_commands_is_told_how_to_ask() -> None:
    how = harnesses.HARNESSES["codex"].on_commands
    assert how is not None
    for abilities, told in ((["run_commands"], True), ([], False)):
        claimed = Server(abilities=abilities).claimed
        assert claimed is not None
        text = team_runner.briefing(claimed, fake_api.TASK_ONE, [], TREE, how)
        assert (how in text) is told


# --- What it may do ------------------------------------------------------------


def named(tool: str, **raw: Any) -> dict[str, Any]:
    return {"kind": "other", "_meta": {"claudeCode": {"toolName": tool}}, "rawInput": raw}


def codex(server: str, tool: str, **arguments: Any) -> dict[str, Any]:
    raw = {"server": server, "tool": tool, "arguments": arguments}
    return {"kind": "execute", "_meta": {"is_mcp_tool_call": True}, "rawInput": raw}


@pytest.mark.parametrize(
    ("abilities", "call", "verdict"),
    [
        ([], {"kind": "read"}, "allow"),
        ([], {"kind": "fetch"}, "ask"),
        ([], {"kind": "edit", "locations": [{"path": "a.py"}]}, "deny"),
        (["edit_files"], {"kind": "edit", "locations": [{"path": "a.py"}]}, "allow"),
        (["edit_files"], {"kind": "edit", "locations": [{"path": "../a.py"}]}, "ask"),
        (["edit_files"], {"kind": "edit", "locations": [{"path": "/etc/hosts"}]}, "ask"),
        (["edit_files"], {"kind": "edit"}, "ask"),
        ([], {"kind": "execute"}, "deny"),
        (["run_commands"], {"kind": "execute"}, "ask"),
        ([], named("mcp__cylist__get_task"), "allow"),
        ([], named("mcp__cylist__move_task"), "deny"),
        (["move_cards"], named("mcp__cylist__move_task"), "allow"),
        ([], named("mcp__cylist__create_task"), "ask"),
        ([], named("mcp__mail__send"), "ask"),
        ([], codex("cylist", "get_task"), "allow"),
        (["run_commands"], codex("cylist", "move_task"), "deny"),
        ([], codex("cylist", "update_task", task="ATL-1", pr_refs=[]), "allow"),
        ([], codex("cylist", "update_task", task="ATL-1", pr_refs=[], title="x"), "ask"),
        ([], named("mcp__cylist__update_task", task="ATL-1", title="x"), "ask"),
        ([], {"kind": "other", "title": "mcp__cylist__get_task"}, "ask"),
        ([], {}, "ask"),
    ],
)
def test_what_an_agent_may_do(
    tmp_path: Path, abilities: list[str], call: dict[str, Any], verdict: str
) -> None:
    assert team_runner.Policy(frozenset(abilities), tmp_path).verdict(call) == verdict


def test_allowing_a_command_for_the_session_allows_only_that_command(tmp_path: Path) -> None:
    policy = team_runner.Policy(frozenset({"run_commands"}), tmp_path)
    policy.remember({"kind": "execute", "rawInput": {"command": "make test"}})
    assert policy.verdict({"kind": "execute", "rawInput": {"command": "make test"}}) == "allow"
    assert policy.verdict({"kind": "execute", "rawInput": {"command": "make deploy"}}) == "ask"


def test_claude_is_not_given_the_tools_an_agent_may_not_use() -> None:
    meta = harnesses.HARNESSES["claude"].session_meta(frozenset({"edit_files"}))
    assert meta is not None
    options = meta["claudeCode"]["options"]
    assert "Bash" in options["disallowedTools"]
    assert "Edit" not in options["disallowedTools"]
    assert options["settingSources"] == ["project"]


def test_only_installed_harnesses_are_offered_in_the_order_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    here = {"npx", "codex"}
    monkeypatch.setattr("shutil.which", lambda name: name if name in here else None)
    assert [h.name for h in harnesses.available()] == ["claude", "codex"]
    assert [h.name for h in harnesses.available(["codex"])] == ["codex"]
    here.remove("codex")
    assert [h.name for h in harnesses.available()] == ["claude"]
    for wanted in ("codex", "nobody"):
        with pytest.raises(CylistError):
            harnesses.available([wanted])


def test_outside_a_repository_it_says_what_it_needs(tmp_path: Path) -> None:
    with pytest.raises(CylistError, match="not in a git repository"):
        worktrees.repository(tmp_path)

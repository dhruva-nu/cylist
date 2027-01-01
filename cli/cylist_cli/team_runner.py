"""``cylist runner``: playing a project's team agents on this machine.

Cylist keeps who an agent is and which card it was put on. This claims a run,
gives the agent a worktree, starts a harness, and hands it the role, the card
and what earlier agents left. The card shows the work as it happens, over the
socket every agent session uses, and answers what the agent has to ask.

**What an agent may do is decided here**, not by the harness: see
:meth:`Policy.verdict`. A run's instructions may have been written by somebody
else on the team, and this is their work on your computer.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import tempfile
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Literal

from cylist_cli import acp, output, worktrees
from cylist_cli.commands import skills
from cylist_cli.context import Context
from cylist_cli.errors import ApiError, CylistError
from cylist_cli.harnesses import Harness
from cylist_cli.presence import narrate
from cylist_cli.session_link import PERMISSION_WAIT, Bridge, Link, in_thread

POLL_SECONDS = 5.0
BEAT_SECONDS = 5.0
CANCEL_WAIT = 20.0
"""Seconds an agent gets to wind up once cancelled, before it is stopped."""

HANDOVER_MAX = 40_000
ERROR_MAX = 2000

Json = dict[str, Any]
Verdict = Literal["allow", "deny", "ask"]

CARD_READS = ("get_", "list_", "read_", "download_")
CARD_WRITES = frozenset(
    {
        "ask_docs",
        "ask_human",
        "day_report",
        "add_comment",
        "add_link",
        "add_checklist_item",
        "set_checklist_item",
        "place_doc",
        "write_doc",
    }
)
"""What any agent may do on the board without asking, beyond reading it."""

WRITING = frozenset({"edit_files", "run_commands"})
"""With either an agent may change files. Cylist runs one such at a time on a card."""

CARD_MOVES = frozenset({"move_task", "finish_subtask", "set_task_status"})


# --- What it may do ------------------------------------------------------------


@dataclass
class Policy:
    """This agent's abilities, as an answer to each permission it asks for."""

    abilities: frozenset[str]
    root: Path
    allowed: set[tuple[str, str]] = field(default_factory=set)
    """What somebody has allowed for the rest of the run."""

    def verdict(self, call: Json) -> Verdict:
        """Reading is free. An ability the agent lacks is refused outright.
        One it has covers files inside its worktree; a command, anything
        outside, and anything unrecognised is asked on the board."""
        name = tool_name(call)
        if name.startswith("mcp__cylist__"):
            return self._on_the_board(name.removeprefix("mcp__cylist__"), _arguments(call))
        if _remembered(call) in self.allowed:
            return "allow"
        kind = call.get("kind")
        if kind in {"read", "search", "think"}:
            return "allow"
        if kind in {"edit", "delete", "move"}:
            if "edit_files" not in self.abilities:
                return "deny"
            return "allow" if self._inside(call) else "ask"
        if kind == "execute" and "run_commands" not in self.abilities:
            return "deny"
        return "ask"

    def _on_the_board(self, tool: str, arguments: Json) -> Verdict:
        # Saying which pull request is the card's, and changing nothing else on it.
        if tool == "update_task" and {"task", "pr_refs"} == arguments.keys():
            return "allow"
        if tool in CARD_MOVES:
            return "allow" if "move_cards" in self.abilities else "deny"
        return "allow" if tool in CARD_WRITES or tool.startswith(CARD_READS) else "ask"

    def _inside(self, call: Json) -> bool:
        """Whether every file it names is in the worktree. None named is no."""
        paths = _paths(call)
        root = self.root.resolve()
        return bool(paths) and all((root / path).resolve().is_relative_to(root) for path in paths)

    def remember(self, call: Json) -> None:
        self.allowed.add(_remembered(call))


def tool_name(call: Json) -> str:
    """The tool's own name, where the harness gives it.

    Never the title: that is prose, and may quote whatever the agent likes.
    """
    meta, raw = call.get("_meta") or {}, call.get("rawInput")
    # Codex names the server and the tool apart, and calls it "execute".
    if meta.get("is_mcp_tool_call") and isinstance(raw, dict):
        return f"mcp__{raw.get('server')}__{raw.get('tool')}"
    given = call.get("name") or (meta.get("claudeCode") or {}).get("toolName")
    return str(given or "")


def _arguments(call: Json) -> Json:
    """What the tool was called with, out of whatever the harness wraps it in."""
    raw = call.get("rawInput")
    if not isinstance(raw, dict):
        return {}
    if (call.get("_meta") or {}).get("is_mcp_tool_call"):
        inner = raw.get("arguments")
        return dict(inner) if isinstance(inner, dict) else {}
    return dict(raw)


def _paths(call: Json) -> list[str]:
    raw = call.get("rawInput")
    named = [
        *(entry.get("path") for entry in call.get("locations") or [] if isinstance(entry, dict)),
        *(
            (raw.get("file_path"), raw.get("notebook_path"), raw.get("path"))
            if isinstance(raw, dict)
            else ()
        ),
    ]
    return [str(path) for path in named if path]


def _remembered(call: Json) -> tuple[str, str]:
    """What "allow for this session" covers: this exact command, or this tool
    on these files. Never every command."""
    raw = call.get("rawInput")
    command = str(raw.get("command") or "") if isinstance(raw, dict) else ""
    subject = command or "\n".join(sorted(_paths(call))) or str(call.get("title") or "")
    return tool_name(call) or str(call.get("kind") or ""), subject


# --- What it did, for the card ---------------------------------------------------


KIND_TOOLS = {
    "read": "Read",
    "edit": "Edit",
    "delete": "Edit",
    "move": "Edit",
    "search": "Grep",
    "execute": "Bash",
    "fetch": "WebFetch",
}
"""An ACP kind as the tool the board already knows how to narrate."""


def as_tool(call: Json) -> tuple[str, Json]:
    """A tool call as the name and input :mod:`.presence.narrate` words."""
    arguments = _arguments(call)
    named = tool_name(call)
    # A harness's own word for running a command says less than the kind does.
    ours = named.startswith("mcp__") or (call.get("_meta") or {}).get("claudeCode")
    if named and (ours or call.get("kind") not in KIND_TOOLS):
        return named, arguments
    title = str(call.get("title") or "")
    tool = KIND_TOOLS.get(str(call.get("kind")), title or "a tool")
    paths = _paths(call)
    if paths:
        arguments.setdefault("file_path", paths[0])
    if tool == "Bash":
        arguments.setdefault("command", title)
    if tool == "Grep":
        arguments.setdefault("pattern", title)
    return tool, arguments


class Scribe:
    """ACP updates in, the card's feed out, and the agent's last words kept.

    A message arrives in pieces and a tool call often before its input does,
    so each is held until it is whole.
    """

    def __init__(self, bridge: Bridge) -> None:
        self._bridge = bridge
        self._text: list[str] = []
        self._calls: dict[str, Json] = {}
        self._told: set[str] = set()
        self.last_words = ""

    def saw(self, update: Json) -> None:
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            content = update.get("content")
            if isinstance(content, dict) and content.get("type") == "text":
                self._text.append(str(content.get("text") or ""))
        elif kind in {"tool_call", "tool_call_update"}:
            self.flush()
            self._tool(update)

    def flush(self) -> None:
        text = "".join(self._text).strip()
        self._text.clear()
        if text:
            self.last_words = text
            self._show("assistant", {"type": "text", "text": text})

    def call(self, update: Json) -> Json:
        """Everything known of a tool call, with this update added."""
        number = str(update.get("toolCallId") or "")
        known = self._calls.setdefault(number, {})
        known.update({key: value for key, value in update.items() if value is not None})
        return known

    def _tool(self, update: Json) -> None:
        number = str(update.get("toolCallId") or "")
        call = self.call(update)
        over = call.get("status") in {"completed", "failed"}
        if number not in self._told and (call.get("rawInput") or over):
            self._told.add(number)
            name, arguments = as_tool(call)
            self._show(
                "assistant", {"type": "tool_use", "id": number, "name": name, "input": arguments}
            )
        if over:
            self._show(
                "user",
                {
                    "type": "tool_result",
                    "tool_use_id": number,
                    # This update's own: until it is over, a call's content is
                    # what it is about to do.
                    "content": _result(update),
                    "is_error": call["status"] == "failed",
                },
            )
            self._calls.pop(number, None)

    def _show(self, kind: str, block: Json) -> None:
        record = {
            "type": kind,
            "timestamp": datetime.now(UTC).isoformat(),
            "message": {"content": [block]},
        }
        for entry in self._bridge.saw(record):
            output.warn(f"  {entry.kind.upper():<6} {entry.text}")


def _result(call: Json) -> str:
    parts = []
    for entry in call.get("content") or []:
        inner = entry.get("content") if isinstance(entry, dict) else None
        if isinstance(inner, dict) and inner.get("type") == "text":
            parts.append(str(inner.get("text") or ""))
    # A command's output comes fenced, as markdown. The feed shows its last line.
    lines = "\n".join(parts).splitlines()
    return "\n".join(line for line in lines if not line.startswith("```"))


# --- The prompt --------------------------------------------------------------------


def briefing(
    claimed: Json,
    task: Json,
    skill_paths: Sequence[Path],
    tree: worktrees.Worktree,
    on_commands: str | None = None,
    notes: Sequence[str] = (),
) -> str:
    """Who to be, the card, what came before, and how to end.

    All of it in the first prompt. A system prompt is optional in ACP, and an
    agent that only worked where one could be set would not be portable.
    """
    agent = claimed["agent"]
    ref = task["reference"]
    abilities = agent.get("abilities") or []
    parts = [
        f"You are the {agent['name']} agent on a team. Your instructions:\n\n"
        f"{agent['instructions']}",
        f"# The card: {ref} {task.get('title', '')}\n\n{task.get('description') or ''}".rstrip(),
    ]
    if claimed.get("handovers"):
        parts.append(
            "# What earlier agents on this card handed over\n\n"
            + "\n\n".join(
                f"## {prior['agent_name']}\n\n{prior['handover']}" for prior in claimed["handovers"]
            )
        )
    if claimed["run"].get("note"):
        parts.append(f"# What you are told for this step\n\n{claimed['run']['note']}")
    if skill_paths:
        parts.append(
            "# Skills\n\nRead the ones that apply before you start:\n\n"
            + "\n".join(f"- {path}" for path in skill_paths)
        )
    rules = [
        f"You are in a git {'clone' if tree.pushed_after else 'worktree'} on branch "
        f"`{tree.branch}`. Work only here.",
        "The `cylist` tools read and comment on the card. Use `ask_human` when a decision "
        "is not yours to make; nobody is watching this terminal.",
        "You may edit files here. Commit what you want the next agent to have."
        if "edit_files" in abilities
        else "You may not edit files. Another agent may be editing them while you read."
        if claimed["run"].get("flow_id")
        else "You may not edit files.",
        f"You may run commands. Somebody approves them on the board. {_pull_requests(tree)}"
        if "run_commands" in abilities
        else "You may not run commands.",
        "You may move the card."
        if "move_cards" in abilities
        else "Do not move the card or change its status.",
    ]
    if on_commands and "run_commands" in abilities:
        rules.append(on_commands)
    rules.extend(notes)
    parts.append("# How you work here\n\n" + "\n".join(f"- {rule}" for rule in rules))
    wanted = f" It has to include: {agent['handover']}" if agent.get("handover") else ""
    parts.append(
        "# When you are done\n\nEnd with one message that is your handover: what you did, what "
        f"you decided and what is left.{wanted} It is saved on the card and given to the next "
        "agent, who sees nothing else you said."
    )
    return "\n\n".join(parts)


def _pull_requests(tree: worktrees.Worktree) -> str:
    if tree.pushed_after:
        return (
            "You cannot push: when you are done this branch is pushed for you, and a draft "
            "pull request opened."
        )
    return (
        "If you raise a pull request, put it on the card with `update_task`, passing only "
        "`task` and `pr_refs`."
    )


# --- One run ----------------------------------------------------------------------


@dataclass
class Outcome:
    state: Literal["done", "failed"]
    handover: str | None = None
    error: str | None = None


async def play(
    ctx: Context,
    claimed: Json,
    harness: Harness,
    tree: worktrees.Worktree,
    skill_dir: Path,
    *,
    env: Mapping[str, str] | None = None,
    notes: Sequence[str] = (),
) -> Outcome:
    """Play one claimed run to its end, with its card watching.

    ``env`` is the harness's whole environment, this process's own unless given.
    ``notes`` are told to the agent with the rules it works by.
    """
    agent, run = claimed["agent"], claimed["run"]
    ref = str(run["task_reference"])
    task = await in_thread(ctx.client.get, f"/tasks/{ref}")
    skill_paths = await in_thread(fetch_skills, ctx, agent, skill_dir)
    policy = Policy(frozenset(agent.get("abilities") or []), tree.path)

    link = Link(ctx, str(uuid.uuid4()))
    bridge = Bridge(ref, link.send, cwd=str(tree.path))
    scribe = Scribe(bridge)
    linking = asyncio.ensure_future(link.run(bridge))

    async def permission(params: Json) -> Json:
        scribe.flush()
        call = scribe.call(params.get("toolCall") or {})
        verdict = policy.verdict(call)
        if verdict == "ask":
            name, arguments = as_tool(call)
            output.warn(f"  Waiting on the board: {narrate.describe_tool(name, arguments)}")
            answer = await bridge.ask(name, arguments, wait=PERMISSION_WAIT)
            key = answer.get("key") if answer else None
            if key == "allow_session":
                policy.remember(call)
            verdict = "allow" if key in {"allow_once", "allow_session"} else "deny"
        return choose(params.get("options") or [], verdict)

    connection: acp.Connection | None = None
    try:
        await link.ready(linking)
        connection = await acp.Connection.start(
            harness.command(),
            cwd=tree.path,
            env=environment() if env is None else env,
            on_update=scribe.saw,
            on_permission=permission,
        )
        await connection.initialize(_version())
        session = await connection.new_session(
            tree.path, [board_server(ctx)], harness.session_meta(policy.abilities)
        )
        session_id = str(session["sessionId"])
        if agent.get("model"):
            await _use_model(connection, session_id, session, str(agent["model"]))
        # Last, because changing the model may change the mode with it.
        await _ask_first(connection, session_id, session, harness)
        bridge.turn(ended=False)
        turn = asyncio.ensure_future(
            connection.prompt(
                session_id,
                briefing(claimed, task, skill_paths, tree, harness.on_commands, notes),
            )
        )
        try:
            stopped = await _until_over(ctx, connection, session_id, str(run["id"]), turn)
        finally:
            turn.cancel()
        scribe.flush()
        bridge.turn(ended=True)
        writes = bool(WRITING & policy.abilities)
        return outcome(stopped, scribe.last_words, tree, writes=writes)
    finally:
        if connection is not None:
            await connection.close()
        with contextlib.suppress(Exception):
            await link.finish("session_ended")
        linking.cancel()


async def _until_over(
    ctx: Context,
    connection: acp.Connection,
    session_id: str,
    run_id: str,
    turn: asyncio.Future[str],
) -> str:
    """Wait for the turn, saying we are still here, and stop it if it is cancelled."""
    while True:
        done, _ = await asyncio.wait({turn}, timeout=BEAT_SECONDS)
        if done:
            return turn.result()
        try:
            now = await in_thread(ctx.client.post, f"/agent-runs/{run_id}/beat")
        except CylistError as exc:
            # A server restarting is no reason to throw the work away.
            output.warn(f"  Could not reach Cylist: {exc.message}")
            continue
        if now.get("state") != "running":
            output.warn("  Cancelled from the board.")
            await connection.cancel(session_id)
            await asyncio.wait({turn}, timeout=CANCEL_WAIT)
            return CALLED_OFF


CALLED_OFF = "called off"
"""Stopped because somebody cancelled it, which no harness says of itself."""


def outcome(
    stopped: str, last_words: str, tree: worktrees.Worktree, *, writes: bool = True
) -> Outcome:
    """``writes`` is off for an agent that changed nothing, whatever the tree holds."""
    handover = last_words[:HANDOVER_MAX]
    if handover and writes and not tree.pushed_after and tree.changed():
        note = f"\n\nThe work is on branch `{tree.branch}`, on the runner's machine until pushed."
        handover = handover[: HANDOVER_MAX - len(note)] + note
    if stopped == "end_turn" and handover:
        return Outcome("done", handover)
    why = {
        "end_turn": "The agent finished without a handover.",
        "refusal": "The model declined to go on.",
        "max_tokens": "The agent ran out of tokens.",
        "max_turn_requests": "The agent reached its limit of steps.",
        CALLED_OFF: "The run was cancelled.",
        # Codex ends its turn when it is told no, rather than carry on without.
        "cancelled": "The agent stopped because something it asked to do was refused.",
    }.get(stopped, f"The agent stopped: {stopped}.")
    return Outcome("failed", handover or None, why)


def choose(options: Sequence[Json], verdict: Verdict) -> Json:
    """The offered option that says this, for this once.

    Never an ``always``: harnesses keep those in the repository's or the
    user's settings, where they would outlive the run.
    """
    wanted = "allow_once" if verdict == "allow" else "reject_once"
    for option in options:
        if option.get("kind") == wanted:
            return {"outcome": {"outcome": "selected", "optionId": option["optionId"]}}
    return {"outcome": {"outcome": "cancelled"}}


async def _ask_first(
    connection: acp.Connection, session_id: str, session: Json, harness: Harness
) -> None:
    """Put the session in the mode that asks, or do not run it at all.

    Everything :class:`Policy` decides rests on being asked. Set even when the
    session says it is in that mode already, since that was before the model.
    """
    modes = session.get("modes") or {}
    if harness.asking_mode not in {mode.get("id") for mode in modes.get("availableModes") or []}:
        raise CylistError(
            f"{harness.name} did not offer its {harness.asking_mode!r} mode, so it might act "
            "without asking. Nothing was run."
        )
    await connection.request(
        "session/set_mode", {"sessionId": session_id, "modeId": harness.asking_mode}
    )


async def _use_model(
    connection: acp.Connection, session_id: str, session: Json, model: str
) -> None:
    """Switch to the agent's model, or say why not and go on with the default."""
    offered = [
        option
        for option in session.get("configOptions") or []
        if option.get("category") == "model" or option.get("id") == "model"
    ]
    try:
        if not offered:
            raise CylistError("this harness does not offer a choice")
        await connection.request(
            "session/set_config_option",
            {"sessionId": session_id, "configId": offered[0]["id"], "value": model},
        )
    except CylistError as exc:
        output.warn(f"  Could not use the model {model}: {exc.message}")


def fetch_skills(ctx: Context, agent: Json, into: Path) -> list[Path]:
    """The agent's skills as folders on disk, and the SKILL.md of each."""
    found = []
    for skill_id in agent.get("skill_ids") or []:
        try:
            folder = ctx.client.get(f"/skills/{skill_id}/folder")
        except ApiError as exc:
            # Deleted since, or never one an agent could be handed.
            output.warn(f"  Skipped a skill: {exc.message}")
            continue
        skills.install(str(agent["project_id"]), folder, into, force=True)
        found.append(into / str(folder["folder"]) / "SKILL.md")
    return found


def environment() -> dict[str, str]:
    """The harness's. Its own Cylist hooks are kept quiet: this process already
    reports the session, and the card would hear it twice."""
    return {**os.environ, "CYLIST_TASK": "", "CYLIST_PRESENCE": "off"}


def board_server(ctx: Context) -> Json:
    """The Cylist MCP server, as ``session/new`` takes one, for this same Cylist.

    It reads the token from the same private file this command does, so the
    token is only passed on if it was given some other way. The address is,
    when one was named: the file's may be a different server altogether.
    """
    command = shutil.which("cylist-mcp")
    if command is None:
        raise CylistError("The Cylist MCP server is not installed. Run 'cylist setup' first.")
    config = ctx.config
    given = {
        "CYLIST_URL": config.url if len(config.urls) == 1 else None,
        "CYLIST_TOKEN": config.token if config.token_source == "CYLIST_TOKEN" else None,  # noqa: S105
    }
    return {
        "name": "cylist",
        "command": command,
        "args": [],
        "env": [{"name": name, "value": value} for name, value in given.items() if value],
    }


def _version() -> str:
    try:
        return version("cylist-cli")
    except PackageNotFoundError:
        return "0"


# --- The queue ----------------------------------------------------------------------


async def serve(
    ctx: Context,
    project: str,
    repo: Path,
    harnesses: Sequence[Harness],
    *,
    base: str,
    anyone: bool,
    once: bool,
) -> None:
    """Take one card at a time until stopped, or until the queue is empty."""
    board_server(ctx)  # refuse now rather than after claiming somebody's run
    offer = {"harnesses": [harness.name for harness in harnesses], "anyone": anyone}
    by_name = {harness.name: harness for harness in harnesses}
    while True:
        try:
            answer = await in_thread(
                ctx.client.post, f"/projects/{project}/agent-runs/claim", offer
            )
        except ApiError:
            raise
        except CylistError as exc:
            if once:
                raise
            output.warn(f"Could not reach Cylist: {exc.message}")
            await asyncio.sleep(POLL_SECONDS)
            continue
        claimed = answer.get("claimed")
        if claimed is None:
            if once:
                return
            await asyncio.sleep(POLL_SECONDS)
            continue
        await run_card(ctx, claimed, by_name, repo, base, f"/projects/{project}", offer)


async def run_card(
    ctx: Context,
    first: Json,
    harnesses: Mapping[str, Harness],
    repo: Path,
    base: str,
    project: str,
    offer: Json,
) -> None:
    """Play a run, and with it whatever its workflow starts beside it.

    All of them have the card's one worktree. Cylist only lets one that may
    change files run there at a time, so the others read what that one writes.
    """
    opened: list[worktrees.Worktree] = []
    opening = asyncio.Lock()

    def start(claimed: Json) -> asyncio.Task[None]:
        harness = harnesses[claimed["run"]["harness"]]
        return asyncio.create_task(run_one(ctx, claimed, harness, repo, base, opened, opening))

    playing = {start(first)}
    beside = {**offer, "task_id": first["run"].get("task_id")}
    # Alone on its card, there is nothing to look for.
    looking = bool(first["run"].get("flow_id"))
    while playing:
        while looking:
            try:
                answer = await in_thread(ctx.client.post, f"{project}/agent-runs/claim", beside)
            except ApiError:
                # A Cylist that does not know of branches. They come one by one.
                looking = False
                break
            except CylistError:
                break
            if answer.get("claimed") is None:
                break
            playing.add(start(answer["claimed"]))
        done, playing = await asyncio.wait(
            playing,
            timeout=POLL_SECONDS if looking else None,
            return_when=asyncio.FIRST_COMPLETED,
        )
        for over in done:
            over.result()
    # Not before the last one is done: the first may have made what the others are in.
    if opened and not await in_thread(opened[0].tidy):
        output.echo(f"{first['run']['task_reference']}: worktree {opened[0].path}")


async def run_one(
    ctx: Context,
    claimed: Json,
    harness: Harness,
    repo: Path,
    base: str,
    opened: list[worktrees.Worktree],
    opening: asyncio.Lock,
) -> None:
    """Play a run and report how it went, however it went."""
    run = claimed["run"]
    ref = str(run["task_reference"])
    output.echo(f"{ref}: {run['agent_name']}, in {harness.name}")
    ended = Outcome("failed", error="The runner was stopped.")
    try:
        async with opening:
            tree = await in_thread(worktrees.prepare, repo, ref, base)
        opened.append(tree)
        with tempfile.TemporaryDirectory(prefix="cylist-skills-") as skill_dir:
            ended = await play(ctx, claimed, harness, tree, Path(skill_dir))
    except CylistError as exc:
        ended = Outcome("failed", error=narrate.redact(exc.message)[:ERROR_MAX])
    finally:
        # Not awaited in a thread: this also runs while Ctrl-C is unwinding.
        with contextlib.suppress(CylistError):
            ctx.client.post(
                f"/agent-runs/{run['id']}/finish",
                {"state": ended.state, "handover": ended.handover, "error": ended.error},
            )
    output.echo(f"{ref}: {ended.state}{f'. {ended.error}' if ended.error else ''}")

"""A harness that speaks ACP and does as its prompt says. Run as a child process.

Asks to edit a file in its worktree, then to run a command, then hands over
what it was told. ``PLEASE HANG`` in the prompt waits to be cancelled; ``PLEASE DIE`` exits;
``PLEASE SIGN IN`` has its key refused.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

OPTIONS = [
    {"optionId": "always", "name": "Always", "kind": "allow_always"},
    {"optionId": "once", "name": "Allow", "kind": "allow_once"},
    {"optionId": "no", "name": "Reject", "kind": "reject_once"},
]


def send(message: dict[str, Any]) -> None:
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def update(**fields: Any) -> None:
    send({"method": "session/update", "params": {"sessionId": "s1", "update": fields}})


def ask(number: str, call: dict[str, Any]) -> str:
    params = {"sessionId": "s1", "toolCall": call, "options": OPTIONS}
    send({"id": number, "method": "session/request_permission", "params": params})
    answer = json.loads(sys.stdin.readline())
    assert answer["id"] == number, answer
    outcome = answer["result"]["outcome"]
    return str(outcome.get("optionId") or outcome["outcome"])


def turn(cwd: Path, text: str) -> str:
    if "PLEASE DIE" in text:
        print("out of credit", file=sys.stderr, flush=True)
        sys.exit(1)
    if "PLEASE SIGN IN" in text:
        raise PermissionError
    if "PLEASE HANG" in text:
        assert json.loads(sys.stdin.readline())["method"] == "session/cancel"
        return "cancelled"
    if "PLEASE STOP AT NO" in text:
        update(
            sessionUpdate="tool_call",
            toolCallId="t0",
            title="cylist: get_task",
            kind="execute",
            rawInput={"server": "cylist", "tool": "get_task", "arguments": {"task": "ATL-1"}},
            _meta={"is_mcp_tool_call": True},
        )
        assert ask("p0", {"toolCallId": "t0", "kind": "execute"}) == "once"
        ask("p1", {"toolCallId": "t1", "title": "make deploy", "kind": "execute"})
        return "cancelled"
    note = str(cwd / "note.md")
    update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": "Writing "})
    update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": "it down."})
    edit = {"toolCallId": "t1", "title": "Write note.md", "kind": "edit"}
    update(sessionUpdate="tool_call", **edit, status="pending")
    edited = ask("p1", {**edit, "rawInput": {"file_path": note}})
    if edited == "once":
        Path(note).write_text("hello\n")
    update(sessionUpdate="tool_call_update", toolCallId="t1", status="completed")
    run = {"toolCallId": "t2", "title": "make deploy", "kind": "execute"}
    update(sessionUpdate="tool_call", **run, rawInput={"command": "make deploy"})
    ran = ask("p2", run)
    update(sessionUpdate="tool_call_update", toolCallId="t2", status="completed")
    said = f"Handover. edit={edited} run={ran}"
    update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": said})
    return "end_turn"


def main() -> None:
    cwd, mode = Path(), "auto"
    for line in sys.stdin:
        message = json.loads(line)
        method, params = message["method"], message["params"]
        result: dict[str, Any] = {}
        if method == "initialize":
            result = {"protocolVersion": 1, "agentCapabilities": {}}
        elif method == "session/new":
            cwd = Path(params["cwd"])
            offered = [] if (cwd / "no-modes").exists() else [{"id": "auto"}, {"id": "default"}]
            result = {"sessionId": "s1", "modes": {"availableModes": offered}}
        elif method == "session/set_mode":
            mode = params["modeId"]
        elif method == "session/prompt":
            assert mode == "default", "this harness approves for itself"
            try:
                result = {"stopReason": turn(cwd, params["prompt"][0]["text"])}
            except PermissionError:
                error = {"code": -32000, "message": "Authentication required"}
                send({"id": message["id"], "error": error})
                continue
        send({"id": message["id"], "result": result})


main()

"""``cylist run ATL-41``: an agent Cylist starts itself, through the Claude Agent SDK.

``cylist work`` hands the terminal to ``claude`` and watches it from outside:
hooks say what it is doing, a daemon holds the socket, the transcript is
tailed for the feed, and a permission is a race between the board and the
terminal's own dialog. Here the agent runs inside this process instead, and
the SDK hands over directly what those had to piece together:

* every message as it happens, which becomes the card's Now line and its
  feed through the same :mod:`.presence.narrate` and
  :class:`.presence.transcript.Narrator` the daemon uses, so a line reads the
  same whichever way it came;
* ``can_use_tool``, so a permission waits on the board and the board's answer
  is the decision. There is no terminal dialog to race;
* an ``ask_human`` tool that runs in this process, and so says which session
  is asking instead of the server guessing it from the person.

It speaks the agent socket exactly as the daemon does
(``backend/app/realtime/protocol.py``), so the server cannot tell the two
apart and needs nothing new.

Imported only by ``cylist run``'s handler: the SDK is an optional extra, and
``commands`` imports every command module on every hook invocation.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    CanUseToolShadowedWarning,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    McpSdkServerConfig,
    Message,
    PermissionResult,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    tool,
)
from claude_agent_sdk.types import PermissionMode, PermissionRuleValue, PermissionUpdate

from cylist_cli import output
from cylist_cli.client import Client
from cylist_cli.context import Context
from cylist_cli.errors import CylistError
from cylist_cli.presence import narrate
from cylist_cli.session_link import PERMISSION_WAIT, Bridge, Link, in_thread
from cylist_cli.session_link import connect_socket as _connect

ASK_POLL_SECONDS = 20
"""Seconds per long-poll of a question, as the MCP ``ask_human`` uses."""

ASK_TOOL = "mcp__board__ask_human"


def decision(
    answer: dict[str, Any] | None,
    tool_name: str,
    tool_input: Any,
    suggestions: list[PermissionUpdate],
) -> PermissionResult:
    """The SDK's verdict for what the board said.

    Unlike the hook, there is no terminal to fall back on, so no answer is a
    denial. "Allow for this session" adds allow rules for this session only,
    with the same narrowing as the hook's ``_session_permissions``: the
    harness's suggested rules, moved to ``session``, or else the tool (for a
    shell command, that exact command). Mode switches it suggests are never
    taken.
    """
    key = answer.get("key") if answer else None
    if key == "allow_once":
        return PermissionResultAllow()
    if key == "allow_session":
        rules = [
            PermissionUpdate(
                type="addRules", rules=entry.rules, behavior="allow", destination="session"
            )
            for entry in suggestions
            if entry.type == "addRules" and entry.behavior == "allow" and entry.rules
        ]
        if not rules:
            command = tool_input.get("command") if isinstance(tool_input, dict) else None
            content = command.strip() if tool_name == "Bash" and isinstance(command, str) else None
            rules = [
                PermissionUpdate(
                    type="addRules",
                    rules=[PermissionRuleValue(tool_name=tool_name, rule_content=content or None)],
                    behavior="allow",
                    destination="session",
                )
            ]
        return PermissionResultAllow(updated_permissions=rules)
    if key == "deny":
        return PermissionResultDeny(message="Denied from the Cylist board.")
    return PermissionResultDeny(
        message="Nobody allowed this on the Cylist board in time, so it did not run."
    )


def record_of(message: Message) -> dict[str, Any] | None:
    """An SDK message in the shape of a transcript record, for :class:`Narrator`.

    ``None`` for anything that is not the agent's own conversation: a
    subagent's (it has a parent tool call), a person's prompt (plain text),
    system and result messages.
    """
    if isinstance(message, AssistantMessage):
        kind = "assistant"
    elif isinstance(message, UserMessage) and isinstance(message.content, list):
        kind = "user"
    else:
        return None
    if message.parent_tool_use_id:
        return None
    blocks: list[dict[str, Any]] = []
    for block in message.content:
        if isinstance(block, TextBlock):
            blocks.append({"type": "text", "text": block.text})
        elif isinstance(block, ToolUseBlock):
            blocks.append(
                {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
            )
        elif isinstance(block, ToolResultBlock):
            blocks.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.tool_use_id,
                    "content": block.content,
                    "is_error": block.is_error,
                }
            )
    return {
        "type": kind,
        "timestamp": datetime.now(UTC).isoformat(),
        "message": {"content": blocks},
    }


# --- ask_human -----------------------------------------------------------------

ASK_DESCRIPTION = (
    "Ask the person you are working for a question, on your Cylist card, and wait "
    "for the answer. Use it when you cannot reasonably decide alone (a product "
    "choice, an ambiguity in the card, something only they know), not to report "
    "progress. Offer 2-4 short options when the choice is between known "
    "alternatives; they may also type a reply. The answer is this tool's result, so "
    "you carry on in the same turn. If nobody answers within the timeout the result "
    "says so: decide yourself and say what you chose."
)

ASK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "question": {"type": "string", "description": "One clear question."},
        "options": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Up to six short choices, in the order to show them.",
        },
        "timeout_minutes": {
            "type": "integer",
            "minimum": 1,
            "maximum": 240,
            "description": "How long to wait for an answer. Default 30.",
        },
    },
    "required": ["question"],
}


async def ask_question(
    http: Client, task: str, session_id: str, question: str, options: list[str], minutes: int
) -> dict[str, Any]:
    """Put a question on the card for this session, and long-poll for the answer."""
    asked = await in_thread(
        http.post,
        f"/tasks/{task}/agent-prompts",
        {
            "question": question,
            "options": options,
            "timeout_seconds": max(60, minutes * 60),
            "client_session_id": session_id,
        },
    )
    output.warn(f"  Asked on the board: {question}")
    path = f"/tasks/{task}/agent-prompts/{asked['id']}"
    current: dict[str, Any] = asked
    try:
        while current.get("status") == "open":
            current = await in_thread(http.get, path, wait=ASK_POLL_SECONDS)
    except asyncio.CancelledError:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(
                in_thread(http.post, f"{path}/withdraw", {"reason": "interrupted"}), 5
            )
        raise
    return answer_payload(current, minutes)


def answer_payload(prompt: dict[str, Any], minutes: int) -> dict[str, Any]:
    """What the model is handed back. The same shape as the MCP ``ask_human``'s."""
    status = prompt.get("status")
    if status == "answered":
        return {
            "answered": True,
            "answer": prompt.get("answer"),
            "option": prompt.get("answer_key"),
            "answered_by": prompt.get("answered_by"),
        }
    if status == "expired":
        why = (
            f"Nobody answered within {minutes} minutes. Decide for yourself and say what you chose."
        )
    else:
        reason = str(prompt.get("closed_reason") or "the session ended").replace("_", " ")
        why = f"The question was withdrawn before anybody answered it: {reason}."
    return {"answered": False, "status": status, "message": why}


def board_server(http: Client, task: str, session_id: str) -> McpSdkServerConfig:
    @tool("ask_human", ASK_DESCRIPTION, ASK_SCHEMA)
    async def ask_human(args: dict[str, Any]) -> dict[str, Any]:
        options = [str(option) for option in args.get("options") or []]
        minutes = min(240, max(1, int(args.get("timeout_minutes") or 30)))
        try:
            payload = await ask_question(
                http, task, session_id, str(args.get("question") or ""), options, minutes
            )
        except CylistError as exc:
            return {"content": [{"type": "text", "text": exc.message}], "is_error": True}
        return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}]}

    return create_sdk_mcp_server("board", tools=[ask_human])


# --- Running it ----------------------------------------------------------------


def briefing(task: dict[str, Any]) -> str:
    """The first prompt, when none is given: the card itself."""
    ref = task.get("reference")
    description = str(task.get("description") or "").strip()
    return f"Work on Cylist card {ref}: {task.get('title', '')}\n\n{description}".strip()


def system_note(ref: str) -> str:
    return (
        f"You are working on Cylist card {ref}. What you do shows on the card as you "
        "work, and the person you work for watches the board rather than this terminal. "
        f"When you need a decision from them, use the {ASK_TOOL} tool; the answer comes "
        "back as its result. Tool permissions are also answered on the board."
    )


async def run_agent(
    ctx: Context,
    task: dict[str, Any],
    prompt: str,
    *,
    model: str | None = None,
    permission_mode: PermissionMode | None = None,
    interactive: bool = True,
) -> None:
    """Put a session on the card, run the agent until it is done, take it off."""
    ref = str(task["reference"])
    session_id = str(uuid.uuid4())
    link = Link(ctx, session_id, _connect)
    bridge = Bridge(ref, link.send, cwd=str(Path.cwd()))
    linking = asyncio.ensure_future(link.run(bridge))
    http = ctx.build_client(ctx.config.require_token())

    async def can_use_tool(
        tool_name: str, tool_input: dict[str, Any], context: ToolPermissionContext
    ) -> PermissionResult:
        output.warn(f"  Waiting on the board: {narrate.describe_tool(tool_name, tool_input)}")
        answer = await bridge.ask(tool_name, tool_input, wait=PERMISSION_WAIT)
        verdict = decision(answer, tool_name, tool_input, context.suggestions)
        output.warn(f"  Board: {answer.get('answer') if answer else 'no answer'}")
        return verdict

    options = ClaudeAgentOptions(
        session_id=session_id,
        cwd=str(Path.cwd()),
        model=model,
        permission_mode=permission_mode,
        system_prompt={"type": "preset", "preset": "claude_code", "append": system_note(ref)},
        mcp_servers={"board": board_server(http, ref, session_id)},
        allowed_tools=[ASK_TOOL],
        can_use_tool=can_use_tool,
        # The user-wide cylist hooks fire in this claude too. Unbound and with
        # presence off they do nothing, so the card hears one session, not two.
        env={"CYLIST_TASK": "", "CYLIST_PRESENCE": "off"},
    )
    # ask_human is allowed outright on purpose, so the callback never sees it;
    # the SDK's warning that the allow rule "shadows" can_use_tool is about
    # exactly that and nothing else.
    warnings.filterwarnings("ignore", category=CanUseToolShadowedWarning)
    try:
        await link.ready(linking)
        output.warn(f"{ref} is on the board. Session {session_id}")
        async with ClaudeSDKClient(options=options) as agent:
            while prompt:
                bridge.turn(ended=False)
                await agent.query(prompt)
                async for message in agent.receive_response():
                    _show(message, bridge)
                bridge.turn(ended=True)
                prompt = await _next_prompt() if interactive else ""
    finally:
        with contextlib.suppress(Exception):
            await link.finish("session_ended")
        linking.cancel()
        http.close()


def _show(message: Message, bridge: Bridge) -> None:
    record = record_of(message)
    for entry in bridge.saw(record) if record else []:
        if entry.kind == "said":
            output.echo(entry.text)
        else:
            output.warn(f"  {entry.kind.upper():<6} {entry.text}")
    if isinstance(message, ResultMessage):
        cost = f", ${message.total_cost_usd:.2f}" if message.total_cost_usd else ""
        output.warn(f"  Turn over: {message.num_turns} steps{cost}")


async def _next_prompt() -> str:
    try:
        line = await in_thread(input, "\nReply to the agent, or press Enter to finish: ")
    except EOFError:
        return ""
    return line.strip()

"""What an agent defined on a project may do, as the tools that stand for it.

A project's agent carries a list of actions (``AgentAction`` in
``backend/app/models/project_agent.py``) and ``cylist run`` is where they mean
something: a tool call outside them is refused before it runs, whatever the
machine's own settings allow. Inside them nothing is granted either — a shell
command an agent *may* run still waits for a person on the board, as any would.

The list is closed. A tool this module has never heard of is refused rather
than let through, so a tool Claude Code gains next month does not quietly widen
every agent there is.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

LABELS: dict[str, str] = {
    "read_files": "read files",
    "edit_files": "edit files",
    "run_commands": "run commands",
    "browse_web": "browse the web",
    "comment": "comment on cards",
    "update_cards": "update and move cards",
    "create_cards": "create cards",
    "write_docs": "write docs",
    "use_other_tools": "use other connected tools",
}
"""Every action, in the words a refusal and the agent's own briefing use."""

_CLAUDE_CODE: dict[str, tuple[str, ...]] = {
    "read_files": ("Read", "Grep", "Glob", "LS", "NotebookRead", "LSP"),
    "edit_files": ("Edit", "MultiEdit", "Write", "NotebookEdit"),
    # A subagent is here because it is a process of its own to answer for.
    "run_commands": (
        "Bash",
        "BashOutput",
        "KillShell",
        "PowerShell",
        "Monitor",
        "Agent",
        "Task",
    ),
    "browse_web": ("WebFetch", "WebSearch"),
    "use_other_tools": ("ListMcpResourcesTool", "ReadMcpResourceTool"),
}

_BOARD: dict[str, tuple[str, ...]] = {
    "comment": ("add_comment",),
    "update_cards": (
        "update_task",
        "move_task",
        "set_task_status",
        "set_task_goal",
        "set_task_agent",
        "set_goal_status",
        "finish_subtask",
        "set_checklist_item",
    ),
    "create_cards": ("create_task", "create_subtask", "add_checklist_item", "create_goal"),
    "write_docs": ("write_doc", "add_link"),
}

_ALWAYS = frozenset(
    {
        "TodoWrite",
        "TaskCreate",
        "TaskUpdate",
        "TaskList",
        "TaskGet",
        "ToolSearch",
        "Skill",
        "EnterPlanMode",
        "ExitPlanMode",
    }
)
"""The harness's own bookkeeping, which touches nothing outside the session."""

_BOARD_READS = ("ask_", "get_", "list_", "read_")
_BOARD_READ_TOOLS = frozenset({"day_report", "download_skill", "place_doc"})

BOARD_SERVER = "cylist"
"""The name ``cylist setup`` and the Agents page register the MCP server under."""

RUN_SERVER = "board"
"""The server ``cylist run`` itself adds, which holds only ``ask_human``."""

_ACTION_OF = {tool: action for action, tools in _CLAUDE_CODE.items() for tool in tools}
_ACTION_OF_BOARD = {tool: action for action, tools in _BOARD.items() for tool in tools}


def refusal(tool: str, tool_input: Any, actions: Iterable[str]) -> str | None:
    """Why an agent with these actions may not call this tool, or None if it may."""
    allowed = set(actions)
    if tool in _ALWAYS:
        return None

    action: str | None
    if tool.startswith("mcp__"):
        server, _, name = tool.removeprefix("mcp__").partition("__")
        if server == RUN_SERVER:
            return None
        if server == BOARD_SERVER:
            if name.startswith(_BOARD_READS) or name in _BOARD_READ_TOOLS:
                return None
            action = _ACTION_OF_BOARD.get(name)
        else:
            action = "use_other_tools"
    else:
        action = _ACTION_OF.get(tool)

    if action is None:
        return f"{tool} is not among the actions this agent has on the Cylist board."
    if action not in allowed:
        return f"This agent may not {LABELS[action]}: its Cylist project has not allowed it to."
    # A subagent in the cloud is out of reach of the hook that asks this.
    if isinstance(tool_input, dict) and tool_input.get("isolation") == "remote":
        return "This agent may not start a subagent on another machine."
    return None


def hidden_tools(actions: Iterable[str]) -> list[str]:
    """The tools to take out of the agent's sight, so it does not plan around
    one it would only be refused. :func:`refusal` is still what decides."""
    allowed = set(actions)
    hidden = [tool for tool, action in _ACTION_OF.items() if action not in allowed]
    hidden += [
        f"mcp__{BOARD_SERVER}__{tool}"
        for tool, action in _ACTION_OF_BOARD.items()
        if action not in allowed
    ]
    return hidden


def briefing(agent: dict[str, Any]) -> str:
    """The agent's part of the system prompt: who it is, what it may do, its prompt."""
    may = [LABELS[action] for action in agent.get("actions") or [] if action in LABELS]
    return (
        f"On this card you are the agent {agent.get('name')!r}. Besides reading the board "
        f"and asking a person, you may: {', '.join(may) or 'nothing else'}. Any other tool "
        "is refused, so do not look for a way round it; say on the board what you could "
        f"not do.\n\nYour standing instructions:\n\n{agent.get('prompt') or ''}"
    )

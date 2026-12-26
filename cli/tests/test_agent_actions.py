"""Which tools each of an agent's actions stands for."""

from __future__ import annotations

import pytest

from cylist_cli import agent_actions
from cylist_cli.agent_actions import LABELS, refusal


@pytest.mark.parametrize(
    ("tool", "action"),
    [
        ("Read", "read_files"),
        ("Write", "edit_files"),
        ("Bash", "run_commands"),
        ("Agent", "run_commands"),
        ("WebFetch", "browse_web"),
        ("mcp__cylist__add_comment", "comment"),
        ("mcp__cylist__set_task_agent", "update_cards"),
        ("mcp__cylist__create_subtask", "create_cards"),
        ("mcp__cylist__write_doc", "write_docs"),
        ("mcp__gmail__send_message", "use_other_tools"),
    ],
)
def test_a_tool_needs_its_own_action_and_no_other(tool: str, action: str) -> None:
    assert refusal(tool, {}, [action]) is None
    refused = refusal(tool, {}, [other for other in LABELS if other != action])
    assert refused is not None
    assert LABELS[action] in refused


@pytest.mark.parametrize(
    "tool",
    [
        "TodoWrite",
        "mcp__board__ask_human",
        "mcp__cylist__ask_human",
        "mcp__cylist__get_task",
        "mcp__cylist__day_report",
    ],
)
def test_reading_the_board_and_asking_need_no_action(tool: str) -> None:
    assert refusal(tool, {}, []) is None


@pytest.mark.parametrize("tool", ["RemoteTrigger", "mcp__cylist__reveal_secret", ""])
def test_a_tool_nobody_classified_is_refused_whatever_is_allowed(tool: str) -> None:
    assert refusal(tool, {}, LABELS) is not None


def test_a_subagent_out_of_the_fences_reach_is_refused() -> None:
    assert refusal("Agent", {"isolation": "worktree"}, LABELS) is None
    assert refusal("Agent", {"isolation": "remote"}, LABELS) is not None


def test_what_is_hidden_is_exactly_what_would_be_refused() -> None:
    actions = ["read_files", "write_docs"]
    hidden = agent_actions.hidden_tools(actions)
    assert all(refusal(tool, {}, actions) for tool in hidden)
    assert "Read" not in hidden
    assert agent_actions.hidden_tools(LABELS) == []


def test_the_briefing_names_the_actions_and_ends_on_the_prompt() -> None:
    brief = agent_actions.briefing({"name": "Coder", "prompt": "Small diffs.", "actions": []})
    assert "nothing else" in brief
    assert brief.endswith("Small diffs.")

"""The harnesses a runner can start, and the little that is particular to each.

A team agent says who to be; a harness is what plays it. Everything they share
is in :mod:`cylist_cli.acp`, so adding one is an entry in :data:`HARNESSES`.
"""

from __future__ import annotations

import os
import shlex
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cylist_cli.errors import CylistError


@dataclass(frozen=True)
class Harness:
    name: str
    argv: tuple[str, ...]
    """What starts it speaking ACP on stdio."""

    asking_mode: str
    """The session mode in which it asks before acting. Set on every session: a
    harness may otherwise start in whatever mode its owner prefers for their own
    work, and one that approves for itself never asks the board anything."""

    session_meta: Callable[[frozenset[str]], dict[str, Any] | None]
    """``_meta`` for ``session/new``, given the agent's abilities. For what ACP
    has no word of its own for: keeping a tool from the agent altogether."""

    def command(self) -> tuple[str, ...]:
        """Its command, or the one ``CYLIST_ACP_<NAME>`` gives instead."""
        override = os.environ.get(f"CYLIST_ACP_{self.name.upper()}")
        return tuple(shlex.split(override)) if override else self.argv

    def installed(self) -> bool:
        return shutil.which(self.command()[0]) is not None


def _claude_meta(abilities: frozenset[str]) -> dict[str, Any]:
    """Tools the agent may not use are taken away, not merely refused.

    ``settingSources`` leaves out the machine owner's own settings, whose allow
    rules were written for their own sessions. It does not reach their default
    mode, which the adapter reads by itself: ``asking_mode`` is for that.
    """
    kept_from_it = []
    if "edit_files" not in abilities:
        kept_from_it += ["Edit", "MultiEdit", "Write", "NotebookEdit"]
    if "run_commands" not in abilities:
        kept_from_it += ["Bash"]
    if "move_cards" not in abilities:
        kept_from_it += [
            "mcp__cylist__move_task",
            "mcp__cylist__finish_subtask",
            "mcp__cylist__set_task_status",
        ]
    return {
        "claudeCode": {
            "options": {
                "disallowedTools": kept_from_it,
                "settingSources": ["project"],
                "allowDangerouslySkipPermissions": False,
            }
        }
    }


HARNESSES: dict[str, Harness] = {
    "claude": Harness(
        name="claude",
        # Pinned: what npx fetches is run with this machine's logins.
        argv=("npx", "-y", "@agentclientprotocol/claude-agent-acp@0.120.1"),
        asking_mode="default",
        session_meta=_claude_meta,
    ),
}


def available() -> list[Harness]:
    """The ones this machine can start."""
    found = [harness for harness in HARNESSES.values() if harness.installed()]
    if not found:
        raise CylistError(
            "No harness to run agents in. The Claude one needs Node.js 22 or later, for npx."
        )
    return found

"""The harnesses a runner can start, and the little that is particular to each.

A team agent says who to be; a harness is what plays it. Everything they share
is in :mod:`cylist_cli.acp`, so adding one is an entry in :data:`HARNESSES`.
"""

from __future__ import annotations

import os
import shlex
import shutil
from collections.abc import Callable, Sequence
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

    signed_in: Callable[[str], dict[str, str]]
    """What its environment needs to use an API key, where there is no login."""

    program: str | None = None
    """What has to be installed besides, when the command alone would not say:
    ``npx`` is there whether or not anybody uses the harness it would fetch."""

    on_commands: str | None = None
    """How an agent that may run commands gets one approved, where the harness
    leaves it to the model to ask."""

    def command(self) -> tuple[str, ...]:
        """Its command, or the one ``CYLIST_ACP_<NAME>`` gives instead."""
        override = os.environ.get(f"CYLIST_ACP_{self.name.upper()}")
        return tuple(shlex.split(override)) if override else self.argv

    def installed(self) -> bool:
        needed = [self.command()[0], *([self.program] if self.program else [])]
        return all(shutil.which(each) is not None for each in needed)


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
        signed_in=lambda key: {"ANTHROPIC_API_KEY": key},
    ),
    "codex": Harness(
        name="codex",
        argv=("npx", "-y", "@agentclientprotocol/codex-acp@2.18.0"),
        # Its own sandbox as well: a command that would write, or use the
        # network, does not run until it has been asked about.
        asking_mode="read-only",
        # It has no way to take a tool away. The mode and the policy are both.
        session_meta=lambda abilities: None,
        signed_in=lambda key: {
            "CODEX_API_KEY": key,
            "DEFAULT_AUTH_REQUEST": '{"methodId": "api-key"}',
            "NO_BROWSER": "1",
        },
        program="codex",
        on_commands=(
            "Your shell is read-only. For a command that writes anything, git included, or "
            "needs the network, ask for it to run with escalated permissions the first time, "
            "with a justification. That is what puts it to somebody on the board. Do not try "
            "it inside the sandbox first, and do not report it blocked without having asked."
        ),
    ),
}


def available(wanted: Sequence[str] = ()) -> list[Harness]:
    """The ones this machine can start, the one for an agent that takes any first.

    ``wanted`` is only those, in that order.
    """
    for name in wanted:
        if name not in HARNESSES:
            raise CylistError(f"No harness called {name!r}. There is {', '.join(HARNESSES)}.")
        if not HARNESSES[name].installed():
            raise CylistError(f"The {name} harness is not installed on this machine.")
    chosen = [HARNESSES[name] for name in dict.fromkeys(wanted)] or HARNESSES.values()
    found = [harness for harness in chosen if harness.installed()]
    if not found:
        raise CylistError(
            "No harness to run agents in. The Claude one needs Node.js 22 or later, for npx."
        )
    return found

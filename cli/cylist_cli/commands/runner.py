"""``cylist runner ATL`` — play a project's team agents on this machine."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import Any

from cylist_cli import output
from cylist_cli.context import Context


def register(subparsers: Any) -> None:
    runner = subparsers.add_parser(
        "runner",
        help="Run the team agents people put on a project's cards.",
        description=(
            "Waits for team agents to be put on PROJECT's cards and plays them here, one card "
            "at a time, each card in a git worktree of its own. The card shows the work and "
            "answers what the agent asks. Takes only the runs you asked for, unless --anyone."
        ),
    )
    runner.add_argument("project", metavar="PROJECT", help="Project key, e.g. ATL.")
    runner.add_argument(
        "--repo", type=Path, default=None, help="The project's git repository. Default: this one."
    )
    runner.add_argument(
        "--base", default="HEAD", help="What a card's branch starts from. Default: HEAD."
    )
    runner.add_argument(
        "--anyone",
        action="store_true",
        help=(
            "Also take runs other people on the project asked for. Their agents' "
            "instructions then run on this machine, with its logins."
        ),
    )
    runner.add_argument(
        "--harness",
        action="append",
        default=[],
        metavar="NAME",
        help=(
            "Run agents only in this: claude or codex. Repeat it for more; the first plays "
            "the agents that take any. Default: every one installed, claude first."
        ),
    )
    runner.add_argument(
        "--once", action="store_true", help="Stop when nothing is waiting, rather than wait."
    )
    runner.set_defaults(handler=_run)


def _run(args: argparse.Namespace, ctx: Context) -> None:
    # Imported here: `commands` imports every module on every hook invocation.
    from cylist_cli import harnesses, team_runner, worktrees

    project = str(args.project).strip().upper()
    repo = worktrees.repository(args.repo or Path.cwd())
    found = harnesses.available(args.harness)
    output.warn(
        f"Running {project}'s agents in {repo}, with {', '.join(h.name for h in found)}. "
        + ("Taking anybody's runs." if args.anyone else "Taking only your own runs.")
    )
    asyncio.run(
        team_runner.serve(
            ctx, project, repo, found, base=args.base, anyone=args.anyone, once=args.once
        )
    )

"""``cylist server-run`` — one step of a run on our own servers.

What the runner image's containers are started with. Not for a person, so it is
left out of ``cylist --help``.
"""

from __future__ import annotations

import argparse
from typing import Any

from cylist_cli.context import Context


def register(subparsers: Any) -> None:
    step = subparsers.add_parser(
        "server-run",
        description="One step of a team agent's run on the server. Started by the dispatcher.",
    )
    step.add_argument("step", choices=("fetch", "play", "push"))
    step.set_defaults(handler=_run)


def _run(args: argparse.Namespace, ctx: Context) -> None:
    # Imported here: `commands` imports every module on every hook invocation.
    from cylist_cli import server_run

    steps = {"fetch": server_run.fetch, "play": server_run.play, "push": server_run.push}
    steps[args.step](ctx, server_run.Job.load())

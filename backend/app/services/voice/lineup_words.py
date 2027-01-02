"""A card's workflow in words: voice has no tree to point at.

The steps are a flow's own, as :mod:`app.services.lineups` writes them out: every
agent in them has its name, and there is no workflow left inside.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from copy import deepcopy

from app.services import lineups
from app.services.lineups import Step, StepKind, StepState


def listed(names: Iterable[str]) -> str:
    """ "UX", "UX and Dev", "UX, Dev and QA"."""
    *most, last = dict.fromkeys(names)
    return f"{', '.join(most)} and {last}" if most else last


def order(steps: Sequence[Step]) -> str:
    """Whose turn comes after whose: "PM, then UX alongside Dev, then QA"."""
    return ", then ".join(_turns(steps))


def _turns(steps: Sequence[Step]) -> list[str]:
    turns = []
    for step in steps:
        if step["kind"] == StepKind.AGENT:
            turns.append(step["name"])
        elif step["kind"] == StepKind.PARALLEL:
            branches = [" followed by ".join(_turns(branch)) for branch in step["branches"]]
            if said := " alongside ".join(branch for branch in branches if branch):
                turns.append(said)
    return turns


def checks(steps: Sequence[Step]) -> list[Step]:
    return [step for step in lineups.leaves(steps) if step["kind"] == StepKind.HUMAN]


def waiting(steps: Sequence[Step]) -> list[Step]:
    """The checks a person can answer now."""
    return [check for check in checks(steps) if check["state"] == StepState.WAITING]


def looked_at(steps: Sequence[Step], check: Step) -> list[Step]:
    """The agents whose work a check is there to look at: those just before it, which
    for one that opens a branch are before the branches. Empty at the very start."""
    return _before(steps, check, []) or []


def _before(steps: Sequence[Step], check: Step, earlier: list[Step]) -> list[Step] | None:
    for step in steps:
        if step is check:
            return earlier
        if step["kind"] == StepKind.AGENT:
            earlier = [step]
        elif step["kind"] == StepKind.PARALLEL:
            ends = []
            for branch in step["branches"]:
                found = _before(branch, check, earlier)
                if found is not None:
                    return found
                ends += [each for each in _last(branch) if each not in ends]
            earlier = ends or earlier
    return None


def _last(steps: Sequence[Step]) -> list[Step]:
    """The agents a list of steps ends with."""
    for step in reversed(steps):
        if step["kind"] == StepKind.AGENT:
            return [step]
        if step["kind"] == StepKind.PARALLEL and (
            found := [each for branch in step["branches"] for each in _last(branch)]
        ):
            return found
    return []


def approved_next(steps: Sequence[Step], check: Step) -> list[str]:
    """The agents whose turn it would be if this check were approved and no other."""
    before = {step["step"] for step, _ in lineups.due(steps).steps}
    after = deepcopy(list(steps))
    for step in lineups.leaves(after):
        if step["step"] == check["step"]:
            step["state"] = StepState.DONE.value
    return [
        step["name"]
        for step, _ in lineups.due(after).steps
        if step["kind"] == StepKind.AGENT and step["step"] not in before
    ]


def named(steps: Sequence[Step], state: StepState) -> list[str]:
    """The agents that are so now."""
    return [
        step["name"]
        for step in lineups.leaves(steps)
        if step["kind"] == StepKind.AGENT and step["state"] == state
    ]

"""The tree a workflow is: what may be in one, and what is next on a card's way
through it.

A workflow is a list of steps, one after another. A step is an agent, a person
looking (``human``), another workflow, or ``parallel``: branches that are lists
of steps themselves, all of which have to be over before the step after them.

A card's flow holds the same tree with the other workflows written out in place,
and on every agent and human a number and a :class:`StepState`. Nothing here
touches the database, and the functions that change a flow's tree change it in
place: hand them a copy of what the row holds.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.core.errors import UnprocessableRequestError

MAX_STEPS = 30
"""Agents and human checks in one workflow, those of the workflows in it included."""

Step = dict[str, Any]


class StepKind(StrEnum):
    AGENT = "agent"
    HUMAN = "human"
    """A person looks at what came before, and sends it on or back."""
    WORKFLOW = "workflow"
    PARALLEL = "parallel"


class StepState(StrEnum):
    """Where one agent or human check of a card's flow is."""

    AHEAD = "ahead"
    """Not started. Also an agent whose turn it is while another one is changing files."""
    RUNNING = "running"
    WAITING = "waiting"
    DONE = "done"
    FAILED = "failed"
    STOPPED = "stopped"
    """Was running when another branch failed, and starts over with it."""


@dataclass(frozen=True)
class Written:
    """A saved workflow, as much of it as another one needs."""

    name: str
    steps: Sequence[Step]


def leaves(steps: Sequence[Step]) -> Iterator[Step]:
    """Every step that is not a parallel one, in the order they are drawn."""
    for step in steps:
        if step["kind"] == StepKind.PARALLEL:
            for branch in step["branches"]:
                yield from leaves(branch)
        else:
            yield step


def ids(steps: Sequence[Step], kind: StepKind) -> set[UUID]:
    """The agents, or the workflows, named in a tree."""
    return {UUID(step[f"{kind}_id"]) for step in leaves(steps) if step["kind"] == kind}


def written_out(
    steps: Sequence[Step], saved: Mapping[UUID, Written], within: tuple[UUID, ...] = ()
) -> list[Step]:
    """The steps with every workflow in them replaced by its own.

    Raises:
        UnprocessableRequestError: if one of them is, in the end, inside itself,
            or it all comes to nothing or too much.
    """
    out = _written_out(steps, saved, within)
    found = list(leaves(out))
    if not any(step["kind"] == StepKind.AGENT for step in found):
        raise UnprocessableRequestError("A workflow needs at least one agent.")
    if len(found) > MAX_STEPS:
        raise UnprocessableRequestError(
            f"A workflow can have {MAX_STEPS} steps, counting those of the workflows in it. "
            f"This comes to {len(found)}.",
            details={"steps": len(found), "most": MAX_STEPS},
        )
    return out


def _written_out(
    steps: Sequence[Step], saved: Mapping[UUID, Written], within: tuple[UUID, ...]
) -> list[Step]:
    out: list[Step] = []
    for step in steps:
        if step["kind"] == StepKind.PARALLEL:
            branches = [_written_out(branch, saved, within) for branch in step["branches"]]
            out.append({**step, "branches": branches})
        elif step["kind"] == StepKind.WORKFLOW:
            inner = UUID(step["workflow_id"])
            if inner in within:
                raise UnprocessableRequestError(
                    f"{saved[inner].name} would end up inside itself.",
                    details={"workflow_id": str(inner)},
                )
            out.extend(_written_out(saved[inner].steps, saved, (*within, inner)))
        else:
            out.append(dict(step))
    return out


@dataclass
class Due:
    """What can start now."""

    steps: list[tuple[Step, list[str]]] = field(default_factory=list)
    """Each with what people said on sending it on."""
    over: bool = False
    said: list[str] = field(default_factory=list)


def due(steps: Sequence[Step], said: Sequence[str] = ()) -> Due:
    """The steps whose turn it is and that have not started.

    What a person says at a check goes to whatever starts after it, which after
    branches may be a good while later.
    """
    heard = list(said)
    for step in steps:
        if step["kind"] == StepKind.PARALLEL:
            branches = [due(branch, heard) for branch in step["branches"]]
            if not all(branch.over for branch in branches):
                return Due([found for branch in branches for found in branch.steps])
            heard = list(dict.fromkeys(note for branch in branches for note in branch.said))
        elif step["state"] == StepState.DONE:
            if step["kind"] == StepKind.AGENT:
                heard = []
            elif step.get("said"):
                heard.append(step["said"])
        elif step["state"] == StepState.AHEAD:
            return Due([(step, heard)])
        else:
            return Due()
    return Due(over=True, said=heard)


def sent_back(steps: Sequence[Step], check: Step) -> list[Step]:
    """What is done again when a person sends a check back: the agent just before
    it, or the last of each branch. With any check between them, which then has
    to be looked at again. Empty if its branch starts with the check.
    """
    at = next((index for index, step in enumerate(steps) if step is check), None)
    if at is not None:
        return _last(steps[:at])
    for step in steps:
        if step["kind"] == StepKind.PARALLEL:
            for branch in step["branches"]:
                if found := sent_back(branch, check):
                    return found
    return []


def _last(steps: Sequence[Step]) -> list[Step]:
    found: list[Step] = []
    for step in reversed(steps):
        if step["kind"] == StepKind.PARALLEL:
            return found + [each for branch in step["branches"] for each in _last(branch)]
        found.append(step)
        if step["kind"] == StepKind.AGENT:
            return found
    return []

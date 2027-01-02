"""The commands the team agents service takes."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from app.models.team_agent import (
    HARNESS_MAX_LENGTH,
    MODEL_MAX_LENGTH,
    NAME_MAX_LENGTH,
    AgentAbility,
    AgentRunState,
    RunPlace,
)
from app.services.commands.base import Command
from app.services.lineups import MAX_STEPS, StepKind

INSTRUCTIONS_MAX_LENGTH = 40_000
HANDOVER_MAX_LENGTH = 40_000
MAX_BRANCHES = 6
STEP_NOTE_MAX_LENGTH = 2000

Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX_LENGTH)
]
Instructions = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=INSTRUCTIONS_MAX_LENGTH)
]
Harness = Annotated[
    str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]*$", max_length=HARNESS_MAX_LENGTH)
]


Place = Annotated[
    RunPlace,
    Field(
        description=(
            "`machine`, for a `cylist runner`; or `server`, which uses the key of whoever "
            "asked and has to be on for the project."
        )
    ),
]


class TeamAgentCreate(Command):
    """A role for an agent to play on this project."""

    name: Name = Field(examples=["UX"])
    instructions: Instructions = Field(description="Who it is and how it works, in markdown.")
    handover: str | None = Field(
        default=None,
        max_length=2000,
        description="What it has to end with, e.g. 'the pull request's link'.",
    )
    abilities: list[AgentAbility] = Field(
        default_factory=list, description="What it may do beyond reading. Empty is read only."
    )
    skill_ids: list[UUID] = Field(
        default_factory=list, max_length=20, description="Skills on this project to hand it."
    )
    harness: Harness | None = Field(
        default=None, description="The harness that has to play it, e.g. `claude`. Null is any."
    )
    model: str | None = Field(default=None, max_length=MODEL_MAX_LENGTH)


class TeamAgentUpdate(Command):
    """Every field optional; one left out is left alone."""

    name: Name | None = None
    instructions: Instructions | None = None
    handover: str | None = Field(default=None, max_length=2000)
    abilities: list[AgentAbility] | None = None
    skill_ids: list[UUID] | None = Field(default=None, max_length=20)
    harness: Harness | None = None
    model: str | None = Field(default=None, max_length=MODEL_MAX_LENGTH)


class WorkflowStep(Command):
    """One step: an agent, a person looking, another workflow, or branches at once."""

    kind: StepKind = StepKind.AGENT
    agent_id: UUID | None = Field(default=None, description="For an `agent` step.")
    note: str | None = Field(
        default=None,
        max_length=STEP_NOTE_MAX_LENGTH,
        description="For an `agent` step: what it should know besides, for this step.",
    )
    workflow_id: UUID | None = Field(
        default=None, description="For a `workflow` step: another one on this project."
    )
    branches: list[Steps] | None = Field(
        default=None,
        description=(
            "For a `parallel` step: lists of steps that go on side by side. The step after "
            "waits for all of them. Agents that may change files still take turns."
        ),
        max_length=MAX_BRANCHES,
    )
    approve: bool = Field(
        default=False, description="On an `agent` step, short for a `human` step after it."
    )

    @model_validator(mode="after")
    def _holds_what_its_kind_needs(self) -> Self:
        needs = {
            StepKind.AGENT: self.agent_id is not None,
            StepKind.HUMAN: True,
            StepKind.WORKFLOW: self.workflow_id is not None,
            StepKind.PARALLEL: self.branches is not None and len(self.branches) > 1,
        }
        if not needs[self.kind]:
            raise ValueError(
                {
                    StepKind.AGENT: "An agent step needs an agent_id.",
                    StepKind.WORKFLOW: "A workflow step needs a workflow_id.",
                    StepKind.PARALLEL: "A parallel step needs two branches or more.",
                }[self.kind]
            )
        return self

    def stored(self) -> dict[str, Any]:
        """Only what its kind uses."""
        match self.kind:
            case StepKind.AGENT:
                note = (self.note or "").strip() or None
                return {"kind": self.kind.value, "agent_id": str(self.agent_id), "note": note}
            case StepKind.WORKFLOW:
                return {"kind": self.kind.value, "workflow_id": str(self.workflow_id)}
            case StepKind.PARALLEL:
                branches = [stored_steps(branch) for branch in self.branches or []]
                return {"kind": self.kind.value, "branches": branches}
            case StepKind.HUMAN:
                return {"kind": self.kind.value}


Steps = Annotated[list[WorkflowStep], Field(min_length=1, max_length=MAX_STEPS)]
WorkflowStep.model_rebuild()


def stored_steps(steps: list[WorkflowStep]) -> list[dict[str, Any]]:
    """As a row holds them, with each ``approve`` as the human step it is short for."""
    out = []
    for index, step in enumerate(steps):
        out.append(step.stored())
        # After the last one there was never anything to hold up.
        if step.approve and step.kind is StepKind.AGENT and index < len(steps) - 1:
            out.append({"kind": StepKind.HUMAN.value})
    return out


class AgentWorkflowCreate(Command):
    """An order of agents, by a name to pick it by."""

    name: Name = Field(examples=["PM, UX, Coding"])
    steps: Steps


class AgentWorkflowUpdate(Command):
    """Every field optional. A card already going through it is not changed."""

    name: Name | None = None
    steps: Steps | None = None


class AgentTriggerCreate(Command):
    """Exactly one of ``agent_id`` and ``workflow_id``."""

    name: Name = Field(examples=["Review what is dev complete"])
    enabled: bool = True
    to_column_id: UUID = Field(description="The column a card has to arrive in.")
    needs_pr: bool = Field(
        default=False,
        description=(
            "Only a card with a pull request. One added once the card is in the column counts too."
        ),
    )
    template_id: UUID | None = Field(default=None, description="Only cards of this template.")
    agent_id: UUID | None = None
    workflow_id: UUID | None = None
    place: Place = RunPlace.MACHINE


class AgentTriggerUpdate(Command):
    """Every field optional. Naming an agent takes the workflow off, and the
    other way round. Saving it makes its runs the caller's."""

    name: Name | None = None
    enabled: bool | None = None
    to_column_id: UUID | None = None
    needs_pr: bool | None = None
    template_id: UUID | None = None
    agent_id: UUID | None = None
    workflow_id: UUID | None = None
    place: Place | None = None


class AgentFlowStart(Command):
    """A saved workflow, or steps for this card alone."""

    workflow_id: UUID | None = None
    steps: Steps | None = None
    place: Place = RunPlace.MACHINE


class AgentFlowResume(Command):
    step: int | None = Field(
        default=None,
        description="Which human check this answers. May be left out where only one is waiting.",
    )
    again: bool = Field(
        default=False,
        description=(
            "Run the agent before the check once more rather than go on; or, for a workflow "
            "that failed, whatever failed or was stopped."
        ),
    )
    note: str | None = Field(
        default=None, max_length=5000, description="Something to tell the agent that runs next."
    )


class AgentRunCreate(Command):
    agent_id: UUID = Field(description="One of the project's team agents.")
    place: Place = RunPlace.MACHINE


class AgentRunClaim(Command):
    """What a runner can play, and whose runs it will take."""

    harnesses: list[Harness] = Field(min_length=1, max_length=20)
    task_id: UUID | None = Field(
        default=None,
        description=(
            "Only runs on this card. For a runner already playing one there, to take those "
            "that go on beside it."
        ),
    )
    anyone: bool = Field(
        default=False,
        description=(
            "Take runs anybody on the project asked for. Off, only the caller's own: a run "
            "is instructions somebody else may have written, carried out on this machine."
        ),
    )


class AgentRunFinish(Command):
    state: Literal[AgentRunState.DONE, AgentRunState.FAILED]
    handover: str | None = Field(default=None, max_length=HANDOVER_MAX_LENGTH)
    error: str | None = Field(default=None, max_length=2000)

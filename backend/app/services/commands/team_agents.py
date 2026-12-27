"""The commands the team agents service takes."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from app.models.team_agent import (
    HARNESS_MAX_LENGTH,
    MODEL_MAX_LENGTH,
    NAME_MAX_LENGTH,
    AgentAbility,
    AgentRunState,
)
from app.services.commands.base import Command

INSTRUCTIONS_MAX_LENGTH = 40_000
HANDOVER_MAX_LENGTH = 40_000

Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX_LENGTH)
]
Instructions = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=INSTRUCTIONS_MAX_LENGTH)
]
Harness = Annotated[
    str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]*$", max_length=HARNESS_MAX_LENGTH)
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


class AgentRunCreate(Command):
    agent_id: UUID = Field(description="One of the project's team agents.")


class AgentRunClaim(Command):
    """What a runner can play, and whose runs it will take."""

    harnesses: list[Harness] = Field(min_length=1, max_length=20)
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

"""The commands the project agents service takes.

Plain inputs to the service, validated as they are built. The HTTP layer
re-exports them (``app.schemas.project_agents``) as the bodies its routes
accept, so there is one definition and the service imports nothing from it.
"""

from __future__ import annotations

from pydantic import Field, field_validator

from app.models.project_agent import NAME_MAX_LENGTH, AgentAction
from app.services.commands.base import Command

PROMPT_MAX_LENGTH = 20_000

_ACTIONS = (
    "What the agent may do. `cylist run` refuses it every tool outside these. "
    "Reading the board and asking a person are always allowed."
)


def _stripped(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("must not be blank")
    return cleaned


def _in_order(actions: list[AgentAction]) -> list[AgentAction]:
    """Each action once, in the vocabulary's order, however they were sent."""
    return [action for action in AgentAction if action in actions]


class ProjectAgentCreate(Command):
    name: str = Field(min_length=1, max_length=NAME_MAX_LENGTH)
    prompt: str = Field(
        min_length=1,
        max_length=PROMPT_MAX_LENGTH,
        description="The standing instructions it works every one of its cards under.",
    )
    actions: list[AgentAction] = Field(
        default_factory=list, max_length=len(AgentAction), description=_ACTIONS
    )

    @field_validator("name", "prompt")
    @classmethod
    def _strip(cls, value: str) -> str:
        return _stripped(value)

    @field_validator("actions")
    @classmethod
    def _order(cls, value: list[AgentAction]) -> list[AgentAction]:
        return _in_order(value)


class ProjectAgentUpdate(Command):
    """Every field optional; omitted or null fields are left as they are."""

    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX_LENGTH)
    prompt: str | None = Field(default=None, min_length=1, max_length=PROMPT_MAX_LENGTH)
    actions: list[AgentAction] | None = Field(
        default=None,
        max_length=len(AgentAction),
        description=f"Replaces the whole list. {_ACTIONS}",
    )

    @field_validator("name", "prompt")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return None if value is None else _stripped(value)

    @field_validator("actions")
    @classmethod
    def _order(cls, value: list[AgentAction] | None) -> list[AgentAction] | None:
        return None if value is None else _in_order(value)

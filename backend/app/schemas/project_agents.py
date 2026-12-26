"""The agents written down on a project, and which cards each has."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from app.models.project_agent import AgentAction
from app.schemas.common import Page, Schema
from app.services.commands.project_agents import (
    ProjectAgentCreate as ProjectAgentCreate,
)
from app.services.commands.project_agents import (
    ProjectAgentUpdate as ProjectAgentUpdate,
)


class CardAgent(Schema):
    """The agent a card is given to, with everything needed to work as it."""

    id: UUID
    name: str
    prompt: str = Field(description="The standing instructions to work the card under.")
    actions: list[AgentAction] = Field(
        description="What it may do. Reading the board and asking a person are always allowed."
    )


class ProjectAgentRead(CardAgent):
    project_id: UUID
    open_task_count: int = Field(
        description="Cards and sub-tasks it has been given that are neither finished nor cancelled."
    )
    created_at: datetime


class ProjectAgentPage(Page[ProjectAgentRead]):
    """A page of a project's agents, by name."""

"""A project's team agents, and their runs."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from app.models.team_agent import AgentAbility, AgentRunState
from app.schemas.common import Page, Schema
from app.services.commands.team_agents import (
    AgentRunClaim as AgentRunClaim,
)
from app.services.commands.team_agents import (
    AgentRunCreate as AgentRunCreate,
)
from app.services.commands.team_agents import (
    AgentRunFinish as AgentRunFinish,
)
from app.services.commands.team_agents import (
    TeamAgentCreate as TeamAgentCreate,
)
from app.services.commands.team_agents import (
    TeamAgentUpdate as TeamAgentUpdate,
)


class TeamAgentRead(Schema):
    id: UUID
    project_id: UUID
    name: str
    instructions: str
    handover: str | None
    abilities: list[AgentAbility]
    skill_ids: list[UUID]
    harness: str | None
    model: str | None
    created_at: datetime
    updated_at: datetime


class TeamAgentPage(Page[TeamAgentRead]):
    """A page of a project's team agents, by name."""


class AgentRunRead(Schema):
    id: UUID
    task_id: UUID
    task_reference: str
    agent_id: UUID | None = Field(description="Null once the agent has been deleted.")
    agent_name: str
    state: AgentRunState
    requested_by: UUID | None
    requested_by_name: str | None
    harness: str | None = Field(description="What it was run in. Null until it is claimed.")
    handover: str | None = Field(description="What the agent left for whoever is next.")
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class AgentRunPage(Page[AgentRunRead]):
    """A page of a card's agent runs, newest first."""


class PriorHandover(Schema):
    agent_name: str
    handover: str


class ClaimedRun(Schema):
    """Everything a runner needs to start: the run, who to be, and what came before."""

    run: AgentRunRead
    agent: TeamAgentRead
    handovers: list[PriorHandover] = Field(
        description="What earlier runs on this card handed over, oldest first."
    )


class AgentRunOffer(Schema):
    claimed: ClaimedRun | None = Field(description="Null when nothing is waiting.")

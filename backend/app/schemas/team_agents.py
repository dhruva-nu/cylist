"""A project's team agents, and their runs."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from app.models.agent_flow import AgentFlowState
from app.models.team_agent import AgentAbility, AgentRunState, RunPlace
from app.schemas.common import Page, Schema
from app.services.commands.team_agents import (
    AgentFlowResume as AgentFlowResume,
)
from app.services.commands.team_agents import (
    AgentFlowStart as AgentFlowStart,
)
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
    AgentTriggerCreate as AgentTriggerCreate,
)
from app.services.commands.team_agents import (
    AgentTriggerUpdate as AgentTriggerUpdate,
)
from app.services.commands.team_agents import (
    AgentWorkflowCreate as AgentWorkflowCreate,
)
from app.services.commands.team_agents import (
    AgentWorkflowUpdate as AgentWorkflowUpdate,
)
from app.services.commands.team_agents import (
    TeamAgentCreate as TeamAgentCreate,
)
from app.services.commands.team_agents import (
    TeamAgentUpdate as TeamAgentUpdate,
)
from app.services.commands.team_agents import (
    WorkflowStep as WorkflowStep,
)
from app.services.lineups import StepKind, StepState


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
    place: RunPlace = Field(description="Whether it runs on the server or somebody's machine.")
    requested_by: UUID | None
    requested_by_name: str | None
    flow_id: UUID | None = Field(description="The workflow it is a step of, if it is one.")
    step: int | None = Field(description="The number of its step in that workflow.")
    note: str | None = Field(description="What the person who sent it on had to say.")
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


class WorkflowStepRead(Schema):
    kind: StepKind
    agent_id: UUID | None = None
    workflow_id: UUID | None = None
    name: str | None = Field(default=None, description="The agent's, or the workflow's.")
    note: str | None = None
    branches: list[list[WorkflowStepRead]] | None = None


class FlowStepRead(Schema):
    """A workflow's step on a card. Workflows within it are written out in place."""

    kind: StepKind = Field(description="`agent`, `human` or `parallel`.")
    step: int | None = Field(
        default=None, description="Its number in this flow, which its runs carry. Not its place."
    )
    state: StepState | None = Field(default=None, description="Null for a `parallel` step.")
    agent_id: UUID | None = None
    name: str | None = None
    note: str | None = None
    branches: list[list[FlowStepRead]] | None = None


class AgentWorkflowRead(Schema):
    id: UUID
    project_id: UUID
    name: str
    steps: list[WorkflowStepRead]
    created_at: datetime
    updated_at: datetime


class AgentWorkflowPage(Page[AgentWorkflowRead]):
    """A page of a project's agent workflows, by name."""


class AgentTriggerRead(Schema):
    id: UUID
    project_id: UUID
    name: str
    enabled: bool
    to_column_id: UUID
    needs_pr: bool
    template_id: UUID | None
    agent_id: UUID | None
    workflow_id: UUID | None
    run_as: UUID | None = Field(
        description="Whose runner, or whose key, what it starts uses: its last editor."
    )
    run_as_name: str | None
    place: RunPlace
    created_at: datetime
    updated_at: datetime


class AgentTriggerPage(Page[AgentTriggerRead]):
    """A page of a project's agent triggers, by name."""


class AgentFlowRead(Schema):
    id: UUID
    task_id: UUID
    name: str
    steps: list[FlowStepRead]
    state: AgentFlowState
    requested_by: UUID | None
    place: RunPlace
    triggered: bool = Field(description="Whether a trigger started it, rather than a person.")
    created_at: datetime
    updated_at: datetime


class AgentFlowPage(Page[AgentFlowRead]):
    """A page of a card's workflows, newest first."""

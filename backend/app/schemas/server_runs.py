"""Running team agents on our own servers."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import Field

from app.schemas.common import Schema
from app.schemas.team_agents import AgentRunRead, PriorHandover, TeamAgentRead
from app.services.commands.server_runs import (
    AgentCredentialSave as AgentCredentialSave,
)
from app.services.commands.server_runs import (
    ProjectServerSave as ProjectServerSave,
)
from app.services.commands.server_runs import (
    ServerRunFailed as ServerRunFailed,
)


class ProjectServerRead(Schema):
    available: bool = Field(description="Whether this Cylist can run agents on its server at all.")
    enabled: bool = Field(description="Whether this project's agents may run there.")
    harnesses: list[str] = Field(description="What the server can play.")
    repo_url: str | None
    base_branch: str | None
    token_hint: str | None = Field(description="The saved token's last characters.")
    updated_at: datetime | None


class AgentCredentialRead(Schema):
    harness: str
    secret_hint: str = Field(description="The key's last characters.")
    created_at: datetime
    updated_at: datetime


class ServerJobRepo(Schema):
    url: str
    base_branch: str
    token: str


class ServerJobRead(Schema):
    run: AgentRunRead
    agent: TeamAgentRead
    handovers: list[PriorHandover]
    project_id: UUID
    api_key: str
    run_token: str
    repo: ServerJobRepo
    time_limit_seconds: int


class ServerJobOffer(Schema):
    claimed: ServerJobRead | None

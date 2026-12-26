"""The agents written down on a project: who a card can be given to.

Addressed under their project when they are listed and written, and by their own
id once they exist. Giving one a card is `PATCH /tasks/{ref}` with an
`agent_id`, because it is the card that changes.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import guards
from app.api.deps import resolved_project
from app.api.paging import PageQuery
from app.api.presenters.tasks import read_tasks
from app.auth.dependencies import current_principal, require
from app.auth.permissions import Permission
from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.db import SessionDependency
from app.models.activity import EntityType, Verb
from app.models.project import Project
from app.models.project_agent import AgentAction, ProjectAgent
from app.schemas.common import Acknowledged
from app.schemas.project_agents import (
    ProjectAgentCreate,
    ProjectAgentPage,
    ProjectAgentRead,
    ProjectAgentUpdate,
)
from app.schemas.tasks import TaskSummaryPage
from app.services import activity, project_agents, projects
from app.services.paging import PageRequest

router = APIRouter(tags=["agents"])


async def resolved_agent(
    agent_id: UUID,
    principal: Principal = Depends(current_principal),
    session: AsyncSession = SessionDependency,
) -> ProjectAgent:
    """Turn the path segment into an agent, 404-ing if nothing matches — or if
    it is on a project the caller is not a member of."""
    agent = await project_agents.get(session, agent_id)
    await projects.require_reachable(
        session, agent.project_id, principal, project_agents.no_such_agent(agent_id)
    )
    return agent


WRITE_AGENTS = guards.on_project(Permission.AGENTS)
WRITE_THIS_AGENT = guards.for_entity(Permission.AGENTS, resolved_agent)


def _agent_read(agent: ProjectAgent, open_task_count: int) -> ProjectAgentRead:
    return ProjectAgentRead(
        id=agent.id,
        project_id=agent.project_id,
        name=agent.name,
        prompt=agent.prompt,
        actions=[AgentAction(action) for action in agent.actions],
        open_task_count=open_task_count,
        created_at=agent.created_at,
    )


async def _read_one(session: AsyncSession, agent: ProjectAgent) -> ProjectAgentRead:
    counts = await project_agents.open_task_counts(session, [agent.id])
    return _agent_read(agent, counts.get(agent.id, 0))


@router.get(
    "/projects/{project_ref}/agents",
    response_model=ProjectAgentPage,
    summary="List a project's agents",
)
async def list_agents(
    project: Project = Depends(resolved_project),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> ProjectAgentPage:
    """The agents written down on this project, by name, a page at a time.

    An agent here is a definition — a name, a prompt and what it may do — and
    not a running process. A card given to one is worked that way by
    `cylist run`.
    """
    found = await project_agents.list_for_project(session, project, page)
    counts = await project_agents.open_task_counts(session, [agent.id for agent in found.rows])
    return ProjectAgentPage(
        items=[_agent_read(agent, counts.get(agent.id, 0)) for agent in found.rows],
        next=found.next,
    )


@router.post(
    "/projects/{project_ref}/agents",
    response_model=ProjectAgentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add an agent to a project",
    responses={409: {"description": "Another agent on this project already has that name."}},
)
async def create_agent(
    body: ProjectAgentCreate,
    project: Project = Depends(resolved_project),
    principal: Principal = Depends(WRITE_AGENTS),
    session: AsyncSession = SessionDependency,
) -> ProjectAgentRead:
    """Write down an agent: its name, its prompt and the actions it may take.

    Give it work afterwards with `PATCH /tasks/{ref}` and its id as `agent_id`.
    """
    agent = await project_agents.create(session, project, body)
    await activity.record(
        session,
        principal,
        Verb.AGENT_CREATED,
        entity_type=EntityType.AGENT,
        entity_id=agent.id,
        project_id=project.id,
        payload={"name": agent.name, "actions": agent.actions},
    )
    return _agent_read(agent, 0)


@router.get("/agents/{agent_id}", response_model=ProjectAgentRead, summary="Get an agent")
async def get_agent(
    agent: ProjectAgent = Depends(resolved_agent),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
) -> ProjectAgentRead:
    """One agent: its prompt, its actions and how much open work it has."""
    return await _read_one(session, agent)


@router.get(
    "/agents/{agent_id}/tasks",
    response_model=TaskSummaryPage,
    summary="Read an agent's open cards, a page at a time",
)
async def list_agent_tasks(
    agent: ProjectAgent = Depends(resolved_agent),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> TaskSummaryPage:
    """The cards and sub-tasks given to this agent that are neither finished nor
    cancelled, oldest first."""
    found = await project_agents.open_tasks(session, agent, page)
    return TaskSummaryPage(items=await read_tasks(session, found.rows), next=found.next)


@router.patch(
    "/agents/{agent_id}",
    response_model=ProjectAgentRead,
    summary="Update an agent",
    responses={409: {"description": "Another agent on this project already has that name."}},
)
async def update_agent(
    body: ProjectAgentUpdate,
    agent: ProjectAgent = Depends(resolved_agent),
    principal: Principal = Depends(WRITE_THIS_AGENT),
    session: AsyncSession = SessionDependency,
) -> ProjectAgentRead:
    """Change an agent's name, prompt or actions. Omitted fields are left alone.

    The next run of each of its cards works under the new definition; one
    already running keeps the one it started with.
    """
    updated, changed = await project_agents.update(session, agent, body)
    if changed:
        await activity.record(
            session,
            principal,
            Verb.AGENT_UPDATED,
            entity_type=EntityType.AGENT,
            entity_id=updated.id,
            project_id=updated.project_id,
            payload={"name": updated.name, "fields": changed, "actions": updated.actions},
        )
    return await _read_one(session, updated)


@router.delete("/agents/{agent_id}", response_model=Acknowledged, summary="Delete an agent")
async def delete_agent(
    agent: ProjectAgent = Depends(resolved_agent),
    principal: Principal = Depends(WRITE_THIS_AGENT),
    session: AsyncSession = SessionDependency,
) -> Acknowledged:
    """Take an agent off the project. Its cards stay, given to no agent."""
    agent_id, name, project_id = agent.id, agent.name, agent.project_id
    await project_agents.delete(session, agent)
    await activity.record(
        session,
        principal,
        Verb.AGENT_DELETED,
        entity_type=EntityType.AGENT,
        entity_id=agent_id,
        project_id=project_id,
        payload={"name": name},
    )
    return Acknowledged()

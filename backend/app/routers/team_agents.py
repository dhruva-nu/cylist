"""The agents a project's team shares, and putting one on a card."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import guards
from app.api.card_deps import WRITE_THIS_CARD, may_write_card, resolved_task
from app.api.deps import resolved_project
from app.api.paging import PageQuery
from app.api.presenters.team_agents import agent_for, run_read
from app.auth.dependencies import current_principal, require
from app.auth.permissions import Permission
from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.core.errors import NotFoundError
from app.db import SessionDependency
from app.models.activity import EntityType, Verb
from app.models.project import Project
from app.models.task import Task
from app.models.team_agent import AgentRun, TeamAgent
from app.schemas.common import Acknowledged
from app.schemas.team_agents import (
    AgentRunClaim,
    AgentRunCreate,
    AgentRunFinish,
    AgentRunOffer,
    AgentRunPage,
    AgentRunRead,
    ClaimedRun,
    PriorHandover,
    TeamAgentCreate,
    TeamAgentPage,
    TeamAgentRead,
    TeamAgentUpdate,
)
from app.services import activity, projects, team_agents
from app.services.paging import PageRequest

router = APIRouter(tags=["team agents"])


async def resolved_agent(
    agent_id: UUID,
    principal: Principal = Depends(current_principal),
    session: AsyncSession = SessionDependency,
) -> TeamAgent:
    """The agent in the path, 404-ing if it is on a project the caller is not on."""
    agent = await team_agents.get(session, agent_id)
    await projects.require_reachable(
        session,
        agent.project_id,
        principal,
        NotFoundError("No such agent.", details={"agent_id": str(agent_id)}),
    )
    return agent


async def resolved_run(
    run_id: UUID,
    principal: Principal = Depends(current_principal),
    session: AsyncSession = SessionDependency,
) -> AgentRun:
    """The run in the path, 404-ing if its card is out of the caller's reach."""
    run = await team_agents.get_run(session, run_id)
    await projects.require_reachable(
        session,
        run.task.project_id,
        principal,
        NotFoundError("No such agent run.", details={"run_id": str(run_id)}),
    )
    return run


WRITE_AGENTS = guards.on_project(Permission.AGENTS)
WRITE_THIS_AGENT = guards.for_entity(Permission.AGENTS, resolved_agent)


async def _record(
    session: AsyncSession, principal: Principal, verb: Verb, agent: TeamAgent, **payload: object
) -> None:
    await activity.record(
        session,
        principal,
        verb,
        entity_type=EntityType.TEAM_AGENT,
        entity_id=agent.id,
        project_id=agent.project_id,
        payload={"name": agent.name, **payload},
    )


# --- The agents --------------------------------------------------------------


@router.get(
    "/projects/{project_ref}/agents",
    response_model=TeamAgentPage,
    summary="List a project's team agents",
)
async def list_agents(
    project: Project = Depends(resolved_project),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> TeamAgentPage:
    """The roles an agent can be given on this project, by name, a page at a time."""
    found = await team_agents.list_agents(session, project, page)
    return TeamAgentPage(
        items=[TeamAgentRead.model_validate(agent) for agent in found.rows], next=found.next
    )


@router.post(
    "/projects/{project_ref}/agents",
    response_model=TeamAgentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a team agent",
    responses={409: {"description": "The project already has an agent by that name."}},
)
async def create_agent(
    body: TeamAgentCreate,
    project: Project = Depends(resolved_project),
    principal: Principal = Depends(WRITE_AGENTS),
    session: AsyncSession = SessionDependency,
) -> TeamAgentRead:
    """Write down a role once, for anybody on the project to put on a card."""
    agent = await team_agents.create(session, project, body)
    await _record(session, principal, Verb.TEAM_AGENT_CREATED, agent)
    return TeamAgentRead.model_validate(agent)


@router.get("/agents/{agent_id}", response_model=TeamAgentRead, summary="Get a team agent")
async def get_agent(
    agent: TeamAgent = Depends(resolved_agent),
    _: Principal = Depends(require(Scope.READ)),
) -> TeamAgentRead:
    return TeamAgentRead.model_validate(agent)


@router.patch(
    "/agents/{agent_id}",
    response_model=TeamAgentRead,
    summary="Change a team agent",
    responses={409: {"description": "The project already has an agent by that name."}},
)
async def update_agent(
    body: TeamAgentUpdate,
    agent: TeamAgent = Depends(resolved_agent),
    principal: Principal = Depends(WRITE_THIS_AGENT),
    session: AsyncSession = SessionDependency,
) -> TeamAgentRead:
    """Change any of its fields. A run already claimed keeps what it started with."""
    fields = await team_agents.change(session, agent, body)
    if fields:
        await _record(session, principal, Verb.TEAM_AGENT_UPDATED, agent, fields=fields)
    return TeamAgentRead.model_validate(agent)


@router.delete(
    "/agents/{agent_id}",
    response_model=Acknowledged,
    summary="Delete a team agent",
    responses={409: {"description": "A workflow or a trigger still uses it."}},
)
async def delete_agent(
    agent: TeamAgent = Depends(resolved_agent),
    principal: Principal = Depends(WRITE_THIS_AGENT),
    session: AsyncSession = SessionDependency,
) -> Acknowledged:
    """Take it off the project. Its finished runs stay on their cards."""
    await _record(session, principal, Verb.TEAM_AGENT_DELETED, agent)
    await team_agents.delete(session, principal, agent)
    return Acknowledged()


# --- Runs ----------------------------------------------------------------------


@router.get(
    "/tasks/{task_ref}/agent-runs",
    response_model=AgentRunPage,
    summary="List the agents that have been put on a task",
)
async def list_runs(
    task: Task = Depends(resolved_task),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> AgentRunPage:
    """Newest first, a page at a time, with what each one handed over."""
    found = await team_agents.list_runs(session, task, page)
    return AgentRunPage(items=[run_read(run) for run in found.rows], next=found.next)


@router.post(
    "/tasks/{task_ref}/agent-runs",
    response_model=AgentRunRead,
    status_code=status.HTTP_201_CREATED,
    summary="Put a team agent on a task",
    responses={
        409: {
            "description": (
                "The card already has an agent queued or running, or it cannot run on the "
                "server: that is off for the project, or you have no key for the agent."
            )
        }
    },
)
async def queue_run(
    body: AgentRunCreate,
    task: Task = Depends(resolved_task),
    principal: Principal = Depends(WRITE_THIS_CARD),
    session: AsyncSession = SessionDependency,
) -> AgentRunRead:
    """Queue a run. On a `machine` it starts when a `cylist runner` claims it —
    yours, or one whose owner takes anybody's. On the `server` it starts as soon
    as there is room, with your own key."""
    return run_read(await team_agents.queue(session, principal, task, body.agent_id, body.place))


@router.post(
    "/projects/{project_ref}/agent-runs/claim",
    response_model=AgentRunOffer,
    summary="Take the next agent run waiting on a project",
)
async def claim_run(
    body: AgentRunClaim,
    project: Project = Depends(resolved_project),
    principal: Principal = Depends(guards.on_project(Permission.TASKS)),
    session: AsyncSession = SessionDependency,
) -> AgentRunOffer:
    """For runners. Hands over the oldest run this one can play, marked
    `running`, or null when none is waiting."""
    run = await team_agents.claim(session, principal, project, body)
    if run is None or run.agent is None:
        return AgentRunOffer(claimed=None)
    prior = await team_agents.prior_handovers(session, run)
    return AgentRunOffer(
        claimed=ClaimedRun(
            run=run_read(run),
            agent=agent_for(run, run.agent),
            handovers=[
                PriorHandover(agent_name=earlier.agent_name, handover=earlier.handover or "")
                for earlier in prior
            ],
        )
    )


@router.post(
    "/agent-runs/{run_id}/beat",
    response_model=AgentRunRead,
    summary="Say that a run's runner is still there",
)
async def beat_run(
    run: AgentRun = Depends(resolved_run),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> AgentRunRead:
    """For runners, every few seconds. If the answer's `state` is not
    `running`, somebody cancelled it: stop the agent."""
    return run_read(await team_agents.beat(session, principal, run))


@router.post(
    "/agent-runs/{run_id}/finish",
    response_model=AgentRunRead,
    summary="Say how a run went",
)
async def finish_run(
    body: AgentRunFinish,
    run: AgentRun = Depends(resolved_run),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> AgentRunRead:
    """For runners. The handover is what the next agent on the card is given."""
    return run_read(await team_agents.finish(session, principal, run, body))


@router.post(
    "/agent-runs/{run_id}/cancel",
    response_model=AgentRunRead,
    summary="Cancel an agent run",
)
async def cancel_run(
    run: AgentRun = Depends(resolved_run),
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> AgentRunRead:
    """Take a waiting run off the queue, or stop one that is running."""
    await may_write_card(session, principal, run.task)
    return run_read(await team_agents.cancel(session, principal, run))

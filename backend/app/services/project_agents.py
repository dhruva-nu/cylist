"""A project's agents: defining them, and finding the cards each has.

Giving a card to an agent is not here. It is a field of the card, changed with
the rest of them through :func:`app.services.tasks.update`, and this module
only answers whether the agent named is one the card's project has.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.core.errors import ConflictError, NotFoundError, not_on_this_project
from app.db import flush_or_refuse
from app.models.project import Project
from app.models.project_agent import ProjectAgent
from app.models.task import Task, TaskStatus, card_loads
from app.services import names
from app.services.commands.project_agents import ProjectAgentCreate, ProjectAgentUpdate
from app.services.paging import PageRequest, Window, keyset


async def get(session: AsyncSession, agent_id: UUID) -> ProjectAgent:
    """Fetch one agent, 404-ing if nothing matches."""
    agent = await session.get(ProjectAgent, agent_id)
    if agent is None:
        raise no_such_agent(agent_id)
    return agent


def no_such_agent(agent_id: UUID) -> NotFoundError:
    return NotFoundError("No such agent.", details={"agent_id": str(agent_id)})


async def list_for_project(
    session: AsyncSession, project: Project, page: PageRequest
) -> Window[ProjectAgent]:
    """A page of the project's agents, by name."""
    return await keyset(
        session,
        select(ProjectAgent).where(ProjectAgent.project_id == project.id),
        keys=(func.lower(ProjectAgent.name), ProjectAgent.id),
        page=page,
    )


async def require_agent(session: AsyncSession, project_id: UUID, agent_id: UUID | None) -> None:
    """Check that an agent a card is being given to is one its project has.

    Raises:
        UnprocessableRequestError: if the id names no agent, or another
            project's.
    """
    if agent_id is None:
        return
    agent = await session.get(ProjectAgent, agent_id)
    if agent is None or agent.project_id != project_id:
        raise not_on_this_project("agent", agent_id=agent_id)


async def create(session: AsyncSession, project: Project, data: ProjectAgentCreate) -> ProjectAgent:
    """Write an agent down on a project.

    Raises:
        ConflictError: if the project already has one by that name.
    """
    await _refuse_duplicate(session, project.id, data.name)
    agent = ProjectAgent(
        project_id=project.id,
        name=data.name,
        prompt=data.prompt,
        actions=[action.value for action in data.actions],
    )
    session.add(agent)
    await flush_or_refuse(session, _taken(data.name))
    return agent


async def update(
    session: AsyncSession, agent: ProjectAgent, data: ProjectAgentUpdate
) -> tuple[ProjectAgent, list[str]]:
    """Apply a partial update. Returns the agent and which fields really changed.

    Raises:
        ConflictError: if the new name is another agent's on the project.
    """
    changed: list[str] = []
    if data.name is not None and data.name != agent.name:
        await _refuse_duplicate(session, agent.project_id, data.name, besides=agent.id)
        agent.name = data.name
        changed.append("name")
    if data.prompt is not None and data.prompt != agent.prompt:
        agent.prompt = data.prompt
        changed.append("prompt")
    if data.actions is not None and [*data.actions] != agent.actions:
        agent.actions = [action.value for action in data.actions]
        changed.append("actions")
    await flush_or_refuse(session, _taken(agent.name))
    return agent, changed


async def delete(session: AsyncSession, agent: ProjectAgent) -> None:
    """Remove an agent. Its cards stay where they are, given to nobody."""
    await session.delete(agent)
    await session.flush()


# --- Its cards ---------------------------------------------------------------


def _open() -> ColumnElement[bool]:
    return Task.finished_at.is_(None) & (Task.status != TaskStatus.CANCELLED)


async def open_task_counts(session: AsyncSession, agent_ids: list[UUID]) -> dict[UUID, int]:
    """How much open work each of these agents has, in one query."""
    rows = await session.execute(
        select(Task.agent_id, func.count())
        .where(Task.agent_id.in_(agent_ids), _open())
        .group_by(Task.agent_id)
    )
    return {agent_id: count for agent_id, count in rows if agent_id is not None}


async def open_tasks(session: AsyncSession, agent: ProjectAgent, page: PageRequest) -> Window[Task]:
    """A page of the open cards and sub-tasks this agent has, oldest first —
    the order to work through them in."""
    return await keyset(
        session,
        select(Task).options(*card_loads()).where(Task.agent_id == agent.id, _open()),
        keys=(Task.created_at, Task.id),
        page=page,
        options=(defer(Task.description),),
    )


# --- Names -------------------------------------------------------------------


async def _refuse_duplicate(
    session: AsyncSession, project_id: UUID, name: str, *, besides: UUID | None = None
) -> None:
    clash = select(ProjectAgent.name).where(
        ProjectAgent.project_id == project_id,
        func.lower(ProjectAgent.name) == func.lower(name),
    )
    if besides is not None:
        clash = clash.where(ProjectAgent.id != besides)
    await names.ensure_free(session, clash, _taken)


def _taken(name: str) -> ConflictError:
    return names.taken(f"This project already has an agent called {name!r}.", name=name)

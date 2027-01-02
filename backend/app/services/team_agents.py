"""The agents a team shares, and putting one on a card.

This process only keeps the queue. A runner on somebody's machine claims a run,
says it is still there while it works, and says how it went; the card's live
feed and permissions go over the agent socket every other session uses. A run
for the server is claimed by :mod:`app.services.server_runs` instead, and from
there on reported the same way.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.core.clock import now
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    Reason,
    UnprocessableRequestError,
)
from app.db import flush_or_refuse
from app.models.agent import Skill
from app.models.agent_flow import AgentTrigger, AgentWorkflow
from app.models.project import Project
from app.models.task import Task
from app.models.team_agent import OPEN_STATES, AgentRun, AgentRunState, RunPlace, TeamAgent
from app.services import agent_progress, lineups, server_runs
from app.services.commands.team_agents import (
    AgentRunClaim,
    AgentRunFinish,
    TeamAgentCreate,
    TeamAgentUpdate,
)
from app.services.lineups import StepKind
from app.services.paging import PageRequest, Window, keyset

PRIOR_HANDOVERS = 10
"""How many earlier handovers a run is given. They all go into one prompt."""


# --- The agents --------------------------------------------------------------


async def get(session: AsyncSession, agent_id: UUID) -> TeamAgent:
    agent = await session.get(TeamAgent, agent_id)
    if agent is None:
        raise NotFoundError("No such agent.", details={"agent_id": str(agent_id)})
    return agent


async def list_agents(
    session: AsyncSession, project: Project, page: PageRequest
) -> Window[TeamAgent]:
    return await keyset(
        session,
        select(TeamAgent).where(TeamAgent.project_id == project.id),
        keys=(TeamAgent.name, TeamAgent.id),
        page=page,
    )


async def create(session: AsyncSession, project: Project, data: TeamAgentCreate) -> TeamAgent:
    await _require_skills(session, project.id, data.skill_ids)
    agent = TeamAgent(project_id=project.id, **data.model_dump())
    session.add(agent)
    await flush_or_refuse(session, _name_taken(data.name))
    await session.refresh(agent)
    return agent


async def change(session: AsyncSession, agent: TeamAgent, data: TeamAgentUpdate) -> list[str]:
    """Apply what was sent, and name the fields that were."""
    fields = data.model_dump(exclude_unset=True)
    for required in ("name", "instructions", "abilities", "skill_ids"):
        if required in fields and fields[required] is None:
            raise UnprocessableRequestError(f"An agent's {required} cannot be null.")
    if "skill_ids" in fields:
        await _require_skills(session, agent.project_id, fields["skill_ids"])
    refusal = _name_taken(fields.get("name", agent.name))
    for field, value in fields.items():
        setattr(agent, field, value)
    await flush_or_refuse(session, refusal)
    await session.refresh(agent)
    return sorted(fields)


async def delete(session: AsyncSession, principal: Principal, agent: TeamAgent) -> None:
    """Remove an agent. A run of it still waiting is cancelled: there is nobody
    left for it to be.

    Raises:
        ConflictError: if a workflow or a trigger still names it. Taking a step
            out of somebody's workflow is theirs to do.
    """
    used_by = [
        *(
            workflow.name
            for workflow in await session.scalars(
                select(AgentWorkflow).where(AgentWorkflow.project_id == agent.project_id)
            )
            if agent.id in lineups.ids(workflow.steps, StepKind.AGENT)
        ),
        *await session.scalars(select(AgentTrigger.name).where(AgentTrigger.agent_id == agent.id)),
    ]
    if used_by:
        raise ConflictError(
            f"{agent.name} is used by {', '.join(used_by)}. Take it out of there first.",
            details={"used_by": used_by},
            reason=Reason.AGENT_IN_USE,
        )
    waiting = await session.scalars(
        select(AgentRun)
        .where(AgentRun.agent_id == agent.id, AgentRun.state == AgentRunState.QUEUED)
        .order_by(AgentRun.task_id)
    )
    for run in waiting.all():
        await agent_progress.lock_card(session, run.task_id)
        await agent_progress.lock_run(session, run)
        if run.state is AgentRunState.QUEUED:
            await _end_cancelled(session, principal, run)
    await session.delete(agent)
    await session.flush()


def _name_taken(name: str) -> ConflictError:
    return ConflictError(
        f"This project already has an agent called {name!r}.",
        details={"name": name},
        reason=Reason.DUPLICATE_NAME,
    )


async def _require_skills(session: AsyncSession, project_id: UUID, ids: Sequence[UUID]) -> None:
    found = set(
        await session.scalars(
            select(Skill.id).where(Skill.project_id == project_id, Skill.id.in_(ids))
        )
    )
    missing = [str(skill_id) for skill_id in ids if skill_id not in found]
    if missing:
        raise UnprocessableRequestError(
            "Not every skill named is on this project.",
            details={"skill_ids": missing},
            reason=Reason.NOT_ON_PROJECT,
        )


# --- Runs ----------------------------------------------------------------------


async def get_run(session: AsyncSession, run_id: UUID) -> AgentRun:
    run = await session.get(AgentRun, run_id)
    if run is None:
        raise NotFoundError("No such agent run.", details={"run_id": str(run_id)})
    return run


async def list_runs(session: AsyncSession, task: Task, page: PageRequest) -> Window[AgentRun]:
    return await keyset(
        session,
        select(AgentRun).where(AgentRun.task_id == task.id),
        keys=(AgentRun.created_at, AgentRun.id),
        page=page,
        descending=True,
    )


async def queue(
    session: AsyncSession,
    principal: Principal,
    task: Task,
    agent_id: UUID,
    place: RunPlace = RunPlace.MACHINE,
) -> AgentRun:
    """Ask for an agent on a card.

    Raises:
        UnprocessableRequestError: if the agent is not on the card's project.
        ConflictError: if the card already has a run that is not over, or it
            could not start on the server — :func:`server_runs.require_ready`.
    """
    agent = await session.get(TeamAgent, agent_id)
    if agent is None or agent.project_id != task.project_id:
        raise UnprocessableRequestError(
            "That agent is not on this card's project.",
            details={"agent_id": str(agent_id)},
            reason=Reason.NOT_ON_PROJECT,
        )
    if place is RunPlace.SERVER:
        await server_runs.require_ready(session, task.project_id, principal.person_id, [agent])
    await agent_progress.fail_silent(session, principal, task.project_id)
    await agent_progress.lock_card(session, task.id)
    if await agent_progress.is_busy(session, task.id):
        raise agent_progress.busy(task)
    run = await agent_progress.put_on(
        session, principal, task, agent, requested_by=principal.person_id, place=place
    )
    await session.flush()
    await session.refresh(run)
    return run


async def claim(
    session: AsyncSession, principal: Principal, project: Project, offer: AgentRunClaim
) -> AgentRun | None:
    """Give the caller's runner the oldest run it can play, if there is one.

    ``SKIP LOCKED``, so two runners asking at once get two runs, not one twice.
    """
    if principal.person_id is None:
        raise ForbiddenError("Only a person's runner can take an agent run.")
    await agent_progress.fail_silent(session, principal, project.id)
    waiting = (
        select(AgentRun)
        .join(Task, Task.id == AgentRun.task_id)
        .join(TeamAgent, TeamAgent.id == AgentRun.agent_id)
        .where(
            Task.project_id == project.id,
            AgentRun.state == AgentRunState.QUEUED,
            AgentRun.place == RunPlace.MACHINE,
            or_(TeamAgent.harness.is_(None), TeamAgent.harness.in_(offer.harnesses)),
        )
        .order_by(AgentRun.created_at, AgentRun.id)
        .limit(1)
        .with_for_update(skip_locked=True, of=AgentRun)
    )
    if offer.task_id is not None:
        waiting = waiting.where(AgentRun.task_id == offer.task_id)
    if not offer.anyone:
        waiting = waiting.where(AgentRun.requested_by == principal.person_id)
    run = await session.scalar(waiting)
    if run is None:
        return None
    agent = run.agent
    run.state = AgentRunState.RUNNING
    run.claimed_by = principal.person_id
    run.harness = (agent.harness if agent else None) or offer.harnesses[0]
    run.started_at = run.beat_at = now()
    await session.flush()
    await session.refresh(run)
    return run


async def prior_handovers(session: AsyncSession, run: AgentRun) -> list[AgentRun]:
    """The finished runs on this card that left something, oldest first."""
    newest = await session.scalars(
        select(AgentRun)
        .where(
            AgentRun.task_id == run.task_id,
            AgentRun.id != run.id,
            AgentRun.state == AgentRunState.DONE,
            AgentRun.handover.is_not(None),
        )
        .order_by(AgentRun.finished_at.desc(), AgentRun.id.desc())
        .limit(PRIOR_HANDOVERS)
    )
    return list(reversed(newest.all()))


async def beat(session: AsyncSession, principal: Principal, run: AgentRun) -> AgentRun:
    """The runner is still there. Its answer carries the state, which is how a
    runner learns that somebody cancelled."""
    _require_claimant(principal, run)
    if run.state is AgentRunState.RUNNING:
        run.beat_at = now()
        await session.flush()
        await session.refresh(run)
    return run


async def finish(
    session: AsyncSession, principal: Principal, run: AgentRun, data: AgentRunFinish
) -> AgentRun:
    """How it went. A run cancelled meanwhile stays cancelled, but keeps what
    the agent handed over before it stopped."""
    _require_claimant(principal, run)
    await agent_progress.lock_card(session, run.task_id)
    await agent_progress.lock_run(session, run)
    if run.state is AgentRunState.CANCELLED:
        run.handover = data.handover
    elif run.state is AgentRunState.RUNNING:
        run.state = AgentRunState(data.state)
        run.handover = data.handover
        run.error = data.error
        run.finished_at = now()
        await session.flush()
        await agent_progress.run_ended(session, principal, run)
    else:
        raise ConflictError(f"This run is already {run.state.value}.")
    await session.flush()
    await session.refresh(run)
    return run


async def cancel(session: AsyncSession, principal: Principal, run: AgentRun) -> AgentRun:
    """Stop a run, and the workflow it is a step of. Its runner hears of it at
    the next beat."""
    await agent_progress.lock_card(session, run.task_id)
    await agent_progress.lock_run(session, run)
    if run.state not in OPEN_STATES:
        raise ConflictError(f"This run is already {run.state.value}.")
    await _end_cancelled(session, principal, run)
    await session.refresh(run)
    return run


async def _end_cancelled(session: AsyncSession, principal: Principal, run: AgentRun) -> None:
    run.state = AgentRunState.CANCELLED
    run.finished_at = now()
    await session.flush()
    await agent_progress.run_ended(session, principal, run)


def _require_claimant(principal: Principal, run: AgentRun) -> None:
    if run.place is RunPlace.SERVER or principal.run_id is not None:
        # Not even the person it acts as: their laptop does not know how it went.
        if principal.run_id != run.id:
            raise ForbiddenError("Only the agent running this on the server can report on it.")
        return
    if principal.person_id is None or run.claimed_by != principal.person_id:
        raise ForbiddenError("Only the person whose runner has this run can report on it.")

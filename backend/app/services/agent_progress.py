"""What happens on a card when one of its agents starts or stops.

Under both :mod:`app.services.team_agents` and :mod:`app.services.agent_flows`:
a run ending is what moves a workflow on, and a workflow moving on is a run
starting. Everything here holds the card's lock (:func:`lock_card`), taken
before any run's, so two endings at once take turns and never deadlock.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.core.clock import now
from app.core.errors import ConflictError, Reason
from app.db import flush_or_refuse
from app.models.activity import EntityType, Verb
from app.models.agent_flow import AgentFlow, AgentFlowState
from app.models.task import Task, TaskStatus
from app.models.team_agent import OPEN_STATES, AgentRun, AgentRunState, RunPlace, TeamAgent
from app.services import activity, projects, tokens
from app.services.commands.tasks import TaskStatusChange
from app.services.tasks import acts

SILENT_AFTER = timedelta(minutes=5)
"""How long a runner may say nothing before its run counts as lost. It reports
every few seconds, so this is a machine asleep or a process gone, not a slow turn."""

OPEN_FLOWS = (AgentFlowState.RUNNING, AgentFlowState.WAITING)
"""A card has at most one flow in these. One pending is not yet on the card."""


async def lock_card(session: AsyncSession, task_id: UUID) -> None:
    """Take turns with anything else starting or ending an agent on this card."""
    await session.execute(
        select(Task.id).where(Task.id == task_id).with_for_update(key_share=True, of=Task)
    )


async def lock_run(session: AsyncSession, run: AgentRun) -> None:
    """Take turns with anything else ending this run, and see what it left."""
    await session.refresh(run, with_for_update={"of": AgentRun})


async def is_busy(session: AsyncSession, task_id: UUID) -> bool:
    """Whether the card has an agent on it, or a workflow waiting for a person."""
    run = exists().where(AgentRun.task_id == task_id, AgentRun.state.in_(OPEN_STATES))
    flow = exists().where(AgentFlow.task_id == task_id, AgentFlow.state.in_(OPEN_FLOWS))
    return bool(await session.scalar(select(run | flow)))


def busy(task: Task) -> ConflictError:
    return ConflictError(
        f"{task.reference} already has an agent queued, running or waiting for a decision. "
        "Finish that first, or cancel it.",
        details={"task": task.reference},
        reason=Reason.AGENT_RUN_OPEN,
    )


async def put_on(
    session: AsyncSession,
    principal: Principal,
    task: Task,
    agent: TeamAgent,
    *,
    requested_by: UUID | None,
    place: RunPlace,
    flow: AgentFlow | None = None,
    note: str | None = None,
) -> AgentRun:
    """Queue one agent's run on a card, alone or as a workflow's current step."""
    run = AgentRun(
        task_id=task.id,
        agent_id=agent.id,
        agent_name=agent.name,
        state=AgentRunState.QUEUED,
        requested_by=requested_by,
        place=place,
        flow_id=flow.id if flow else None,
        step=flow.position if flow else None,
        note=note,
    )
    session.add(run)
    await flush_or_refuse(session, busy(task))
    await record(session, principal, Verb.TASK_AGENT_QUEUED, task, run)
    return run


async def take_step(
    session: AsyncSession,
    principal: Principal,
    task: Task,
    flow: AgentFlow,
    note: str | None = None,
    *,
    requested_by: UUID | None = None,
) -> None:
    """Queue the agent whose turn it is, or stop the flow if there is no such agent.

    It runs for whoever started the flow, unless ``requested_by`` asked for this step."""
    step = flow.steps[flow.position]
    agent = await session.get(TeamAgent, UUID(step["agent_id"]))
    if agent is None:
        await _stop(session, principal, task, flow, f"{step['agent_name']} has been deleted.")
        return
    flow.state = AgentFlowState.RUNNING
    await flush_or_refuse(session, busy(task))
    await put_on(
        session,
        principal,
        task,
        agent,
        requested_by=requested_by or flow.requested_by,
        place=flow.place,
        flow=flow,
        note=note,
    )


async def run_ended(session: AsyncSession, principal: Principal, run: AgentRun) -> None:
    """Carry on from a run that is over. The caller holds the card's lock and has
    written how the run ended."""
    task = run.task
    await tokens.wind_down(session, run.id)
    await record(session, principal, Verb.TASK_AGENT_FINISHED, task, run)
    flow = await session.get(AgentFlow, run.flow_id) if run.flow_id else None
    if flow is not None:
        await session.refresh(flow)
        if flow.state is AgentFlowState.RUNNING and flow.position == run.step:
            await _flow_after(session, principal, task, flow, run)
    await start_pending(session, principal, task)
    await session.flush()


async def _flow_after(
    session: AsyncSession, principal: Principal, task: Task, flow: AgentFlow, run: AgentRun
) -> None:
    if run.state is AgentRunState.CANCELLED:
        flow.state = AgentFlowState.CANCELLED
    elif run.state is AgentRunState.FAILED:
        why = run.error or "It did not say why."
        await _stop(session, principal, task, flow, f"{run.agent_name} failed. {why}")
    elif flow.position + 1 >= len(flow.steps):
        flow.state = AgentFlowState.DONE
    elif flow.steps[flow.position]["approve"]:
        flow.state = AgentFlowState.WAITING
    else:
        flow.position += 1
        await take_step(session, principal, task, flow)
    await session.flush()


async def _stop(
    session: AsyncSession, principal: Principal, task: Task, flow: AgentFlow, why: str
) -> None:
    """Fail a flow, and block its card so the board says so.

    A card somebody has already put on hold, cancelled or finished is left as
    they put it.
    """
    flow.state = AgentFlowState.FAILED
    if task.status is not TaskStatus.ACTIVE or task.finished_at is not None:
        return
    asked = flow.requested_by
    reachable = asked is not None and await projects.is_member(session, task.project_id, asked)
    await acts.change_status(
        session,
        principal,
        task,
        TaskStatusChange(
            status=TaskStatus.BLOCKED,
            reason=f"{flow.name} stopped: {why}"[:2000],
            waiting_on=[asked] if asked is not None and reachable else [],
        ),
    )
    flow.blocked_card = True


async def start_pending(session: AsyncSession, principal: Principal, task: Task) -> None:
    """Start what a trigger asked for while the card was busy, oldest first."""
    while not await is_busy(session, task.id):
        flow = await session.scalar(
            select(AgentFlow)
            .where(AgentFlow.task_id == task.id, AgentFlow.state == AgentFlowState.PENDING)
            .order_by(AgentFlow.created_at, AgentFlow.id)
            .limit(1)
        )
        if flow is None:
            return
        await take_step(session, principal, task, flow)
        await session.flush()


async def fail_silent(session: AsyncSession, principal: Principal, project_id: UUID) -> None:
    """Fail the project's runs whose runner has gone, so their cards are free."""
    gone = AgentRun.beat_at < now() - SILENT_AFTER
    silent = await session.scalars(
        select(AgentRun)
        .join(Task, Task.id == AgentRun.task_id)
        .where(Task.project_id == project_id, AgentRun.state == AgentRunState.RUNNING, gone)
        .order_by(AgentRun.task_id)
    )
    for run in silent.all():
        await lock_card(session, run.task_id)
        # It may have reported, or been failed by somebody else, while we waited.
        still = await session.scalar(
            select(AgentRun.id)
            .where(AgentRun.id == run.id, AgentRun.state == AgentRunState.RUNNING, gone)
            .with_for_update()
        )
        if still is None:
            continue
        run.state = AgentRunState.FAILED
        run.error = "The runner stopped responding."
        run.finished_at = now()
        await session.flush()
        await run_ended(session, principal, run)


async def record(
    session: AsyncSession, principal: Principal, verb: Verb, task: Task, run: AgentRun
) -> None:
    await activity.record(
        session,
        principal,
        verb,
        entity_type=EntityType.TASK,
        entity_id=task.id,
        project_id=task.project_id,
        payload={
            "reference": task.reference,
            "agent": run.agent_name,
            "state": run.state.value,
            "run_id": str(run.id),
        },
    )

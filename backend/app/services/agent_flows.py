"""Workflows of agents: written down, started on a card by hand or by a
trigger, and moved on by a person where a step asks for one.

What a run ending does to its workflow is :mod:`app.services.agent_progress`.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.core.clock import now
from app.core.errors import (
    ConflictError,
    NotFoundError,
    Reason,
    UnprocessableRequestError,
    not_on_this_project,
)
from app.db import flush_or_refuse
from app.models.activity import Activity, Channel, Verb
from app.models.agent_flow import AgentFlow, AgentFlowState, AgentTrigger, AgentWorkflow
from app.models.board import BoardColumn
from app.models.person import Person
from app.models.project import Project
from app.models.task import Task, TaskStatus
from app.models.team_agent import OPEN_STATES, AgentRun, RunPlace, TeamAgent
from app.models.template import TaskTemplate
from app.services import agent_progress, projects, server_runs, team_agents
from app.services.commands.tasks import TaskStatusChange
from app.services.commands.team_agents import (
    AgentFlowResume,
    AgentFlowStart,
    AgentTriggerCreate,
    AgentTriggerUpdate,
    AgentWorkflowCreate,
    AgentWorkflowUpdate,
    WorkflowStep,
)
from app.services.paging import PageRequest, Window, keyset
from app.services.tasks import acts

log = logging.getLogger(__name__)

TRIGGERED_PER_DAY = 5
"""How many times triggers may start something on one card in a day. Two that
feed each other — review sends it back, coding sends it on — stop here."""


# --- Workflows -----------------------------------------------------------------


async def get_workflow(session: AsyncSession, workflow_id: UUID) -> AgentWorkflow:
    workflow = await session.get(AgentWorkflow, workflow_id)
    if workflow is None:
        raise NotFoundError("No such workflow.", details={"workflow_id": str(workflow_id)})
    return workflow


async def list_workflows(
    session: AsyncSession, project: Project, page: PageRequest
) -> Window[AgentWorkflow]:
    return await keyset(
        session,
        select(AgentWorkflow).where(AgentWorkflow.project_id == project.id),
        keys=(AgentWorkflow.name, AgentWorkflow.id),
        page=page,
    )


async def create_workflow(
    session: AsyncSession, project: Project, data: AgentWorkflowCreate
) -> AgentWorkflow:
    await _agents_named(session, project.id, data.steps)
    workflow = AgentWorkflow(project_id=project.id, name=data.name, steps=_stored(data.steps))
    session.add(workflow)
    await flush_or_refuse(session, _name_taken("workflow", data.name))
    await session.refresh(workflow)
    return workflow


async def change_workflow(
    session: AsyncSession, workflow: AgentWorkflow, data: AgentWorkflowUpdate
) -> AgentWorkflow:
    refusal = _name_taken("workflow", data.name or workflow.name)
    if data.name is not None:
        workflow.name = data.name
    if data.steps is not None:
        await _agents_named(session, workflow.project_id, data.steps)
        workflow.steps = _stored(data.steps)
    await flush_or_refuse(session, refusal)
    await session.refresh(workflow)
    return workflow


async def delete_workflow(session: AsyncSession, workflow: AgentWorkflow) -> None:
    used_by = list(
        await session.scalars(
            select(AgentTrigger.name).where(AgentTrigger.workflow_id == workflow.id)
        )
    )
    if used_by:
        raise ConflictError(
            f"{workflow.name} is started by {', '.join(used_by)}. Change that first.",
            details={"used_by": used_by},
            reason=Reason.AGENT_IN_USE,
        )
    await session.delete(workflow)
    await session.flush()


async def names_of(session: AsyncSession, project_id: UUID) -> dict[UUID, str]:
    """The project's agents by id, for a page that shows steps by name."""
    rows = await session.execute(
        select(TeamAgent.id, TeamAgent.name).where(TeamAgent.project_id == project_id)
    )
    return dict(rows.tuples().all())


# --- Triggers ------------------------------------------------------------------


async def get_trigger(session: AsyncSession, trigger_id: UUID) -> AgentTrigger:
    trigger = await session.get(AgentTrigger, trigger_id)
    if trigger is None:
        raise NotFoundError("No such trigger.", details={"trigger_id": str(trigger_id)})
    return trigger


async def list_triggers(
    session: AsyncSession, project: Project, page: PageRequest
) -> Window[AgentTrigger]:
    return await keyset(
        session,
        select(AgentTrigger).where(AgentTrigger.project_id == project.id),
        keys=(AgentTrigger.name, AgentTrigger.id),
        page=page,
    )


async def create_trigger(
    session: AsyncSession, principal: Principal, project: Project, data: AgentTriggerCreate
) -> AgentTrigger:
    trigger = AgentTrigger(project_id=project.id, run_as=principal.person_id, **data.model_dump())
    await _require_sound(session, trigger)
    session.add(trigger)
    await flush_or_refuse(session, _name_taken("trigger", data.name))
    await session.refresh(trigger)
    return trigger


async def change_trigger(
    session: AsyncSession, principal: Principal, trigger: AgentTrigger, data: AgentTriggerUpdate
) -> AgentTrigger:
    fields = data.model_dump(exclude_unset=True)
    for required in ("name", "enabled", "to_column_id", "needs_pr", "place"):
        if required in fields and fields[required] is None:
            raise UnprocessableRequestError(f"A trigger's {required} cannot be null.")
    if fields.get("agent_id") and "workflow_id" not in fields:
        fields["workflow_id"] = None
    if fields.get("workflow_id") and "agent_id" not in fields:
        fields["agent_id"] = None
    refusal = _name_taken("trigger", fields.get("name", trigger.name))
    with session.no_autoflush:
        for field, value in fields.items():
            setattr(trigger, field, value)
        # Whoever says what runs is who it runs for.
        trigger.run_as = principal.person_id
        await _require_sound(session, trigger)
    await flush_or_refuse(session, refusal)
    await session.refresh(trigger)
    return trigger


async def delete_trigger(session: AsyncSession, trigger: AgentTrigger) -> None:
    await session.delete(trigger)
    await session.flush()


async def _require_sound(session: AsyncSession, trigger: AgentTrigger) -> None:
    if (trigger.agent_id is None) == (trigger.workflow_id is None):
        raise UnprocessableRequestError("A trigger starts one agent or one workflow.")
    for noun, model, wanted in (
        ("column", BoardColumn, trigger.to_column_id),
        ("template", TaskTemplate, trigger.template_id),
        ("agent", TeamAgent, trigger.agent_id),
        ("workflow", AgentWorkflow, trigger.workflow_id),
    ):
        if wanted is None:
            continue
        found: Any = await session.get(model, wanted)
        if found is None or found.project_id != trigger.project_id:
            raise not_on_this_project(noun, **{f"{noun}_id": wanted})
    # One switched off may be saved without a key, or nobody but its owner
    # could switch it off.
    if trigger.enabled and trigger.place is RunPlace.SERVER:
        if trigger.workflow_id is not None:
            steps = _parsed((await get_workflow(session, trigger.workflow_id)).steps)
        else:
            assert trigger.agent_id is not None
            steps = [WorkflowStep(agent_id=trigger.agent_id)]
        await _require_server(session, trigger.project_id, trigger.run_as, steps)


async def _require_server(
    session: AsyncSession, project_id: UUID, person_id: UUID | None, steps: Sequence[WorkflowStep]
) -> None:
    """Every step up front: better refused now than stopped half way through."""
    agents = await session.scalars(
        select(TeamAgent).where(TeamAgent.id.in_([step.agent_id for step in steps]))
    )
    await server_runs.require_ready(session, project_id, person_id, agents.all())


async def fire(
    session: AsyncSession, entry: Activity, triggers: Sequence[AgentTrigger], task: Task | None
) -> None:
    """Start what this change to a card triggers.

    One that cannot start is logged and let go: it must not hold up the other
    changes waiting to be matched, nor be tried for ever.
    """
    if task is None:
        return
    for trigger in triggers:
        if not matches(trigger, entry, task):
            continue
        try:
            async with session.begin_nested():
                await _start_triggered(session, trigger, task)
        except Exception:
            log.exception("trigger %s could not start on %s", trigger.id, entry.entity_id)


def matches(trigger: AgentTrigger, entry: Activity, task: Task) -> bool:
    """Whether a card has just arrived where this trigger watches.

    A move into the column, or being made there. With ``needs_pr``, a pull
    request added once it is there as well: which comes first is chance.
    """
    if entry.occurred_at is not None and trigger.created_at > entry.occurred_at:
        return False
    if trigger.template_id is not None and task.template_id != trigger.template_id:
        return False
    if trigger.needs_pr and not task.pr_refs:
        return False
    changed = {change.get("field") for change in entry.payload.get("changes") or []}
    if entry.verb == Verb.TASK_MOVED:
        arrived = entry.payload.get("column_id")
        return "column" in changed and arrived == str(trigger.to_column_id)
    if entry.verb == Verb.TASK_CREATED:
        return task.column_id == trigger.to_column_id
    if entry.verb == Verb.TASK_UPDATED:
        return trigger.needs_pr and "pr_refs" in changed and task.column_id == trigger.to_column_id
    return False


async def _start_triggered(session: AsyncSession, trigger: AgentTrigger, task: Task) -> None:
    person = await session.get(Person, trigger.run_as) if trigger.run_as else None
    if person is None or not await projects.is_member(session, trigger.project_id, person.id):
        log.warning("trigger %s has nobody on the project to run as", trigger.id)
        return
    await agent_progress.lock_card(session, task.id)
    mine = exists().where(
        AgentFlow.task_id == task.id,
        AgentFlow.trigger_id == trigger.id,
        AgentFlow.state.in_((AgentFlowState.PENDING, *agent_progress.OPEN_FLOWS)),
    )
    today = select(func.count()).where(
        AgentFlow.task_id == task.id,
        AgentFlow.triggered.is_(True),
        AgentFlow.created_at > now() - timedelta(days=1),
    )
    if await session.scalar(select(mine)):
        return
    if (await session.scalar(today) or 0) >= TRIGGERED_PER_DAY:
        log.warning("trigger %s held back: %s has had its day's runs", trigger.id, task.id)
        return
    if trigger.workflow_id is not None:
        workflow = await get_workflow(session, trigger.workflow_id)
        name, steps = workflow.name, _parsed(workflow.steps)
    else:
        assert trigger.agent_id is not None
        name, steps = trigger.name, [WorkflowStep(agent_id=trigger.agent_id)]
    principal = Principal(
        token_id=None,
        person_id=person.id,
        label=trigger.name,
        scopes=frozenset(),
        channel=Channel.API,
    )
    await _begin(session, principal, task, name, steps, trigger.place, trigger=trigger)


# --- One card's way through -----------------------------------------------------


async def get_flow(session: AsyncSession, flow_id: UUID) -> AgentFlow:
    flow = await session.get(AgentFlow, flow_id)
    if flow is None:
        raise NotFoundError("No such workflow run.", details={"flow_id": str(flow_id)})
    return flow


async def list_flows(session: AsyncSession, task: Task, page: PageRequest) -> Window[AgentFlow]:
    return await keyset(
        session,
        select(AgentFlow).where(AgentFlow.task_id == task.id),
        keys=(AgentFlow.created_at, AgentFlow.id),
        page=page,
        descending=True,
    )


async def start(
    session: AsyncSession, principal: Principal, task: Task, data: AgentFlowStart
) -> AgentFlow:
    """Send a card through a saved workflow, or through steps of its own.

    Raises:
        UnprocessableRequestError: unless exactly one of the two is given, and
            every agent in it is on the card's project.
        ConflictError: if the card already has an agent, or a step could not
            start on the server.
    """
    if (data.workflow_id is None) == (data.steps is None):
        raise UnprocessableRequestError("Give a workflow, or steps for this card alone.")
    if data.workflow_id is not None:
        workflow = await session.get(AgentWorkflow, data.workflow_id)
        if workflow is None or workflow.project_id != task.project_id:
            raise not_on_this_project("workflow", workflow_id=data.workflow_id)
        name, steps = workflow.name, _parsed(workflow.steps)
    else:
        name, steps = "Workflow", list(data.steps or [])
    if data.place is RunPlace.SERVER:
        await _agents_named(session, task.project_id, steps)
        await _require_server(session, task.project_id, principal.person_id, steps)
    await agent_progress.fail_silent(session, principal, task.project_id)
    await agent_progress.lock_card(session, task.id)
    if await agent_progress.is_busy(session, task.id):
        raise agent_progress.busy(task)
    return await _begin(session, principal, task, name, steps, data.place)


async def _begin(
    session: AsyncSession,
    principal: Principal,
    task: Task,
    name: str,
    steps: Sequence[WorkflowStep],
    place: RunPlace,
    *,
    trigger: AgentTrigger | None = None,
) -> AgentFlow:
    named = await _agents_named(session, task.project_id, steps)
    flow = AgentFlow(
        task_id=task.id,
        name=name,
        steps=[
            {
                "agent_id": str(step.agent_id),
                "agent_name": named[step.agent_id],
                "approve": step.approve,
            }
            for step in steps
        ],
        position=0,
        state=AgentFlowState.PENDING,
        requested_by=principal.person_id,
        place=place,
        trigger_id=trigger.id if trigger else None,
        triggered=trigger is not None,
    )
    session.add(flow)
    await session.flush()
    # A person was refused already if the card was busy. A trigger waits its turn:
    # the agent that moved the card is usually still on it.
    await agent_progress.start_pending(session, principal, task)
    await session.flush()
    await session.refresh(flow)
    return flow


async def resume(
    session: AsyncSession,
    principal: Principal,
    task: Task,
    flow: AgentFlow,
    data: AgentFlowResume,
) -> AgentFlow:
    """A person's decision: go on, or have the step it stopped at done again.

    On the server, a step done again runs for whoever asked for that, with a key
    of theirs; the steps after it are for whoever started the workflow. On a
    laptop it stays with the runner that has the work so far.

    Raises:
        ConflictError: if there is nothing to decide, the card has another
            agent, or the step done again could not start on the server.
    """
    await _lock_flow(session, flow)
    asker = None
    if (
        data.again
        and flow.place is RunPlace.SERVER
        and flow.state in (AgentFlowState.WAITING, AgentFlowState.FAILED)
    ):
        asker = principal.person_id
        step = WorkflowStep(agent_id=UUID(flow.steps[flow.position]["agent_id"]))
        await _require_server(session, task.project_id, asker, [step])
    if flow.state is AgentFlowState.WAITING:
        if not data.again:
            flow.position += 1
    elif flow.state is AgentFlowState.FAILED:
        if not data.again:
            raise ConflictError(
                "That step failed, so there is nothing to go on from. Run it again."
            )
        if await agent_progress.is_busy(session, task.id):
            raise agent_progress.busy(task)
        if flow.blocked_card:
            flow.blocked_card = False
            if task.status is TaskStatus.BLOCKED:
                await acts.change_status(
                    session, principal, task, TaskStatusChange(status=TaskStatus.ACTIVE)
                )
    else:
        raise ConflictError(f"This workflow is {flow.state.value}, not waiting for anybody.")
    await agent_progress.take_step(
        session, principal, task, flow, (data.note or "").strip() or None, requested_by=asker
    )
    await session.flush()
    await session.refresh(flow)
    return flow


async def cancel(
    session: AsyncSession, principal: Principal, task: Task, flow: AgentFlow
) -> AgentFlow:
    """Stop a workflow where it is, and the agent running for it.

    A failed one can be taken off too. A card it blocked stays blocked: the
    reason it gave still holds, and saying otherwise is for a person.
    """
    await _lock_flow(session, flow)
    if flow.state in (AgentFlowState.DONE, AgentFlowState.CANCELLED):
        raise ConflictError(f"This workflow is already {flow.state.value}.")
    run = await session.scalar(
        select(AgentRun).where(AgentRun.flow_id == flow.id, AgentRun.state.in_(OPEN_STATES))
    )
    if run is not None:
        await team_agents.cancel(session, principal, run)
    else:
        flow.state = AgentFlowState.CANCELLED
        await session.flush()
        await agent_progress.start_pending(session, principal, task)
    await session.flush()
    await session.refresh(flow)
    return flow


async def _lock_flow(session: AsyncSession, flow: AgentFlow) -> None:
    await agent_progress.lock_card(session, flow.task_id)
    await session.refresh(flow)


# --- Steps -----------------------------------------------------------------------


def _stored(steps: Sequence[WorkflowStep]) -> list[dict[str, Any]]:
    return [step.model_dump(mode="json") for step in steps]


def _parsed(steps: Sequence[dict[str, Any]]) -> list[WorkflowStep]:
    return [WorkflowStep.model_validate(step) for step in steps]


async def _agents_named(
    session: AsyncSession, project_id: UUID, steps: Sequence[WorkflowStep]
) -> dict[UUID, str]:
    known = await names_of(session, project_id)
    missing = sorted({str(step.agent_id) for step in steps if step.agent_id not in known})
    if missing:
        raise not_on_this_project("agent", agent_id=", ".join(missing))
    return known


def _name_taken(noun: str, name: str) -> ConflictError:
    return ConflictError(
        f"This project already has a {noun} called {name!r}.",
        details={"name": name},
        reason=Reason.DUPLICATE_NAME,
    )

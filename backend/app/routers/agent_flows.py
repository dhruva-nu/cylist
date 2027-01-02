"""Workflows of team agents, what triggers them, and a card's way through one."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import guards
from app.api.card_deps import WRITE_THIS_CARD, may_write_card, resolved_task
from app.api.deps import resolved_project
from app.api.paging import PageQuery
from app.auth.dependencies import current_principal, require
from app.auth.permissions import Permission
from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.core.errors import NotFoundError
from app.db import SessionDependency
from app.models.activity import EntityType, Verb
from app.models.agent_flow import AgentFlow, AgentTrigger, AgentWorkflow
from app.models.person import Person
from app.models.project import Project
from app.models.task import Task
from app.schemas.common import Acknowledged
from app.schemas.team_agents import (
    AgentFlowPage,
    AgentFlowRead,
    AgentFlowResume,
    AgentFlowStart,
    AgentTriggerCreate,
    AgentTriggerPage,
    AgentTriggerRead,
    AgentTriggerUpdate,
    AgentWorkflowCreate,
    AgentWorkflowPage,
    AgentWorkflowRead,
    AgentWorkflowUpdate,
    WorkflowStepRead,
)
from app.services import activity, agent_flows, projects, tasks
from app.services.lineups import Step
from app.services.paging import PageRequest

router = APIRouter(tags=["team agents"])

WRITE_AGENTS = guards.on_project(Permission.AGENTS)


async def resolved_workflow(
    workflow_id: UUID,
    principal: Principal = Depends(current_principal),
    session: AsyncSession = SessionDependency,
) -> AgentWorkflow:
    workflow = await agent_flows.get_workflow(session, workflow_id)
    missing = NotFoundError("No such workflow.", details={"workflow_id": str(workflow_id)})
    await projects.require_reachable(session, workflow.project_id, principal, missing)
    return workflow


async def resolved_trigger(
    trigger_id: UUID,
    principal: Principal = Depends(current_principal),
    session: AsyncSession = SessionDependency,
) -> AgentTrigger:
    trigger = await agent_flows.get_trigger(session, trigger_id)
    missing = NotFoundError("No such trigger.", details={"trigger_id": str(trigger_id)})
    await projects.require_reachable(session, trigger.project_id, principal, missing)
    return trigger


async def _own_flow(
    session: AsyncSession, principal: Principal, flow_id: UUID
) -> tuple[AgentFlow, Task]:
    """The flow and its card, once the caller may write that card."""
    flow = await agent_flows.get_flow(session, flow_id)
    task = await tasks.get(session, flow.task_id)
    missing = NotFoundError("No such workflow run.", details={"flow_id": str(flow_id)})
    await projects.require_reachable(session, task.project_id, principal, missing)
    await may_write_card(session, principal, task)
    return flow, task


WRITE_THIS_WORKFLOW = guards.for_entity(Permission.AGENTS, resolved_workflow)
WRITE_THIS_TRIGGER = guards.for_entity(Permission.AGENTS, resolved_trigger)


def _steps_read(steps: list[Step], names: dict[UUID, str]) -> list[WorkflowStepRead]:
    read = []
    for step in steps:
        named = step.get("agent_id") or step.get("workflow_id")
        branches = step.get("branches")
        read.append(
            WorkflowStepRead(
                kind=step["kind"],
                agent_id=step.get("agent_id"),
                workflow_id=step.get("workflow_id"),
                name=names.get(UUID(named)) if named else None,
                note=step.get("note"),
                branches=[_steps_read(branch, names) for branch in branches] if branches else None,
            )
        )
    return read


async def _workflow_read(session: AsyncSession, *found: AgentWorkflow) -> list[AgentWorkflowRead]:
    if not found:
        return []
    names = await agent_flows.names_of(session, found[0].project_id)
    return [
        AgentWorkflowRead(
            id=workflow.id,
            project_id=workflow.project_id,
            name=workflow.name,
            steps=_steps_read(workflow.steps, names),
            created_at=workflow.created_at,
            updated_at=workflow.updated_at,
        )
        for workflow in found
    ]


async def _trigger_read(session: AsyncSession, trigger: AgentTrigger) -> AgentTriggerRead:
    person = await session.get(Person, trigger.run_as) if trigger.run_as else None
    return AgentTriggerRead(
        id=trigger.id,
        project_id=trigger.project_id,
        name=trigger.name,
        enabled=trigger.enabled,
        to_column_id=trigger.to_column_id,
        needs_pr=trigger.needs_pr,
        template_id=trigger.template_id,
        agent_id=trigger.agent_id,
        workflow_id=trigger.workflow_id,
        run_as=trigger.run_as,
        run_as_name=person.name if person is not None else None,
        place=trigger.place,
        created_at=trigger.created_at,
        updated_at=trigger.updated_at,
    )


async def _record(
    session: AsyncSession, principal: Principal, verb: Verb, thing: AgentWorkflow | AgentTrigger
) -> None:
    await activity.record(
        session,
        principal,
        verb,
        entity_type=EntityType.TEAM_AGENT,
        entity_id=thing.id,
        project_id=thing.project_id,
        payload={"name": thing.name},
    )


# --- Workflows -----------------------------------------------------------------


@router.get(
    "/projects/{project_ref}/agent-workflows",
    response_model=AgentWorkflowPage,
    summary="List a project's agent workflows",
)
async def list_workflows(
    project: Project = Depends(resolved_project),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> AgentWorkflowPage:
    """The orders of agents the project has named, a page at a time."""
    found = await agent_flows.list_workflows(session, project, page)
    return AgentWorkflowPage(items=await _workflow_read(session, *found.rows), next=found.next)


@router.post(
    "/projects/{project_ref}/agent-workflows",
    response_model=AgentWorkflowRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add an agent workflow",
    responses={409: {"description": "The project already has a workflow by that name."}},
)
async def create_workflow(
    body: AgentWorkflowCreate,
    project: Project = Depends(resolved_project),
    principal: Principal = Depends(WRITE_AGENTS),
    session: AsyncSession = SessionDependency,
) -> AgentWorkflowRead:
    """Name an order of agents, with branches and checks by people if need be. Each
    agent is given what those before it handed over."""
    workflow = await agent_flows.create_workflow(session, project, body)
    await _record(session, principal, Verb.TEAM_AGENT_WORKFLOW_SAVED, workflow)
    return (await _workflow_read(session, workflow))[0]


@router.patch(
    "/agent-workflows/{workflow_id}",
    response_model=AgentWorkflowRead,
    summary="Change an agent workflow",
    responses={409: {"description": "The project already has a workflow by that name."}},
)
async def update_workflow(
    body: AgentWorkflowUpdate,
    workflow: AgentWorkflow = Depends(resolved_workflow),
    principal: Principal = Depends(WRITE_THIS_WORKFLOW),
    session: AsyncSession = SessionDependency,
) -> AgentWorkflowRead:
    """Cards already going through it keep the steps they started with."""
    await agent_flows.change_workflow(session, workflow, body)
    await _record(session, principal, Verb.TEAM_AGENT_WORKFLOW_SAVED, workflow)
    return (await _workflow_read(session, workflow))[0]


@router.delete(
    "/agent-workflows/{workflow_id}",
    response_model=Acknowledged,
    summary="Delete an agent workflow",
    responses={
        409: {"description": "A trigger still starts it, or another workflow has it as a step."}
    },
)
async def delete_workflow(
    workflow: AgentWorkflow = Depends(resolved_workflow),
    principal: Principal = Depends(WRITE_THIS_WORKFLOW),
    session: AsyncSession = SessionDependency,
) -> Acknowledged:
    await _record(session, principal, Verb.TEAM_AGENT_WORKFLOW_DELETED, workflow)
    await agent_flows.delete_workflow(session, workflow)
    return Acknowledged()


# --- Triggers ------------------------------------------------------------------


@router.get(
    "/projects/{project_ref}/agent-triggers",
    response_model=AgentTriggerPage,
    summary="List a project's agent triggers",
)
async def list_triggers(
    project: Project = Depends(resolved_project),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> AgentTriggerPage:
    """The rules that put agents on cards, by name, a page at a time."""
    found = await agent_flows.list_triggers(session, project, page)
    return AgentTriggerPage(
        items=[await _trigger_read(session, trigger) for trigger in found.rows], next=found.next
    )


@router.post(
    "/projects/{project_ref}/agent-triggers",
    response_model=AgentTriggerRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add an agent trigger",
    responses={409: {"description": "The project already has a trigger by that name."}},
)
async def create_trigger(
    body: AgentTriggerCreate,
    project: Project = Depends(resolved_project),
    principal: Principal = Depends(WRITE_AGENTS),
    session: AsyncSession = SessionDependency,
) -> AgentTriggerRead:
    """Start an agent or a workflow whenever a card arrives in a column. What it
    starts is queued for the caller's own runner, or the server with their key."""
    trigger = await agent_flows.create_trigger(session, principal, project, body)
    await _record(session, principal, Verb.TEAM_AGENT_TRIGGER_SAVED, trigger)
    return await _trigger_read(session, trigger)


@router.patch(
    "/agent-triggers/{trigger_id}",
    response_model=AgentTriggerRead,
    summary="Change an agent trigger",
    responses={409: {"description": "The project already has a trigger by that name."}},
)
async def update_trigger(
    body: AgentTriggerUpdate,
    trigger: AgentTrigger = Depends(resolved_trigger),
    principal: Principal = Depends(WRITE_THIS_TRIGGER),
    session: AsyncSession = SessionDependency,
) -> AgentTriggerRead:
    """Change any of its fields, or turn it off. What it starts from now on is
    queued for the caller's runner, or the server with their key."""
    await agent_flows.change_trigger(session, principal, trigger, body)
    await _record(session, principal, Verb.TEAM_AGENT_TRIGGER_SAVED, trigger)
    return await _trigger_read(session, trigger)


@router.delete(
    "/agent-triggers/{trigger_id}", response_model=Acknowledged, summary="Delete an agent trigger"
)
async def delete_trigger(
    trigger: AgentTrigger = Depends(resolved_trigger),
    principal: Principal = Depends(WRITE_THIS_TRIGGER),
    session: AsyncSession = SessionDependency,
) -> Acknowledged:
    await _record(session, principal, Verb.TEAM_AGENT_TRIGGER_DELETED, trigger)
    await agent_flows.delete_trigger(session, trigger)
    return Acknowledged()


# --- A card's way through one -----------------------------------------------------


@router.get(
    "/tasks/{task_ref}/agent-flows",
    response_model=AgentFlowPage,
    summary="List the agent workflows a task has been through",
)
async def list_flows(
    task: Task = Depends(resolved_task),
    _: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
    page: PageRequest = PageQuery,
) -> AgentFlowPage:
    """Newest first, a page at a time. The runs name the flow they belong to."""
    found = await agent_flows.list_flows(session, task, page)
    return AgentFlowPage(
        items=[AgentFlowRead.model_validate(flow) for flow in found.rows], next=found.next
    )


@router.post(
    "/tasks/{task_ref}/agent-flows",
    response_model=AgentFlowRead,
    status_code=status.HTTP_201_CREATED,
    summary="Send a task through an agent workflow",
    responses={409: {"description": "The card already has an agent."}},
)
async def start_flow(
    body: AgentFlowStart,
    task: Task = Depends(resolved_task),
    principal: Principal = Depends(WRITE_THIS_CARD),
    session: AsyncSession = SessionDependency,
) -> AgentFlowRead:
    """A saved workflow, or steps for this card alone. What comes first is queued now."""
    return AgentFlowRead.model_validate(await agent_flows.start(session, principal, task, body))


@router.post(
    "/agent-flows/{flow_id}/resume",
    response_model=AgentFlowRead,
    summary="Send a stopped workflow on, or back",
    responses={409: {"description": "It is not waiting for anybody."}},
)
async def resume_flow(
    flow_id: UUID,
    body: AgentFlowResume,
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> AgentFlowRead:
    """Answer a human check: send the work on, or back to the agent before it with a
    note. One that failed can only be run again, which also unblocks the card."""
    flow, task = await _own_flow(session, principal, flow_id)
    return AgentFlowRead.model_validate(
        await agent_flows.resume(session, principal, task, flow, body)
    )


@router.post(
    "/agent-flows/{flow_id}/cancel",
    response_model=AgentFlowRead,
    summary="Cancel an agent workflow",
)
async def cancel_flow(
    flow_id: UUID,
    principal: Principal = Depends(require(Scope.WRITE)),
    session: AsyncSession = SessionDependency,
) -> AgentFlowRead:
    """Stop it where it is, with the agents running for it."""
    flow, task = await _own_flow(session, principal, flow_id)
    return AgentFlowRead.model_validate(await agent_flows.cancel(session, principal, task, flow))

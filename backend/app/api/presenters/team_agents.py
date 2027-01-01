"""An agent run, as every route that returns one draws it."""

from __future__ import annotations

from app.models.team_agent import WRITING_ABILITIES, AgentRun, TeamAgent
from app.schemas.team_agents import AgentRunRead, TeamAgentRead


def run_read(run: AgentRun) -> AgentRunRead:
    return AgentRunRead(
        id=run.id,
        task_id=run.task_id,
        task_reference=run.task.reference,
        agent_id=run.agent_id,
        agent_name=run.agent_name,
        state=run.state,
        place=run.place,
        requested_by=run.requested_by,
        requested_by_name=run.requester.name if run.requester is not None else None,
        flow_id=run.flow_id,
        step=run.step,
        note=run.note,
        harness=run.harness,
        handover=run.handover,
        error=run.error,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


def agent_for(run: AgentRun, agent: TeamAgent) -> TeamAgentRead:
    """Who a runner is to be. A run started beside one that changes files is not
    handed the ability to, though its agent has been given it since."""
    read = TeamAgentRead.model_validate(agent)
    if not run.writes:
        read.abilities = [each for each in read.abilities if each not in WRITING_ABILITIES]
    return read

"""The eight changes board voice can make: planned when asked for, made on a yes.

:mod:`.proposals` decides *whether* a change is made. Here is *what* it is. The
worker plans one and the person's yes makes it, in the worker when it is said
aloud and in the app when it is the button, so both are the one :func:`apply`.

**Planning a change is making it and taking it back.** The same services write
it inside a savepoint that is then undone, so whatever a person would be
refused by hand is refused here, in the server's own words and before anything
is read back; and the fields read back are what the write itself reported.

**A yes is to what was read back.** How things stood then is kept with the
change. Before it is made that is read again, with the card held, and if any of
it is different nothing is written.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.permissions import Permission
from app.auth.principal import BY_VOICE, Principal
from app.auth.scopes import Scope
from app.core.clock import now
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    Reason,
    UnprocessableRequestError,
)
from app.db import attempt
from app.models.agent_flow import AgentFlow, AgentFlowState, AgentWorkflow
from app.models.agent_session import AgentPrompt, AgentPromptKind, AgentPromptStatus
from app.models.board import BoardColumn
from app.models.person import Person
from app.models.project import Project
from app.models.task import Task, TaskStatus, TaskType, card_loads
from app.models.team_agent import AgentRun, AgentRunState, TeamAgent
from app.models.voice import VoiceProposal, VoiceProposalKind
from app.services import (
    agent_flows,
    agent_progress,
    agent_prompts,
    columns,
    lineups,
    mentions,
    permissions,
    projects,
    tasks,
    team_agents,
)
from app.services.commands.agent_sessions import AgentPromptAnswer
from app.services.commands.tasks import CommentCreate, TaskCreate, TaskMove, TaskStatusChange
from app.services.commands.team_agents import AgentFlowResume, AgentFlowStart
from app.services.lineups import Step, StepKind, StepState
from app.services.tasks import acts
from app.services.tasks.moves import open_work
from app.services.voice import lineup_words


class _Change(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class MoveCard(_Change):
    kind: Literal["move"] = "move"
    card: str
    column_id: UUID
    outcome: str | None = None


class AddComment(_Change):
    kind: Literal["comment"] = "comment"
    card: str
    body: str


class CreateCard(_Change):
    """A card in the board's first column, like any other new one."""

    kind: Literal["create_card"] = "create_card"
    project_id: UUID
    title: str
    description: str
    type: TaskType = TaskType.CHORE
    assignee_id: UUID
    due_date: date | None = None
    comment: str | None = None
    """A first comment, made with the card: it is how somebody is tagged on a new one."""


class UnblockCard(_Change):
    """A blocked card made active again. Blocking one needs a reason, and is done on the card."""

    kind: Literal["unblock"] = "unblock"
    card: str


class AnswerAgent(_Change):
    """An answer to an agent's *question*. A permission is never given here."""

    kind: Literal["answer_agent"] = "answer_agent"
    card: str
    prompt_id: UUID
    key: str | None = None
    text: str | None = None


class RunAgent(_Change):
    """One team agent put on a card, for the runner of whoever asked."""

    kind: Literal["run_agent"] = "run_agent"
    card: str
    agent_id: UUID


class RunWorkflow(_Change):
    """A card sent through a saved workflow of team agents."""

    kind: Literal["run_workflow"] = "run_workflow"
    card: str
    workflow_id: UUID


class ApproveStep(_Change):
    """A workflow that waits for a person sent on to its next agent. Not a permission:
    what the next agent may do is still asked for on the card."""

    kind: Literal["approve_step"] = "approve_step"
    card: str
    note: str | None = None


type Change = Annotated[
    MoveCard
    | AddComment
    | CreateCard
    | UnblockCard
    | AnswerAgent
    | RunAgent
    | RunWorkflow
    | ApproveStep,
    Field(discriminator="kind"),
]

_CHANGE: Final[TypeAdapter[Change]] = TypeAdapter(Change)

KINDS: Final = {
    "move": VoiceProposalKind.MOVE_CARD,
    "comment": VoiceProposalKind.COMMENT,
    "create_card": VoiceProposalKind.CREATE_CARD,
    "answer_agent": VoiceProposalKind.ANSWER_AGENT,
    "unblock": VoiceProposalKind.UNBLOCK_CARD,
    "run_agent": VoiceProposalKind.RUN_AGENT,
    "run_workflow": VoiceProposalKind.RUN_WORKFLOW,
    "approve_step": VoiceProposalKind.APPROVE_STEP,
}
"""What the row calls each. The page knows them by the change's own ``kind``."""

HANDOVER_SHOWN: Final = 1000
"""Characters of a handover shown beside the question. All of it is on the card."""


class NothingToDoError(Exception):
    """There is nothing left to change: the card is there already, or the question
    has been answered. The message says so, and can be said to the person."""


@dataclass(frozen=True)
class FieldSet:
    """One thing a change would write, as the card names it."""

    label: str
    to: str
    before: str | None = None


@dataclass(frozen=True)
class Card:
    """The card a change is about, or the one it made."""

    reference: str
    title: str


@dataclass(frozen=True)
class Planned:
    """A change that would be accepted now, and everything it would write."""

    change: Change
    card: Card | None
    """``None`` for a card that does not exist yet."""

    precondition: dict[str, Any]
    fields: tuple[FieldSet, ...]

    @property
    def payload(self) -> dict[str, Any]:
        return {"change": _CHANGE.dump_python(self.change, mode="json")}

    @property
    def kind(self) -> VoiceProposalKind:
        return KINDS[self.change.kind]

    def field(self, label: str) -> FieldSet | None:
        return next((field for field in self.fields if field.label == label), None)


@dataclass(frozen=True)
class Made:
    """What a change turned out to be once it was made, kept on its row so that
    whichever process did not make it can still say what happened."""

    kind: str
    card: Card
    column: str | None = None
    outcome: str | None = None
    agent: str | None = None
    """The team agent it is now the turn of, or agents. ``None`` if it is nobody's yet."""


def made(proposal: VoiceProposal) -> Made | None:
    """What came of a change that was said yes to, or ``None`` if it was not made."""
    kept = proposal.payload.get("made")
    if kept is None:
        return None
    return Made(
        kind=kept["kind"],
        card=Card(kept["card_ref"], kept["title"]),
        column=kept["column"],
        outcome=kept["outcome"],
        agent=kept.get("agent"),
    )


class _RehearsedError(Exception):
    """Undoes a rehearsal. Never leaves this module."""


async def plan(session: AsyncSession, principal: Principal, change: Change) -> Planned:
    """What a change would write if it were made now. Writes nothing itself.

    Raises:
        NothingToDoError: if it is so already.
        AppError: whatever making it by hand would be refused with.
    """
    planned: Planned | None = None
    try:
        # All of it, the reading too: the locks it takes go when this is undone,
        # and are not held into whatever the caller does next.
        async with attempt(session):
            stands = await _hold(session, principal, change)
            planned = (await _write(session, principal, change, stands)).planned
            raise _RehearsedError
    except _RehearsedError:
        assert planned is not None
        return planned


async def apply(session: AsyncSession, principal: Principal, proposal: VoiceProposal) -> bool:
    """Make the change, unless what was read back is no longer so.

    An :data:`~app.services.voice.proposals.Applier`.
    """
    change = _CHANGE.validate_python(proposal.payload["change"])
    try:
        stands = await _hold(session, principal, change)
    except NothingToDoError:
        return False
    if stands.precondition != proposal.precondition:
        return False
    try:
        async with attempt(session):
            written = await _write(session, principal, change, stands)
    except NothingToDoError:
        return False
    result = written.made
    proposal.payload = {
        **proposal.payload,
        "made": {
            "kind": result.kind,
            "card_ref": result.card.reference,
            "title": result.card.title,
            "column": result.column,
            "outcome": result.outcome,
            "agent": result.agent,
        },
    }
    return True


# --- How things stand ----------------------------------------------------------


@dataclass(frozen=True)
class _Stands:
    precondition: dict[str, Any]
    task: Task | None = None
    project: Project | None = None
    prompt: AgentPrompt | None = None
    flow: AgentFlow | None = None
    check: Step | None = None
    """The one of the flow's steps that waits for a person."""

    @property
    def card(self) -> Task:
        assert self.task is not None
        return self.task


async def _hold(session: AsyncSession, principal: Principal, change: Change) -> _Stands:
    """How what a change depends on stands, held until this transaction ends,
    once it is certain that this person may make it.

    What it returns has to be what the person is told, or a yes could be to
    something else: a card's title, where it is, and what is still open on it.
    """
    if not principal.has(Scope.WRITE):
        raise ForbiddenError("This session may not change anything.", reason=Reason.MISSING_SCOPES)
    if isinstance(change, CreateCard):
        return await _hold_project(session, principal, change)

    if isinstance(change, RunAgent | RunWorkflow):
        # Before this card is held: it takes the locks of others.
        about = await tasks.resolve_reachable(session, principal, change.card)
        await agent_progress.fail_silent(session, principal, about.project_id)
    task = await _hold_card(session, principal, change.card)
    match change:
        case MoveCard():
            await permissions.enforce(session, task.project, principal, Permission.TASKS)
            await permissions.enforce_column_entry(
                session, task.project, principal, change.column_id
            )
            open_cards, open_boxes = await open_work(session, task)
            to = await session.scalar(
                select(BoardColumn.name).where(BoardColumn.id == change.column_id)
            )
            last = await columns.last(session, task.project_id)
            return _Stands(
                {
                    "to": to,
                    "to_last": last.id == change.column_id,
                    "title": task.title,
                    "column_id": str(task.column_id),
                    "outcome": task.outcome,
                    "status": task.status.value,
                    "open_work": [*open_cards, *open_boxes],
                },
                task,
            )
        case AddComment():
            await permissions.enforce(session, task.project, principal, Permission.COMMENTS)
            tags = await _tags(session, task.project_id, change.body)
            return _Stands({"title": task.title, "tags": tags}, task)
        case UnblockCard():
            await permissions.enforce(session, task.project, principal, Permission.TASKS)
            if task.status is not TaskStatus.BLOCKED:
                now_is = "on hold, not blocked" if task.status is TaskStatus.HOLD else "not blocked"
                raise NothingToDoError(f"“{task.title}”, {task.reference}, is {now_is}.")
            stall = (await tasks.stalls(session, [task])).get(task.id)
            return _Stands(
                {
                    "title": task.title,
                    "status": task.status.value,
                    "reason": stall.reason if stall else "",
                    "waiting_on": sorted(person.name for person in task.waiting_on),
                },
                task,
            )
        case AnswerAgent():
            await permissions.enforce(session, task.project, principal, Permission.TASKS)
            prompt = await _open_question(session, task, change.prompt_id)
            return _Stands({"title": task.title, "question": prompt.text}, task, prompt=prompt)
        case RunAgent():
            await permissions.enforce(session, task.project, principal, Permission.TASKS)
            agent = await session.get(TeamAgent, change.agent_id, populate_existing=True)
            if agent is None or agent.project_id != task.project_id:
                raise NotFoundError("That agent is not on this project any more.")
            return _Stands({"title": task.title, "agent": agent.name}, task)
        case RunWorkflow():
            await permissions.enforce(session, task.project, principal, Permission.TASKS)
            workflow = await session.get(
                AgentWorkflow, change.workflow_id, with_for_update=True, populate_existing=True
            )
            if workflow is None or workflow.project_id != task.project_id:
                raise NotFoundError("That workflow is not on this project any more.")
            # With the workflows in it written out: changing one of those changes this.
            steps = await agent_flows.whole(session, task.project_id, workflow.steps)
            names = await agent_flows.names_of(session, task.project_id)
            for step in lineups.leaves(steps):
                if step["kind"] == StepKind.AGENT:
                    step["name"] = names[UUID(step["agent_id"])]
            return _Stands({"title": task.title, "workflow": workflow.name, "steps": steps}, task)
        case ApproveStep():
            await permissions.enforce(session, task.project, principal, Permission.TASKS)
            flow, check, runs = await _waiting_flow(session, task)
            return _Stands(
                {
                    "title": task.title,
                    "flow_id": str(flow.id),
                    "step": check["step"],
                    # A step may be run again meanwhile, and hand over something else.
                    "run_ids": [str(run.id) for run in runs],
                    "handover": _handed_over(runs),
                },
                task,
                flow=flow,
                check=check,
            )


async def _hold_project(session: AsyncSession, principal: Principal, change: CreateCard) -> _Stands:
    project = await session.get(Project, change.project_id, populate_existing=True)
    gone = NotFoundError("That project is not one of yours.")
    if project is None:
        raise gone
    await projects.require_reachable(session, project.id, principal, gone)
    await permissions.enforce(session, project, principal, Permission.TASKS)
    if change.comment:
        await permissions.enforce(session, project, principal, Permission.COMMENTS)
    first = await columns.first(session, project)
    tags = await _tags(session, project.id, change.comment or "")
    return _Stands(
        {"column_id": str(first.id), "column": first.name, "tags": tags}, project=project
    )


async def _tags(session: AsyncSession, project_id: UUID, text: str) -> list[str]:
    """Who the text would tag now. A yes is to those people, so one renamed or gone
    since is a change."""
    return [
        str(person.id) for person in await mentions.tagged_on_project(session, project_id, text)
    ]


async def _hold_card(session: AsyncSession, principal: Principal, reference: str) -> Task:
    task = await tasks.resolve_reachable(session, principal, reference)
    await session.flush()
    # Not the full lock: a comment or a history line points at the card, and would
    # wait for that one while holding what this is about to ask for.
    await session.execute(select(Task.id).where(Task.id == task.id).with_for_update(key_share=True))
    held = await session.get(Task, task.id, options=card_loads(), populate_existing=True)
    if held is None:
        raise NotFoundError(f"{reference} has been deleted.")
    return held


async def _open_question(session: AsyncSession, task: Task, prompt_id: UUID) -> AgentPrompt:
    prompt = await session.get(AgentPrompt, prompt_id, with_for_update=True, populate_existing=True)
    if prompt is None or prompt.task_id != task.id:
        raise NothingToDoError(f"No agent is waiting for an answer on {task.reference}.")
    if prompt.kind is not AgentPromptKind.QUESTION:
        raise ForbiddenError("An agent is given permission on the card, never by voice.")
    if prompt.status is not AgentPromptStatus.OPEN or prompt.expires_at <= now():
        raise NothingToDoError(f"The agent on {task.reference} is not waiting any more.")
    return prompt


async def _waiting_flow(
    session: AsyncSession, task: Task
) -> tuple[AgentFlow, Step, list[AgentRun]]:
    """The workflow on a card that waits for a person, the check it waits at, and the
    runs that check is there to look at."""
    flow = await session.scalar(
        select(AgentFlow)
        .where(AgentFlow.task_id == task.id, AgentFlow.state.in_(agent_progress.OPEN_FLOWS))
        .execution_options(populate_existing=True)
    )
    # One branch can wait while the agents of another are at work.
    checks = lineup_words.waiting(flow.steps) if flow else []
    if flow is None or not checks:
        raise NothingToDoError(f"Nothing on “{task.title}”, {task.reference}, waits for approval.")
    if len(checks) > 1:
        raise ConflictError(
            f"More than one step on “{task.title}”, {task.reference}, waits for approval. "
            "See to them on the card."
        )
    runs = []
    for step in lineup_words.looked_at(flow.steps, checks[0]):
        run = await session.scalar(
            select(AgentRun)
            .where(
                AgentRun.flow_id == flow.id,
                AgentRun.step == step["step"],
                AgentRun.state == AgentRunState.DONE,
            )
            .order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
            .limit(1)
        )
        if run is not None:
            runs.append(run)
    return flow, checks[0], runs


def _handed_over(runs: Sequence[AgentRun]) -> str | None:
    """What a check is to look at, each under its agent's name if there are several."""
    said = [(run.agent_name, run.handover.strip()) for run in runs if run.handover]
    if len(runs) == 1:
        return said[0][1] if said else None
    return "\n\n".join(f"{name}: {handover}" for name, handover in said) or None


async def open_prompts(
    session: AsyncSession, principal: Principal, reference: str
) -> tuple[AgentPrompt, ...]:
    """What agents on a card are waiting to be told, permissions among it."""
    task = await tasks.resolve_reachable(session, principal, reference)
    found = await session.scalars(
        select(AgentPrompt)
        .where(
            AgentPrompt.task_id == task.id,
            AgentPrompt.status == AgentPromptStatus.OPEN,
            AgentPrompt.expires_at > now(),
        )
        .order_by(AgentPrompt.asked_at)
    )
    return tuple(found)


# --- Making it -----------------------------------------------------------------


@dataclass(frozen=True)
class _Written:
    planned: Planned
    made: Made


async def _write(
    session: AsyncSession, principal: Principal, change: Change, stands: _Stands
) -> _Written:
    """Write a change through the services a person's own request goes through."""
    principal = principal.by_way_of(BY_VOICE)
    match change:
        case MoveCard():
            return await _move(session, principal, change, stands)
        case AddComment():
            card = _card(stands.card)
            said = await _comment(session, principal, stands.card, change.body)
            return _written(change, stands, card, *said)
        case UnblockCard():
            card = _card(stands.card)
            await acts.change_status(
                session, principal, stands.card, TaskStatusChange(status=TaskStatus.ACTIVE)
            )
            fields = [FieldSet("Status", TaskStatus.ACTIVE.label, TaskStatus.BLOCKED.label)]
            if reason := stands.precondition["reason"]:
                fields.append(FieldSet("Reason", "None", reason))
            if waiting := stands.precondition["waiting_on"]:
                fields.append(FieldSet("Waiting on", "Nobody", ", ".join(waiting)))
            return _written(change, stands, card, *fields)
        case CreateCard():
            return await _create(session, principal, change, stands)
        case AnswerAgent():
            assert stands.prompt is not None
            card, question = _card(stands.card), stands.prompt.text
            answered = await agent_prompts.answer(
                session,
                principal,
                stands.card,
                change.prompt_id,
                _checked(AgentPromptAnswer, key=change.key, text=change.text),
            )
            return _written(
                change,
                stands,
                card,
                FieldSet("Question", question),
                FieldSet("Answer", answered.answer or ""),
            )
        case RunAgent():
            card = _card(stands.card)
            run = await team_agents.queue(session, principal, stands.card, change.agent_id)
            return _with_agent(
                _written(change, stands, card, FieldSet("Agent", run.agent_name)), [run.agent_name]
            )
        case RunWorkflow():
            return await _run_workflow(session, principal, change, stands)
        case ApproveStep():
            return await _approve(session, principal, change, stands)


async def _comment(
    session: AsyncSession, principal: Principal, task: Task, body: str
) -> list[FieldSet]:
    """Comment on a card, and name who that tags, as the card itself would draw them."""
    entry = await acts.comment(
        session,
        principal,
        task,
        _checked(CommentCreate, body=body, author_id=principal.person_id),
    )
    fields = [FieldSet("Comment", entry.body)]
    if tagged := await mentions.tagged_on_project(session, task.project_id, entry.body):
        fields.append(FieldSet("Tags", ", ".join(person.name for person in tagged)))
    return fields


async def _move(
    session: AsyncSession, principal: Principal, change: MoveCard, stands: _Stands
) -> _Written:
    card = _card(stands.card)
    moved, changes = await acts.move(
        session,
        principal,
        stands.card,
        TaskMove(column_id=change.column_id, outcome=change.outcome),
    )
    where = moved.column.name if moved.column else ""
    if not changes:
        ended = f" as {moved.outcome}" if moved.outcome and moved.outcome != where else ""
        raise NothingToDoError(f"“{card.title}”, {card.reference}, is already in {where}{ended}.")
    written = _written(
        change,
        stands,
        card,
        *(
            FieldSet(
                label=str(entry["label"]).capitalize(),
                before=_words(entry["from"]),
                to=_words(entry["to"]) or "None",
            )
            for entry in changes
        ),
    )
    return replace(written, made=replace(written.made, column=where, outcome=moved.outcome))


async def _create(
    session: AsyncSession, principal: Principal, change: CreateCard, stands: _Stands
) -> _Written:
    assert stands.project is not None
    assignee = await session.get(Person, change.assignee_id)
    task = await acts.create(
        session,
        principal,
        stands.project,
        _checked(
            TaskCreate,
            title=change.title,
            description=change.description,
            type=change.type,
            assignee_id=change.assignee_id,
            due_date=change.due_date,
        ),
    )
    column = task.column.name if task.column else ""
    said = await _comment(session, principal, task, change.comment) if change.comment else []
    written = _written(
        change,
        stands,
        None,
        FieldSet("Title", task.title),
        FieldSet("Description", task.description),
        FieldSet("Project", stands.project.name),
        FieldSet("Column", column),
        FieldSet("Type", task.type.value.capitalize()),
        FieldSet("Priority", task.priority.value.upper()),
        FieldSet("Owner", assignee.name if assignee else ""),
        FieldSet("Due", task.due_date.isoformat() if task.due_date else "None"),
        *said,
        made_as=_card(task),
    )
    return replace(written, made=replace(written.made, column=column))


async def _run_workflow(
    session: AsyncSession, principal: Principal, change: RunWorkflow, stands: _Stands
) -> _Written:
    card = _card(stands.card)
    flow = await agent_flows.start(
        session,
        principal,
        stands.card,
        _checked(AgentFlowStart, workflow_id=change.workflow_id),
    )
    fields = [
        FieldSet("Workflow", flow.name),
        FieldSet("Agents", lineup_words.order(flow.steps)),
    ]
    looks = [lineup_words.looked_at(flow.steps, check) for check in lineup_words.checks(flow.steps)]
    if not all(looks):
        fields.append(FieldSet("Approval first", "Before any agent starts"))
    if stops := [lineup_words.listed(step["name"] for step in look) for look in looks if look]:
        fields.append(FieldSet("Approval after", ", ".join(dict.fromkeys(stops))))
    started = lineup_words.named(flow.steps, StepState.RUNNING)
    return _with_agent(_written(change, stands, card, *fields), started)


async def _approve(
    session: AsyncSession, principal: Principal, change: ApproveStep, stands: _Stands
) -> _Written:
    assert stands.flow is not None and stands.check is not None
    card, check, before = _card(stands.card), stands.check, stands.flow.steps
    by = [step["name"] for step in lineup_words.looked_at(before, check)]
    at_work = _running(before)
    flow = await agent_flows.resume(
        session,
        principal,
        stands.card,
        stands.flow,
        _checked(AgentFlowResume, note=change.note, step=check["step"]),
    )
    if deleted := lineup_words.named(flow.steps, StepState.FAILED):
        raise ConflictError(
            f"{lineup_words.listed(deleted)} is next, and has been deleted. See to it on the card."
        )
    following = [name for step, name in _running(flow.steps).items() if step not in at_work]
    fields = [FieldSet("Approve", lineup_words.listed(by))] if by else []
    if following:
        fields.append(FieldSet("Next", lineup_words.listed(following)))
    elif flow.state is AgentFlowState.DONE:
        fields.append(FieldSet("After that", "The workflow is finished"))
    elif flow.state is AgentFlowState.WAITING:
        fields.append(FieldSet("After that", "It waits for another approval"))
    else:
        fields.append(FieldSet("After that", "It goes on when the agents at work are done"))
    if change.note:
        fields.append(FieldSet("Note", change.note))
    if handover := (stands.precondition["handover"] or "").strip():
        shown = handover[:HANDOVER_SHOWN]
        fields.append(FieldSet("Handover", shown if shown == handover else f"{shown.rstrip()}…"))
    return _with_agent(_written(change, stands, card, *fields), following)


def _running(steps: Sequence[Step]) -> dict[int, str]:
    """The agents at work, by the number of their step."""
    return {
        step["step"]: step["name"]
        for step in lineups.leaves(steps)
        if step["kind"] == StepKind.AGENT and step["state"] == StepState.RUNNING
    }


def _with_agent(written: _Written, agents: Sequence[str]) -> _Written:
    agent = lineup_words.listed(agents) if agents else None
    return replace(written, made=replace(written.made, agent=agent))


def _written(
    change: Change,
    stands: _Stands,
    card: Card | None,
    *fields: FieldSet,
    made_as: Card | None = None,
) -> _Written:
    about = made_as or card
    assert about is not None
    return _Written(
        Planned(change, card, stands.precondition, fields), Made(kind=change.kind, card=about)
    )


def _card(task: Task) -> Card:
    return Card(task.reference, task.title)


def _words(value: object) -> str | None:
    return None if value is None or value == "" else str(value)


def _checked[T: BaseModel](command: type[T], **values: object) -> T:
    """A command as its route would accept it, or the refusal of one it would not.

    Raises:
        UnprocessableRequestError: naming the field and what is wrong with it, and
            not what was in it.
    """
    try:
        return command.model_validate(values)
    except ValidationError as error:
        problem = error.errors(include_input=False, include_url=False)[0]
        named = " ".join(str(part) for part in problem["loc"]).replace("_", " ") or "it"
        raise UnprocessableRequestError(f"{named.capitalize()}: {problem['msg']}.") from None

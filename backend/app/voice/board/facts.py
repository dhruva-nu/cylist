"""What a question is answered from, read as the person who asked it.

Each function here is one short transaction, and hands back plain values: a row
read in it could not be looked at afterwards, and nothing keeps one open while
a model thinks. What each read returns is bounded, because it goes to a model
that pays for every word, and says so wherever it was cut short.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import date
from typing import Final, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.models.agent_session import AgentPromptKind
from app.models.board import BoardColumn
from app.models.person import Person
from app.models.project import ProjectMember
from app.models.task import ChecklistState, CommentKind, Task, TaskStatus
from app.models.today import TodoState
from app.services import (
    agent_flows,
    agent_prompts,
    agent_sessions,
    columns,
    goals,
    projects,
    reports,
    tasks,
    team_agents,
    today,
)
from app.services.lineups import StepState
from app.services.paging import DEFAULT_LIMIT, MAX_LIMIT, PageRequest
from app.services.voice import lineup_words

COMMENTS: Final = 5
"""How much of a card's timeline is read: its end is where it has got to."""

PARTS: Final = 20
"""How many of a card's sub-tasks or tick boxes are listed."""

RUNS: Final = 6
"""How many team agents' runs on a card are read, newest first."""

ON_THE_PAGE: Final = DEFAULT_LIMIT
"""How many cards of a column the board page reads before somebody asks for more."""

GENERAL: Final = "general"
"""What the page calls the board of the cards that have no template."""

LONG: Final = 1200
"""Characters of a description that are read."""

SHORT: Final = 300
"""Characters of a comment, a reason or a question that are read."""


MEMBERS: Final = 40
"""How many of a project's members a model is told of."""

NAME: Final = 80
"""Characters of a person's or a project's name that are read."""

_LAST_NUMBER: Final = re.compile(r"\d+(?=\D*$)")


class Asker(Protocol):
    """Whoever is asking: who and where they are, and a transaction to read in as
    them. See :class:`app.voice.calls.OpenCall`."""

    @property
    def zone(self) -> ZoneInfo: ...

    @property
    def person_id(self) -> UUID: ...

    def acting(self) -> AbstractAsyncContextManager[tuple[AsyncSession, Principal]]: ...


@dataclass(frozen=True)
class AgentFact:
    """The state a card's border shows, and what its agent is held up by."""

    state: str
    waiting_for: str | None
    is_permission: bool


@dataclass(frozen=True)
class Team:
    """Who is speaking, and who is on the project they are on."""

    me: str
    project: str | None
    members: tuple[str, ...]
    more: int
    """How many members are not named here."""


@dataclass(frozen=True)
class CardFact:
    reference: str
    title: str
    column: str
    status: TaskStatus
    finished: bool
    assignee: str
    assignee_id: UUID
    due: date | None
    """The date it is working towards, which a finished card has none of."""

    goal: str | None
    priority: str
    type: str
    stalled_because: str | None
    stalled_since: date | None
    waiting_on: tuple[str, ...]
    agent: AgentFact | None
    board: str
    """Which of the project's boards it is drawn on: its template's id, or
    :data:`GENERAL`."""

    board_name: str

    @property
    def open(self) -> bool:
        """Still to be done: neither finished nor cancelled."""
        return not self.finished and self.status is not TaskStatus.CANCELLED


@dataclass(frozen=True)
class GoalFact:
    reference: str
    name: str
    status: str
    owner: str
    target: date | None
    total: int
    done: int
    cancelled: int
    open: int
    blocked: int
    on_hold: int


@dataclass(frozen=True)
class BoardFact:
    key: str
    name: str
    today: date
    columns: tuple[tuple[str, int], ...]
    """Every column, left to right, and how many cards it holds."""

    cards: tuple[CardFact, ...]
    goals: tuple[GoalFact, ...]
    whole: bool
    """False when some column holds more cards than were read."""

    on_the_page: bool
    """Whether the board page has every card without being asked for more."""

    more_goals: bool


@dataclass(frozen=True)
class PartFact:
    """A tick box, or a sub-task."""

    id: str
    title: str
    state: str


@dataclass(frozen=True)
class CommentFact:
    author: str
    day: date
    text: str


@dataclass(frozen=True)
class CardDetail:
    card: CardFact
    today: date
    description: str
    checklist: tuple[PartFact, ...]
    checklist_done: int
    checklist_total: int
    subtasks: tuple[PartFact, ...]
    subtasks_done: int
    subtasks_total: int
    comments: tuple[CommentFact, ...]
    pull_requests: tuple[tuple[str, str], ...]
    """The number of each, and how far it has got."""


@dataclass(frozen=True)
class RunFact:
    """One team agent's turn on a card, and what came of it."""

    agent: str
    state: str
    handover: str | None
    error: str | None


@dataclass(frozen=True)
class FlowFact:
    """The last workflow a card was sent through, and how far it has got."""

    name: str
    state: str
    order: str
    """Every agent in it, in words."""

    working: tuple[str, ...]
    failed: tuple[str, ...]
    checks: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]
    """What waits for a person: whose work each is to look at, and who is next."""


@dataclass(frozen=True)
class AgentWork:
    reference: str
    title: str
    flow: FlowFact | None
    runs: tuple[RunFact, ...]
    """Newest first."""

    more: bool


@dataclass(frozen=True)
class PlanCard:
    reference: str
    title: str
    column: str | None
    to_dos: tuple[str, ...]


@dataclass(frozen=True)
class DayPlan:
    key: str
    today: date
    picked: tuple[PlanCard, ...]
    other_to_dos: tuple[str, ...]
    open_count: int
    done_count: int


@dataclass(frozen=True)
class ReportCard:
    reference: str
    title: str
    finished: bool
    entries: tuple[str, ...]


@dataclass(frozen=True)
class ReportFact:
    key: str
    name: str
    day: date
    headline: str
    finished: tuple[str, ...]
    cards: tuple[ReportCard, ...]
    card_total: int
    elsewhere: int


def cut(text: str, length: int) -> str:
    """One line of it, no longer than that."""
    line = " ".join(text.split())
    return line if len(line) <= length else f"{line[:length].rstrip()}…"


async def my_projects(asker: Asker) -> dict[str, str]:
    """The key and name of each project the person is on, newest first."""
    async with asker.acting() as (session, principal):
        window = await projects.list_projects(session, principal, PageRequest(limit=MAX_LIMIT))
        return {project.key: project.name for project in window.rows}


async def team(asker: Asker, key: str | None) -> Team:
    """The person speaking by name, and the members of a project of theirs."""
    async with asker.acting() as (session, principal):
        me = await session.get(Person, asker.person_id)
        name = cut(me.name, NAME) if me else ""
        if key is None:
            return Team(name, None, (), 0)
        project = await projects.resolve_reachable(session, key, principal)
        found = await session.scalars(
            select(Person.name)
            .join(ProjectMember, ProjectMember.person_id == Person.id)
            .where(ProjectMember.project_id == project.id)
            .order_by(Person.name)
        )
        members = list(found)
        return Team(
            name,
            cut(project.name, NAME),
            tuple(cut(member, NAME) for member in members[:MEMBERS]),
            max(len(members) - MEMBERS, 0),
        )


async def board(asker: Asker, key: str) -> BoardFact:
    """A project's board, its goals, and the agents on its cards."""
    async with asker.acting() as (session, principal):
        project = await projects.resolve_reachable(session, key, principal)
        stacks = await tasks.board_pages(session, project, limit=MAX_LIMIT)
        order = [stack.column for stack in stacks]
        found = [task for stack in stacks for task in stack.window.rows]
        window = await goals.page_for_project(session, project, PageRequest(limit=MAX_LIMIT))
        tally = await goals.progress(session, project.id, [goal.id for goal in window.rows])
        return BoardFact(
            key=project.key,
            name=project.name,
            today=reports.today_in(asker.zone),
            columns=tuple((stack.column.name, stack.total) for stack in stacks),
            cards=tuple(await _cards(session, found, order, asker.zone)),
            goals=tuple(
                GoalFact(
                    reference=goal.reference,
                    name=goal.name,
                    status=goal.status.value,
                    owner=goal.owner.name,
                    target=goal.target_date,
                    total=tally[goal.id].total,
                    done=tally[goal.id].done,
                    cancelled=tally[goal.id].cancelled,
                    open=tally[goal.id].open,
                    blocked=tally[goal.id].blocked,
                    on_hold=tally[goal.id].on_hold,
                )
                for goal in window.rows
            ),
            whole=all(stack.window.next is None for stack in stacks),
            on_the_page=all(stack.total <= ON_THE_PAGE for stack in stacks),
            more_goals=window.next is not None,
        )


async def _cards(
    session: AsyncSession, found: Sequence[Task], order: list[BoardColumn], zone: ZoneInfo
) -> list[CardFact]:
    stalls = await tasks.stalls(session, list(found))
    sessions = await agent_sessions.for_tasks(session, [task.id for task in found])
    prompts = await agent_prompts.shown_for(
        session, [row for rows in sessions.values() for row in rows]
    )
    last = order[-1].id if order else None

    def agent(task: Task) -> AgentFact | None:
        shown = agent_sessions.presence(sessions.get(task.id, []), prompts)
        if shown is None or shown.state == "done":
            return None
        asking = shown.prompt if shown.prompt and shown.prompt.status == "open" else None
        return AgentFact(
            state=shown.state,
            waiting_for=cut(asking.text, SHORT) if asking else None,
            is_permission=asking is not None and asking.kind is AgentPromptKind.PERMISSION,
        )

    facts = []
    for task in found:
        stall = stalls.get(task.id)
        off_board = task.finished_at is not None
        facts.append(
            CardFact(
                reference=task.reference,
                title=cut(task.title, SHORT),
                column=task.column.name if task.column else _off_board(task),
                status=task.status,
                finished=task.column_id == last if task.column_id is not None else off_board,
                assignee=task.assignee.name,
                assignee_id=task.assignee_id,
                due=tasks.board_dates(task, order).next_due,
                goal=task.goal.name if task.goal else None,
                priority=task.priority.value,
                type=task.type.value,
                stalled_because=cut(stall.reason, SHORT) if stall else None,
                stalled_since=stall.since.astimezone(zone).date() if stall else None,
                waiting_on=tuple(person.name for person in task.waiting_on),
                agent=agent(task),
                board=str(task.template_id) if task.template_id else GENERAL,
                board_name=cut(task.template.name, SHORT) if task.template else "General",
            )
        )
    return facts


def _off_board(task: Task) -> str:
    return "a sub-task, which is in no column" if task.parent_id else "cold storage"


async def card(asker: Asker, reference: str) -> CardDetail:
    """One card in full, wherever among the person's projects it is.

    Raises:
        NotFoundError: if there is none, or it is out of their reach.
    """
    async with asker.acting() as (session, principal):
        task = await tasks.resolve_reachable(session, principal, reference)
        order = await columns.list_for_project(session, task.project)
        boxes = await tasks.checklist(session, task)
        # One dropped is not one done, nor one still to do.
        subs = [
            sub
            for sub in await tasks.subtasks(session, task)
            if sub.status is not TaskStatus.CANCELLED
        ]
        timeline = await tasks.comment_page(session, task, PageRequest(limit=COMMENTS))
        return CardDetail(
            card=(await _cards(session, [task], order, asker.zone))[0],
            today=reports.today_in(asker.zone),
            description=cut(task.description, LONG),
            checklist=tuple(
                PartFact(str(box.id), cut(box.title, SHORT), box.state.value)
                for box in boxes[:PARTS]
            ),
            checklist_done=sum(box.state is ChecklistState.DONE for box in boxes),
            checklist_total=len(boxes),
            subtasks=tuple(
                PartFact(
                    sub.reference,
                    cut(sub.title, SHORT),
                    "done" if sub.finished_at else sub.status.value,
                )
                for sub in subs[:PARTS]
            ),
            subtasks_done=sum(sub.finished_at is not None for sub in subs),
            subtasks_total=len(subs),
            comments=tuple(
                CommentFact(
                    author=entry.author.name if entry.author else "An agent",
                    day=entry.created_at.astimezone(asker.zone).date(),
                    text=cut(entry.body, SHORT),
                )
                for entry in timeline.rows
                if entry.kind is CommentKind.COMMENT and entry.body
            ),
            pull_requests=tuple(
                (number.group(), ref["state"])
                for ref in task.pr_refs[:PARTS]
                if (number := _LAST_NUMBER.search(ref["url"])) is not None
            ),
        )


async def agent_work(asker: Asker, reference: str) -> AgentWork:
    """What team agents have done on a card, and where its workflow is.

    Raises:
        NotFoundError: if there is no such card, or it is out of their reach.
    """
    async with asker.acting() as (session, principal):
        task = await tasks.resolve_reachable(session, principal, reference)
        flows = await agent_flows.list_flows(session, task, PageRequest(limit=1))
        runs = await team_agents.list_runs(session, task, PageRequest(limit=RUNS))
        flow = flows.rows[0] if flows.rows else None
        newest = next((run for run in runs.rows if run.handover), None)
        return AgentWork(
            reference=task.reference,
            title=cut(task.title, SHORT),
            flow=FlowFact(
                name=flow.name,
                state=flow.state.value,
                order=lineup_words.order(flow.steps),
                working=tuple(lineup_words.named(flow.steps, StepState.RUNNING)),
                failed=tuple(lineup_words.named(flow.steps, StepState.FAILED)),
                checks=tuple(
                    (
                        tuple(s["name"] for s in lineup_words.looked_at(flow.steps, check)),
                        tuple(lineup_words.approved_next(flow.steps, check)),
                    )
                    for check in lineup_words.waiting(flow.steps)
                ),
            )
            if flow
            else None,
            runs=tuple(
                RunFact(
                    agent=run.agent_name,
                    state=run.state.value,
                    # The newest is the one being asked about.
                    handover=cut(run.handover, LONG if run is newest else SHORT)
                    if run.handover
                    else None,
                    error=cut(run.error, SHORT) if run.error else None,
                )
                for run in runs.rows
            ),
            more=runs.next is not None,
        )


async def plan(asker: Asker, key: str) -> DayPlan:
    """What the person has put on today, brought in step with its cards the way
    opening the planner brings it."""
    async with asker.acting() as (session, principal):
        project = await projects.resolve_reachable(session, key, principal)
        day = reports.today_in(asker.zone)
        await today.sync_day(session, project, asker.person_id, day)
        picks = await today.picks_for(session, project, asker.person_id, day)
        free = await today.free_pick(session, project, asker.person_id, day)
        todos = [todo for picked in picks for todo in picked.todos]
        others = list(free.todos) if free else []
        return DayPlan(
            key=project.key,
            today=day,
            picked=tuple(
                PlanCard(
                    reference=picked.task.reference,
                    title=cut(picked.task.title, SHORT),
                    column=picked.task.column.name if picked.task.column else None,
                    to_dos=tuple(
                        cut(todo.text, SHORT)
                        for todo in picked.todos
                        if todo.state is TodoState.OPEN
                    )[:PARTS],
                )
                for picked in picks[:PARTS]
                if picked.task is not None
            ),
            other_to_dos=tuple(
                cut(todo.text, SHORT) for todo in others if todo.state is TodoState.OPEN
            )[:PARTS],
            open_count=sum(todo.state is TodoState.OPEN for todo in todos + others),
            done_count=sum(todo.state is TodoState.DONE for todo in todos + others),
        )


async def report(asker: Asker, key: str, day: date) -> ReportFact:
    async with asker.acting() as (session, principal):
        project = await projects.resolve_reachable(session, key, principal)
        found = await reports.for_day(
            session,
            project,
            day=day,
            zone=asker.zone,
            person_id=asker.person_id,
        )
        return ReportFact(
            key=project.key,
            name=project.name,
            day=day,
            headline=found.headline,
            finished=tuple(found.finished),
            cards=tuple(
                ReportCard(
                    reference=touched.reference,
                    title=cut(touched.title, SHORT),
                    finished=touched.finished,
                    entries=tuple(cut(entry.summary, SHORT) for entry in touched.entries[:3]),
                )
                for touched in found.tasks[:PARTS]
            ),
            card_total=len(found.tasks),
            elsewhere=len(found.elsewhere),
        )


def key_of(reference: str) -> str:
    """The project a card or a goal is on, from its reference."""
    return reference.split("-", 1)[0]

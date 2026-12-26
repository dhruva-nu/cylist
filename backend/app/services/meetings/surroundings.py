"""What a meeting can be talking about: its people, its board and its agents.

For whatever reads the lines. Read afresh for every line, because the board is
what the last line made it. It is no more than the person listening could read on
the board themselves, and no text of a card but its title: a description or a
comment is not needed to know which card somebody means, and what is read here is
sent to a language model.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.core.errors import NotFoundError
from app.models.agent_session import AgentPrompt, AgentPromptKind, AgentPromptStatus
from app.models.meeting import Meeting, MeetingPerson
from app.models.person import Person
from app.models.project import ProjectMember
from app.models.task import Task, TaskStatus, card_loads
from app.services import projects
from app.services.tasks.lookup import LISTED_WITHOUT

MAX_CARDS = 500
"""How many open cards are looked at, most recently touched first. What a model is
shown of them is fewer, and the reader's to choose."""

MAX_AGENT_QUESTIONS = 20


@dataclass(frozen=True)
class Somebody:
    id: UUID
    name: str
    here: bool
    """Whether whoever started the meeting said they are in the room."""


@dataclass(frozen=True)
class OpenCard:
    id: UUID
    reference: str
    number: int
    title: str
    assignee: str
    due_date: date | None
    status: TaskStatus
    pull_requests: frozenset[int]
    """By their numbers, which is how they are spoken of."""


@dataclass(frozen=True)
class AgentWaiting:
    """An agent that has asked a question. Never one that wants a permission: that
    is for one person, on their own machine."""

    prompt_id: UUID
    task_id: UUID
    reference: str
    question: str


@dataclass(frozen=True)
class Surroundings:
    key: str
    """The project's, which is how its cards are named aloud."""
    people: list[Somebody]
    cards: list[OpenCard]
    agents: list[AgentWaiting]


async def look_around(
    session: AsyncSession, principal: Principal, meeting_id: UUID
) -> Surroundings:
    """The board a meeting is about, as it is now.

    Raises:
        NotFoundError: if the meeting has gone, or whoever is listening has been
            taken off its project.
    """
    gone = NotFoundError("No meeting with that id.")
    meeting = await session.get(Meeting, meeting_id)
    if meeting is None:
        raise gone
    await projects.require_reachable(session, meeting.project_id, principal, gone)
    here = set(
        await session.scalars(
            select(MeetingPerson.person_id).where(MeetingPerson.meeting_id == meeting.id)
        )
    )
    people = await session.scalars(
        select(Person)
        .join(ProjectMember, ProjectMember.person_id == Person.id)
        .where(ProjectMember.project_id == meeting.project_id, Person.archived_at.is_(None))
        .order_by(Person.name, Person.id)
    )
    cards = await session.scalars(
        select(Task)
        .options(*card_loads(), *LISTED_WITHOUT)
        .where(
            Task.project_id == meeting.project_id,
            Task.column_id.is_not(None),
            Task.finished_at.is_(None),
            Task.status != TaskStatus.CANCELLED,
        )
        .order_by(Task.updated_at.desc(), Task.id)
        .limit(MAX_CARDS)
    )
    asking = await session.execute(
        select(AgentPrompt, Task)
        .join(Task, Task.id == AgentPrompt.task_id)
        .where(
            Task.project_id == meeting.project_id,
            AgentPrompt.kind == AgentPromptKind.QUESTION,
            AgentPrompt.status == AgentPromptStatus.OPEN,
        )
        .options(*LISTED_WITHOUT)
        .order_by(AgentPrompt.asked_at.desc())
        .limit(MAX_AGENT_QUESTIONS)
    )
    return Surroundings(
        key=meeting.project.key,
        people=[Somebody(one.id, one.name, one.id in here) for one in people],
        cards=[_card(task) for task in cards],
        agents=[
            AgentWaiting(prompt.id, task.id, task.reference, prompt.text)
            for prompt, task in asking.tuples()
        ],
    )


def _card(task: Task) -> OpenCard:
    ends = (str(pr.get("url", "")).rstrip("/").rpartition("/")[2] for pr in task.pr_refs)
    return OpenCard(
        id=task.id,
        reference=task.reference,
        number=task.number or 0,
        title=task.title,
        assignee=task.assignee.name,
        due_date=task.due_date,
        status=task.status,
        pull_requests=frozenset(int(end) for end in ends if end.isdecimal()),
    )

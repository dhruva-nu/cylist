"""What a person asked to have changed, worked out against the real board.

A model says which card, which column and whose, in words it heard. Here those
become one card, one column and one person of theirs, or a question. Nothing is
checked for being allowed and nothing is written: that is
:mod:`app.services.voice.changes`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final
from uuid import UUID

from sqlalchemy import select

from app.models.agent_session import AgentPromptKind
from app.models.board import BoardColumn
from app.models.person import Person
from app.models.project import ProjectMember
from app.models.task import TaskType
from app.services import columns, projects, tasks
from app.services.agent_prompts.reading import options_of
from app.services.meetings.surroundings import Somebody
from app.services.voice import changes
from app.services.voice.changes import AddComment, AnswerAgent, CreateCard, MoveCard
from app.voice.board import hearing
from app.voice.board.desk import Desk, NeedsAskingError
from app.voice.meeting import dates, people

NO_DESCRIPTION: Final = "Created by voice."
"""A card has to say something, and nothing is made up for somebody who said
nothing. It is read back like the rest."""

NOT_BY_VOICE: Final = "I can't give an agent permission by voice. You can do it on the card."

_ME: Final = frozenset({"me", "my", "myself", "mine", "i"})


async def moving(desk: Desk, card: str, to: str) -> MoveCard:
    """The card, and the column or the ending of the last one that was named."""
    about = (await desk.patient.card_meant(card)).card
    async with desk.person.acting() as (session, principal):
        task = await tasks.resolve_reachable(session, principal, about.reference)
        board = await columns.list_for_project(session, task.project)
    column, outcome = _destination(board, to)
    return MoveCard(card=about.reference, column_id=column.id, outcome=outcome)


def _destination(board: Sequence[BoardColumn], to: str) -> tuple[BoardColumn, str | None]:
    # By place on the board, because two columns can share a name.
    found = hearing.titled(to, [(at, column.name) for at, column in enumerate(board)])
    if len(found) == 1:
        return board[found[0]], None
    if not found and board:
        endings = hearing.titled(to, [(ending, ending) for ending in board[-1].outcomes])
        if len(endings) == 1:
            return board[-1], endings[0]
    names = ", ".join(column.name for column in board)
    raise NeedsAskingError(f"I'm not sure which column you mean. The columns are {names}.")


async def commenting(desk: Desk, card: str, text: str) -> AddComment:
    if not text.strip():
        raise NeedsAskingError("What should the comment say?")
    about = (await desk.patient.card_meant(card)).card
    return AddComment(card=about.reference, body=text)


async def creating(
    desk: Desk,
    *,
    title: str,
    description: str | None,
    kind: TaskType,
    owner: str | None,
    due: str | None,
    project: str | None,
) -> CreateCard:
    if not title.strip():
        raise NeedsAskingError("What should the card be called?")
    key = await desk.patient.project(project)
    day = None
    if due and due.strip():
        day = dates.resolve(due, desk.today)
        if day is None:
            raise NeedsAskingError("Which day is it due?")
    async with desk.person.acting() as (session, principal):
        on = await projects.resolve_reachable(session, key, principal)
        rows = await session.execute(
            select(Person.id, Person.name)
            .join(ProjectMember, ProjectMember.person_id == Person.id)
            .where(ProjectMember.project_id == on.id)
        )
        members = [Somebody(person_id, name, here=False) for person_id, name in rows]
    return CreateCard(
        project_id=on.id,
        title=title.strip(),
        description=(description or "").strip() or NO_DESCRIPTION,
        type=kind,
        assignee_id=_owner(owner, members) or desk.person.person_id,
        due_date=day,
    )


def _owner(who: str | None, members: Sequence[Somebody]) -> UUID | None:
    if who is None or not who.strip() or hearing.compact(who) in _ME:
        return None
    found = people.meant(who, members, [who])
    if found is None:
        raise NeedsAskingError("I'm not sure who on this project you mean. Who is it for?")
    return found.id


async def answering(desk: Desk, card: str, answer: str) -> AnswerAgent:
    if not answer.strip():
        raise NeedsAskingError("What should I tell the agent?")
    about = (await desk.patient.card_meant(card)).card
    async with desk.person.acting() as (session, principal):
        waiting = await changes.open_prompts(session, principal, about.reference)
        questions = [prompt for prompt in waiting if prompt.kind is AgentPromptKind.QUESTION]
        if not questions:
            raise NeedsAskingError(
                NOT_BY_VOICE
                if waiting
                else f"No agent is asking anything on “{about.title}”, {about.reference}."
            )
        if len(questions) > 1:
            raise NeedsAskingError("More than one agent is asking there. Answer them on the card.")
        [prompt] = questions
        offered = [(option.key, option.label) for option in options_of(prompt)]
        prompt_id = prompt.id
    # One of its own options, if that is what was said: it may be waiting for
    # exactly those words.
    said = hearing.compact(answer)
    chosen = [key for key, label in offered if said and hearing.compact(label) == said]
    if len(chosen) == 1:
        return AnswerAgent(card=about.reference, prompt_id=prompt_id, key=chosen[0])
    return AnswerAgent(card=about.reference, prompt_id=prompt_id, text=answer.strip())

"""What a person asked to have changed, worked out against the real board.

A model says which card, which column and whose, in words it heard. Here those
become one card, one column and one person of theirs, or a question. Nothing is
checked for being allowed and nothing is written: that is
:mod:`app.services.voice.changes`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_session import AgentPromptKind
from app.models.board import BoardColumn
from app.models.person import Person
from app.models.project import ProjectMember
from app.models.task import TaskType
from app.models.team_agent import TeamAgent
from app.services import agent_flows, columns, mentions, projects, tasks
from app.services.agent_prompts.reading import options_of
from app.services.paging import MAX_LIMIT, PageRequest
from app.services.voice import changes
from app.services.voice.changes import (
    AddComment,
    AnswerAgent,
    ApproveStep,
    CreateCard,
    MoveCard,
    RunAgent,
    RunWorkflow,
    UnblockCard,
)
from app.voice.board import hearing
from app.voice.board.answers import quoted
from app.voice.board.desk import Desk, NeedsAskingError
from app.voice.meeting import dates

NO_DESCRIPTION: Final = "Created by voice."
"""A card has to say something, and nothing is made up for somebody who said
nothing. It is read back like the rest."""

NOT_BY_VOICE: Final = "I can't give an agent permission by voice. You can do it on the card."

NO_DESCRIPTION_HEARD: Final = "What should the description say? Or say there isn't one."

LISTED: Final = 8
"""How many people are named back when it is not clear who was meant."""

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


async def unblocking(desk: Desk, card: str) -> UnblockCard:
    about = (await desk.patient.card_meant(card)).card
    return UnblockCard(card=about.reference)


async def commenting(desk: Desk, card: str, text: str, tag: Sequence[str] = ()) -> AddComment:
    if not text.strip():
        raise NeedsAskingError("What should the comment say?")
    about = (await desk.patient.card_meant(card)).card
    if tag:
        async with desk.person.acting() as (session, principal):
            task = await tasks.resolve_reachable(session, principal, about.reference)
            members = await _members(session, task.project_id)
        text = _tagging(text, tag, members, desk.person.person_id)
    return AddComment(card=about.reference, body=text)


async def _members(session: AsyncSession, project_id: UUID) -> list[Person]:
    found = await session.scalars(
        select(Person)
        .join(ProjectMember, ProjectMember.person_id == Person.id)
        .where(ProjectMember.project_id == project_id)
        .order_by(Person.name)
    )
    return list(found)


def _member(who: str, members: Sequence[Person], me: UUID, asking: str) -> Person:
    """The one member somebody named, which may be themselves."""
    if hearing.compact(who) in _ME:
        found = [person for person in members if person.id == me]
    else:
        found = hearing.titled(who, [(person, person.name) for person in members])
    if len(found) == 1:
        return found[0]
    # Those it could be, if it could be several; everybody, if it is none.
    could_be = found or members
    names = ", ".join(person.name for person in could_be[:LISTED])
    more = " and others" if len(could_be) > LISTED else ""
    which = "It could be" if found else "The people on it are"
    raise NeedsAskingError(
        f"I'm not sure who on this project you mean. {which} {names}{more}. {asking}"
    )


def _tagging(text: str, tag: Sequence[str], members: Sequence[Person], me: UUID) -> str:
    """The text with ``@Name`` in front for each person it does not tag already."""
    already = {person.id for person in mentions.tagged_in(text, members)}
    named = {
        person.id: person
        for who in tag
        if who.strip()
        for person in [_member(who, members, me, "Who should I tag?")]
    }
    tags = " ".join(f"@{person.name}" for key, person in named.items() if key not in already)
    return f"{tags} {text.strip()}" if tags else text


async def creating(
    desk: Desk,
    *,
    title: str,
    description: str | None,
    kind: TaskType,
    owner: str | None,
    due: str | None,
    project: str | None,
    no_description: bool = False,
    comment: str | None = None,
    tag: Sequence[str] = (),
) -> CreateCard:
    if not title.strip():
        raise NeedsAskingError("What should the card be called?")
    description = (description or "").strip()
    if not description and not no_description:
        raise NeedsAskingError(NO_DESCRIPTION_HEARD)
    comment = (comment or "").strip()
    if tag and not comment:
        raise NeedsAskingError("What should the comment say?")
    key = await desk.patient.project(project)
    day = None
    if due and due.strip():
        day = dates.resolve(due, desk.today)
        if day is None:
            raise NeedsAskingError("Which day is it due?")
    async with desk.person.acting() as (session, principal):
        on = await projects.resolve_reachable(session, key, principal)
        members = await _members(session, on.id)
    me = desk.person.person_id
    assignee = me
    if owner and owner.strip() and hearing.compact(owner) not in _ME:
        assignee = _member(owner, members, me, "Who is it for?").id
    if tag:
        comment = _tagging(comment, tag, members, me)
    return CreateCard(
        project_id=on.id,
        title=title.strip(),
        description=description or NO_DESCRIPTION,
        type=kind,
        assignee_id=assignee,
        due_date=day,
        comment=comment or None,
    )


async def running(desk: Desk, card: str, agent: str) -> RunAgent:
    """The card, and the one of its project's team agents that was named."""
    about = (await desk.patient.card_meant(card)).card
    async with desk.person.acting() as (session, principal):
        task = await tasks.resolve_reachable(session, principal, about.reference)
        rows = await session.execute(
            select(TeamAgent.id, TeamAgent.name).where(TeamAgent.project_id == task.project_id)
        )
        found = dict(rows.tuples().all())
    return RunAgent(card=about.reference, agent_id=_named(agent, found, "agent"))


async def starting(desk: Desk, card: str, workflow: str | None) -> RunWorkflow:
    """The card, and the workflow named: with none named, the only one there is."""
    about = (await desk.patient.card_meant(card)).card
    async with desk.person.acting() as (session, principal):
        task = await tasks.resolve_reachable(session, principal, about.reference)
        page = await agent_flows.list_workflows(session, task.project, PageRequest(limit=MAX_LIMIT))
        found = {each.id: each.name for each in page.rows}
    if len(found) == 1 and not (workflow or "").strip():
        return RunWorkflow(card=about.reference, workflow_id=next(iter(found)))
    return RunWorkflow(card=about.reference, workflow_id=_named(workflow or "", found, "workflow"))


def _named(said: str, found: Mapping[UUID, str], what: str) -> UUID:
    if not found:
        raise NeedsAskingError(
            f"This project has no {what}s yet. They are made on its Agents page."
        )
    fits = hearing.titled(said, list(found.items())) if said.strip() else []
    if len(fits) == 1:
        return fits[0]
    names = [quoted(found[each]) for each in fits or sorted(found, key=lambda id_: found[id_])]
    more = " and others" if len(names) > LISTED else ""
    raise NeedsAskingError(f"Which {what} do you mean? There is {', '.join(names[:LISTED])}{more}.")


async def approving(desk: Desk, card: str, note: str | None) -> ApproveStep:
    about = (await desk.patient.card_meant(card)).card
    return ApproveStep(card=about.reference, note=(note or "").strip() or None)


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

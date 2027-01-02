"""What Cylist would not do without asking, and what it does with the answer.

The first answer wins. Whoever is second is told who was first and what they said,
and nothing is done twice.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import ConfigDict, TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.permissions import Permission
from app.auth.principal import Principal
from app.core.clock import now
from app.core.errors import (
    ConflictError,
    NotFoundError,
    Reason,
    UnprocessableRequestError,
)
from app.models.agent_session import AgentPrompt, AgentPromptKind, AgentPromptStatus
from app.models.meeting import (
    Meeting,
    MeetingChange,
    MeetingLine,
    MeetingQuestion,
    QuestionKind,
    QuestionStatus,
)
from app.models.task import Task, card_loads
from app.services import agent_prompts, permissions, projects
from app.services.commands.agent_sessions import AgentPromptAnswer
from app.services.commands.meetings import (
    AgentQuestion,
    AnswerChoice,
    CardQuestion,
    MeetingAnswer,
    OwnerQuestion,
    Question,
)
from app.services.meetings import changes, lines, meetings, parts, writing
from app.services.meetings.changes import Origin
from app.services.meetings.parts import CardMade
from app.services.paging import PageRequest, keyset
from app.services.readmodels.meetings import (
    MeetingCardRead,
    MeetingPersonRead,
    MeetingQuestionRead,
)

SENT = "Sent"
"""What an answer sent to an agent is recorded as: the words are on the card."""

_asked: TypeAdapter[Question] = TypeAdapter(Question, config=ConfigDict(hide_input_in_errors=True))

_TAKES = {
    QuestionKind.OWNER: AnswerChoice.PERSON,
    QuestionKind.CARD: AnswerChoice.CARD,
    QuestionKind.AGENT: AnswerChoice.SEND,
}
"""The one choice each kind takes, beside leaving it out."""


def asked_in(kept: dict[str, Any]) -> Question:
    """What a question asks, from how it is kept."""
    return _asked.validate_python(kept)


async def reachable(
    session: AsyncSession, principal: Principal, question_id: UUID
) -> MeetingQuestion:
    """A question by id, if the caller may see the project its meeting is on.

    Raises:
        NotFoundError: if there is none, or it is out of reach.
    """
    refusal = NotFoundError("No meeting question with that id.")
    question = await session.get(MeetingQuestion, question_id)
    if question is None:
        raise refusal
    project_id = await session.scalar(
        select(Meeting.project_id).where(Meeting.id == question.meeting_id)
    )
    if project_id is None:
        raise refusal
    await projects.require_reachable(session, project_id, principal, refusal)
    return question


# --- Asking --------------------------------------------------------------------


async def ask(
    session: AsyncSession, meeting: Meeting, asked: Question, origin: Origin
) -> MeetingQuestion | None:
    """Put a question on the meeting, which is held. Writes nothing to the board.

    ``None`` if there is nothing left to ask: none of the cards is on the project,
    or the agent is not waiting on a question any more. A permission an agent wants
    is never asked about here. It is for one person, on their own machine.
    """
    if isinstance(asked, CardQuestion):
        on_project = await _cards(session, meeting, asked.candidates)
        if not on_project:
            return None
        asked = asked.model_copy(update={"candidates": [task.id for task in on_project]})
    if isinstance(asked, AgentQuestion) and not await _is_waiting(session, meeting, asked):
        return None

    start, end = origin.quote
    question = MeetingQuestion(
        meeting_id=meeting.id,
        line_id=origin.line_id,
        revision=origin.revision,
        ordinal=origin.ordinal,
        heard_ms=origin.heard_ms,
        quote_start=start,
        quote_end=end,
        kind=_kind(asked),
        status=QuestionStatus.OPEN,
        asks=asked.asked(),
    )
    session.add(question)
    await session.flush()
    meetings.announce(session, meeting)
    return question


def _kind(asked: Question) -> QuestionKind:
    match asked:
        case OwnerQuestion():
            return QuestionKind.OWNER
        case CardQuestion():
            return QuestionKind.CARD
        case AgentQuestion():
            return QuestionKind.AGENT


async def _is_waiting(session: AsyncSession, meeting: Meeting, asked: AgentQuestion) -> bool:
    found = await session.scalar(
        select(AgentPrompt.id)
        .join(Task, Task.id == AgentPrompt.task_id)
        .where(
            AgentPrompt.id == asked.prompt_id,
            AgentPrompt.task_id == asked.task_id,
            AgentPrompt.kind == AgentPromptKind.QUESTION,
            AgentPrompt.status == AgentPromptStatus.OPEN,
            Task.project_id == meeting.project_id,
        )
    )
    return found is not None


# --- Answering -----------------------------------------------------------------


async def answer(
    session: AsyncSession, principal: Principal, question: MeetingQuestion, given: MeetingAnswer
) -> MeetingQuestionRead:
    """Do what was asked about, as whoever answers, or leave it out.

    The meeting is held throughout, so two answers take turns and the second finds
    the first. If doing it is refused, the refusal goes to whoever pressed, and the
    question is still open.

    Raises:
        ForbiddenError: if the caller could not do it by hand.
        UnprocessableRequestError: if that is not an answer to this question.
        ConflictError: if it is already answered, or the agent has stopped waiting.
    """
    takes = _TAKES[question.kind]
    if given.choice not in (takes, AnswerChoice.LEAVE_OUT):
        raise UnprocessableRequestError(
            f"Answer this question with `{takes.value}` or `{AnswerChoice.LEAVE_OUT.value}`.",
            details={"kind": question.kind.value},
        )
    meeting = await meetings.lock(
        session, question.meeting_id, adding_card=given.choice is AnswerChoice.PERSON
    )
    question = await _read_again(session, question.id)
    if question.status is not QuestionStatus.OPEN:
        raise _already_answered(question)

    asked = asked_in(question.asks)
    await _allow(session, principal, meeting, asked)
    if given.choice is AnswerChoice.LEAVE_OUT:
        question.status, question.answer = QuestionStatus.LEFT_OUT, None
    else:
        question.answer = await _do(session, principal, meeting, question, asked, given)
        question.status = QuestionStatus.ANSWERED
    question.answered_by_id = principal.person_id
    question.answered_at = now()
    await session.flush()
    meetings.announce(session, meeting)
    return await _read_one(session, meeting, question)


async def _do(
    session: AsyncSession,
    principal: Principal,
    meeting: Meeting,
    question: MeetingQuestion,
    asked: Question,
    given: MeetingAnswer,
) -> str:
    """Do it, and return what was picked in words."""
    origin = Origin(
        heard_ms=question.heard_ms,
        line_id=question.line_id,
        question_id=question.id,
        quote=(question.quote_start, question.quote_end),
    )
    match asked:
        case OwnerQuestion():
            assert given.person_id is not None  # MeetingAnswer says so
            [person] = await projects.require_members(
                session, meeting.project_id, [given.person_id]
            )
            await changes.apply_new_card(
                session,
                principal,
                meeting,
                title=asked.title,
                description=asked.description,
                assignee_id=person.id,
                due_date=asked.due_date,
                origin=origin,
            )
            return person.name
        case CardQuestion():
            assert given.task_id is not None  # MeetingAnswer says so
            if given.task_id not in asked.candidates:
                raise UnprocessableRequestError(
                    "That card is not one of the choices.",
                    details={"task_id": str(given.task_id)},
                )
            task = await writing.lock_card(session, meeting, given.task_id)
            await changes.apply(session, principal, meeting, task.id, asked.parts, origin)
            return task.reference
        case AgentQuestion():
            task = await writing.lock_card(session, meeting, asked.task_id)
            await agent_prompts.answer(
                session,
                principal.by_way_of(meetings.provenance(meeting)),
                task,
                asked.prompt_id,
                AgentPromptAnswer(text=asked.text),
            )
            return SENT


async def picked_card(
    session: AsyncSession, meeting: Meeting, question: MeetingQuestion
) -> UUID | None:
    """The card a question was answered with. ``None`` if it was with none of them,
    or the card has gone."""
    if question.answer is None:
        return None
    cards = await _cards(session, meeting, _about(asked_in(question.asks)))
    return next((task.id for task in cards if task.reference == question.answer), None)


# --- Settled by what was said later --------------------------------------------


async def find(
    session: AsyncSession, meeting: Meeting, question_id: UUID
) -> MeetingQuestion | None:
    """A question of this meeting, which is held. One of another meeting is not
    there as far as anything said in this one goes."""
    question = await session.get(MeetingQuestion, question_id)
    return question if question is not None and question.meeting_id == meeting.id else None


async def settle(
    session: AsyncSession,
    question: MeetingQuestion,
    line: MeetingLine,
    by: MeetingChange | MeetingQuestion | None,
    *,
    answer: str | None = None,
) -> None:
    """Close an open question with what a later line did about it.

    ``by`` is ``None`` if there was nothing to do, the card saying so already.
    Nobody is recorded as answering. An agent waiting on this one is told nothing:
    only somebody pressing Send does that.

    It stays closed if the change is undone, as it does when the change came of an
    answer. The change can be put back, and a question open beside it would be one
    press from doing the same thing twice.
    """
    question.status = QuestionStatus.SETTLED
    question.answer = settling_answer(by) or answer
    question.answered_at = now()
    question.settled_line_id = line.id
    if isinstance(by, MeetingChange):
        by.question_id = question.id
    elif by is not None:
        by.replaces_id = question.id
    await session.flush()


def settling_answer(by: MeetingChange | MeetingQuestion | None) -> str | None:
    """What settled a question, in the words of an answer to one."""
    if not isinstance(by, MeetingChange):
        return None
    if not by.is_new_card:
        return by.task_reference
    return next(
        (part.assignee.name for part in parts.load(by.parts) if isinstance(part, CardMade)), None
    )


def reopen(question: MeetingQuestion) -> None:
    """Ask it again: what settled it was not what was said after all."""
    question.status = QuestionStatus.OPEN
    question.answer = None
    question.answered_by_id = None
    question.answered_at = None
    question.settled_line_id = None


async def _allow(
    session: AsyncSession, principal: Principal, meeting: Meeting, asked: Question
) -> None:
    """Whether the caller could do this by hand, which is asked of "Not a task" too:
    turning work away from the board is as much a decision about it as adding it."""
    if isinstance(asked, CardQuestion):
        plan = await writing.planned(session, meeting, asked.parts)
        await writing.allow(session, principal, meeting.project, plan)
    else:
        await permissions.enforce(session, meeting.project, principal, Permission.TASKS)


async def ask_again(
    session: AsyncSession, principal: Principal, question: MeetingQuestion
) -> MeetingQuestionRead:
    """Open a question that was left out.

    Raises:
        ForbiddenError: if the caller could not do what it asks by hand.
        ConflictError: if it was answered or settled, and not left out.
    """
    meeting = await meetings.lock(session, question.meeting_id)
    question = await _read_again(session, question.id)
    if question.status in (QuestionStatus.ANSWERED, QuestionStatus.SETTLED):
        raise _already_answered(question)
    if question.status is QuestionStatus.LEFT_OUT:
        await _allow(session, principal, meeting, asked_in(question.asks))
        reopen(question)
        await session.flush()
        meetings.announce(session, meeting)
    return await _read_one(session, meeting, question)


async def _read_again(session: AsyncSession, question_id: UUID) -> MeetingQuestion:
    question = await session.get(MeetingQuestion, question_id, populate_existing=True)
    if question is None:
        # The line went on, and the longer version does not ask this.
        raise NotFoundError("No meeting question with that id.")
    return question


def _already_answered(question: MeetingQuestion) -> ConflictError:
    who = question.answered_by.name if question.answered_by else "somebody"
    if question.status is QuestionStatus.LEFT_OUT:
        said = f"Already left out by {who}."
    else:
        how = (
            "settled by what was said later"
            if question.status is QuestionStatus.SETTLED
            else f"answered by {who}"
        )
        said = f"Already {how}: {question.answer}." if question.answer else f"Already {how}."
    return ConflictError(
        said,
        details={"question_id": str(question.id), "status": question.status.value},
        log_message=f"Meeting question {question.id} has already been answered.",
        reason=Reason.QUESTION_ANSWERED,
    )


# --- Reading -------------------------------------------------------------------


async def page(
    session: AsyncSession, meeting: Meeting, request: PageRequest
) -> tuple[list[MeetingQuestionRead], UUID | None]:
    """A page of a meeting's questions, in the order the words behind them were heard."""
    window = await keyset(
        session,
        select(MeetingQuestion).where(MeetingQuestion.meeting_id == meeting.id),
        keys=(MeetingQuestion.heard_ms, MeetingQuestion.id),
        page=request,
    )
    return await read_all(session, meeting, window.rows), window.next


async def _read_one(
    session: AsyncSession, meeting: Meeting, question: MeetingQuestion
) -> MeetingQuestionRead:
    await session.refresh(question, ["answered_by"])
    return (await read_all(session, meeting, [question]))[0]


async def read_all(
    session: AsyncSession, meeting: Meeting, found: list[MeetingQuestion]
) -> list[MeetingQuestionRead]:
    """Questions of one meeting, as a reader is shown them."""
    quoted = await lines.quotes(session, found)
    asked = {question.id: asked_in(question.asks) for question in found}
    cards = {
        task.id: task
        for task in await _cards(
            session, meeting, [card for question in asked.values() for card in _about(question)]
        )
    }
    rows = await session.execute(
        select(MeetingChange.question_id, MeetingChange.id).where(
            MeetingChange.question_id.in_(asked)
        )
    )
    came_of = dict(rows.tuples().all())
    later = await session.execute(
        select(MeetingQuestion.replaces_id, MeetingQuestion.id).where(
            MeetingQuestion.replaces_id.in_(asked)
        )
    )
    instead = dict(later.tuples().all())
    people = [MeetingPersonRead.model_validate(person) for person in meeting.people]
    named = await writing.people_in(
        session,
        [part for asks in asked.values() if isinstance(asks, CardQuestion) for part in asks.parts],
    )
    reads = []
    for question in found:
        asks = asked[question.id]
        plan = writing.plan(meeting, asks.parts, named) if isinstance(asks, CardQuestion) else []
        reads.append(
            MeetingQuestionRead(
                id=question.id,
                meeting_id=question.meeting_id,
                line_id=question.line_id,
                heard_ms=question.heard_ms,
                quote=quoted[question.id],
                kind=question.kind,
                status=question.status,
                text=_words(
                    asks, [cards[card].reference for card in _about(asks) if card in cards]
                ),
                title=asks.title if isinstance(asks, OwnerQuestion) else None,
                due_date=asks.due_date if isinstance(asks, OwnerQuestion) else None,
                people=people if isinstance(asks, OwnerQuestion) else [],
                cards=[
                    MeetingCardRead.model_validate(cards[card])
                    for card in _about(asks)
                    if card in cards
                ],
                parts=parts.read(plan),
                answer=question.answer,
                answered_by=meetings.person_read(question.answered_by),
                answered_at=question.answered_at,
                change_id=came_of.get(question.id),
                replaced_by=instead.get(question.id),
            )
        )
    return reads


def _words(asked: Question, references: list[str]) -> str:
    match asked:
        case OwnerQuestion():
            return f"Nobody took this one. Add '{asked.title}'?"
        case CardQuestion():
            if len(references) == 1:
                return f"Is this about {references[0]}?"
            return "Which card is this about?"
        case AgentQuestion():
            return f"Tell the agent: {asked.text}?"


def _about(asked: Question) -> list[UUID]:
    match asked:
        case OwnerQuestion():
            return []
        case CardQuestion():
            return asked.candidates
        case AgentQuestion():
            return [asked.task_id]


async def _cards(session: AsyncSession, meeting: Meeting, task_ids: list[UUID]) -> list[Task]:
    """These cards, in the order they were named, leaving out any not on the project."""
    if not task_ids:
        return []
    found = {
        task.id: task
        for task in await session.scalars(
            select(Task)
            .options(*card_loads())
            .where(Task.id.in_(task_ids), Task.project_id == meeting.project_id)
        )
    }
    return [found[task_id] for task_id in dict.fromkeys(task_ids) if task_id in found]

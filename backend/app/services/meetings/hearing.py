"""The way in for whatever reads what was said: the meeting brain.

It hands over three things, in this order for each stretch of speech:

1. :func:`record_line`, as soon as there are words;
2. :func:`settle`, with everything those words led to, once they have been read —
   or :func:`mark_not_checked`, if they could not be;
3. nothing else. When the voice session ends, for whatever reason, whoever notices
   calls :func:`app.services.meetings.meetings.voice_ended`.

**All of it is safe to repeat.** The voice service may deliver a stretch of speech
twice, or again with more in it, and a process may die half-way through settling
one. What a line led to is matched against what it has led to already
(:func:`_reconcile`): the same is left alone, something different replaces it, and
what somebody has already undone or answered is theirs and stays as they left it.

**Every write is checked as the person listening, at that moment.** ``acting``
builds them again for each one, so somebody taken off the project while they are
speaking stops being able to write with the words that follow.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Hashable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.core.errors import AppError, ForbiddenError, NotFoundError, Reason
from app.db import Database
from app.models.meeting import (
    ChangeStatus,
    LineState,
    Meeting,
    MeetingChange,
    MeetingLine,
    MeetingQuestion,
    QuestionKind,
    QuestionStatus,
)
from app.services import projects
from app.services.commands.meetings import (
    AgentQuestion,
    CardChange,
    CardQuestion,
    NewCard,
    Outcome,
    OwnerQuestion,
)
from app.services.meetings import changes, lines, meetings, questions, writing
from app.services.meetings.changes import Origin

Acting = Callable[[AsyncSession], Awaitable[Principal]]
"""Builds the person a voice session belongs to, afresh, in the transaction that is
about to act as them. Raises an ``AppError`` once they may not act at all."""


@dataclass(frozen=True)
class Heard:
    """A line as it was written down: what to say it led to, once that is known."""

    line_id: UUID
    revision: int
    checked: bool
    """Whether it has been read already, in which case there is nothing to do."""


async def record_line(
    session: AsyncSession,
    principal: Principal,
    meeting_id: UUID,
    *,
    voice_session_id: UUID,
    turn_key: str,
    text: str,
    heard_at: datetime,
) -> Heard | None:
    """Write down a stretch of speech, replacing a shorter version of the same one.

    Args:
        turn_key: What the voice service calls it, unique within the session. The
            same key again is the same line.
        heard_at: When it began, which the meeting's clock is read at.

    Returns:
        The line, or ``None`` if these words are not the meeting's: they were
        spoken after it stopped listening, or through a session it has let go of.

    Raises:
        NotFoundError: if the meeting has gone, or whoever is listening has been
            taken off its project.
        ForbiddenError: if their session may no longer write.
    """
    meeting = await meetings.lock(session, meeting_id)
    await _fence(session, principal, meeting)
    line = await lines.record(
        session,
        meeting,
        voice_session_id=voice_session_id,
        turn_key=turn_key,
        text=text,
        heard_at=heard_at,
    )
    if line is None:
        return None
    return Heard(line_id=line.id, revision=line.revision, checked=line.state is LineState.CHECKED)


async def mark_not_checked(session: AsyncSession, line_id: UUID, revision: int) -> None:
    """The words could not be read for things to do. They are kept, and say so."""
    await _mark(session, line_id, revision, LineState.NOT_CHECKED)


async def settle(
    database: Database,
    acting: Acting,
    line_id: UUID,
    revision: int,
    outcomes: Sequence[Outcome],
) -> bool:
    """Do and ask everything a line led to, and mark it as read.

    Each outcome is a transaction of its own, so one the server refuses is shown as
    "Not changed", with the reason, and takes nothing else with it.

    Returns:
        False if the line has gone on since, in which case the longer version is
        the one to settle and the rest of this one was not done.

    Raises:
        AppError: if whoever is listening may not act at all any more, or the
            meeting has gone. What was done before that stands.
    """
    async with database.session() as session:
        principal = await acting(session)
        place = await _hold(session, line_id, revision)
        if place is None:
            return False
        await _fence(session, principal, place.meeting)
        if place.line.state is LineState.CHECKED:
            return True
        await _reconcile(session, principal, place, outcomes)

    for ordinal, outcome in enumerate(outcomes):
        try:
            async with database.session() as session:
                if not await _do(session, acting, line_id, revision, ordinal, outcome):
                    return False
        except _OutOfReachError as gone:
            raise gone.refusal from gone
        except AppError as refused:
            async with database.session() as session:
                await _keep_refused(session, line_id, revision, ordinal, outcome, refused)

    async with database.session() as session:
        return await _mark(session, line_id, revision, LineState.CHECKED)


class _OutOfReachError(Exception):
    """Whoever is listening may not act here at all, which is not a thing to show
    beside one outcome and carry on from."""

    def __init__(self, refusal: AppError) -> None:
        super().__init__(refusal.message)
        self.refusal = refusal


async def _do(
    session: AsyncSession,
    acting: Acting,
    line_id: UUID,
    revision: int,
    ordinal: int,
    outcome: Outcome,
) -> bool:
    """Do or ask one thing, unless it has been already. False if the line went on."""
    try:
        # Asked again for each one: a session can end, or a person lose their
        # account, between two things that were said in one breath.
        principal = await acting(session)
        place = await _hold(session, line_id, revision, adding_card=isinstance(outcome, NewCard))
        if place is None:
            return False
        await _fence(session, principal, place.meeting)
    except AppError as refusal:
        raise _OutOfReachError(refusal) from refusal
    if await _is_done(session, place.line, ordinal):
        return True
    meeting = place.meeting
    origin = Origin.of_line(place.line, ordinal, quote=outcome.quote, asks=outcome.asked())
    match outcome:
        case CardChange():
            await changes.apply(session, principal, meeting, outcome.task_id, outcome.parts, origin)
        case NewCard():
            await changes.apply_new_card(
                session,
                principal,
                meeting,
                title=outcome.title,
                description=outcome.description,
                assignee_id=outcome.assignee_id,
                due_date=outcome.due_date,
                origin=origin,
            )
        case OwnerQuestion() | CardQuestion() | AgentQuestion():
            await questions.ask(session, meeting, outcome, origin)
    return True


async def _keep_refused(
    session: AsyncSession,
    line_id: UUID,
    revision: int,
    ordinal: int,
    outcome: Outcome,
    refused: AppError,
) -> None:
    """Show an outcome the server would not have, in a transaction of its own: the
    one that tried has been rolled back, and this must not be."""
    place = await _hold(session, line_id, revision)
    if place is None or await _is_done(session, place.line, ordinal):
        return
    meeting = place.meeting
    origin = Origin.of_line(place.line, ordinal, quote=outcome.quote, asks=outcome.asked())
    match outcome:
        case CardChange():
            task = await writing.find_card(session, meeting, outcome.task_id)
            plan = await writing.planned(session, meeting, outcome.parts)
            await changes.keep_refused(
                session,
                meeting,
                origin,
                list(plan),
                reason=refused.message,
                title=task.title if task else "A card that has gone",
                task=task,
            )
        case NewCard():
            card = await writing.planned_card(
                session,
                meeting,
                title=outcome.title,
                description=outcome.description,
                assignee_id=outcome.assignee_id,
                due_date=outcome.due_date,
            )
            await changes.keep_refused(
                session,
                meeting,
                origin,
                [card],
                reason=refused.message,
                title=outcome.title,
                is_new_card=True,
            )
        case _:  # Asking writes nothing to the board, so nothing about it is refused.
            raise refused


# --- The same words again ------------------------------------------------------


async def _reconcile(
    session: AsyncSession, principal: Principal, place: _Place, outcomes: Sequence[Outcome]
) -> None:
    """Match what a line leads to now against what it has led to already.

    "Rahul will take the load test." and a moment later "Rahul will take the load
    test, Tuesday." are one line, and must leave one card, due on Tuesday. So
    before anything new is done, each thing already there is either

    * kept, because it is the same, or because somebody has undone or answered it
      since, or because it can no longer be taken back. A question that has been
      answered goes on saying what it asked, whatever it stands for now; or
    * brought up to date, if it is a new card whose details are what changed; or
    * taken back, to be done as it is said now — or not at all, if the longer
      version does not say it.

    What is kept is given the place of the outcome it stands for, which is what
    :func:`_do` looks for before doing anything.
    """
    meeting, line = place.meeting, place.line
    already = await _led_to(session, line)
    if not already:
        return
    # Let go of every place first: until then, the one a row is moving to may
    # still be another's.
    for row in already:
        row.ordinal = None
    await session.flush()

    stands_for = await _matched(session, meeting, already, outcomes)
    for row in already:
        ordinal = stands_for.get(row.id)
        outcome = outcomes[ordinal] if ordinal is not None else None
        stays = await _stays(session, principal, meeting, row, outcome)
        if stays and outcome is not None:
            row.revision, row.ordinal = line.revision, ordinal
            row.quote_start, row.quote_end = lines.find(line.text, outcome.quote)
            if isinstance(row, MeetingChange):
                row.asks = outcome.asked()
    await session.flush()
    meetings.announce(session, meeting)


async def _stays(
    session: AsyncSession,
    principal: Principal,
    meeting: Meeting,
    row: MeetingChange | MeetingQuestion,
    outcome: Outcome | None,
) -> bool:
    """Whether what is there already stands for ``outcome``. If not, it is gone."""
    if outcome is not None and row.asks == outcome.asked():
        return True
    if isinstance(row, MeetingQuestion):
        if row.status is not QuestionStatus.OPEN:
            return True
        await session.delete(row)
        return False

    if row.status is ChangeStatus.UNDONE:
        return True
    if row.status is ChangeStatus.APPLIED:
        try:
            if isinstance(outcome, NewCard) and row.is_new_card:
                await changes.amend_card(session, principal, meeting, row, outcome)
                return True
            await changes.retract(session, principal, meeting, row)
        except AppError:
            # Somebody has been there since. It is on the board, so it stays on the
            # list, where whoever is reading can decide what to do about it.
            return True
    await session.delete(row)
    return False


async def _led_to(
    session: AsyncSession, line: MeetingLine
) -> list[MeetingChange | MeetingQuestion]:
    """What a line has led to so far, in the order it was said. Not what came of
    answering its questions: that is whoever answered's, not the line's."""
    found = [
        *await session.scalars(
            select(MeetingChange).where(
                MeetingChange.line_id == line.id, MeetingChange.question_id.is_(None)
            )
        ),
        *await session.scalars(select(MeetingQuestion).where(MeetingQuestion.line_id == line.id)),
    ]
    return sorted(
        found,
        key=lambda row: (row.ordinal is None, row.ordinal or 0, row.id),
    )


async def _matched(
    session: AsyncSession,
    meeting: Meeting,
    already: Sequence[MeetingChange | MeetingQuestion],
    outcomes: Sequence[Outcome],
) -> dict[UUID, int]:
    """Which outcome of the longer version each thing already there stands for.

    The surest matches are made first, each outcome going to one row at most, and
    the first mentioned to the first. A question about which card was meant, once
    somebody has answered it, also stands for the same words said to a card: the
    rest of the sentence often names it. Written again they would be there twice,
    or be there although the answer was none of these.
    """
    left = {ordinal: outcome.asked() for ordinal, outcome in enumerate(outcomes)}
    found: dict[UUID, int] = {}

    def match[Row: MeetingChange | MeetingQuestion](
        rows: Sequence[Row], fits: Callable[[Row, dict[str, Any]], bool]
    ) -> None:
        for row in rows:
            if row.id in found:
                continue
            for ordinal, asked in left.items():
                if fits(row, asked):
                    found[row.id] = ordinal
                    del left[ordinal]
                    break

    which = [
        row for row in already if isinstance(row, MeetingQuestion) and row.kind is QuestionKind.CARD
    ]
    settled = [row for row in which if row.status is not QuestionStatus.OPEN]
    picked = {row.id: await questions.picked_card(session, meeting, row) for row in settled}

    match(already, lambda row, asked: row.asks == asked)
    match(
        settled,
        lambda row, asked: _says_to_a_card(row, asked) and asked["task_id"] == picked[row.id],
    )
    match(
        [row for row in already if row not in which],
        lambda row, asked: _about(row.asks or {}) == _about(asked),
    )
    match(settled, _says_to_a_card)
    match(which, lambda row, asked: _asks_which(asked) and asked["parts"] == row.asks["parts"])
    match(which, lambda _, asked: _asks_which(asked))
    return found


def _says_to_a_card(question: MeetingQuestion, asked: dict[str, Any]) -> bool:
    """Whether this is what a question about which card was meant would have written."""
    return bool(asked["outcome"] == "card_change" and asked["parts"] == question.asks["parts"])


def _asks_which(asked: dict[str, Any]) -> bool:
    return bool(asked["outcome"] == "card_question")


def _about(asked: dict[str, Any]) -> Hashable:
    """What an outcome is about, for matching two readings of the same words.

    A change is about its card, and an answer about its agent's question. A task is
    about nothing that exists yet, so any two may be the same one — whether or not
    anybody had been named for it by then, which is often just what the rest of the
    sentence adds.
    """
    match asked.get("outcome"):
        case "card_change":
            return ("card", asked["task_id"])
        case "agent_question":
            return ("agent", asked["prompt_id"])
        case "card_question":
            return ("which", None)
        case _:
            return ("task", None)


async def _is_done(session: AsyncSession, line: MeetingLine, ordinal: int) -> bool:
    for model in (MeetingChange, MeetingQuestion):
        found = await session.scalar(
            select(model.id).where(
                model.line_id == line.id,
                model.revision == line.revision,
                model.ordinal == ordinal,
            )
        )
        if found is not None:
            return True
    return False


# --- Getting hold of one -------------------------------------------------------


@dataclass(frozen=True)
class _Place:
    """A line and the meeting it is in, which is held."""

    meeting: Meeting
    line: MeetingLine


async def _hold(
    session: AsyncSession, line_id: UUID, revision: int, *, adding_card: bool = False
) -> _Place | None:
    """A line, in its meeting, held. ``None`` if it has gone on since this revision.

    Raises:
        NotFoundError: if it is not there any more: its meeting has been deleted.
    """
    gone = NotFoundError("No meeting line with that id.")
    meeting_id = await session.scalar(
        select(MeetingLine.meeting_id).where(MeetingLine.id == line_id)
    )
    if meeting_id is None:
        raise gone
    meeting = await meetings.lock(session, meeting_id, adding_card=adding_card)
    line = await session.get(MeetingLine, line_id, populate_existing=True)
    if line is None:
        raise gone
    return _Place(meeting=meeting, line=line) if line.revision == revision else None


async def _fence(session: AsyncSession, principal: Principal, meeting: Meeting) -> None:
    """Whether whoever is listening may still act here at all.

    Raises:
        NotFoundError: if they are not on the project any more, as every route of
            the meeting would now tell them.
        ForbiddenError: if their session may not write.
    """
    await projects.require_reachable(
        session, meeting.project_id, principal, NotFoundError("No meeting with that id.")
    )
    if not principal.has(Scope.WRITE):
        raise ForbiddenError("This session may not change anything.", reason=Reason.MISSING_SCOPES)


async def _mark(session: AsyncSession, line_id: UUID, revision: int, state: LineState) -> bool:
    place = await _hold(session, line_id, revision)
    if place is None:
        return False
    if place.line.state is not LineState.CHECKED:
        place.line.state = state
        await session.flush()
        meetings.announce(session, place.meeting)
    return True

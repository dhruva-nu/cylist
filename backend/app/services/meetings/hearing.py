"""The way in for whatever reads what was said: the meeting brain.

It hands over three things, in this order for each stretch of speech:

1. :func:`record_line`, as soon as there are words;
2. :func:`settle`, with everything those words led to, once they have been read —
   or :func:`mark_not_checked`, if they could not be;
3. nothing else. :func:`look_back` is what to read a line beside: a sentence that
   goes on after a breath is a line of its own, so what one line begins another
   often finishes. When the voice session ends, for whatever reason, whoever notices
   calls :func:`app.services.meetings.meetings.voice_ended`.

**All of it is safe to repeat.** The voice service may deliver a stretch of speech
twice, or again with more in it, and a process may die half-way through settling
one. What a line led to is matched against what it has led to already
(:func:`_reconcile`): the same is left alone, something different replaces it, and
what somebody has already undone or answered is theirs and stays as they left it.

**A line can settle what an earlier one asked**, by naming the question it settles
(``Outcome.settles``). The question is closed with the change, in one transaction,
and whoever is first wins: once somebody has answered it, the line does nothing.

**Every write is checked as the person listening, at that moment.** ``acting``
builds them again for each one, so somebody taken off the project while they are
speaking stops being able to write with the words that follow.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Hashable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.core.errors import (
    AppError,
    ForbiddenError,
    NotFoundError,
    Reason,
    UnprocessableRequestError,
)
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
from app.models.voice import VoiceSession
from app.services import projects
from app.services.commands.meetings import (
    AgentQuestion,
    CardChange,
    CardQuestion,
    NewCard,
    Outcome,
    OwnerQuestion,
    Part,
    Question,
)
from app.services.meetings import changes, lines, meetings, questions, writing
from app.services.meetings.changes import Origin
from app.services.readmodels.meetings import (
    MeetingChangeRead,
    MeetingLineRead,
    MeetingQuestionRead,
)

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


MAX_OPEN_QUESTIONS = 20
"""How many open questions a line is read beside. Nobody answers one from an hour
ago in passing, and what a reader is given has to stay small."""


async def give_up_on_abandoned(session: AsyncSession, *, over_before: datetime) -> int:
    """Mark every line still being checked in a voice session that was over by then.

    Whoever reads the lines marks what it does not get to, unless its process died
    with them in its hands. Returns how many.
    """
    left = await session.execute(
        update(MeetingLine)
        .where(
            MeetingLine.state == LineState.CHECKING,
            MeetingLine.voice_session_id.in_(
                select(VoiceSession.id).where(VoiceSession.ended_at < over_before)
            ),
        )
        .values(state=LineState.NOT_CHECKED)
        .returning(MeetingLine.meeting_id)
        .execution_options(synchronize_session=False)
    )
    found = list(left.scalars())
    if found:
        for meeting in await session.scalars(select(Meeting).where(Meeting.id.in_(found))):
            meetings.announce(session, meeting)
    return len(found)


@dataclass(frozen=True)
class Lately:
    """The last of a meeting, for reading what is said next beside it."""

    lines: list[MeetingLineRead]
    """In the order they were heard."""
    changes: list[MeetingChangeRead]
    """What those lines led to, what somebody has undone included."""
    questions: list[MeetingQuestionRead]
    """The newest still open, however long ago they were asked, and whatever became
    of the ones these lines asked or settled."""
    asked: dict[UUID, Question]
    """What each of those questions would do, by its id, for an answer to be made of."""
    voices: dict[UUID, UUID] = field(default_factory=dict)
    """The voice session each line was heard through. Pausing ends one."""


async def look_back(
    session: AsyncSession, principal: Principal, meeting_id: UUID, *, lines: int = 6
) -> Lately:
    """The last few lines of a meeting, what they did, and what is still being asked.

    Holds nothing, so a longer line or an answer may arrive while it is being
    thought about. That is what :func:`settle` checks again.

    Raises:
        NotFoundError: if the meeting has gone, or whoever is listening has been
            taken off its project.
        ForbiddenError: if their session may no longer write.
    """
    meeting = await session.get(Meeting, meeting_id)
    if meeting is None:
        raise NotFoundError("No meeting with that id.")
    await _fence(session, principal, meeting)
    newest = await session.scalars(
        select(MeetingLine)
        .where(MeetingLine.meeting_id == meeting.id)
        .order_by(MeetingLine.position.desc())
        .limit(lines)
    )
    heard = list(newest)[::-1]
    ids = [line.id for line in heard]
    done = await session.scalars(
        select(MeetingChange)
        .where(MeetingChange.line_id.in_(ids))
        .order_by(MeetingChange.heard_ms, MeetingChange.id)
    )
    still_open = (
        select(MeetingQuestion.id)
        .where(
            MeetingQuestion.meeting_id == meeting.id,
            MeetingQuestion.status == QuestionStatus.OPEN,
        )
        .order_by(MeetingQuestion.heard_ms.desc(), MeetingQuestion.id.desc())
        .limit(MAX_OPEN_QUESTIONS)
    )
    asked = await session.scalars(
        select(MeetingQuestion)
        .where(
            MeetingQuestion.meeting_id == meeting.id,
            or_(
                MeetingQuestion.id.in_(still_open.scalar_subquery()),
                MeetingQuestion.line_id.in_(ids),
                MeetingQuestion.settled_line_id.in_(ids),
            ),
        )
        .order_by(MeetingQuestion.heard_ms, MeetingQuestion.id)
    )
    questions_found = list(asked)
    return Lately(
        lines=[MeetingLineRead.model_validate(line) for line in heard],
        changes=await changes.read_all(session, list(done)),
        questions=await questions.read_all(session, meeting, questions_found),
        asked={row.id: questions.asked_in(row.asks) for row in questions_found},
        voices={line.id: line.voice_session_id for line in heard},
    )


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
        outcomes = await _reconcile(session, principal, place, outcomes)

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
    meeting, line = place.meeting, place.line
    settles = None
    if outcome.settles is not None:
        settles = await questions.find(session, meeting, outcome.settles)
        if settles is None and isinstance(outcome, CardChange | NewCard):
            raise UnprocessableRequestError(
                "The question this settles is not in this meeting any more.",
                details={"question_id": str(outcome.settles)},
            )
        if settles is not None and settles.status is not QuestionStatus.OPEN:
            if settles.settled_line_id != line.id:
                # Somebody answered it, or an earlier line settled it: they were first.
                return True
            # By the outcome before this one: "both of them".
            settles = None

    origin = Origin.of_line(line, ordinal, quote=outcome.quote, asks=outcome.asked())
    match outcome:
        case CardChange():
            made = await changes.apply(
                session, principal, meeting, outcome.task_id, outcome.parts, origin
            )
            if settles is not None:
                card = await writing.lock_card(session, meeting, outcome.task_id)
                await questions.settle(session, settles, line, made, answer=card.reference)
        case NewCard():
            card_made = await changes.apply_new_card(
                session,
                principal,
                meeting,
                title=outcome.title,
                description=outcome.description,
                assignee_id=outcome.assignee_id,
                due_date=outcome.due_date,
                origin=origin,
            )
            if settles is not None:
                await questions.settle(session, settles, line, card_made)
        case OwnerQuestion() | CardQuestion() | AgentQuestion():
            asked = await questions.ask(session, meeting, outcome, origin)
            if settles is not None and asked is not None:
                await questions.settle(session, settles, line, asked)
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
) -> list[Outcome]:
    """Match what a line leads to now against what it has led to already.

    "Rahul will take the load test." and a moment later "Rahul will take the load
    test, Tuesday." are one line, and must leave one card, due on Tuesday. So
    before anything new is done, each thing already there is either

    * kept, because it is the same, or because somebody has undone or answered it
      since, or because it can no longer be taken back. A question that has been
      answered goes on saying what it asked, whatever it stands for now; or
    * brought up to date, if it is a new card whose details are what changed; or
    * taken back, to be done as it is said now — or not at all, if the longer
      version does not say it. A question it had settled is then open again.

    What is kept is given the place of the outcome it stands for, which is what
    :func:`_do` looks for before doing anything. Returns the outcomes with what an
    answer has already written left out of them.
    """
    meeting, line = place.meeting, place.line
    already = await _led_to(session, line)
    closed = list(
        await session.scalars(
            select(MeetingQuestion).where(
                MeetingQuestion.settled_line_id == line.id,
                MeetingQuestion.status == QuestionStatus.SETTLED,
            )
        )
    )
    if not already and not closed:
        return list(outcomes)
    # Let go of every place first: until then, the one a row is moving to may
    # still be another's.
    for row in already:
        row.ordinal = None
    await session.flush()

    # A question this line both asked and settled is accounted for by what settled
    # it, and one it is about to settle has to be there for that.
    named = {outcome.settles for outcome in outcomes if outcome.settles is not None}
    rows = [
        row
        for row in already
        if row not in closed
        and not (
            isinstance(row, MeetingQuestion)
            and row.status is QuestionStatus.OPEN
            and row.id in named
        )
    ]
    stands_for, said = await _matched(session, meeting, rows, outcomes)
    kept: list[tuple[MeetingChange | MeetingQuestion, Outcome | None]] = []
    for row in rows:
        ordinal = stands_for.get(row.id)
        outcome = said[ordinal] if ordinal is not None else None
        if not await _stays(session, principal, meeting, row, outcome):
            continue
        kept.append((row, outcome))
        if outcome is not None:
            row.revision, row.ordinal = line.revision, ordinal
            row.quote_start, row.quote_end = lines.find(line.text, outcome.quote)
            if isinstance(row, MeetingChange):
                row.asks = outcome.asked()
    await _settle_again(session, place, kept, closed, named)
    await session.flush()
    meetings.announce(session, meeting)
    return said


async def _settle_again(
    session: AsyncSession,
    place: _Place,
    kept: Sequence[tuple[MeetingChange | MeetingQuestion, Outcome | None]],
    closed: Sequence[MeetingQuestion],
    named: set[UUID],
) -> None:
    """Have each question this line settled follow what is left of what settled it."""
    meeting, line = place.meeting, place.line
    still = {_settled_by(row) for row, _ in kept}
    for question in closed:
        if question.id in still:
            continue
        if question.line_id == line.id and question.id not in named:
            # Asked by this line too, which does not ask it any more.
            await session.delete(question)
        else:
            questions.reopen(question)
    await session.flush()

    for row, outcome in kept:
        tied = _settled_by(row)
        if tied is not None:
            # One it answers to already may have been brought up to date with it.
            for question in closed:
                if question.id == tied:
                    question.answer = questions.settling_answer(row)
        elif (
            outcome is not None
            and outcome.settles is not None
            and row.status in (ChangeStatus.APPLIED, QuestionStatus.OPEN)
        ):
            # What it settles was only noticed with the rest of the sentence. Only by
            # something that stands: a question closed by one that is closed itself, or
            # by a change somebody has undone, would be asked by nobody any more.
            late = await questions.find(session, meeting, outcome.settles)
            if late is not None and late.status is QuestionStatus.OPEN:
                await questions.settle(session, late, line, row)


def _settled_by(row: MeetingChange | MeetingQuestion) -> UUID | None:
    """The question a line's change or question settled."""
    return row.question_id if isinstance(row, MeetingChange) else row.replaces_id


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
    answering its questions, which has no ``asks``: that is whoever answered's, not
    the line's."""
    found = [
        *await session.scalars(
            select(MeetingChange).where(
                MeetingChange.line_id == line.id, MeetingChange.asks.is_not(None)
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
) -> tuple[dict[UUID, int], list[Outcome]]:
    """Which outcome of the longer version each thing already there stands for.

    The surest matches are made first, each outcome going to one row at most, and
    the first mentioned to the first.

    A question about which card was meant, once somebody has answered it, also
    stands for the same words said to a card: the rest of the sentence often names
    it. Written again they would be there twice, or be there although the answer was
    none of these. Where the rest of the sentence says something more about the card
    as well, only the parts the answer wrote are left out, so the outcomes are
    returned too. Parts are compared as they are: a comment that has been reworded
    cannot be told from a new one, and is written.
    """
    said = list(outcomes)
    left = set(range(len(said)))
    found: dict[UUID, int] = {}
    spent: set[UUID] = set()

    def match[Row: MeetingChange | MeetingQuestion](
        rows: Sequence[Row], fits: Callable[[Row, dict[str, Any]], bool]
    ) -> None:
        for row in rows:
            if row.id in found or row.id in spent:
                continue
            for ordinal in sorted(left):
                if fits(row, said[ordinal].asked()):
                    found[row.id] = ordinal
                    left.remove(ordinal)
                    break

    def leave_out(rows: Sequence[MeetingQuestion], *, picked: dict[UUID, UUID] | None) -> None:
        """Take what these questions were about out of what is said to a card: the
        card that was picked, or without ``picked`` whichever has all of it."""
        for row in rows:
            if row.id in found or row.id in spent:
                continue
            for ordinal in sorted(left):
                outcome = said[ordinal]
                if not isinstance(outcome, CardChange):
                    continue
                if picked is not None and picked.get(row.id) != outcome.task_id:
                    continue
                rest = _without(outcome.parts, row.asks["parts"])
                written = len(outcome.parts) - len(rest)
                if written == 0 or (picked is None and written < len(row.asks["parts"])):
                    continue
                if rest:
                    said[ordinal] = outcome.model_copy(update={"parts": rest})
                    spent.add(row.id)
                else:
                    found[row.id] = ordinal
                    left.remove(ordinal)
                break

    which = [
        row for row in already if isinstance(row, MeetingQuestion) and row.kind is QuestionKind.CARD
    ]
    settled = [row for row in which if row.status is not QuestionStatus.OPEN]
    cards = {row.id: await questions.picked_card(session, meeting, row) for row in settled}

    match(already, lambda row, asked: row.asks == asked)
    leave_out(settled, picked={row_id: card for row_id, card in cards.items() if card})
    leave_out(settled, picked=None)
    # Again, for a change that was itself what was left the last time.
    match(already, lambda row, asked: row.asks == asked)
    match(
        [row for row in already if row not in which],
        lambda row, asked: _about(row.asks or {}) == _about(asked),
    )
    match(which, lambda row, asked: _asks_which(asked) and asked["parts"] == row.asks["parts"])
    match(which, lambda _, asked: _asks_which(asked))
    return found, said


def _without(said: Sequence[Part], written: Sequence[dict[str, Any]]) -> list[Part]:
    """What is said to a card, less what a question about it has had written already."""
    rest = list(said)
    for one in written:
        same = next((part for part in rest if part.model_dump(mode="json") == one), None)
        if same is not None:
            rest.remove(same)
    return rest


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

"""What a meeting did: applying a block of writes, undoing it, putting it back.

A block is all or nothing in both directions. Undo is a write like any other, by
whoever presses it and with the permission making the change would have needed,
and it is made only if everything the block wrote is still as it left it.
Otherwise it says who got there since, and does nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.core.clock import now
from app.core.errors import ConflictError, NotFoundError, Reason
from app.models.meeting import ChangeStatus, Meeting, MeetingChange, MeetingLine
from app.models.task import Task
from app.services import projects
from app.services.commands.meetings import NewCard, Part
from app.services.meetings import lines, meetings, parts, since, writing
from app.services.meetings.parts import CardMade, CardPart, Named, Written
from app.services.paging import PageRequest, keyset
from app.services.readmodels.meetings import MeetingChangeRead

_SETTLES = {"due_date": "due date", "assignee": "assignee", "status": "status"}
"""The parts that set something a card has one of, and what each is called. Only
these can be set twice, so only these make one change stand in another's way."""


@dataclass(frozen=True)
class Origin:
    """What a change or a question came of: the place in the meeting it belongs to."""

    heard_ms: int
    line_id: UUID | None = None
    revision: int | None = None
    ordinal: int | None = None
    question_id: UUID | None = None
    quote: tuple[int | None, int | None] = (None, None)
    asks: dict[str, Any] | None = None

    @classmethod
    def of_line(
        cls, line: MeetingLine, ordinal: int, *, quote: str | None, asks: dict[str, Any]
    ) -> Origin:
        return cls(
            heard_ms=line.heard_ms,
            line_id=line.id,
            revision=line.revision,
            ordinal=ordinal,
            quote=lines.find(line.text, quote),
            asks=asks,
        )


# --- Finding one ---------------------------------------------------------------


async def reachable(session: AsyncSession, principal: Principal, change_id: UUID) -> MeetingChange:
    """A change by id, if the caller may see the project its meeting is on.

    Raises:
        NotFoundError: if there is none, or it is out of reach.
    """
    refusal = NotFoundError("No meeting change with that id.")
    change = await session.get(MeetingChange, change_id)
    if change is None:
        raise refusal
    project_id = await session.scalar(
        select(Meeting.project_id).where(Meeting.id == change.meeting_id)
    )
    if project_id is None:
        raise refusal
    await projects.require_reachable(session, project_id, principal, refusal)
    return change


# --- Making one ----------------------------------------------------------------


async def apply(
    session: AsyncSession,
    principal: Principal,
    meeting: Meeting,
    task_id: UUID,
    asked: list[Part],
    origin: Origin,
) -> MeetingChange | None:
    """Write a block to a card, in a meeting that is held.

    ``None`` if the card already says all of it, in which case nothing is written.

    Raises:
        AppError: if the card is not on the project, or its own services refuse.
    """
    principal = principal.by_way_of(meetings.provenance(meeting))
    task = await writing.lock_card(session, meeting, task_id)
    plan = await writing.planned(session, meeting, asked)
    await writing.allow(session, principal, meeting.project, plan)
    plan = await writing.without_what_is_so(session, task, plan)
    if not plan:
        return None
    written = await writing.put(session, principal, task, plan)
    return await _keep(
        session,
        meeting,
        principal,
        origin,
        written,
        task=task,
        new_card_id=await _made_by(session, meeting, task.id),
    )


async def apply_new_card(
    session: AsyncSession,
    principal: Principal,
    meeting: Meeting,
    *,
    title: str,
    description: str | None,
    assignee_id: UUID,
    due_date: date | None,
    origin: Origin,
) -> MeetingChange:
    """Make a card for somebody, in a meeting held with ``adding_card``.

    Raises:
        AppError: if the board's own services refuse, the assignee not being on
            the project among the reasons.
    """
    principal = principal.by_way_of(meetings.provenance(meeting))
    card = await writing.planned_card(
        session,
        meeting,
        title=title,
        description=description,
        assignee_id=assignee_id,
        due_date=due_date,
    )
    await writing.allow(session, principal, meeting.project, [card])
    task = await writing.make(session, principal, meeting.project, card)
    return await _keep(session, meeting, principal, origin, [card], task=task, is_new_card=True)


async def keep_refused(
    session: AsyncSession,
    meeting: Meeting,
    origin: Origin,
    plan: list[Written],
    *,
    reason: str,
    title: str,
    task: Task | None = None,
    is_new_card: bool = False,
) -> MeetingChange:
    """Show what could not be done, with the server's own reason."""
    change = MeetingChange(
        **_where(meeting, origin),
        task_id=task.id if task else None,
        task_reference=task.reference if task else None,
        task_title=title,
        is_new_card=is_new_card,
        status=ChangeStatus.NOT_CHANGED,
        reason=reason,
        parts=parts.dump(plan),
    )
    session.add(change)
    await session.flush()
    meetings.announce(session, meeting)
    return change


async def _keep(
    session: AsyncSession,
    meeting: Meeting,
    principal: Principal,
    origin: Origin,
    written: list[Written] | list[CardPart] | list[CardMade],
    *,
    task: Task,
    is_new_card: bool = False,
    new_card_id: UUID | None = None,
) -> MeetingChange:
    change = MeetingChange(
        **_where(meeting, origin),
        task_id=task.id,
        task_reference=task.reference,
        task_title=task.title,
        is_new_card=is_new_card,
        new_card_id=new_card_id,
        status=ChangeStatus.APPLIED,
        parts=parts.dump(written),
        applied_seq=_next(meeting),
        applied_by_id=principal.person_id,
    )
    session.add(change)
    await session.flush()
    meetings.announce(session, meeting)
    return change


def _where(meeting: Meeting, origin: Origin) -> dict[str, Any]:
    start, end = origin.quote
    return {
        "meeting_id": meeting.id,
        "line_id": origin.line_id,
        "revision": origin.revision,
        "ordinal": origin.ordinal,
        "question_id": origin.question_id,
        "heard_ms": origin.heard_ms,
        "quote_start": start,
        "quote_end": end,
        "asks": origin.asks,
    }


def _next(meeting: Meeting) -> int:
    meeting.change_counter += 1
    return meeting.change_counter


async def _made_by(session: AsyncSession, meeting: Meeting, task_id: UUID) -> UUID | None:
    """The change that made this card, if this meeting did."""
    found: UUID | None = await session.scalar(
        select(MeetingChange.id).where(
            MeetingChange.meeting_id == meeting.id,
            MeetingChange.task_id == task_id,
            MeetingChange.is_new_card,
            MeetingChange.status == ChangeStatus.APPLIED,
        )
    )
    return found


# --- Undo ----------------------------------------------------------------------


async def undo(
    session: AsyncSession, principal: Principal, change: MeetingChange
) -> MeetingChangeRead:
    """Take one block back, or say who made that impossible.

    Raises:
        ForbiddenError: if the caller could not have made the change by hand.
        ConflictError: if it no longer stands as it was left, if a later change in
            the meeting set the same thing, if whoever had the card before has left
            the project, or if nothing was changed to begin with.
    """
    meeting = await meetings.lock(session, change.meeting_id)
    change = await _read_again(session, change.id)
    if change.status is ChangeStatus.NOT_CHANGED:
        raise ConflictError(
            "Nothing was changed, so there is nothing to undo.",
            details={"change_id": str(change.id)},
        )
    if change.status is ChangeStatus.APPLIED:
        await retract(session, principal, meeting, change)
    return await _read_one(session, change)


async def retract(
    session: AsyncSession, principal: Principal, meeting: Meeting, change: MeetingChange
) -> None:
    """The undo itself, on a change that is applied, in a meeting that is held.

    Everything that could refuse is asked before anything is written.
    """
    principal = principal.by_way_of(meetings.provenance(meeting))
    written = parts.load(change.parts)
    await writing.allow_taking_back(session, principal, meeting.project, written)

    task = await _card_of(session, meeting, change)
    if task is not None:
        await writing.lock_checklist(session, task)
        # The card being gone is not a refusal: there is nothing of the block left
        # on it to take back.
        if change.is_new_card:
            touched = await since.touched_by_others(session, meeting, task)
            if touched is not None:
                raise since.refusal("Not undone", touched, change)
            await writing.remove(session, principal, task)
        else:
            on_card = [part for part in written if part.kind != "card"]
            await _refuse_unless_last(session, change, on_card)
            standing = await writing.standing(session, task)
            for part in on_card:
                did = await since.moved_on(session, task, part, standing)
                if did is not None:
                    raise since.refusal("Not undone", did, change)
            left = await writing.nobody_to_return_to(session, task, on_card)
            if left is not None:
                raise _assignee_gone("Not undone", change, left)
            await writing.take_back(session, principal, task, on_card)

    undone = [change]
    if change.is_new_card:
        followers = await _followers(session, change, MeetingChange.status == ChangeStatus.APPLIED)
        for follower in followers:
            follower.undone_with_id = change.id
        undone += followers
        for row in await _followers(session, change):
            # The database has let go of the card by itself. These are the rows this
            # session holds, which would otherwise write its id back.
            row.task_id = None
        change.task_id = None
    moment = now()
    for row in undone:
        row.status = ChangeStatus.UNDONE
        row.undone_by_id = principal.person_id
        row.undone_at = moment
    await session.flush()
    meetings.announce(session, meeting)


async def amend_card(
    session: AsyncSession,
    principal: Principal,
    meeting: Meeting,
    change: MeetingChange,
    said: NewCard,
) -> None:
    """Bring a card this meeting made up to date with the rest of the sentence.

    Edited where it stands and not made again, so that it keeps the reference it
    was first given: somebody may be reading it out.

    Raises:
        ConflictError: if it is not only this change's any more — somebody has
            touched it, or something said since has set one of the same fields.
    """
    principal = principal.by_way_of(meetings.provenance(meeting))
    task = await _card_of(session, meeting, change)
    if task is None:
        raise _card_gone(change, "Its card has been deleted.")
    await writing.lock_checklist(session, task)
    touched = await since.touched_by_others(session, meeting, task)
    if touched is not None:
        raise since.refusal("Not changed", touched, change)
    if await _followers(session, change, MeetingChange.status == ChangeStatus.APPLIED):
        raise ConflictError(
            "Something said since has changed this card.",
            details={"change_id": str(change.id)},
            reason=Reason.LATER_CHANGE_FIRST,
        )

    card = await writing.planned_card(
        session,
        meeting,
        title=said.title,
        description=said.description,
        assignee_id=said.assignee_id,
        due_date=said.due_date,
    )
    await writing.allow(session, principal, meeting.project, [card])
    await writing.remake(session, principal, task, card)
    change.parts = parts.dump([card])
    change.task_title = card.title
    await session.flush()


async def _refuse_unless_last(
    session: AsyncSession, change: MeetingChange, written: list[CardPart]
) -> None:
    """Refuse to undo past a later change to the same thing in the same meeting.

    Its own "before" is what this one set. Undone in the wrong order, the later one
    would later put back a value that had itself been taken back.
    """
    sets = {part.kind for part in written} & _SETTLES.keys()
    if not sets:
        return
    later = await session.scalars(
        select(MeetingChange)
        .where(
            MeetingChange.meeting_id == change.meeting_id,
            MeetingChange.task_id == change.task_id,
            MeetingChange.status == ChangeStatus.APPLIED,
            MeetingChange.applied_seq > change.applied_seq,
        )
        .order_by(MeetingChange.applied_seq.desc())
    )
    for other in later:
        both = sorted(sets & {part.kind for part in parts.load(other.parts)})
        if both:
            raise ConflictError(
                f"Not undone. A later change in this meeting set the {_SETTLES[both[0]]} of "
                f"{change.task_reference}. Undo that one first.",
                details={"change_id": str(change.id), "later_change_id": str(other.id)},
                reason=Reason.LATER_CHANGE_FIRST,
            )


# --- Put back ------------------------------------------------------------------


async def put_back(
    session: AsyncSession, principal: Principal, change: MeetingChange
) -> MeetingChangeRead:
    """Apply an undone block again, to the card as it is now.

    Raises:
        ForbiddenError: if the caller could not make the change by hand.
        ConflictError: if its card has gone, or whoever it gave a card to has left
            the project.
    """
    meeting = await meetings.lock(session, change.meeting_id, adding_card=change.is_new_card)
    change = await _read_again(session, change.id)
    if change.status is ChangeStatus.NOT_CHANGED:
        raise ConflictError(
            "Nothing was changed, so there is nothing to put back.",
            details={"change_id": str(change.id)},
        )
    if change.status is ChangeStatus.APPLIED:
        return await _read_one(session, change)

    principal = principal.by_way_of(meetings.provenance(meeting))
    written = parts.load(change.parts)
    if change.is_new_card:
        await _put_back_card(session, principal, meeting, change, written)
    else:
        if change.new_card_id is not None and await _is_undone(session, change.new_card_id):
            raise _card_gone(change, "Its card is undone. Put that back first.")
        task = await _card_of(session, meeting, change)
        if task is None:
            did = await since.deleted(session, change, meeting.project_id)
            raise _card_gone(change, f"Not put back. {did} since.")
        await _put(session, principal, meeting, change, task, written)
    await session.flush()
    meetings.announce(session, meeting)
    return await _read_one(session, change)


async def _put_back_card(
    session: AsyncSession,
    principal: Principal,
    meeting: Meeting,
    change: MeetingChange,
    written: list[Written],
) -> None:
    """Make the card again, under a new reference, with what was struck through with it.

    All of it is looked at before the card is made, so that a refusal is about the
    change that was pressed and leaves no number used up.
    """
    struck = await _followers(session, change, MeetingChange.undone_with_id == change.id)
    all_of_it = [*written, *(part for row in struck for part in parts.load(row.parts))]
    await writing.allow(session, principal, meeting.project, all_of_it)
    await _refuse_if_gone(session, meeting, change, all_of_it)
    [card] = [part for part in written if isinstance(part, CardMade)]
    task = await writing.make(session, principal, meeting.project, card)
    _stands_again(change, meeting, principal)
    for row in [change, *await _followers(session, change)]:
        # Every one, those undone by hand among them: each can still be put back,
        # and this is the card it would now go on.
        row.task_id = task.id
        row.task_reference = task.reference
    await session.flush()
    for follower in struck:
        await _put(session, principal, meeting, follower, task, parts.load(follower.parts))


async def _put(
    session: AsyncSession,
    principal: Principal,
    meeting: Meeting,
    change: MeetingChange,
    task: Task,
    written: list[Written],
) -> None:
    on_card = [part for part in written if part.kind != "card"]
    await writing.allow(session, principal, meeting.project, on_card)
    await _refuse_if_gone(session, meeting, change, on_card)
    on_card = await writing.waiting_on_who_is_here(session, task, on_card)
    # What it replaces now, which is not what it replaced the first time: that is
    # what undoing it again has to go back to.
    change.parts = parts.dump(await writing.put(session, principal, task, on_card))
    _stands_again(change, meeting, principal)


async def _refuse_if_gone(
    session: AsyncSession, meeting: Meeting, change: MeetingChange, written: Sequence[Written]
) -> None:
    left = await writing.nobody_to_give_to(session, meeting.project_id, written)
    if left is not None:
        raise _assignee_gone("Not put back", change, left)


def _assignee_gone(act: str, change: MeetingChange, left: Named) -> ConflictError:
    return ConflictError(
        f"{act}. {left.name} is no longer on this project.",
        details={"change_id": str(change.id), "person_id": str(left.id)},
        log_message=f"Meeting change {change.id}: whoever would have its card has left.",
        reason=Reason.ASSIGNEE_GONE,
    )


def _stands_again(change: MeetingChange, meeting: Meeting, principal: Principal) -> None:
    change.status = ChangeStatus.APPLIED
    change.applied_seq = _next(meeting)
    change.applied_by_id = principal.person_id
    change.undone_by_id = None
    change.undone_by = None
    change.undone_at = None
    change.undone_with_id = None


def _card_gone(change: MeetingChange, message: str) -> ConflictError:
    return ConflictError(
        message,
        details={"change_id": str(change.id)},
        log_message=f"Meeting change {change.id}: its card has gone.",
        reason=Reason.CARD_GONE,
    )


# --- Both ----------------------------------------------------------------------


async def _read_again(session: AsyncSession, change_id: UUID) -> MeetingChange:
    """The change as it is now that its meeting is held: whoever pressed first has
    finished, and what they did is here to be seen."""
    change = await session.get(MeetingChange, change_id, populate_existing=True)
    if change is None:
        raise NotFoundError("No meeting change with that id.")
    return change


async def _card_of(session: AsyncSession, meeting: Meeting, change: MeetingChange) -> Task | None:
    """The change's card, held, or ``None`` if it has been deleted.

    The meeting is held already, but nothing stops the card's own page deleting
    the card between reading its id and locking it, so its going is looked for
    there and not assumed from the id.
    """
    if change.task_id is None:
        return None
    return await writing.find_card(session, meeting, change.task_id)


async def _followers(
    session: AsyncSession, change: MeetingChange, *conditions: Any
) -> list[MeetingChange]:
    """This meeting's changes to the card this one made, in the order they were applied."""
    return list(
        await session.scalars(
            select(MeetingChange)
            .where(MeetingChange.new_card_id == change.id, *conditions)
            .order_by(MeetingChange.applied_seq)
        )
    )


async def _is_undone(session: AsyncSession, change_id: UUID) -> bool:
    status = await session.scalar(select(MeetingChange.status).where(MeetingChange.id == change_id))
    return status is ChangeStatus.UNDONE


# --- Reading -------------------------------------------------------------------


async def page(
    session: AsyncSession, meeting: Meeting, request: PageRequest
) -> tuple[list[MeetingChangeRead], UUID | None]:
    """A page of a meeting's changes, in the order the words behind them were heard."""
    window = await keyset(
        session,
        select(MeetingChange).where(MeetingChange.meeting_id == meeting.id),
        keys=(MeetingChange.heard_ms, MeetingChange.id),
        page=request,
    )
    return await read_all(session, window.rows), window.next


async def _read_one(session: AsyncSession, change: MeetingChange) -> MeetingChangeRead:
    await session.refresh(change, ["undone_by"])
    return (await read_all(session, [change]))[0]


async def read_all(session: AsyncSession, found: list[MeetingChange]) -> list[MeetingChangeRead]:
    """Changes as a reader is shown them, their cards by today's titles."""
    quoted = await lines.quotes(session, found)
    task_ids = {change.task_id for change in found if change.task_id is not None}
    titles: dict[UUID, str] = {}
    if task_ids:
        rows = await session.execute(select(Task.id, Task.title).where(Task.id.in_(task_ids)))
        titles = dict(rows.tuples().all())
    return [
        MeetingChangeRead(
            id=change.id,
            meeting_id=change.meeting_id,
            line_id=change.line_id,
            question_id=change.question_id,
            heard_ms=change.heard_ms,
            quote=quoted[change.id],
            status=change.status,
            reason=change.reason,
            is_new_card=change.is_new_card,
            task_id=change.task_id if change.task_id in titles else None,
            task_reference=change.task_reference,
            task_title=(
                titles.get(change.task_id, change.task_title)
                if change.task_id
                else change.task_title
            ),
            parts=parts.read(parts.load(change.parts)),
            undone_with=change.undone_with_id,
            undone_by=meetings.person_read(change.undone_by),
            undone_at=change.undone_at,
        )
        for change in found
    ]

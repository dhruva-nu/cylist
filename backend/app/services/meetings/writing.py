"""How a block reaches a card, and leaves it again.

Everything goes through the same services, with the same history lines, as doing
it by hand would (:mod:`app.services.tasks.acts`): a webhook that fires when a
comment is added fires for these, and a refusal a person would get is the one the
meeting gets. What is here is the half those do not have — reading what was there
first, so that it can be put back.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.permissions import Permission
from app.auth.principal import Principal
from app.core.errors import UnprocessableRequestError, not_on_this_project
from app.models.meeting import Meeting
from app.models.person import Person
from app.models.project import Project, ProjectMember
from app.models.task import (
    Task,
    TaskChecklistItem,
    TaskComment,
    TaskStatus,
    TaskType,
    card_loads,
)
from app.services import permissions, tasks
from app.services.commands.meetings import (
    AssigneePart,
    BlockedPart,
    ChecklistPart,
    CommentPart,
    DueDatePart,
    Part,
    UnblockedPart,
)
from app.services.commands.tasks import (
    ChecklistItemCreate,
    CommentCreate,
    TaskCreate,
    TaskStatusChange,
    TaskUpdate,
)
from app.services.meetings.parts import (
    AssigneeSet,
    CardMade,
    CardPart,
    ChecklistWritten,
    CommentWritten,
    DueDateSet,
    Named,
    Standing,
    StatusSet,
    Written,
)
from app.services.tasks import acts

NO_REASON = "No reason was given."
"""For putting a card back on hold when its history has none to give: one from
before reasons were insisted on. A stall has to say something."""


async def find_card(session: AsyncSession, meeting: Meeting, task_id: UUID) -> Task | None:
    """The card, read fresh, and held until this transaction ends. ``None`` if it has
    been deleted, or is not on the meeting's project."""
    await session.flush()
    held = await session.scalar(
        select(Task.id)
        .where(Task.id == task_id, Task.project_id == meeting.project_id)
        .with_for_update()
    )
    if held is None:
        return None
    return await session.get(Task, task_id, options=card_loads(), populate_existing=True)


async def lock_card(session: AsyncSession, meeting: Meeting, task_id: UUID) -> Task:
    """:func:`find_card`, for a caller that has nothing to do without it.

    Raises:
        UnprocessableRequestError: if there is no such card on the meeting's project.
    """
    task = await find_card(session, meeting, task_id)
    if task is None:
        raise not_on_this_project("task", task_id=task_id)
    return task


async def lock_checklist(session: AsyncSession, task: Task) -> None:
    """Hold every tick box of a card that is held.

    A tick writes to its own row and nothing else, so holding the card does not
    keep one out. Whoever is about to decide by them has to wait for one under way,
    or would not see it.
    """
    await session.execute(
        select(TaskChecklistItem.id)
        .where(TaskChecklistItem.task_id == task.id)
        .order_by(TaskChecklistItem.id)
        .with_for_update()
    )


async def standing(session: AsyncSession, task: Task) -> Standing:
    """The card's status now, with its reason and who it is waiting on."""
    stall = (await tasks.stalls(session, [task])).get(task.id)
    return Standing(
        status=task.status,
        reason=stall.reason if stall else "",
        waiting_on=[Named(id=person.id, name=person.name) for person in task.waiting_on],
    )


# --- Permission ----------------------------------------------------------------


async def allow(
    session: AsyncSession, principal: Principal, project: Project, parts: Sequence[Written]
) -> None:
    """Refuse a caller who could not make this block by hand.

    Raises:
        ForbiddenError: in the words the card's own page would refuse in.
    """
    comments = [part for part in parts if part.kind == "comment"]
    if len(comments) < len(parts):
        await permissions.enforce(session, project, principal, Permission.TASKS)
    if comments:
        await permissions.enforce(session, project, principal, Permission.COMMENTS)


async def allow_taking_back(
    session: AsyncSession, principal: Principal, project: Project, parts: Sequence[Written]
) -> None:
    """Refuse a caller who could not take this block back by hand.

    The same, except that removing a comment is its author's business or an
    admin's, whoever else may comment.
    """
    others = [part for part in parts if part.kind != "comment"]
    if others:
        await permissions.enforce(session, project, principal, Permission.TASKS)
    for part in parts:
        if not isinstance(part, CommentWritten):
            continue
        entry = await _comment(session, part)
        if entry is None:
            await permissions.enforce(session, project, principal, Permission.COMMENTS)
        else:
            await permissions.enforce_comment_deletion(session, project, principal, entry.author_id)


# --- Planning ------------------------------------------------------------------


async def planned(session: AsyncSession, meeting: Meeting, parts: Sequence[Part]) -> list[CardPart]:
    """The parts as they will be written: the meeting named, people by name."""
    return plan(meeting, parts, await people_in(session, parts))


def plan(meeting: Meeting, parts: Sequence[Part], named: dict[UUID, Named]) -> list[CardPart]:
    """:func:`planned`, for a caller with many blocks and :func:`people_in` all of them."""
    return [_planned(meeting, part, named) for part in parts]


def _planned(meeting: Meeting, part: Part, named: dict[UUID, Named]) -> CardPart:
    match part:
        case CommentPart():
            return CommentWritten(text=f"{credit(meeting)}: {part.text}")
        case ChecklistPart():
            return ChecklistWritten(title=part.title)
        case DueDatePart():
            return DueDateSet(after=part.due_date)
        case AssigneePart():
            return AssigneeSet(after=named[part.person_id])
        case BlockedPart():
            people = [named[person_id] for person_id in dict.fromkeys(part.waiting_on)]
            return StatusSet(
                after=Standing(status=TaskStatus.BLOCKED, reason=part.reason, waiting_on=people)
            )
        case UnblockedPart():
            return StatusSet(after=Standing(status=TaskStatus.ACTIVE))


async def planned_card(
    session: AsyncSession,
    meeting: Meeting,
    *,
    title: str,
    description: str | None,
    assignee_id: UUID,
    due_date: date | None,
) -> CardMade:
    """The card as it will be made. Its description says where it came from."""
    origin = f"{credit(meeting)}."
    return CardMade(
        title=title,
        description=f"{description}\n\n{origin}" if description else origin,
        assignee=(await _named(session, [assignee_id]))[assignee_id],
        due_date=due_date,
    )


def credit(meeting: Meeting) -> str:
    """Where something came from. Never who said it, which nothing here can know."""
    return f"From the meeting '{meeting.title}'"


async def without_what_is_so(
    session: AsyncSession, task: Task, parts: Sequence[CardPart]
) -> list[CardPart]:
    """The parts that would make a difference.

    "It's due Friday", about a card that is due on Friday, is somebody reading
    the board out. It is not a change, and showing one with an Undo would offer to
    take away something the meeting did not do.
    """
    now = await standing(session, task)
    return [part for part in parts if not _already(task, now, part)]


def _already(task: Task, now: Standing, part: CardPart) -> bool:
    match part:
        case DueDateSet():
            return task.due_date == part.after
        case AssigneeSet():
            return task.assignee_id == part.after.id
        case StatusSet():
            return now.same_as(part.after) or (
                part.after.status is TaskStatus.ACTIVE and now.status is TaskStatus.ACTIVE
            )
        case _:
            return False


# --- Writing -------------------------------------------------------------------


async def make(
    session: AsyncSession, principal: Principal, project: Project, card: CardMade
) -> Task:
    """Make the card, in the board's first column like any other."""
    return await acts.create(
        session,
        principal,
        project,
        TaskCreate(
            title=card.title,
            description=card.description,
            type=TaskType.CHORE,
            assignee_id=card.assignee.id,
            due_date=card.due_date,
        ),
    )


async def remake(session: AsyncSession, principal: Principal, task: Task, card: CardMade) -> None:
    """Write over a card the meeting made with what it is now known to be."""
    await acts.update(
        session,
        principal,
        task,
        TaskUpdate(
            title=card.title,
            description=card.description,
            assignee_id=card.assignee.id,
            due_date=card.due_date,
        ),
    )


async def put(
    session: AsyncSession, principal: Principal, task: Task, parts: Sequence[CardPart]
) -> list[CardPart]:
    """Write a block to a card that is held, and return it with what it replaced.

    Raises:
        AppError: whatever the card's own services refuse, in their words.
    """
    was = await standing(session, task)
    if was.status is TaskStatus.CANCELLED and any(isinstance(part, StatusSet) for part in parts):
        raise UnprocessableRequestError(
            f"{task.reference} is cancelled. Bring it back on the card itself first.",
            details={"task": task.reference},
        )

    # Read before the write below changes them, and written together: a due date
    # and an assignee said in one breath are one line of history.
    due_date, assignee = task.due_date, Named(id=task.assignee_id, name=task.assignee.name)
    await _set_fields(
        session,
        principal,
        task,
        due_date=next((part for part in parts if isinstance(part, DueDateSet)), None),
        assignee=next((part for part in parts if isinstance(part, AssigneeSet)), None),
    )

    written: list[CardPart] = []
    for part in parts:
        match part:
            case CommentWritten():
                entry = await acts.comment(
                    session,
                    principal,
                    task,
                    CommentCreate(body=part.text, author_id=principal.person_id),
                )
                written.append(part.model_copy(update={"comment_id": entry.id}))
            case ChecklistWritten():
                item = await acts.add_checklist_item(
                    session, principal, task, ChecklistItemCreate(title=part.title)
                )
                written.append(part.model_copy(update={"item_id": item.id}))
            case DueDateSet():
                written.append(part.model_copy(update={"before": due_date}))
            case AssigneeSet():
                written.append(part.model_copy(update={"before": assignee}))
            case StatusSet():
                await _set_status(session, principal, task, part.after)
                written.append(part.model_copy(update={"before": was}))
    return written


async def nobody_to_return_to(
    session: AsyncSession, task: Task, parts: Sequence[CardPart]
) -> Named | None:
    """Who the card would go back to, if they are not on the project any more."""
    before = [part.before for part in parts if isinstance(part, AssigneeSet) and part.before]
    return await _first_to_have_left(session, task.project_id, before)


async def nobody_to_give_to(
    session: AsyncSession, project_id: UUID, parts: Sequence[Written]
) -> Named | None:
    """Who a block would give a card to, if they are not on the project any more."""
    given = [part.after for part in parts if isinstance(part, AssigneeSet)]
    given += [part.assignee for part in parts if isinstance(part, CardMade)]
    return await _first_to_have_left(session, project_id, given)


async def _first_to_have_left(
    session: AsyncSession, project_id: UUID, people: list[Named]
) -> Named | None:
    here = await _still_members(session, project_id, [person.id for person in people])
    return next((person for person in people if person.id not in here), None)


async def waiting_on_who_is_here(
    session: AsyncSession, task: Task, parts: Sequence[CardPart]
) -> list[CardPart]:
    """A block to put back, with nobody in it to wait on who has left since."""
    return [
        part.model_copy(update={"after": await _as_it_can_be(session, task, part.after)})
        if isinstance(part, StatusSet)
        else part
        for part in parts
    ]


async def take_back(
    session: AsyncSession, principal: Principal, task: Task, parts: Sequence[CardPart]
) -> None:
    """Undo a block on a card that is held. The caller has made sure that every part
    of it still stands, so there is nothing left here that would refuse half-way."""
    due_date = next((part for part in parts if isinstance(part, DueDateSet)), None)
    assignee = next((part for part in parts if isinstance(part, AssigneeSet)), None)
    await _restore_fields(session, principal, task, due_date, assignee)
    for part in parts:
        match part:
            case CommentWritten():
                entry = await _comment(session, part)
                if entry is not None:
                    await acts.delete_comment(session, principal, entry)
            case ChecklistWritten():
                item = await session.get(TaskChecklistItem, part.item_id) if part.item_id else None
                if item is not None:
                    await acts.delete_checklist_item(session, principal, item)
            case StatusSet():
                if part.before is not None:
                    before = await _as_it_can_be(session, task, part.before)
                    await _set_status(session, principal, task, before)
            case _:
                pass


async def remove(session: AsyncSession, principal: Principal, task: Task) -> None:
    """Delete a card the meeting made."""
    await acts.delete(session, principal, task)


async def _set_fields(
    session: AsyncSession,
    principal: Principal,
    task: Task,
    *,
    due_date: DueDateSet | None,
    assignee: AssigneeSet | None,
) -> None:
    fields: dict[str, object] = {}
    if due_date is not None:
        fields["due_date"] = due_date.after
    if assignee is not None:
        fields["assignee_id"] = assignee.after.id
    if fields:
        await acts.update(session, principal, task, TaskUpdate.model_validate(fields))


async def _restore_fields(
    session: AsyncSession,
    principal: Principal,
    task: Task,
    due_date: DueDateSet | None,
    assignee: AssigneeSet | None,
) -> None:
    fields: dict[str, object] = {}
    if due_date is not None:
        # Sent even when it is null, which is the request it looks like: the card
        # had no date before this block gave it one.
        fields["due_date"] = due_date.before
    if assignee is not None and assignee.before is not None:
        fields["assignee_id"] = assignee.before.id
    if fields:
        await acts.update(session, principal, task, TaskUpdate.model_validate(fields))


async def _set_status(
    session: AsyncSession, principal: Principal, task: Task, to: Standing
) -> None:
    stalled = to.status is not TaskStatus.ACTIVE
    await acts.change_status(
        session,
        principal,
        task,
        TaskStatusChange(
            status=to.status,
            reason=(to.reason or NO_REASON) if stalled else None,
            waiting_on=[person.id for person in to.waiting_on],
        ),
    )


async def _as_it_can_be(session: AsyncSession, task: Task, was: Standing) -> Standing:
    """A status from before, waiting on whoever of them is still on the project.

    Going back to "blocked, waiting on Ravi" after Ravi has left is still going
    back to blocked; insisting on him would leave a change nobody could undo.
    """
    still_here = await _still_members(
        session, task.project_id, [person.id for person in was.waiting_on]
    )
    return was.model_copy(
        update={"waiting_on": [person for person in was.waiting_on if person.id in still_here]}
    )


async def _still_members(
    session: AsyncSession, project_id: UUID, person_ids: list[UUID]
) -> set[UUID]:
    if not person_ids:
        return set()
    return set(
        await session.scalars(
            select(ProjectMember.person_id).where(
                ProjectMember.project_id == project_id, ProjectMember.person_id.in_(person_ids)
            )
        )
    )


async def _comment(session: AsyncSession, part: CommentWritten) -> TaskComment | None:
    if part.comment_id is None:
        return None
    return await session.get(TaskComment, part.comment_id, populate_existing=True)


async def people_in(session: AsyncSession, parts: Sequence[Part]) -> dict[UUID, Named]:
    """Everybody these parts name."""
    wanted: list[UUID] = []
    for part in parts:
        if isinstance(part, AssigneePart):
            wanted.append(part.person_id)
        elif isinstance(part, BlockedPart):
            wanted.extend(part.waiting_on)
    return await _named(session, wanted)


async def _named(session: AsyncSession, person_ids: list[UUID]) -> dict[UUID, Named]:
    """These people by name. Whether they are on the project is for the write to say,
    so one who is not in the directory either is named for the refusal to show."""
    found = {}
    if person_ids:
        rows = await session.execute(
            select(Person.id, Person.name).where(Person.id.in_(person_ids))
        )
        found = dict(rows.tuples().all())
    return {
        person_id: Named(id=person_id, name=found.get(person_id, "Somebody unknown"))
        for person_id in person_ids
    }

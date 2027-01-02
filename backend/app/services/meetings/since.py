"""Who got to a card after a meeting did, for the sentence that refuses an undo.

A refusal that only said "it has changed" would send its reader through the card's
history to find out by whom. The history already knows, so this asks it.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import now
from app.core.errors import ConflictError, Reason
from app.models.activity import Activity, ActivityArchive, EntityType, Verb
from app.models.meeting import Meeting, MeetingChange
from app.models.person import Person
from app.models.task import ChecklistState, Task, TaskChecklistItem
from app.services import activity
from app.services.meetings.parts import (
    AssigneeSet,
    CardPart,
    ChecklistWritten,
    CommentWritten,
    DueDateSet,
    Standing,
    StatusSet,
)

NOBODY = "Somebody"
"""Who did it, when the trail cannot say: the entry has been archived."""

_CHECKLIST = {
    ChecklistState.DONE: "ticked off '{title}'",
    ChecklistState.CANCELLED: "cancelled '{title}'",
}

_TOUCHED = {
    Verb.TASK_COMMENTED: "commented on {card}",
    Verb.TASK_MOVED: "moved {card}",
    Verb.TASK_FINISHED: "finished part of {card}",
    Verb.TASK_SUBTASK_CREATED: "split {card}",
    Verb.TASK_CHECKLIST_ADDED: "added to {card}",
    Verb.AGENT_SESSION_STARTED: "put an agent on {card}",
}
"""How a reader is told a new card is not only the meeting's any more. Anything
else is "changed" it."""


def refusal(act: str, did: str, change: MeetingChange) -> ConflictError:
    """ "Not undone. Aditi set the due date to 5 Jan since." """
    return ConflictError(
        f"{act}. {did} since.",
        details={"change_id": str(change.id)},
        log_message=f"Meeting change {change.id}: what it wrote has changed since.",
        reason=Reason.CHANGED_SINCE,
    )


async def moved_on(
    session: AsyncSession, task: Task, part: CardPart, standing: Standing
) -> str | None:
    """Who changed what this part wrote, and to what — or ``None`` if it still stands.

    ``standing`` is the card's status as it is now, which the caller has read.
    """
    match part:
        case CommentWritten():
            # Whether somebody has answered it or not, taking back a remark takes
            # back only the remark.
            return None
        case ChecklistWritten():
            return await _box_moved_on(session, task, part)
        case DueDateSet():
            if task.due_date == part.after:
                return None
            did = (
                f"set the due date to {day(task.due_date)}"
                if task.due_date is not None
                else "took the due date off"
            )
            return f"{await _who(session, task, _field('due_date'))} {did}"
        case AssigneeSet():
            if task.assignee_id == part.after.id:
                return None
            who = await _who(session, task, _field("assignee"))
            return f"{who} gave the card to {task.assignee.name}"
        case StatusSet():
            if standing.same_as(part.after):
                return None
            who = await _who(session, task, Activity.verb == Verb.TASK_STATUS_CHANGED)
            if standing.status is not part.after.status:
                return f"{who} changed the status to {standing.status.label.lower()}"
            return f"{who} changed why it is {standing.status.label.lower()}"


async def touched_by_others(session: AsyncSession, meeting: Meeting, task: Task) -> str | None:
    """Who has done anything to a card this meeting made, other than in this meeting.

    Everything done to a card, or to a sub-task of it, is on the trail, and what a
    meeting does says so there. What is left is everybody else. ``None`` if there
    is nothing: the card is still only what the meeting made it.
    """
    parts = list(await session.scalars(select(Task.id).where(Task.parent_id == task.id)))
    last = await session.scalar(
        select(Activity)
        .where(
            Activity.entity_type == EntityType.TASK,
            Activity.entity_id.in_([task.id, *parts]),
            activity.changed_something(),
            _elsewhere(Activity.payload, meeting.id),
        )
        .order_by(Activity.occurred_at.desc(), Activity.id.desc())
        .limit(1)
    )
    if last is not None:
        verb = _TOUCHED.get(Verb(last.verb), "changed {card}")
        return f"{await _name(session, last)} {verb.format(card=task.reference)}"
    if parts or await _touched_long_ago(session, meeting, task):
        return f"{NOBODY} changed {task.reference}"
    return None


async def _touched_long_ago(session: AsyncSession, meeting: Meeting, task: Task) -> bool:
    """The same question of the archive, which nothing indexes — so only once the
    card's own first entry has gone there, and not on every undo."""
    born = exists().where(
        Activity.entity_type == EntityType.TASK,
        Activity.entity_id == task.id,
        Activity.verb == Verb.TASK_CREATED,
    )
    if await session.scalar(select(born)):
        return False
    touched = exists().where(
        ActivityArchive.entity_type == EntityType.TASK,
        ActivityArchive.entity_id == task.id,
        _elsewhere(ActivityArchive.payload, meeting.id),
    )
    return bool(await session.scalar(select(touched)))


async def deleted(session: AsyncSession, change: MeetingChange, project_id: UUID) -> str:
    """Who deleted the card a change was made to."""
    last = await session.scalar(
        select(Activity)
        .where(
            Activity.project_id == project_id,
            Activity.verb == Verb.TASK_DELETED,
            Activity.payload["reference"].astext == change.task_reference,
        )
        .order_by(Activity.occurred_at.desc(), Activity.id.desc())
        .limit(1)
    )
    who = await _name(session, last) if last is not None else NOBODY
    return f"{who} deleted {change.task_reference}"


def day(when: date) -> str:
    """ "5 Jan", with the year where it is not this one."""
    said = f"{when.day} {when:%b}"
    return said if when.year == now().year else f"{said} {when.year}"


async def _box_moved_on(session: AsyncSession, task: Task, part: ChecklistWritten) -> str | None:
    item = await _item(session, part)
    if item is None:
        return None
    if item.state is not ChecklistState.OPEN:
        did = _CHECKLIST[item.state].format(title=item.title)
    elif item.title != part.title:
        did = f"renamed '{part.title}'"
    else:
        return None
    changed = Activity.verb == Verb.TASK_CHECKLIST_UPDATED
    who = await _who(session, task, changed & Activity.payload.contains({"item_id": str(item.id)}))
    return f"{who} {did}"


async def _item(session: AsyncSession, part: ChecklistWritten) -> TaskChecklistItem | None:
    if part.item_id is None:
        return None
    return await session.get(TaskChecklistItem, part.item_id, populate_existing=True)


def _field(name: str) -> ColumnElement[bool]:
    return Activity.payload.contains({"changes": [{"field": name}]})


def _elsewhere(payload: Any, meeting_id: UUID) -> ColumnElement[bool]:
    done_in = payload["via"]["meeting_id"].astext
    return or_(done_in.is_(None), done_in != str(meeting_id))


async def _who(session: AsyncSession, task: Task, what: ColumnElement[bool]) -> str:
    """Whoever last did this to the card."""
    last = await session.scalar(
        select(Activity)
        .where(Activity.entity_type == EntityType.TASK, Activity.entity_id == task.id, what)
        .order_by(Activity.occurred_at.desc(), Activity.id.desc())
        .limit(1)
    )
    return await _name(session, last) if last is not None else NOBODY


async def _name(session: AsyncSession, entry: Activity) -> str:
    """The person rather than the credential: "board bot set the due date" is not
    somebody a reader can go and ask."""
    person = (
        await session.get(Person, entry.actor_person_id)
        if entry.actor_person_id is not None
        else None
    )
    return person.name if person is not None else entry.actor_label

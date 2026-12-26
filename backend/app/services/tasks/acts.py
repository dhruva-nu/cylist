"""The changes to a card that can be made from more than one place.

The board's own routes make all of them. Ticking a linked to-do on a day's plan
finishes a sub-task, ticks a box or moves a stage as well, a meeting being
listened to creates cards, comments on them, and undoes both, and board voice
moves them. Each is written
here once, change and history line together, so the paths cannot drift: whichever
way it was asked for, the card is changed exactly as the board would change it,
and recorded the same way.

None of these checks who may: the caller does — the route with its guard, and
the others with the same rules (``may_write_card``, ``may_stage_card``) the
board's guards apply.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.models.activity import EntityType, Verb
from app.models.project import Project
from app.models.task import Task, TaskChecklistItem, TaskComment
from app.services import activity, mentions, tasks
from app.services.commands.tasks import (
    ChecklistItemCreate,
    ChecklistItemUpdate,
    CommentCreate,
    TaskCreate,
    TaskMove,
    TaskStatusChange,
    TaskUpdate,
)
from app.services.tasks.recording import record_on_card


async def create(
    session: AsyncSession, principal: Principal, project: Project, body: TaskCreate
) -> Task:
    """Add a card to the board, and start its history."""
    task = await tasks.create(session, project, body, creator_id=principal.person_id)
    await record_on_card(session, principal, Verb.TASK_CREATED, task, {"title": task.title})
    return task


async def update(session: AsyncSession, principal: Principal, task: Task, body: TaskUpdate) -> Task:
    """Change a card's fields, and say which on its history."""
    updated, changes = await tasks.update(session, task, body)
    await record_on_card(session, principal, Verb.TASK_UPDATED, updated, {"changes": changes})
    return updated


async def change_status(
    session: AsyncSession, principal: Principal, task: Task, body: TaskStatusChange
) -> Task:
    """Stall a card or set it going again, and say so on its history."""
    updated, entry = await tasks.change_status(session, task, body)
    status_change = tasks.field_change("status", "status", entry.meta["from"], entry.meta["to"])
    await record_on_card(
        session,
        principal,
        Verb.TASK_STATUS_CHANGED,
        updated,
        {**entry.meta, "changes": [status_change]},
    )
    return updated


async def move(
    session: AsyncSession, principal: Principal, task: Task, body: TaskMove
) -> tuple[Task, list[tasks.FieldChange]]:
    """Put a card in a column, and say where it came from on its history.

    Also returns what changed about it, as its history now has it.
    """
    # Taken before the move, which changes it in place. The changes below name
    # the column the card left; a hook filtering on it needs its id.
    from_column_id = task.column_id
    moved, changes = await tasks.move(session, task, body)
    await record_on_card(
        session,
        principal,
        Verb.TASK_MOVED,
        moved,
        {
            "column_id": str(moved.column_id),
            "from_column_id": str(from_column_id) if from_column_id else None,
            "position": moved.position,
            "changes": changes,
        },
    )
    return moved, changes


async def delete(session: AsyncSession, principal: Principal, task: Task) -> None:
    """Take a card off the board for good, and leave a line that says it was there."""
    project_id, reference = task.project_id, task.reference
    await tasks.delete(session, task)
    # No entity id: the card is gone, and the reference is what the entry
    # still has to name it by.
    await activity.record(
        session,
        principal,
        Verb.TASK_DELETED,
        entity_type=EntityType.TASK,
        project_id=project_id,
        payload={"reference": reference},
    )


async def comment(
    session: AsyncSession, principal: Principal, task: Task, body: CommentCreate
) -> TaskComment:
    """Say something on a card, and quote it on its history."""
    entry = await tasks.comment(session, task, body)
    tagged = await mentions.tagged_on_project(session, task.project_id, entry.body)
    await record_on_card(
        session,
        principal,
        Verb.TASK_COMMENTED,
        task,
        {
            "comment_id": str(entry.id),
            # The words, not just the fact of them: a history line reading
            # "Added a comment." sends you to the card to find out what for.
            # Kept in the entry rather than looked up through `comment_id`, so
            # the record still says what was said after the comment is edited.
            "comment": activity.excerpt(entry.body),
            # Who it tagged, read from the whole text rather than the excerpt
            # and kept for the same reason: a hook asking "did this comment
            # tag somebody?" gets the answer as it was when it was said.
            "mentioned": [{"id": str(person.id), "name": person.name} for person in tagged],
        },
    )
    return entry


async def delete_comment(session: AsyncSession, principal: Principal, entry: TaskComment) -> None:
    """Take a remark off a card, and say what it was on its history."""
    task = await tasks.get(session, entry.task_id)
    comment_id, said = entry.id, entry.body
    await tasks.delete_comment(session, entry)
    await record_on_card(
        session,
        principal,
        Verb.TASK_COMMENT_DELETED,
        task,
        {"comment_id": str(comment_id), "comment": activity.excerpt(said)},
    )


async def add_checklist_item(
    session: AsyncSession, principal: Principal, task: Task, body: ChecklistItemCreate
) -> TaskChecklistItem:
    """Add a tick box to a card, and say so on its history."""
    item = await tasks.add_checklist_item(session, task, body)
    await record_on_card(
        session, principal, Verb.TASK_CHECKLIST_ADDED, task, _box(item.id, item.title)
    )
    return item


async def delete_checklist_item(
    session: AsyncSession, principal: Principal, item: TaskChecklistItem
) -> None:
    """Take a tick box off a card, and say so on its history."""
    task = await tasks.get(session, item.task_id)
    item_id, title = item.id, item.title
    await tasks.delete_checklist_item(session, item)
    await record_on_card(
        session, principal, Verb.TASK_CHECKLIST_DELETED, task, _box(item_id, title)
    )


def _box(item_id: UUID, title: str) -> dict[str, str]:
    """A tick box as its card's history names it: by its words, for a reader, and by
    its id, for telling two boxes with the same words apart."""
    return {"item_id": str(item_id), "title": title}


async def finish(
    session: AsyncSession, principal: Principal, task: Task, *, finished: bool
) -> Task:
    """Tick a sub-task off, or put it back, and say so on its history."""
    updated, changes = await tasks.set_finished(session, task, finished=finished)
    # Nothing changed means the tick box was already where the caller wants it,
    # and a history line for that would be a record of a click rather than of
    # the work.
    if changes:
        await record_on_card(
            session,
            principal,
            Verb.TASK_FINISHED,
            updated,
            {
                "parent": updated.parent.reference if updated.parent else None,
                "finished": finished,
                "changes": changes,
            },
        )
    return updated


async def update_checklist_item(
    session: AsyncSession,
    principal: Principal,
    item: TaskChecklistItem,
    body: ChecklistItemUpdate,
) -> TaskChecklistItem:
    """Change one tick box, and say so on its card's history."""
    updated = await tasks.update_checklist_item(session, item, body)
    task = await tasks.get(session, updated.task_id)
    await record_on_card(
        session,
        principal,
        Verb.TASK_CHECKLIST_UPDATED,
        task,
        {**_box(updated.id, updated.title), "state": updated.state.value},
    )
    return updated


async def move_stage(session: AsyncSession, principal: Principal, task: Task, index: int) -> Task:
    """Put a card on one of its stages, and say so on its history."""
    updated, changes = await tasks.set_sub_status(session, task, index)
    await record_on_card(
        session,
        principal,
        Verb.TASK_SUB_STATUS_MOVED,
        updated,
        {
            "sub_status_index": updated.sub_status_index,
            "sub_status": updated.sub_statuses[index],
            "changes": changes,
        },
    )
    return updated

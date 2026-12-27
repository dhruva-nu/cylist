"""Which hooks a change fires, and queueing a delivery to each."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import now
from app.db import Database, publish_into
from app.models.activity import Activity, EntityType, Verb
from app.models.agent_flow import AgentTrigger
from app.models.hook import Hook, HookDelivery
from app.models.person import Person
from app.models.task import Task, card_loads
from app.realtime.events import HooksQueued
from app.services import agent_flows
from app.services.activity import Recorded
from app.services.hooks.catalogue import EVENTS
from app.services.hooks.payload import Card, event_body

# --- Matching a change -----------------------------------------------------


async def on_recorded(session: AsyncSession, recorded: Recorded) -> None:
    """The activity trail's subscriber: say that this change has hooks to match.

    Marks the row and wakes the courier once it has committed — nothing is read
    or matched here, so a write pays nothing for the hooks and cannot be failed
    by them. The mark is part of the same transaction as the row, so a change
    that rolls back is never announced and one that commits is never lost.
    """
    entry = recorded.entry
    if entry.project_id is None or entry.verb not in EVENTS:
        return
    if "changes" in entry.payload and not entry.payload["changes"]:
        return
    entry.hooks_pending = True
    publish_into(session, HooksQueued())


MATCH_BATCH = 100
"""Changes the courier matches in one transaction."""


async def match_pending(database: Database) -> int:
    """Match changes that are waiting against their projects' hooks.

    The courier's half of hook matching, in a transaction of its own: it takes a
    batch of the changes marked ``hooks_pending`` — ``FOR UPDATE SKIP LOCKED``,
    so several processes split the backlog rather than queueing the same
    deliveries twice — queues what each earned, and clears the marks in the
    same commit. A pass that fails leaves them marked, to be matched again.

    Matching reads the card as it is *now*, not as it was at the change. The
    facts a filter needs that a later change could alter — the column a move
    arrived in — are on the change itself (``column_id`` on a ``task.moved``), so
    a card that has moved on again does not make its earlier move miss a hook.

    Returns how many changes it matched, so a caller can go round again while a
    batch comes back full.
    """
    async with database.session() as session:
        entries = list(
            await session.scalars(
                select(Activity)
                .where(Activity.hooks_pending.is_(True))
                .order_by(Activity.occurred_at, Activity.id)
                .limit(MATCH_BATCH)
                .with_for_update(skip_locked=True)
            )
        )
        hooks_by_project: dict[UUID | None, list[Hook]] = {}
        triggers = await _triggers_of(session, entries)
        for entry in entries:
            await queue_for(session, entry, hooks_by_project)
            if entry.project_id in triggers and entry.verb in ARRIVALS:
                card = await _card_of(session, entry)
                await agent_flows.fire(session, entry, triggers[entry.project_id], card.task)
            entry.hooks_pending = False
    return len(entries)


ARRIVALS = frozenset({Verb.TASK_CREATED, Verb.TASK_MOVED, Verb.TASK_UPDATED})
"""The changes that can put a card where an agent trigger is watching."""


async def _triggers_of(
    session: AsyncSession, entries: list[Activity]
) -> dict[UUID | None, list[AgentTrigger]]:
    """The agent triggers that are on, for the projects these changes are in."""
    found: dict[UUID | None, list[AgentTrigger]] = {}
    projects = {entry.project_id for entry in entries if entry.verb in ARRIVALS}
    if projects:
        for trigger in await session.scalars(
            select(AgentTrigger)
            .where(AgentTrigger.project_id.in_(projects), AgentTrigger.enabled.is_(True))
            .order_by(AgentTrigger.created_at, AgentTrigger.id)
        ):
            found.setdefault(trigger.project_id, []).append(trigger)
    return found


async def queue_for(
    session: AsyncSession,
    entry: Activity,
    hooks_by_project: dict[UUID | None, list[Hook]] | None = None,
) -> int:
    """Queue a delivery to every enabled hook on the project that this change matches.

    Returns how many were queued. Costs one query for a change on a project
    with no hooks — shared across a batch through ``hooks_by_project`` — and does
    nothing at all for a verb outside :data:`EVENTS`.
    """
    if entry.project_id is None or entry.verb not in EVENTS:
        return 0
    if "changes" in entry.payload and not entry.payload["changes"]:
        return 0

    known = hooks_by_project if hooks_by_project is not None else {}
    if entry.project_id not in known:
        known[entry.project_id] = list(
            await session.scalars(
                select(Hook).where(
                    Hook.project_id == entry.project_id,
                    Hook.enabled.is_(True),
                    Hook.manual.is_(False),
                )
            )
        )
    # Hooks as they stood when the change was made: one added since was not
    # listening, and must not be handed what happened before it existed.
    candidates = [
        hook
        for hook in known[entry.project_id]
        if (not hook.verbs or entry.verb in hook.verbs)
        and (entry.occurred_at is None or hook.created_at <= entry.occurred_at)
    ]
    if not candidates:
        return 0

    card = await _card_of(session, entry)
    matched = [hook for hook in candidates if matches(hook, entry.verb, card)]
    if not matched:
        return 0

    body = await event_body(session, entry, card)
    for hook in matched:
        session.add(
            HookDelivery(
                hook_id=hook.id,
                activity_id=entry.id,
                event=entry.verb,
                payload=body,
                next_attempt_at=now(),
                # When the change happened, not when the courier got to it, so
                # a receiver's deliveries stay in the order the changes were made.
                created_at=entry.occurred_at,
            )
        )
    return len(matched)


async def _card_of(session: AsyncSession, entry: Activity) -> Card:
    task = (
        await session.get(Task, entry.entity_id, options=card_loads())
        if entry.entity_type == EntityType.TASK and entry.entity_id is not None
        else None
    )
    changes = entry.payload.get("changes") or []
    moved_column = entry.verb == Verb.TASK_MOVED and any(
        change.get("field") == "column" for change in changes
    )
    from_column = entry.payload.get("from_column_id") if moved_column else None
    arrived = entry.payload.get("column_id") if moved_column else None
    assignee = await session.get(Person, task.assignee_id) if task is not None else None
    mentioned = (entry.payload.get("mentioned") or []) if entry.verb == Verb.TASK_COMMENTED else []
    return Card(
        task=task,
        moved_column=moved_column,
        from_column_id=UUID(from_column) if from_column else None,
        to_column_id=UUID(arrived) if arrived else (task.column_id if task is not None else None),
        assigned_to_agent=assignee is not None and assignee.is_agent,
        mentioned=frozenset(UUID(person["id"]) for person in mentioned),
    )


def matches(hook: Hook, verb: str, card: Card) -> bool:
    """Whether one hook fires for one change. See the module docstring for the rules."""
    if hook.verbs and verb not in hook.verbs:
        return False
    filtered = any(
        (
            hook.to_column_id,
            hook.from_column_id,
            hook.template_id,
            hook.task_type,
            hook.agent_only,
            hook.mentions_only,
            hook.mentioned_person_id,
        )
    )
    if not filtered:
        return True

    task = card.task
    if task is None:
        return False
    if hook.template_id is not None and task.template_id != hook.template_id:
        return False
    if hook.task_type is not None and task.type != hook.task_type:
        return False
    if hook.agent_only and not card.assigned_to_agent:
        return False
    if (hook.mentions_only or hook.mentioned_person_id is not None) and (
        verb != Verb.TASK_COMMENTED or not card.mentioned
    ):
        return False
    if hook.mentioned_person_id is not None and hook.mentioned_person_id not in card.mentioned:
        return False
    if hook.from_column_id is not None and (
        not card.moved_column or card.from_column_id != hook.from_column_id
    ):
        return False
    if hook.to_column_id is not None:
        if verb == Verb.TASK_MOVED and not card.moved_column:
            return False
        if card.to_column_id != hook.to_column_id:
            return False
    return True

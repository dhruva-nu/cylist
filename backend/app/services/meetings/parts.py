"""What one block of writes is stored as: each part, and what was there before it.

A command says what to set. What is stored says what *was* set — the comment's id,
the tick box's, the value that was replaced — because that is what taking it back
needs, and what a reader is shown.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.models.task import TaskStatus
from app.services.readmodels.meetings import MeetingPartRead, PartKind


class _Stored(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


class Named(_Stored):
    """A person as they were called then, so a reader needs no directory."""

    id: UUID
    name: str


class CommentWritten(_Stored):
    kind: Literal["comment"] = "comment"
    text: str
    comment_id: UUID | None = None
    """The comment, once there is one. Null on a part that was never applied."""


class ChecklistWritten(_Stored):
    kind: Literal["checklist"] = "checklist"
    title: str
    item_id: UUID | None = None


class DueDateSet(_Stored):
    kind: Literal["due_date"] = "due_date"
    before: date | None = None
    after: date


class AssigneeSet(_Stored):
    kind: Literal["assignee"] = "assignee"
    before: Named | None = None
    after: Named


class Standing(_Stored):
    """A card's status with everything that goes with it: a card blocked for another
    reason, or waiting on somebody else, is in another state."""

    status: TaskStatus
    reason: str = ""
    waiting_on: list[Named] = []

    def same_as(self, other: Standing) -> bool:
        return (self.status, self.reason, {person.id for person in self.waiting_on}) == (
            other.status,
            other.reason,
            {person.id for person in other.waiting_on},
        )


class StatusSet(_Stored):
    kind: Literal["status"] = "status"
    before: Standing | None = None
    after: Standing


class CardMade(_Stored):
    """A new card, with what it takes to make it again."""

    kind: Literal["card"] = "card"
    title: str
    description: str
    assignee: Named
    due_date: date | None = None


type CardPart = CommentWritten | ChecklistWritten | DueDateSet | AssigneeSet | StatusSet
"""A write to a card that exists."""

type Written = CardPart | CardMade

_stored: TypeAdapter[list[Written]] = TypeAdapter(
    list[Annotated[Written, Field(discriminator="kind")]],
    # Made of what somebody said, and errors are logged.
    config=ConfigDict(hide_input_in_errors=True),
)


def dump(parts: Sequence[Written]) -> list[dict[str, Any]]:
    """As ``MeetingChange.parts`` keeps them."""
    return [part.model_dump(mode="json") for part in parts]


def load(parts: list[dict[str, Any]]) -> list[Written]:
    return _stored.validate_python(parts)


def read(parts: Sequence[Written]) -> list[MeetingPartRead]:
    """As a reader is shown them, a new card's fields a row each."""
    return [row for part in parts for row in _rows(part)]


def _rows(part: Written) -> list[MeetingPartRead]:
    match part:
        case CommentWritten():
            return [_row(PartKind.COMMENT, text=part.text)]
        case ChecklistWritten():
            return [_row(PartKind.CHECKLIST, text=part.title)]
        case DueDateSet():
            return [_row(PartKind.DUE_DATE, before=_day(part.before), after=_day(part.after))]
        case AssigneeSet():
            before = part.before.name if part.before else None
            return [_row(PartKind.ASSIGNEE, before=before, after=part.after.name)]
        case StatusSet():
            return [
                _row(
                    PartKind.STATUS,
                    text=part.after.reason or None,
                    before=part.before.status.value if part.before else None,
                    after=part.after.status.value,
                    waiting_on=[person.name for person in part.after.waiting_on],
                )
            ]
        case CardMade():
            rows = [_row(PartKind.ASSIGNEE, after=part.assignee.name)]
            if part.due_date is not None:
                rows.append(_row(PartKind.DUE_DATE, after=_day(part.due_date)))
            return rows


def _row(
    kind: PartKind,
    *,
    text: str | None = None,
    before: str | None = None,
    after: str | None = None,
    waiting_on: list[str] | None = None,
) -> MeetingPartRead:
    return MeetingPartRead(
        kind=kind, text=text, before=before, after=after, waiting_on=waiting_on or []
    )


def _day(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None

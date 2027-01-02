"""The page a model reads a line from.

Small, whatever the size of the board, and nothing but names, titles and what was
said. Words from the room and from the board go in as values and never as part of
what the model is told to do, which is :mod:`app.voice.gemini.meeting`'s and the
same for every line.
"""

from __future__ import annotations

from typing import Any, Final

from app.models.meeting import ChangeStatus
from app.models.task import TaskStatus
from app.services.meetings.surroundings import OpenCard
from app.services.readmodels.meetings import MeetingChangeRead, MeetingPartRead, PartKind
from app.voice.meeting.deciding import Scene
from app.voice.meeting.reading import Page, agent_handle, question_handle

MAX_CARDS_SHOWN: Final = 60
MAX_PEOPLE_SHOWN: Final = 100
_LONGEST: Final = 500


def page_of(scene: Scene) -> Page:
    people = scene.around.people[:MAX_PEOPLE_SHOWN]
    return Page(
        {
            "today": f"{scene.today:%A} {scene.today.isoformat()}",
            "people_here": [person.name for person in people if person.here],
            "other_people_on_the_project": [person.name for person in people if not person.here],
            "cards": [_card(card) for card in likeliest(scene)],
            "agent_questions": [
                {"id": agent_handle(index), "card": one.reference, "asks": one.question[:_LONGEST]}
                for index, one in enumerate(scene.around.agents)
            ],
            "open_questions": [
                {
                    "id": question_handle(index),
                    "kind": asked.kind.value,
                    "asks": asked.text[:_LONGEST],
                    **({"could_be": [c.reference for c in asked.cards]} if asked.cards else {}),
                }
                for index, asked in enumerate(scene.questions)
            ],
            "earlier_lines": [
                {
                    "said": line.text,
                    "already_done": [
                        _done(change) for change in scene.before if change.line_id == line.id
                    ],
                }
                for line in scene.earlier
            ],
            "line": scene.line.text,
        }
    )


def likeliest(scene: Scene) -> list[OpenCard]:
    """The cards worth showing: the ones whose words have been said, then the ones
    touched last, which is the order they come in."""
    points = {card.id: sum(scene.talk.points_at(card, bare=True)) for card in scene.cards}
    return sorted(scene.cards, key=lambda card: -points[card.id])[:MAX_CARDS_SHOWN]


def _card(card: OpenCard) -> dict[str, Any]:
    shown: dict[str, Any] = {
        "ref": card.reference,
        "title": card.title,
        "assignee": card.assignee,
    }
    if card.due_date:
        shown["due"] = card.due_date.isoformat()
    if card.status is not TaskStatus.ACTIVE:
        shown["status"] = card.status.value
    if card.pull_requests:
        shown["pull_requests"] = [f"#{number}" for number in sorted(card.pull_requests)]
    return shown


def _done(change: MeetingChangeRead) -> str:
    said = "; ".join(_part(part) for part in change.parts)
    what = f"new card {change.task_reference}" if change.is_new_card else change.task_reference
    how = {ChangeStatus.UNDONE: " (undone since)", ChangeStatus.NOT_CHANGED: " (refused)"}
    return f"{what} '{change.task_title}': {said}{how.get(change.status, '')}"


def _part(part: MeetingPartRead) -> str:
    match part.kind:
        case PartKind.COMMENT:
            return f"comment: {part.text}"
        case PartKind.CHECKLIST:
            return f"checklist item: {part.text}"
        case PartKind.DUE_DATE:
            return f"due {part.after}"
        case PartKind.ASSIGNEE:
            return f"assigned to {part.after}"
        case PartKind.STATUS:
            return f"{part.after}: {part.text}" if part.text else f"{part.after}"

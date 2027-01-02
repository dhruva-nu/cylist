"""The commands the meetings services take.

Two callers, two halves. The HTTP layer re-exports the first
(``app.schemas.meetings``) as the bodies its routes accept. The second is what
the meeting brain hands over after reading a line: what to do, and what to ask.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, ConfigDict, Field, StringConstraints, model_validator

from app.models.meeting import TITLE_MAX_LENGTH
from app.services.commands.base import Command

MAX_PEOPLE = 100
MAX_CARD_CHOICES = 4

_Said = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
_Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TITLE_MAX_LENGTH)
]

# --- What a person sends -----------------------------------------------------


class MeetingStart(Command):
    """A meeting that begins being listened to as it is created."""

    title: _Title = Field(description="What the meeting is called.", examples=["Platform sync"])
    people: list[UUID] = Field(
        default_factory=list,
        max_length=MAX_PEOPLE,
        description=(
            "Who is here: members of the project, as whoever starts it says. Optional. "
            "Names heard in the meeting are matched against these people first."
        ),
    )
    timezone: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "The starter's IANA time zone, e.g. `Asia/Kolkata`: what a day named aloud "
            "is read in. Defaults to UTC."
        ),
    )


class AnswerChoice(StrEnum):
    """What a question is answered with."""

    PERSON = "person"
    """An `owner` question: this person takes it. Needs `person_id`."""
    CARD = "card"
    """A `card` question: it is about this one. Needs `task_id`."""
    SEND = "send"
    """An `agent` question: send the answer."""
    LEAVE_OUT = "leave_out"
    """Any question: "Not a task", "None of these", "Not now"."""


class MeetingAnswer(Command):
    """The answer to a question. Which choices it takes depends on its `kind`."""

    choice: AnswerChoice = Field(
        description=(
            "`person` (with `person_id`) for an `owner` question, `card` (with `task_id`) "
            "for a `card` question, `send` for an `agent` question, and `leave_out` for any."
        )
    )
    person_id: UUID | None = Field(
        default=None, description="Any member of the project, here or not. With `person` only."
    )
    task_id: UUID | None = Field(
        default=None, description="One of the question's `cards`. With `card` only."
    )

    @model_validator(mode="after")
    def _names_what_it_picks(self) -> Self:
        if (self.choice is AnswerChoice.PERSON) != (self.person_id is not None):
            raise ValueError("person_id goes with the choice `person`, and only with it")
        if (self.choice is AnswerChoice.CARD) != (self.task_id is not None):
            raise ValueError("task_id goes with the choice `card`, and only with it")
        return self


# --- What the brain hands over -------------------------------------------------
#
# Everything a meeting may do is a class here. Moving, finishing, cancelling and
# deleting cards are not, so there is nothing to ask for them with.


class _Heard(Command):
    """Something made of what somebody said, which an error must not repeat: errors
    are logged, and what was said is kept only in the meeting's lines."""

    model_config = ConfigDict(hide_input_in_errors=True)


class CommentPart(_Heard):
    kind: Literal["comment"] = "comment"
    text: _Said
    """What was said about the card. The meeting's name is put in front of it."""


class ChecklistPart(_Heard):
    kind: Literal["checklist"] = "checklist"
    title: _Title


class DueDatePart(_Heard):
    kind: Literal["due_date"] = "due_date"
    due_date: date


class AssigneePart(_Heard):
    kind: Literal["assignee"] = "assignee"
    person_id: UUID


class BlockedPart(_Heard):
    kind: Literal["blocked"] = "blocked"
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    waiting_on: list[UUID] = Field(default_factory=list)


class UnblockedPart(_Heard):
    kind: Literal["unblocked"] = "unblocked"


Part = Annotated[
    CommentPart | ChecklistPart | DueDatePart | AssigneePart | BlockedPart | UnblockedPart,
    Field(discriminator="kind"),
]


def _set_once(parts: list[Part]) -> list[Part]:
    """A card has one due date, one assignee and one status, so a block that sets
    any of them twice has no meaning to apply, or to undo."""
    settles = [
        "status" if part.kind in ("blocked", "unblocked") else part.kind
        for part in parts
        if part.kind not in ("comment", "checklist")
    ]
    if len(settles) != len(set(settles)):
        raise ValueError("a block sets the due date, the assignee and the status once each")
    return parts


Parts = Annotated[list[Part], Field(min_length=1, max_length=20), AfterValidator(_set_once)]


class _Outcome(_Heard):
    quote: str | None = None
    """The words in the line this came from, exactly as they are in it. Words that
    are not in it highlight nothing."""

    settles: UUID | None = None
    """The open question of the same meeting that this settles, usually one an
    earlier line raised: "Someone should check the certificate." "Rahul will." It is
    closed with whatever this does, and nothing is done if somebody has answered it
    first. A question may settle one too, by being the better one to ask."""

    def asked(self) -> dict[str, Any]:
        """What to keep of this. Not the quote, which is somebody's words: those are
        kept in the line alone, so that deleting it deletes them. And not what it
        settles, which is no part of what was said. So whoever reads a line again
        because it has grown must name the question again, although it is closed by
        then: if what settled it is replaced and nothing names it, it is open again."""
        return self.model_dump(mode="json", exclude={"quote", "settles"})


class CardChange(_Outcome):
    """Write these things to a card that exists."""

    outcome: Literal["card_change"] = "card_change"
    task_id: UUID
    parts: Parts


class NewCard(_Outcome):
    """A card for somebody who was named. There is no leaving the name out:
    a card nobody took is an :class:`OwnerQuestion`."""

    outcome: Literal["new_card"] = "new_card"
    title: _Title
    description: _Said | None = None
    assignee_id: UUID
    due_date: date | None = None


class OwnerQuestion(_Outcome):
    """A task nobody was named for."""

    outcome: Literal["owner_question"] = "owner_question"
    title: _Title
    description: _Said | None = None
    due_date: date | None = None


class CardQuestion(_Outcome):
    """Something for a card, when two or more fit or none clearly does."""

    outcome: Literal["card_question"] = "card_question"
    candidates: list[UUID] = Field(min_length=1, max_length=MAX_CARD_CHOICES)
    parts: Parts
    only_which: bool = False
    """What to write was said plainly, and which card is all there is to ask. Only then
    may naming one settle it: otherwise a person says yes to the rest as well."""


class AgentQuestion(_Outcome):
    """An answer that was heard for an agent's open question."""

    outcome: Literal["agent_question"] = "agent_question"
    task_id: UUID
    prompt_id: UUID
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


Outcome = Annotated[
    CardChange | NewCard | OwnerQuestion | CardQuestion | AgentQuestion,
    Field(discriminator="outcome"),
]
"""One thing a line led to. A line that was small talk leads to none."""

Question = Annotated[OwnerQuestion | CardQuestion | AgentQuestion, Field(discriminator="outcome")]

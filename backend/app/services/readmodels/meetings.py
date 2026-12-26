"""What the meetings services return.

Plain values the services build and hand back. The HTTP layer re-exports them
(``app.schemas.meetings``) as the responses its routes declare.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import Field

from app.models.meeting import (
    ChangeStatus,
    LineState,
    MeetingPhase,
    PauseReason,
    QuestionKind,
    QuestionStatus,
)
from app.services.readmodels.base import ReadModel


class MeetingPersonRead(ReadModel):
    """A person as a meeting shows them: a name and its colour."""

    id: UUID
    name: str
    colour: str


class MeetingRead(ReadModel):
    """One meeting, as a list shows it and as its page heads it."""

    id: UUID
    project_id: UUID
    project_key: str
    title: str
    phase: MeetingPhase
    pause_reason: PauseReason | None = Field(description="Why, while `phase` is `paused`.")
    started_by: MeetingPersonRead | None = Field(
        description="Who started it: the only person who may pause and resume it, and one "
        "of those who may end or delete it. The others are the project's admins."
    )
    people: list[MeetingPersonRead] = Field(
        description="Who is here, as whoever started it said. Not something that was heard."
    )
    timezone: str = Field(description="The starter's, which days named aloud were read in.")
    started_at: datetime
    ended_at: datetime | None
    listened_ms: int = Field(
        description="Time spent listening, in milliseconds, at the moment of this response. "
        "While `phase` is `live` a client keeps counting from it; otherwise it stands still."
    )
    change_count: int = Field(
        description="Changes that stand, leaving out undone and refused ones. A new card "
        "is one; any other block counts each thing it wrote."
    )
    card_count: int = Field(description="How many cards those changes are on.")
    open_question_count: int
    transcript_deleted_at: datetime | None = Field(
        description="When the lines were deleted for being old. Null while they are kept."
    )


class MeetingLineRead(ReadModel):
    """One stretch of speech, which may hold more than one voice.

    There is no field for who spoke: one microphone cannot tell.
    """

    id: UUID
    heard_ms: int = Field(
        description="Where the meeting's clock stood when it was said, in milliseconds."
    )
    text: str
    state: LineState = Field(
        description="`checking` until it has been read for things to do; `not_checked` if "
        "it could not be, in which case nothing was done about it."
    )


class PartKind(StrEnum):
    COMMENT = "comment"
    CHECKLIST = "checklist"
    DUE_DATE = "due_date"
    ASSIGNEE = "assignee"
    STATUS = "status"


class MeetingPartRead(ReadModel):
    """One row of a change: what was written, and what was there before."""

    kind: PartKind
    text: str | None = Field(
        description="A `comment`'s words as they are on the card, a `checklist` item's "
        "title, or the reason a `status` was given."
    )
    before: str | None = Field(
        description="What it said before: a date as `YYYY-MM-DD`, a person's name, or a "
        "status. Null where there was nothing, and on a `comment` or `checklist`."
    )
    after: str | None = Field(description="What it says now, in the same form.")
    waiting_on: list[str] = Field(description="For a `status` of `blocked`, who by name.")


class MeetingChangeRead(ReadModel):
    """One block: some writes to one card that are undone and put back together."""

    id: UUID
    meeting_id: UUID
    line_id: UUID | None = Field(
        description="The line it was heard in. Null once the lines have been deleted."
    )
    question_id: UUID | None = Field(
        description="The question it answered or settled, if it was asked about first."
    )
    heard_ms: int = Field(description="For 'Heard at 2:05', whether or not the line is kept.")
    quote: str | None = Field(
        description="The words in the line that led to this, exactly as they are in its `text`."
    )
    status: ChangeStatus
    reason: str | None = Field(description="Why, for one that is `not_changed`.")
    is_new_card: bool
    task_id: UUID | None = Field(
        description="The card. Null when it has been deleted, or was never made."
    )
    task_reference: str | None
    task_title: str
    parts: list[MeetingPartRead]
    undone_with: UUID | None = Field(
        description="Set when this is undone only because the change that made its card is. "
        "Neither Undo nor Put back applies to it: it follows that change."
    )
    undone_by: MeetingPersonRead | None
    undone_at: datetime | None


class MeetingCardRead(ReadModel):
    id: UUID
    reference: str
    title: str


class MeetingQuestionRead(ReadModel):
    """Something Cylist would not do without asking."""

    id: UUID
    meeting_id: UUID
    line_id: UUID | None
    heard_ms: int
    quote: str | None
    kind: QuestionKind
    status: QuestionStatus = Field(
        description="`settled` when something said later in the meeting decided it, so nobody "
        "pressed anything: `answered_by` is null, and it can be neither answered nor asked again."
    )
    text: str = Field(
        description="The question in words: \"Nobody took this one. Add 'Check the staging "
        "certificate'?\", 'Which card is this about?', or 'Is this about LAB-3?' if there is "
        "only one it could be, and 'Tell the agent: page #ops?'."
    )
    title: str | None = Field(description="For `owner`, what the new card would be called.")
    due_date: date | None = Field(description="For `owner`, the date that was heard, if any.")
    people: list[MeetingPersonRead] = Field(
        description="For `owner`, who is here. Any other member may be picked too."
    )
    cards: list[MeetingCardRead] = Field(
        description="For `card`, the cards to pick from. For `agent`, the one it is on."
    )
    parts: list[MeetingPartRead] = Field(
        description="For `card`, what would be written to the card that is picked."
    )
    answer: str | None = Field(
        description="What was picked, in words: a person's name, a card's reference, `Sent`. "
        "Null on one that is `settled` by a better question."
    )
    answered_by: MeetingPersonRead | None
    answered_at: datetime | None
    change_id: UUID | None = Field(
        description="The change that came of the answer, or that settled it, if one did."
    )
    replaced_by: UUID | None = Field(
        description="For one that is `settled`, the later question asked instead of it, if that "
        "is what settled it."
    )


class MeetingVoice(ReadModel):
    """What a browser needs to put its microphone on the line."""

    voice_session_id: UUID
    connection: dict[str, Any] = Field(
        description="Handed to the voice client as it is. Short-lived, and for this session alone."
    )


class MeetingStarted(ReadModel):
    """A meeting that has begun listening, and the voice session it listens through."""

    meeting: MeetingRead
    voice: MeetingVoice

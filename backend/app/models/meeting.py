"""Meetings: what was said in a room, and what Cylist did about it.

One microphone in the room, one person who started it, and a list of *lines* —
stretches of speech turned into text. A line says when it was heard and what was
said, and never who said it: one microphone cannot tell voices apart, so there
is no column a guess could be written in.

What a line led to hangs off it. A *change* is one block of writes to one card,
undone and put back as a whole; a *question* is something Cylist would not do
without asking. Both keep the moment they were heard themselves rather than
reading it through the line, because the words are deleted a while after the
meeting ends (:func:`app.services.retention.forget_meeting_lines`) and the list
of what changed is not.

A meeting outlives its voice sessions: each pause ends one and each resume starts
another, so ``voice_session_id`` is only the latest. It is an id and not a foreign
key — the session's row belongs to the voice services, and nothing here needs it
to still exist.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.person import Person
from app.models.project import Project

TITLE_MAX_LENGTH = 200
TURN_KEY_MAX_LENGTH = 200


class MeetingPhase(StrEnum):
    """Where a meeting has got to. One not started yet does not exist."""

    LIVE = "live"
    """Being listened to."""

    PAUSED = "paused"
    """Nothing is being heard, and it can be resumed."""

    ENDED = "ended"
    """Over. Its changes can still be undone and its questions answered."""


class PauseReason(StrEnum):
    """Why nothing is being heard, for a page that has to say so."""

    PRESSED = "pressed"
    """Whoever started it pressed Pause."""

    CONNECTION_LOST = "connection_lost"
    """The voice session dropped, or the page that held it was closed."""

    TIME_LIMIT = "time_limit"
    """The voice session reached the longest one may last."""


class LineState(StrEnum):
    """Whether what was said has been read for things to do."""

    CHECKING = "checking"
    CHECKED = "checked"
    NOT_CHECKED = "not_checked"
    """The language model could not read it. The words are kept, and nothing was done."""


class ChangeStatus(StrEnum):
    """What became of one block of writes."""

    APPLIED = "applied"
    UNDONE = "undone"
    NOT_CHANGED = "not_changed"
    """The server refused it, and ``reason`` says why. Nothing was written."""


class QuestionKind(StrEnum):
    """What Cylist is asking."""

    OWNER = "owner"
    """A task nobody was named for: whose is it?"""

    CARD = "card"
    """Something about a card, and not clear which."""

    AGENT = "agent"
    """An answer to an agent that is waiting: send it?"""


class QuestionStatus(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    LEFT_OUT = "left_out"
    """Not a task, none of these, not now. Can be asked again."""
    SETTLED = "settled"
    """By something said later in the meeting, and not by anybody pressing anything."""


def _enum(python_type: type[StrEnum], name: str) -> Enum:
    """Values in a VARCHAR plus a CHECK, never a native type — see ``app.models.task``."""
    return Enum(
        python_type,
        name=name,
        native_enum=False,
        create_constraint=True,
        values_callable=lambda enum: [member.value for member in enum],
    )


def _uuid(*args: Any, **kwargs: Any) -> Any:
    return mapped_column(postgresql.UUID(as_uuid=True), *args, **kwargs)


class Meeting(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "meeting"
    __table_args__ = (
        # A project's meetings, newest first, a page at a time.
        Index("ix_meeting_project_id_started_at_id", "project_id", "started_at", "id"),
        # One microphone, one meeting: a person who is being listened to in one
        # cannot start another, whichever tab or process asks.
        Index(
            "ix_meeting_live_started_by_id",
            "started_by_id",
            unique=True,
            postgresql_where=sql_text("phase = 'live'"),
        ),
        # What the sweep for forgotten pauses reads, and what a voice session
        # that has ended finds its meeting by.
        Index("ix_meeting_paused_at", "paused_at", postgresql_where=sql_text("phase = 'paused'")),
        Index("ix_meeting_voice_session_id", "voice_session_id"),
        # The meetings that ended and still have their words.
        Index(
            "ix_meeting_transcript_kept",
            "ended_at",
            postgresql_where=sql_text("phase = 'ended' AND transcript_deleted_at IS NULL"),
        ),
        CheckConstraint(
            "(phase = 'live') = (listening_since IS NOT NULL)", name="live_is_listening"
        ),
        CheckConstraint("(phase = 'paused') = (paused_at IS NOT NULL)", name="paused_has_moment"),
        CheckConstraint(
            "(phase = 'paused') = (pause_reason IS NOT NULL)", name="paused_has_reason"
        ),
        CheckConstraint("(phase = 'ended') = (ended_at IS NOT NULL)", name="ended_has_moment"),
        CheckConstraint("listened_ms >= 0", name="listened_not_negative"),
    )

    project_id: Mapped[UUID] = _uuid(ForeignKey("project.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(TITLE_MAX_LENGTH), nullable=False)

    started_by_id: Mapped[UUID | None] = _uuid(ForeignKey("person.id", ondelete="SET NULL"))
    """Who started it, and so the one person who may pause and resume it."""

    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    """The starter's, as an IANA key: what "Tuesday" is read in."""

    phase: Mapped[MeetingPhase] = mapped_column(
        _enum(MeetingPhase, "meeting_phase"), nullable=False
    )

    voice_session_id: Mapped[UUID | None] = _uuid()
    """The voice session it was last heard through. Kept after a pause, because
    the last words said before it may still be on their way."""

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    listened_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    """Time spent listening, up to the last pause. While the meeting is live the
    clock is this plus the time since ``listening_since``."""

    listening_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pause_reason: Mapped[PauseReason | None] = mapped_column(
        _enum(PauseReason, "meeting_pause_reason")
    )

    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When listening last stopped, by a pause or by the end. Words heard before
    this through the same voice session still belong here; words after do not."""

    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    transcript_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When the lines were deleted for being old, so a page can say so rather
    than show a meeting in which nobody spoke."""

    line_counter: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    """Lines ever recorded, which is the next one's ``position``."""

    change_counter: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    """Times a block was applied or put back, which is the next one's ``applied_seq``."""

    project: Mapped[Project] = relationship(lazy="selectin")
    started_by: Mapped[Person | None] = relationship(lazy="selectin")
    people: Mapped[list[Person]] = relationship(
        secondary="meeting_person", order_by=Person.name, lazy="selectin"
    )
    """Who is here, as whoever started it said. A claim, not something heard."""


class MeetingPerson(Base):
    __tablename__ = "meeting_person"

    meeting_id: Mapped[UUID] = _uuid(ForeignKey("meeting.id", ondelete="CASCADE"), primary_key=True)
    person_id: Mapped[UUID] = _uuid(ForeignKey("person.id", ondelete="CASCADE"), primary_key=True)


class MeetingLine(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One stretch of speech. It may hold more than one voice."""

    __tablename__ = "meeting_line"
    __table_args__ = (
        # A turn delivered again, or again with more words, is the same line.
        UniqueConstraint("meeting_id", "voice_session_id", "turn_key", name="uq_meeting_line_turn"),
        UniqueConstraint("meeting_id", "position", name="uq_meeting_line_position"),
        CheckConstraint("heard_ms >= 0", name="heard_not_negative"),
    )

    meeting_id: Mapped[UUID] = _uuid(ForeignKey("meeting.id", ondelete="CASCADE"), nullable=False)
    voice_session_id: Mapped[UUID] = _uuid(nullable=False)
    turn_key: Mapped[str] = mapped_column(String(TURN_KEY_MAX_LENGTH), nullable=False)
    """What the voice service calls the stretch of speech, unique in its session."""

    position: Mapped[int] = mapped_column(Integer, nullable=False)
    """The order lines were first heard in. Handed out by ``Meeting.line_counter``
    and never changed, so a page that has read up to one line misses none after it."""

    heard_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    """Where the meeting's clock stood when the speech began."""

    text: Mapped[str] = mapped_column(Text, nullable=False)

    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    """Goes up when the words are replaced, so what was read out of the shorter
    version can be told from what was read out of this one."""

    state: Mapped[LineState] = mapped_column(
        _enum(LineState, "meeting_line_state"), nullable=False, default=LineState.CHECKING
    )


class MeetingQuestion(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "meeting_question"
    __table_args__ = (
        UniqueConstraint("line_id", "revision", "ordinal", name="uq_meeting_question_outcome"),
        Index("ix_meeting_question_meeting_id_heard_ms_id", "meeting_id", "heard_ms", "id"),
        # What a longer version of a line looks for, and what deleting a line or a
        # question has the database look for.
        Index("ix_meeting_question_settled_line_id", "settled_line_id"),
        Index("ix_meeting_question_replaces_id", "replaces_id"),
    )

    meeting_id: Mapped[UUID] = _uuid(ForeignKey("meeting.id", ondelete="CASCADE"), nullable=False)
    line_id: Mapped[UUID | None] = _uuid(ForeignKey("meeting_line.id", ondelete="SET NULL"))
    revision: Mapped[int | None] = mapped_column(Integer)
    ordinal: Mapped[int | None] = mapped_column(Integer)
    """Which outcome of that reading of the line this is, as on :class:`MeetingChange`."""

    heard_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    quote_start: Mapped[int | None] = mapped_column(Integer)
    quote_end: Mapped[int | None] = mapped_column(Integer)

    kind: Mapped[QuestionKind] = mapped_column(
        _enum(QuestionKind, "meeting_question_kind"), nullable=False
    )
    status: Mapped[QuestionStatus] = mapped_column(
        _enum(QuestionStatus, "meeting_question_status"),
        nullable=False,
        default=QuestionStatus.OPEN,
    )

    asks: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    """What was asked: one of the question commands in
    :mod:`app.services.commands.meetings`, whole, so that answering does exactly
    what was offered."""

    answer: Mapped[str | None] = mapped_column(String(300))
    """What was picked, in words: a person's name, a card's reference, "Sent"."""

    settled_line_id: Mapped[UUID | None] = _uuid(ForeignKey("meeting_line.id", ondelete="SET NULL"))
    """While this is settled, the later line that did it: if that line goes on and no
    longer says so, this is open again."""

    replaces_id: Mapped[UUID | None] = _uuid(ForeignKey("meeting_question.id", ondelete="SET NULL"))
    """The earlier question this was asked instead of, once more had been said."""

    answered_by_id: Mapped[UUID | None] = _uuid(ForeignKey("person.id", ondelete="SET NULL"))
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    answered_by: Mapped[Person | None] = relationship(lazy="selectin")


class MeetingChange(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One block: some writes to one card that stand or fall together."""

    __tablename__ = "meeting_change"
    __table_args__ = (
        # What makes applying safe to repeat: one outcome of one reading of one
        # line is one row, however many times it is delivered.
        UniqueConstraint("line_id", "revision", "ordinal", name="uq_meeting_change_outcome"),
        Index("ix_meeting_change_meeting_id_heard_ms_id", "meeting_id", "heard_ms", "id"),
        # Deleting a card has to find these to let go of it.
        Index("ix_meeting_change_task_id", "task_id"),
        Index("ix_meeting_change_question_id", "question_id"),
        # Undoing a new card reads the changes made to it, and deleting a meeting
        # has the database look for both kinds of reference, once per change.
        Index("ix_meeting_change_new_card_id", "new_card_id"),
        Index("ix_meeting_change_undone_with_id", "undone_with_id"),
        CheckConstraint(
            "(status = 'not_changed') = (applied_seq IS NULL)", name="applied_has_sequence"
        ),
        CheckConstraint("jsonb_typeof(parts) = 'array'", name="parts_array"),
    )

    meeting_id: Mapped[UUID] = _uuid(ForeignKey("meeting.id", ondelete="CASCADE"), nullable=False)
    line_id: Mapped[UUID | None] = _uuid(ForeignKey("meeting_line.id", ondelete="SET NULL"))
    revision: Mapped[int | None] = mapped_column(Integer)
    ordinal: Mapped[int | None] = mapped_column(Integer)
    """Which outcome of that reading of the line this is, counting from zero. Null
    on a change made by answering a question, where the question is what stops it
    being made twice, and on one the line no longer says but that has to stay."""

    question_id: Mapped[UUID | None] = _uuid(ForeignKey("meeting_question.id", ondelete="SET NULL"))
    """The question this answered or settled. A line's own change has ``asks`` as
    well; one that came of somebody's answer does not."""

    heard_ms: Mapped[int] = mapped_column(Integer, nullable=False)

    quote_start: Mapped[int | None] = mapped_column(Integer)
    quote_end: Mapped[int | None] = mapped_column(Integer)
    """Which part of the line led to this, as positions in its text. Positions
    and not the words, because words that were said are kept in one place only —
    the line — so that deleting it deletes them."""

    task_id: Mapped[UUID | None] = _uuid(ForeignKey("task.id", ondelete="SET NULL"))
    """The card, while there is one."""

    task_reference: Mapped[str | None] = mapped_column(String(40))
    task_title: Mapped[str] = mapped_column(String(200), nullable=False)
    """The card as it was called, for when it has gone."""

    is_new_card: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    new_card_id: Mapped[UUID | None] = _uuid(ForeignKey("meeting_change.id", ondelete="SET NULL"))
    """For a change to a card this meeting itself made: the change that made it.
    It is what "struck through with it" follows, and how the change finds the
    card again after an undo and a put back have given it a new reference."""

    undone_with_id: Mapped[UUID | None] = _uuid(
        ForeignKey("meeting_change.id", ondelete="SET NULL")
    )
    """Set while this is undone only because the card it was made to was."""

    status: Mapped[ChangeStatus] = mapped_column(
        _enum(ChangeStatus, "meeting_change_status"), nullable=False
    )
    reason: Mapped[str | None] = mapped_column(Text)

    asks: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    """What was read out of the line, as it was handed over, so that a longer
    version of the same words can be told from a different instruction. Null on
    a change made by answering a question."""

    parts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    """What was written, part by part, with what was there before: the documents
    in :mod:`app.services.meetings.parts`. Owned by this row and read only with
    it, which is why they are not rows of their own."""

    applied_seq: Mapped[int | None] = mapped_column(Integer)
    """The order blocks were applied or put back in, across the meeting. Which of
    two that set the same field came last is this, not when they were heard."""

    applied_by_id: Mapped[UUID | None] = _uuid(ForeignKey("person.id", ondelete="SET NULL"))
    undone_by_id: Mapped[UUID | None] = _uuid(ForeignKey("person.id", ondelete="SET NULL"))
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    undone_by: Mapped[Person | None] = relationship(lazy="selectin", foreign_keys=[undone_by_id])

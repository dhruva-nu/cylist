"""Voice: who is talking to Cylist, and the change waiting for their yes.

Two processes read and write these. The app starts and ends sessions; the voice
worker (:mod:`app.voice`) answers them. They share nothing in memory, so
whatever one has to know of the other is here: that a session is over, that a
change was confirmed by the button rather than aloud.

**What was said is in neither table.** A session row is ids and times.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin


class VoiceKind(StrEnum):
    """What the session is for, which decides which brain answers it."""

    BOARD = "board"
    """One person asking about the board, and answered aloud."""

    MEETING = "meeting"
    """A room being listened to. Nothing is ever said back."""


class VoiceEndReason(StrEnum):
    """Why a session stopped."""

    USER = "user"
    """The person ended it."""

    REPLACED = "replaced"
    """The same person started another, in this tab or a different one."""

    SIGNED_OUT = "signed_out"
    """The credential it was started with stopped being good: signed out,
    revoked, expired, or the person archived."""

    IDLE = "idle"
    """Nobody said anything for long enough."""

    LIMIT = "limit"
    """It reached the longest a session may run."""

    CLOSED = "closed"
    """The call ended at the other end: the page went away, or its connection."""

    LOST = "lost"
    """Nobody reported it still running: it was never answered, or the worker
    holding it died."""

    WORKER_STOPPED = "worker_stopped"
    """The voice worker was shut down under it, as a deploy does."""

    FAILED = "failed"
    """The brain could not carry on."""


class VoiceProposalKind(StrEnum):
    """The writes board voice can make, and there are no others."""

    MOVE_CARD = "move_card"
    COMMENT = "comment"
    CREATE_CARD = "create_card"
    ANSWER_AGENT = "answer_agent"
    UNBLOCK_CARD = "unblock_card"
    RUN_AGENT = "run_agent"
    RUN_WORKFLOW = "run_workflow"
    APPROVE_STEP = "approve_step"


class VoiceProposalStatus(StrEnum):
    WAITING = "waiting"
    """Read back, and not answered yet."""

    CONFIRMED = "confirmed"
    """Said yes to, and made."""

    CANCELLED = "cancelled"
    """Dropped: a no, a newer request, the session ending, or the server
    refusing the write."""

    STALE = "stale"
    """Said yes to, but what was read back was no longer true, so not made."""


class VoiceDecider(StrEnum):
    VOICE = "voice"
    BUTTON = "button"


def _enum(kind: type[StrEnum], name: str) -> Enum:
    """A VARCHAR with a CHECK, as every enum here is stored."""
    return Enum(
        kind,
        name=name,
        native_enum=False,
        create_constraint=True,
        values_callable=lambda enum: [member.value for member in enum],
        length=20,
    )


class VoiceSession(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "voice_sessions"
    __table_args__ = (
        # One live session per person, decided here rather than by a check that
        # two tabs could both pass.
        Index(
            "uq_voice_sessions_live_person_id",
            "person_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index("ix_voice_sessions_person_id", "person_id"),
        Index("ix_voice_sessions_token_id", "token_id"),
        Index("ix_voice_sessions_project_id", "project_id"),
        Index("ix_voice_sessions_meeting_id", "meeting_id"),
        CheckConstraint(
            "(kind = 'meeting') = (meeting_id IS NOT NULL)", name="meeting_names_its_meeting"
        ),
        CheckConstraint("(ended_at IS NULL) = (end_reason IS NULL)", name="ended_says_why"),
    )

    person_id: Mapped[UUID] = mapped_column(
        postgresql.UUID(as_uuid=True),
        ForeignKey("person.id", ondelete="CASCADE"),
        nullable=False,
    )

    token_id: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("api_token.id", ondelete="SET NULL")
    )
    """The credential it was started with. The session may do nothing once this
    is revoked, so signing out ends it wherever it is running."""

    kind: Mapped[VoiceKind] = mapped_column(_enum(VoiceKind, "voice_kind"), nullable=False)

    project_id: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("project.id", ondelete="CASCADE")
    )
    """The meeting's project. Board voice reaches every project its person is on."""

    meeting_id: Mapped[UUID | None] = mapped_column(postgresql.UUID(as_uuid=True))

    voqalize_session_id: Mapped[str | None] = mapped_column(String(64))
    """Voqalize's own id for the call. The worker answers no other call that
    names this row, and it is what to quote when asking Voqalize about one."""

    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    """What the starting credential allowed. Never more than that, whatever
    becomes of the credential afterwards."""

    tz: Mapped[str] = mapped_column(String(64), nullable=False)
    """The IANA zone "today" and "Tuesday" are read in."""

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When the worker last said it was still holding the call; null until it
    first answers. What tells a session that is running from a row that a dead
    process, or a page that never connected, left open."""

    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_reason: Mapped[VoiceEndReason | None] = mapped_column(
        _enum(VoiceEndReason, "voice_end_reason")
    )


class VoiceProposal(Base, UUIDPrimaryKeyMixin):
    """One change read back to a person, and what became of it."""

    __tablename__ = "voice_proposals"
    __table_args__ = (
        # Only one change waits at a time, so "yes" can only mean one thing.
        Index(
            "uq_voice_proposals_waiting_voice_session_id",
            "voice_session_id",
            unique=True,
            postgresql_where=text("status = 'waiting'"),
        ),
        Index("ix_voice_proposals_voice_session_id", "voice_session_id"),
        CheckConstraint("(status = 'waiting') = (decided_at IS NULL)", name="decided_says_when"),
    )

    voice_session_id: Mapped[UUID] = mapped_column(
        postgresql.UUID(as_uuid=True),
        ForeignKey("voice_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )

    kind: Mapped[VoiceProposalKind] = mapped_column(
        _enum(VoiceProposalKind, "voice_proposal_kind"), nullable=False
    )

    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    """The change itself. Emptied when it is not made: a comment nobody agreed
    to is not kept."""

    precondition: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    """How things stood when it was read back, which the yes was said to."""

    read_back_turn: Mapped[int] = mapped_column(Integer, nullable=False)
    """The turn of the call it was read back in. A spoken yes counts only from
    a later one, so one sentence can never both ask and confirm."""

    status: Mapped[VoiceProposalStatus] = mapped_column(
        _enum(VoiceProposalStatus, "voice_proposal_status"),
        nullable=False,
        default=VoiceProposalStatus.WAITING,
    )

    decided_by: Mapped[VoiceDecider | None] = mapped_column(_enum(VoiceDecider, "voice_decider"))
    """How the person answered. Null when nobody did: a newer request took its
    place, or the session ended."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

"""Meetings: what was said in a room, what was done about it, and what was asked.

``meeting_line`` holds what was said, with when and never by whom: one
microphone cannot tell. A stretch of speech is one line however often the voice
service delivers it, which its unique key over the meeting, the voice session and
the service's own name for the turn holds to.

``meeting_change`` is one block of writes to one card, with what each replaced,
so that it can be undone and put back whole. ``meeting_question`` is what was
asked instead of done. Both let go of their line when it is deleted, which
retention does a while after the meeting ends, and of their card when it is.

``meeting.voice_session_id`` and ``meeting_line.voice_session_id`` are ids and
not foreign keys: a session belongs to the voice services, and nothing here
needs its row to outlive it. ``ix_meeting_live_started_by_id`` is what stops one
person being listened to in two meetings at once.

Downgrading drops all of it. Cards keep what meetings did to them, and the
activity trail still says which meeting it was.

Revision ID: 0056
Revises: 0055
Created: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "meeting",
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("started_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column(
            "phase",
            sa.Enum(
                "live",
                "paused",
                "ended",
                name="meeting_phase",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("voice_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("listened_ms", sa.Integer(), nullable=False),
        sa.Column("listening_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "pause_reason",
            sa.Enum(
                "pressed",
                "connection_lost",
                "time_limit",
                name="meeting_pause_reason",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("transcript_deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("line_counter", sa.Integer(), nullable=False),
        sa.Column("change_counter", sa.Integer(), nullable=False),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(phase = 'ended') = (ended_at IS NOT NULL)", name=op.f("ck_meeting_ended_has_moment")
        ),
        sa.CheckConstraint(
            "(phase = 'live') = (listening_since IS NOT NULL)",
            name=op.f("ck_meeting_live_is_listening"),
        ),
        sa.CheckConstraint(
            "(phase = 'paused') = (pause_reason IS NOT NULL)",
            name=op.f("ck_meeting_paused_has_reason"),
        ),
        sa.CheckConstraint(
            "(phase = 'paused') = (paused_at IS NOT NULL)",
            name=op.f("ck_meeting_paused_has_moment"),
        ),
        sa.CheckConstraint("listened_ms >= 0", name=op.f("ck_meeting_listened_not_negative")),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name=op.f("fk_meeting_project_id_project"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["started_by_id"],
            ["person.id"],
            name=op.f("fk_meeting_started_by_id_person"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meeting")),
    )
    op.create_index(
        "ix_meeting_live_started_by_id",
        "meeting",
        ["started_by_id"],
        unique=True,
        postgresql_where=sa.text("phase = 'live'"),
    )
    op.create_index(
        "ix_meeting_paused_at",
        "meeting",
        ["paused_at"],
        unique=False,
        postgresql_where=sa.text("phase = 'paused'"),
    )
    op.create_index(
        "ix_meeting_project_id_started_at_id",
        "meeting",
        ["project_id", "started_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_meeting_transcript_kept",
        "meeting",
        ["ended_at"],
        unique=False,
        postgresql_where=sa.text("phase = 'ended' AND transcript_deleted_at IS NULL"),
    )
    op.create_index("ix_meeting_voice_session_id", "meeting", ["voice_session_id"], unique=False)
    op.create_table(
        "meeting_line",
        sa.Column("meeting_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("voice_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("turn_key", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("heard_ms", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "checking",
                "checked",
                "not_checked",
                name="meeting_line_state",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("heard_ms >= 0", name=op.f("ck_meeting_line_heard_not_negative")),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meeting.id"],
            name=op.f("fk_meeting_line_meeting_id_meeting"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meeting_line")),
        sa.UniqueConstraint("meeting_id", "position", name="uq_meeting_line_position"),
        sa.UniqueConstraint(
            "meeting_id", "voice_session_id", "turn_key", name="uq_meeting_line_turn"
        ),
    )
    op.create_table(
        "meeting_person",
        sa.Column("meeting_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("person_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meeting.id"],
            name=op.f("fk_meeting_person_meeting_id_meeting"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["person.id"],
            name=op.f("fk_meeting_person_person_id_person"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("meeting_id", "person_id", name=op.f("pk_meeting_person")),
    )
    op.create_table(
        "meeting_question",
        sa.Column("meeting_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("line_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=True),
        sa.Column("ordinal", sa.Integer(), nullable=True),
        sa.Column("heard_ms", sa.Integer(), nullable=False),
        sa.Column("quote_start", sa.Integer(), nullable=True),
        sa.Column("quote_end", sa.Integer(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "owner",
                "card",
                "agent",
                name="meeting_question_kind",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "open",
                "answered",
                "left_out",
                "settled",
                name="meeting_question_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("asks", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("answer", sa.String(length=300), nullable=True),
        sa.Column("settled_line_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("replaces_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("answered_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["answered_by_id"],
            ["person.id"],
            name=op.f("fk_meeting_question_answered_by_id_person"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["line_id"],
            ["meeting_line.id"],
            name=op.f("fk_meeting_question_line_id_meeting_line"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meeting.id"],
            name=op.f("fk_meeting_question_meeting_id_meeting"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["replaces_id"],
            ["meeting_question.id"],
            name=op.f("fk_meeting_question_replaces_id_meeting_question"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["settled_line_id"],
            ["meeting_line.id"],
            name=op.f("fk_meeting_question_settled_line_id_meeting_line"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meeting_question")),
        sa.UniqueConstraint("line_id", "revision", "ordinal", name="uq_meeting_question_outcome"),
    )
    op.create_index(
        "ix_meeting_question_meeting_id_heard_ms_id",
        "meeting_question",
        ["meeting_id", "heard_ms", "id"],
        unique=False,
    )
    op.create_index(
        "ix_meeting_question_replaces_id", "meeting_question", ["replaces_id"], unique=False
    )
    op.create_index(
        "ix_meeting_question_settled_line_id",
        "meeting_question",
        ["settled_line_id"],
        unique=False,
    )
    op.create_table(
        "meeting_change",
        sa.Column("meeting_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("line_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=True),
        sa.Column("ordinal", sa.Integer(), nullable=True),
        sa.Column("question_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("heard_ms", sa.Integer(), nullable=False),
        sa.Column("quote_start", sa.Integer(), nullable=True),
        sa.Column("quote_end", sa.Integer(), nullable=True),
        sa.Column("task_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("task_reference", sa.String(length=40), nullable=True),
        sa.Column("task_title", sa.String(length=200), nullable=False),
        sa.Column("is_new_card", sa.Boolean(), nullable=False),
        sa.Column("new_card_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("undone_with_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "applied",
                "undone",
                "not_changed",
                name="meeting_change_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "asks", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("parts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("applied_seq", sa.Integer(), nullable=True),
        sa.Column("applied_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("undone_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'not_changed') = (applied_seq IS NULL)",
            name=op.f("ck_meeting_change_applied_has_sequence"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(parts) = 'array'", name=op.f("ck_meeting_change_parts_array")
        ),
        sa.ForeignKeyConstraint(
            ["applied_by_id"],
            ["person.id"],
            name=op.f("fk_meeting_change_applied_by_id_person"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["line_id"],
            ["meeting_line.id"],
            name=op.f("fk_meeting_change_line_id_meeting_line"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meeting.id"],
            name=op.f("fk_meeting_change_meeting_id_meeting"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["new_card_id"],
            ["meeting_change.id"],
            name=op.f("fk_meeting_change_new_card_id_meeting_change"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["meeting_question.id"],
            name=op.f("fk_meeting_change_question_id_meeting_question"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["task.id"],
            name=op.f("fk_meeting_change_task_id_task"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["undone_by_id"],
            ["person.id"],
            name=op.f("fk_meeting_change_undone_by_id_person"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["undone_with_id"],
            ["meeting_change.id"],
            name=op.f("fk_meeting_change_undone_with_id_meeting_change"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meeting_change")),
        sa.UniqueConstraint("line_id", "revision", "ordinal", name="uq_meeting_change_outcome"),
    )
    op.create_index(
        "ix_meeting_change_meeting_id_heard_ms_id",
        "meeting_change",
        ["meeting_id", "heard_ms", "id"],
        unique=False,
    )
    op.create_index(
        "ix_meeting_change_new_card_id", "meeting_change", ["new_card_id"], unique=False
    )
    op.create_index(
        "ix_meeting_change_question_id", "meeting_change", ["question_id"], unique=False
    )
    op.create_index("ix_meeting_change_task_id", "meeting_change", ["task_id"], unique=False)
    op.create_index(
        "ix_meeting_change_undone_with_id", "meeting_change", ["undone_with_id"], unique=False
    )


def downgrade() -> None:
    op.drop_table("meeting_change")
    op.drop_table("meeting_question")
    op.drop_table("meeting_person")
    op.drop_table("meeting_line")
    op.drop_table("meeting")

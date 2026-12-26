"""Voice: the sessions people talk in, and the change waiting for a yes.

``voice_sessions`` has a row for each voice session, board or meeting. The app
starts them and a separate process, the voice worker, answers them, so the row
is what the two know of each other: whose it is, whether it is still running,
and why it stopped. A partial unique index makes "one live session per person"
the database's to keep rather than a check two tabs could both pass.

``voice_proposals`` holds the change that was read back to somebody and what
became of it. It is a table and not the worker's memory because the button and
a spoken yes arrive in different processes, and exactly one of them may make
the change.

``voice_sessions.meeting_id`` has no foreign key: the meetings table comes in
a revision of its own.

Two new tables and nothing changed on any old one, so there is nothing to
backfill and the downgrade only drops them.

Revision ID: 0055
Revises: 0054
Created: 2026-12-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "voice_sessions",
        sa.Column("person_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "kind",
            sa.Enum(
                "board",
                "meeting",
                name="voice_kind",
                native_enum=False,
                create_constraint=True,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("meeting_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("voqalize_session_id", sa.String(length=64), nullable=True),
        sa.Column("scopes", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("tz", sa.String(length=64), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "end_reason",
            sa.Enum(
                "user",
                "replaced",
                "signed_out",
                "idle",
                "limit",
                "closed",
                "lost",
                "worker_stopped",
                "failed",
                name="voice_end_reason",
                native_enum=False,
                create_constraint=True,
                length=20,
            ),
            nullable=True,
        ),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.CheckConstraint(
            "(kind = 'meeting') = (meeting_id IS NOT NULL)",
            name=op.f("ck_voice_sessions_meeting_names_its_meeting"),
        ),
        sa.CheckConstraint(
            "(ended_at IS NULL) = (end_reason IS NULL)",
            name=op.f("ck_voice_sessions_ended_says_why"),
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["person.id"],
            name=op.f("fk_voice_sessions_person_id_person"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["project.id"],
            name=op.f("fk_voice_sessions_project_id_project"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["token_id"],
            ["api_token.id"],
            name=op.f("fk_voice_sessions_token_id_api_token"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_voice_sessions")),
    )
    op.create_index("ix_voice_sessions_meeting_id", "voice_sessions", ["meeting_id"], unique=False)
    op.create_index("ix_voice_sessions_person_id", "voice_sessions", ["person_id"], unique=False)
    op.create_index("ix_voice_sessions_project_id", "voice_sessions", ["project_id"], unique=False)
    op.create_index("ix_voice_sessions_token_id", "voice_sessions", ["token_id"], unique=False)
    op.create_index(
        "uq_voice_sessions_live_person_id",
        "voice_sessions",
        ["person_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.create_table(
        "voice_proposals",
        sa.Column("voice_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "move_card",
                "comment",
                "create_card",
                "answer_agent",
                name="voice_proposal_kind",
                native_enum=False,
                create_constraint=True,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("precondition", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("read_back_turn", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "waiting",
                "confirmed",
                "cancelled",
                "stale",
                name="voice_proposal_status",
                native_enum=False,
                create_constraint=True,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column(
            "decided_by",
            sa.Enum(
                "voice",
                "button",
                name="voice_decider",
                native_enum=False,
                create_constraint=True,
                length=20,
            ),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.CheckConstraint(
            "(status = 'waiting') = (decided_at IS NULL)",
            name=op.f("ck_voice_proposals_decided_says_when"),
        ),
        sa.ForeignKeyConstraint(
            ["voice_session_id"],
            ["voice_sessions.id"],
            name=op.f("fk_voice_proposals_voice_session_id_voice_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_voice_proposals")),
    )
    op.create_index(
        "ix_voice_proposals_voice_session_id", "voice_proposals", ["voice_session_id"], unique=False
    )
    op.create_index(
        "uq_voice_proposals_waiting_voice_session_id",
        "voice_proposals",
        ["voice_session_id"],
        unique=True,
        postgresql_where=sa.text("status = 'waiting'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_voice_proposals_waiting_voice_session_id",
        table_name="voice_proposals",
        postgresql_where=sa.text("status = 'waiting'"),
    )
    op.drop_index("ix_voice_proposals_voice_session_id", table_name="voice_proposals")
    op.drop_table("voice_proposals")
    op.drop_index(
        "uq_voice_sessions_live_person_id",
        table_name="voice_sessions",
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.drop_index("ix_voice_sessions_token_id", table_name="voice_sessions")
    op.drop_index("ix_voice_sessions_project_id", table_name="voice_sessions")
    op.drop_index("ix_voice_sessions_person_id", table_name="voice_sessions")
    op.drop_index("ix_voice_sessions_meeting_id", table_name="voice_sessions")
    op.drop_table("voice_sessions")

"""Feature flags, and the one password that manages them (CYLIST-219).

A flag is managed from ``/featureflag``, which has its own sign-in: one shared
password, no account. Its sessions are a table of their own rather than rows
in ``api_token``, so that holding one opens the flag page and nothing else —
there is no scope check to get wrong, because no other route can read it.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    text,
    true,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

FLAG_KEY_MAX_LENGTH = 64
FLAG_DESCRIPTION_MAX_LENGTH = 300


class FeatureFlag(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "feature_flag"
    __table_args__ = (Index("ix_feature_flag_key", "key", unique=True),)

    key: Mapped[str] = mapped_column(String(FLAG_KEY_MAX_LENGTH), nullable=False)
    """What code asks for. Never renamed: the code that asks holds this spelling."""

    description: Mapped[str] = mapped_column(String(FLAG_DESCRIPTION_MAX_LENGTH), nullable=False)

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    """The off switch. Off means off for everyone; the targets are kept."""


class FeatureFlagTarget(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One person, or one project, a flag is on for.

    Not a relationship on the flag: there can be thousands, so they are counted
    or read a page at a time.
    """

    __tablename__ = "feature_flag_target"
    __table_args__ = (
        CheckConstraint("num_nonnulls(person_id, project_id) = 1", name="one_subject"),
        Index(
            "ix_feature_flag_target_person",
            "person_id",
            "flag_id",
            unique=True,
            postgresql_where=text("person_id IS NOT NULL"),
        ),
        Index(
            "ix_feature_flag_target_project",
            "project_id",
            "flag_id",
            unique=True,
            postgresql_where=text("project_id IS NOT NULL"),
        ),
        Index("ix_feature_flag_target_flag_id", "flag_id"),
    )

    flag_id: Mapped[UUID] = mapped_column(
        postgresql.UUID(as_uuid=True),
        ForeignKey("feature_flag.id", ondelete="CASCADE"),
        nullable=False,
    )
    person_id: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("person.id", ondelete="CASCADE")
    )
    project_id: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("project.id", ondelete="CASCADE")
    )


class FeatureFlagPassword(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """The flag page's password: one row, seeded by migration 0061."""

    __tablename__ = "feature_flag_password"

    password_hash: Mapped[str] = mapped_column(Text, nullable=False)


class FeatureFlagSession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "feature_flag_session"
    __table_args__ = (Index("ix_feature_flag_session_token_hash", "token_hash", unique=True),)

    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

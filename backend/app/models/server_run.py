"""What running a team agent on our own servers needs: a repository to work in,
and an account to be billed.

Two kinds of secret, held by two kinds of owner. A **project's server** says
which repository its agents work in and carries the token that pushes to it; a
project admin sets it. An **agent credential** is a key for Claude or Codex: one
person's own, used only for the runs that person asked for, or one a project
admin shares, used for the runs of any member without their own.

Both are sealed with the vault's key and neither is ever shown again. They sit
outside the vault because nobody looks them up: the dispatcher is their only
reader.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, LargeBinary, String
from sqlalchemy import text as sql_text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.team_agent import HARNESS_MAX_LENGTH

REPO_URL_MAX_LENGTH = 300
BRANCH_MAX_LENGTH = 200
HINT_LENGTH = 4
"""How many of a secret's last characters are kept, so its owner can tell which
one they gave."""


class ProjectServer(Base, TimestampMixin):
    """Where a project's agents work when they run on the server."""

    __tablename__ = "project_server"

    project_id: Mapped[UUID] = mapped_column(
        postgresql.UUID(as_uuid=True),
        ForeignKey("project.id", ondelete="CASCADE"),
        primary_key=True,
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )
    repo_url: Mapped[str] = mapped_column(String(REPO_URL_MAX_LENGTH), nullable=False)
    base_branch: Mapped[str] = mapped_column(String(BRANCH_MAX_LENGTH), nullable=False)
    """What a card's branch starts from."""

    token_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    """Fetches and pushes the repository. Given to the steps around an agent,
    never to the agent."""
    token_hint: Mapped[str] = mapped_column(String(HINT_LENGTH), nullable=False)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False)


class AgentCredential(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """An API key for one harness: one person's own, or one shared by a project."""

    __tablename__ = "agent_credential"
    __table_args__ = (
        Index("ix_agent_credential_person_id_harness", "person_id", "harness", unique=True),
        Index("ix_agent_credential_project_id_harness", "project_id", "harness", unique=True),
        CheckConstraint("num_nonnulls(person_id, project_id) = 1", name="one_owner"),
    )

    person_id: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("person.id", ondelete="CASCADE")
    )
    project_id: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("project.id", ondelete="CASCADE")
    )
    harness: Mapped[str] = mapped_column(String(HARNESS_MAX_LENGTH), nullable=False)
    secret_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    secret_hint: Mapped[str] = mapped_column(String(HINT_LENGTH), nullable=False)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False)

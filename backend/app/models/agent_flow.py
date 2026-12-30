"""Workflows: several team agents on one card, one after another.

A **workflow** is an order written down once: "PM, then UX, then Coding". A
**flow** is one card going through one. It copies the steps when it starts, so
changing a workflow never changes what a card is already half way through.

A **trigger** starts an agent or a workflow by itself: "a card arriving in Dev
complete with a pull request gets the Review agent". It is a hook that puts an
agent on the card instead of calling a URL, and is matched where hooks are.

Steps are a list on the row rather than rows of their own. They are only ever
read together and in order, and nothing points at one.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, CheckConstraint, Enum, ForeignKey, Index, Integer, String
from sqlalchemy import text as sql_text
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.team_agent import RunPlace, place_column

NAME_MAX_LENGTH = 80


class AgentFlowState(StrEnum):
    """Where a card is in its workflow."""

    PENDING = "pending"
    """A trigger asked for it while the card had another agent. Starts after."""
    RUNNING = "running"
    WAITING = "waiting"
    """A step is done, and a person has to look before the next one starts."""
    DONE = "done"
    FAILED = "failed"
    """A step failed. It can be tried again from there."""
    CANCELLED = "cancelled"


class AgentWorkflow(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """An order of agents the project uses often enough to name."""

    __tablename__ = "agent_workflow"
    __table_args__ = (
        Index("ix_agent_workflow_project_id_name", "project_id", "name", unique=True),
    )

    project_id: Mapped[UUID] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH), nullable=False)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    """``{agent_id, approve}`` in order. An agent named here cannot be deleted."""


class AgentTrigger(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A rule that puts an agent, or a workflow of them, on a card."""

    __tablename__ = "agent_trigger"
    __table_args__ = (
        Index("ix_agent_trigger_project_id_name", "project_id", "name", unique=True),
        Index("ix_agent_trigger_agent_id", "agent_id"),
        Index("ix_agent_trigger_workflow_id", "workflow_id"),
        Index("ix_agent_trigger_run_as", "run_as"),
        CheckConstraint("(agent_id IS NULL) <> (workflow_id IS NULL)", name="one_target"),
    )

    project_id: Mapped[UUID] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH), nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sql_text("true")
    )

    to_column_id: Mapped[UUID] = mapped_column(postgresql.UUID(as_uuid=True), nullable=False)
    """The column a card has to arrive in. An id and not a foreign key, as a
    hook's is: with the column gone the trigger goes quiet."""
    needs_pr: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )
    """Only a card with a pull request. One added while the card is already in
    the column fires it too, so the two may happen in either order."""
    template_id: Mapped[UUID | None] = mapped_column(postgresql.UUID(as_uuid=True))

    agent_id: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("team_agent.id", ondelete="CASCADE")
    )
    workflow_id: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("agent_workflow.id", ondelete="CASCADE")
    )

    run_as: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("person.id", ondelete="SET NULL")
    )
    """Who last saved it, and so whose runner its runs are for. Not whoever
    moved the card: they asked for nothing to be run on their machine."""
    place: Mapped[RunPlace] = place_column()


class AgentFlow(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One card on its way through a list of agents."""

    __tablename__ = "agent_flow"
    __table_args__ = (
        Index(
            "ix_agent_flow_task_id_open",
            "task_id",
            unique=True,
            postgresql_where=sql_text("state IN ('running', 'waiting')"),
        ),
        Index("ix_agent_flow_task_id_created_at", "task_id", "created_at"),
        Index("ix_agent_flow_requested_by", "requested_by"),
        Index("ix_agent_flow_trigger_id", "trigger_id"),
    )

    task_id: Mapped[UUID] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("task.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH), nullable=False)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    """``{agent_id, agent_name, approve}``, as they were when it started."""
    position: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    """The step it is on, or stopped at. Counts from nought."""
    state: Mapped[AgentFlowState] = mapped_column(
        Enum(
            AgentFlowState,
            name="agent_flow_state",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=False,
    )
    requested_by: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("person.id", ondelete="SET NULL")
    )
    """Whose runner every step is for."""
    place: Mapped[RunPlace] = place_column()
    """Where every step runs."""
    trigger_id: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("agent_trigger.id", ondelete="SET NULL")
    )
    triggered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )
    """Whether a trigger started it. Outlives the trigger, because it counts
    towards how many a card may be given in a day."""
    blocked_card: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )
    """Whether its failure is what blocked the card, so trying again may unblock it."""

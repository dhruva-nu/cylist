"""The agents a project's team shares, and the runs they are sent on.

A **team agent** is a role written down once: "UX", with its instructions, the
skills it works from, what it may do and what it has to hand over. It names no
harness's prompt format and holds no code, so whatever speaks the Agent Client
Protocol can play it.

An **agent run** is one agent put on one card. This process never plays it: it
waits here, queued, until something that can claims it — somebody's own
``cylist runner``, or the dispatcher that starts containers on our servers, by
its :class:`RunPlace`. What the agent hands over is kept on the row for whoever
works on the card next.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Index, Integer, String, Text
from sqlalchemy import text as sql_text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.person import Person
from app.models.task import Task

NAME_MAX_LENGTH = 80
HARNESS_MAX_LENGTH = 40
MODEL_MAX_LENGTH = 100


class AgentAbility(StrEnum):
    """One thing an agent may do beyond reading. None of them is read only."""

    EDIT_FILES = "edit_files"
    RUN_COMMANDS = "run_commands"
    MOVE_CARDS = "move_cards"


WRITING_ABILITIES = frozenset({AgentAbility.EDIT_FILES, AgentAbility.RUN_COMMANDS})
"""With either of these an agent can change files: a command may write anything."""


class AgentRunState(StrEnum):
    """Where a run is."""

    QUEUED = "queued"
    """Waiting for a runner to claim it."""
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RunPlace(StrEnum):
    """Where a run is played, and so who may claim it."""

    MACHINE = "machine"
    """On the computer of whoever asked, by their ``cylist runner``."""
    SERVER = "server"
    """In a container on our servers, with the key of whoever asked."""


def place_column() -> Mapped[RunPlace]:
    """The same column on a run, a flow and a trigger: each hands it to the next."""
    return mapped_column(
        Enum(
            RunPlace,
            name="run_place",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=False,
        default=RunPlace.MACHINE,
        server_default=sql_text("'machine'"),
    )


OPEN_STATES = (AgentRunState.QUEUED, AgentRunState.RUNNING)
"""A card has at most one run that :attr:`AgentRun.writes` in these at a time."""


class TeamAgent(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One role an agent can be given on this project."""

    __tablename__ = "team_agent"
    __table_args__ = (Index("ix_team_agent_project_id_name", "project_id", "name", unique=True),)

    project_id: Mapped[UUID] = mapped_column(
        postgresql.UUID(as_uuid=True),
        ForeignKey("project.id", ondelete="CASCADE"),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH), nullable=False)

    instructions: Mapped[str] = mapped_column(Text, nullable=False)
    """Markdown, sent as part of the first prompt rather than as a system
    prompt: not every harness lets a client set one."""

    handover: Mapped[str | None] = mapped_column(Text)
    """What it has to end with — "a spec", "the pull request's link"."""

    abilities: Mapped[list[str]] = mapped_column(
        postgresql.ARRAY(String(40)), nullable=False, default=list, server_default=sql_text("'{}'")
    )
    """:class:`AgentAbility` values. Empty is read only."""

    skill_ids: Mapped[list[UUID]] = mapped_column(
        postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
        nullable=False,
        default=list,
        server_default=sql_text("'{}'"),
    )
    """Ids rather than a join table. A skill deleted since is simply not handed
    over, which is all a cascade would have achieved."""

    harness: Mapped[str | None] = mapped_column(String(HARNESS_MAX_LENGTH))
    """Which harness has to play it, by the runner's name for it. Null is any."""

    model: Mapped[str | None] = mapped_column(String(MODEL_MAX_LENGTH))

    @property
    def writes(self) -> bool:
        return not WRITING_ABILITIES.isdisjoint(self.abilities)


class AgentRun(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One agent put on one card, and what came of it."""

    __tablename__ = "agent_run"
    __table_args__ = (
        # Two agents changing one card's files at once is never what was meant.
        Index(
            "ix_agent_run_task_id_open_writer",
            "task_id",
            unique=True,
            postgresql_where=sql_text("writes AND state IN ('queued', 'running')"),
        ),
        Index("ix_agent_run_task_id_created_at", "task_id", "created_at"),
        Index("ix_agent_run_agent_id", "agent_id"),
        Index("ix_agent_run_requested_by", "requested_by"),
        Index("ix_agent_run_claimed_by", "claimed_by"),
        Index("ix_agent_run_flow_id", "flow_id"),
    )

    task_id: Mapped[UUID] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("task.id", ondelete="CASCADE"), nullable=False
    )

    agent_id: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("team_agent.id", ondelete="SET NULL")
    )
    agent_name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH), nullable=False)
    """Its name when it was sent, so a run outlives the agent's deletion."""

    state: Mapped[AgentRunState] = mapped_column(
        Enum(
            AgentRunState,
            name="agent_run_state",
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum: [member.value for member in enum],
        ),
        nullable=False,
        default=AgentRunState.QUEUED,
        server_default=sql_text("'queued'"),
    )

    requested_by: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("person.id", ondelete="SET NULL")
    )
    """Whose runner takes it, unless a runner offered to take anybody's. On the
    server, whose key it uses."""

    place: Mapped[RunPlace] = place_column()

    claimed_by: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("person.id", ondelete="SET NULL")
    )
    """Whose runner has it. Only they may say how it went."""

    harness: Mapped[str | None] = mapped_column(String(HARNESS_MAX_LENGTH))
    """What it was actually run in."""

    flow_id: Mapped[UUID | None] = mapped_column(
        postgresql.UUID(as_uuid=True), ForeignKey("agent_flow.id", ondelete="SET NULL")
    )
    """The workflow this is a step of. Null for an agent put on a card alone."""
    step: Mapped[int | None] = mapped_column(Integer)
    """Which of the flow's steps, by its number there."""
    writes: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sql_text("true")
    )
    """Whether it may change files. One that may not can run beside one that may,
    and is held to that even if its agent is given the ability meanwhile."""
    note: Mapped[str | None] = mapped_column(Text)
    """What the person who sent it on, or back, had to say to the agent."""

    handover: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    beat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When its runner was last heard from. One silent for long enough is
    failed by the next request that looks, or a card would be held for ever."""
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    agent: Mapped[TeamAgent | None] = relationship(lazy="selectin")
    task: Mapped[Task] = relationship(lazy="selectin")
    requester: Mapped[Person | None] = relationship(foreign_keys=[requested_by], lazy="selectin")

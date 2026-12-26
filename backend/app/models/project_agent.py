"""The agents a project has written down: a name, a prompt and what it may do.

An :class:`ProjectAgent` is a definition, not a process. The process is an
:class:`~app.models.agent_session.AgentSession` — a harness on somebody's
machine, working a card — and the entry in the directory called ``Agent`` is
who a machine's cards are assigned to. This is the third thing: *how* a card is
to be worked, decided once and put on as many cards as it suits. "Reviewer"
reads and comments; "Backend coder" edits and runs the tests.

A card keeps its owner when it is given to one. A definition is answerable for
nothing, so somebody still has to be.
"""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from sqlalchemy import ForeignKey, Index, String, Text, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

NAME_MAX_LENGTH = 80


class AgentAction(StrEnum):
    """Something an agent may be allowed to do. The vocabulary is fixed.

    Fixed for the reason a role's permissions are: each entry is a fence that
    ``cylist run`` recognises, by the tools it stands for — see
    ``cli/cylist_cli/agent_actions.py``. Reading the board and asking a person
    are not on the list, because every agent may always do both.
    """

    READ_FILES = "read_files"
    EDIT_FILES = "edit_files"
    RUN_COMMANDS = "run_commands"
    BROWSE_WEB = "browse_web"
    COMMENT = "comment"
    UPDATE_CARDS = "update_cards"
    CREATE_CARDS = "create_cards"
    WRITE_DOCS = "write_docs"
    USE_OTHER_TOOLS = "use_other_tools"


class ProjectAgent(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "project_agent"
    __table_args__ = (
        # Case-insensitive: an agent is picked by name, from a list and over
        # MCP, and "Reviewer" beside "reviewer" makes either a guess.
        Index("ix_project_agent_project_id_name", "project_id", text("lower(name)"), unique=True),
    )

    project_id: Mapped[UUID] = mapped_column(
        postgresql.UUID(as_uuid=True),
        ForeignKey("project.id", ondelete="CASCADE"),
        nullable=False,
    )

    name: Mapped[str] = mapped_column(String(NAME_MAX_LENGTH), nullable=False)

    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    """The standing instructions it works every one of its cards under. The card
    says what to do; this says how."""

    actions: Mapped[list[str]] = mapped_column(
        postgresql.ARRAY(String(40)), nullable=False, server_default=text("'{}'")
    )
    """What it may do, as :class:`AgentAction` values in that enum's order.
    Empty is an agent that can only read the board and ask."""

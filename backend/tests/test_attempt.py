"""Part of a transaction undone: its news goes with it, and nobody else's does."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.db import OUTBOX, Database, attempt, publish_into
from app.models.person import Person, PersonKind
from app.realtime.events import BoardChanged, PushQueued
from app.services.push.triggers import _PENDING


def somebody(name: str) -> Person:
    return Person(name=name, kind=PersonKind.TEAM, title="", responsibilities="", colour="#000000")


async def test_a_push_queued_by_undone_work_is_forgotten(database: Database) -> None:
    """Remembered, the next change to that agent session would think a push was
    already on its way, and none would be sent."""
    async with database.session() as session:
        with pytest.raises(RuntimeError):
            async with attempt(session):
                undone = PushQueued(snapshot="undone")
                session.info.setdefault(_PENDING, {})[uuid4()] = undone
                publish_into(session, undone)
                raise RuntimeError
        assert not session.info.get(OUTBOX)
        assert not session.info.get(_PENDING)


async def test_a_push_queued_before_it_says_what_it_said_before(database: Database) -> None:
    """The one event a later flush rewrites in place."""
    agent_session_id = uuid4()
    async with database.session() as session:
        queued = PushQueued(snapshot="before")
        session.info[_PENDING] = {agent_session_id: queued}
        publish_into(session, queued)
        with pytest.raises(RuntimeError):
            async with attempt(session):
                queued.snapshot = "undone"
                raise RuntimeError

        [kept] = session.info[OUTBOX]
        assert kept.snapshot == "before"
        # Still one event, so a later flush brings up to date the one that is sent.
        assert session.info[_PENDING][agent_session_id] is kept


async def test_news_of_what_was_already_to_be_written_is_kept(database: Database) -> None:
    """Opening a savepoint writes what was pending, outside it: that stands."""

    def tell(session: Session, _: object) -> None:
        publish_into(
            session,
            BoardChanged(project_id=uuid4(), entity_type="person", entity_id=None, verb="x"),
        )

    async with database.session() as session:
        event.listen(session.sync_session, "after_flush", tell)
        session.add(somebody("Written before"))
        with pytest.raises(RuntimeError):
            async with attempt(session):
                raise RuntimeError
        assert len(session.info[OUTBOX]) == 1
        assert await session.scalar(select(Person.name)) == "Written before"

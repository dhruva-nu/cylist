"""Part of a transaction undone: its news goes with it, and nobody else's does.
And which failures are worth trying again."""

from __future__ import annotations

from uuid import uuid4

import pytest
from asyncpg.exceptions import (
    AdminShutdownError,
    CannotConnectNowError,
    ConnectionDoesNotExistError,
    InvalidPasswordError,
    TooManyConnectionsError,
)
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session

from app.db import OUTBOX, Database, attempt, is_passing, publish_into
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


class _RefusedError(Exception):
    """An error of the driver's, which carries the server's code for it."""

    def __init__(self, sqlstate: str | None) -> None:
        self.sqlstate = sqlstate


def _refused(sqlstate: str | None) -> DBAPIError:
    return DBAPIError("SELECT 1", None, _RefusedError(sqlstate))


@pytest.mark.parametrize(
    ("error", "passing"),
    [
        (ConnectionRefusedError(), True),
        (PoolTimeoutError(), True),
        (_refused("40P01"), True),
        (_refused("57P03"), True),
        (_refused("22021"), False),
        (_refused("23505"), False),
        (_refused(None), False),
        (ValueError(), False),
    ],
)
def test_only_the_databases_own_troubles_pass(error: Exception, passing: bool) -> None:
    assert is_passing(error) is passing


@pytest.mark.parametrize(
    ("refusal", "passing"),
    [
        (CannotConnectNowError, True),
        (TooManyConnectionsError, True),
        (ConnectionDoesNotExistError, True),
        (AdminShutdownError, True),
        (ConnectionRefusedError, True),
        (InvalidPasswordError, False),
    ],
)
async def test_so_do_those_of_connecting_to_it(refusal: type[Exception], passing: bool) -> None:
    """As a database that is starting up says no: the driver's own error, which nothing
    has wrapped, since there was no statement yet to wrap it for."""

    async def refuse() -> None:
        raise refusal("the database system is starting up")

    engine = create_async_engine("postgresql+asyncpg://nobody@localhost/x", async_creator=refuse)
    with pytest.raises(Exception) as caught:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    await engine.dispose()
    assert is_passing(caught.value) is passing

"""Database engine, session lifecycle and the FastAPI dependency.

One request is one transaction: the session yielded by :func:`get_session`
commits when the handler returns and rolls back if it raises. Handlers
therefore never call ``commit`` themselves.

*When* that commit happens matters as much as that it happens, which is what
:data:`SessionDependency` is for — see its note. The same timing is why the
outbox exists: a session collects the news it wants told, and
:meth:`Database.session` tells it only once the transaction has committed.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session
from sqlalchemy.pool import AsyncAdaptedQueuePool, ConnectionPoolEntry, QueuePool

from app.config import Settings
from app.core.errors import AppError
from app.models.base import UUIDPrimaryKeyMixin
from app.realtime.events import Event

logger = logging.getLogger(__name__)

OUTBOX = "outbox"
"""Key under ``session.info`` where pending events wait for the commit.

Written by :func:`app.services.activity.record`, drained here. It lives on
the session rather than in a context variable because its lifetime is exactly
a transaction's: a rollback must discard the news along with the rows, and
that falls out for free if the two are the same object.
"""


def publish_into(session: AsyncSession | Session, event: Event) -> None:
    """Queue one event to be published if — and only if — this session commits.

    The alternative, publishing where the change is made, is the bug
    :data:`SessionDependency` already documents, arriving faster: a client
    told that something happened refetches immediately and reads the state
    from before the commit.

    A plain :class:`Session` is accepted for the ORM event listeners, which
    are handed the synchronous session an :class:`AsyncSession` wraps; the
    two share one ``info`` dict, so it is the same outbox.
    """
    session.info.setdefault(OUTBOX, []).append(event)


@asynccontextmanager
async def attempt(session: AsyncSession) -> AsyncIterator[None]:
    """Run part of a transaction so that it can fail without the rest.

    A savepoint, and ``session.info`` with it: news queued by work that was
    undone must not be told when the transaction round it commits. Whatever was
    raised is raised on, for the caller to decide what it means.
    """
    # Opening a savepoint writes what was already pending, outside it. Done
    # first, so that the news of those rows is kept as they are.
    await session.flush()
    # All of it and in one copy: a queued push is rewritten in place, and is
    # found both on the outbox and by what keeps it up to date.
    before = deepcopy(dict(session.info))
    try:
        async with session.begin_nested():
            yield
    except BaseException:
        session.info.clear()
        session.info.update(before)
        raise


def is_passing(error: Exception) -> bool:
    """Whether a failure is the database's own, and may be over the next time.

    Out of reach, out of connections, restarting, or two transactions in each
    other's way. Not a statement it will refuse however often it is asked.
    """
    if isinstance(error, OSError | PoolTimeoutError):
        return True
    # What connecting raises is the driver's own error, with no statement to wrap it for.
    raised: object = error
    if isinstance(error, DBAPIError):
        if error.connection_invalidated:
            return True
        raised = error.orig
    state = getattr(raised, "sqlstate", None) or ""
    return state[:2] in {"08", "40", "53", "57"}


async def flush_or_refuse(session: AsyncSession, refusal: AppError) -> None:
    """Flush, turning a unique or foreign-key violation into ``refusal``.

    For a write guarded by a pre-check that another request can overtake: two
    people naming a goal "Search" at the same moment both pass the SELECT, and
    the index is what decides between them. The loser gets the refusal the
    pre-check would have given it — the same 409, the same message — rather
    than a 500. ``refusal`` is built by the caller before the flush because a
    failed flush leaves the session unusable, rows and attributes with it.

    The transaction is left aborted, so ``refusal`` must be raised all the way
    out; nothing should catch it and carry on writing.
    """
    try:
        await session.flush()
    except IntegrityError as exc:
        raise refusal from exc


async def lock_row(session: AsyncSession, model: type[UUIDPrimaryKeyMixin], row_id: UUID) -> None:
    """Take ``SELECT ... FOR UPDATE`` on one row until the transaction ends.

    For the writes that check and then act and cannot leave the deciding to an
    index: counting a template's cards before deleting it, or replacing a
    role's permissions by deleting and re-inserting them. Locking the row the
    work is about makes two such requests take turns, so the second checks
    what the first wrote instead of racing it to a constraint.

    **Lock the project first.** Creating a card locks its project's row to
    number it, and then needs the card's column and template, which it
    references. Anything that locks one of those and then writes a row that
    references the project — an activity entry, which nearly everything writes
    — is the other half of a deadlock. So a caller locking any row belonging
    to a project locks the project before it, in the order numbering does.
    """
    await session.execute(select(model.id).where(model.id == row_id).with_for_update())


class PoolWaits:
    """How long requests have stood in line for a connection, and how many
    are standing there now. Kept by :class:`_MeasuredPool`, read by
    :meth:`Database.pool_status` for ``/metrics``."""

    def __init__(self) -> None:
        self.waiting = 0
        self.count = 0
        self.seconds = 0.0


class _MeasuredPool(AsyncAdaptedQueuePool):
    """The pool ``create_async_engine`` builds anyway, timing each checkout.

    ``_do_get`` is the method a pool implements to hand out a connection, and
    the one that blocks when the pool is exhausted, so the time spent in it is
    the wait — plus opening a connection, when one has to be opened. A full
    pool shows up here as seconds well before it shows up as the checkout
    timeout's 500s (CYLIST-131).
    """

    _sqla_logger_namespace = "sqlalchemy.pool.impl.AsyncAdaptedQueuePool"
    """Log as the pool this stands in for, so SQLAlchemy's logging settings
    still apply to it rather than the app's."""

    waits: PoolWaits
    """Set by :class:`Database` as soon as the engine exists, and carried to
    the pool that replaces this one on :meth:`recreate`."""

    def _do_get(self) -> ConnectionPoolEntry:
        waits = self.waits
        waits.waiting += 1
        started = time.perf_counter()
        try:
            return super()._do_get()
        finally:
            waits.waiting -= 1
            waits.count += 1
            waits.seconds += time.perf_counter() - started

    def recreate(self) -> QueuePool:
        # What `dispose` swaps in. The same class, so the same measuring; the
        # counts carry on rather than restart, as a counter's should.
        pool = super().recreate()
        assert isinstance(pool, _MeasuredPool)
        pool.waits = self.waits
        return pool


@dataclass(frozen=True)
class PoolStatus:
    """The pool at one moment, for ``/metrics``."""

    size: int
    """Connections kept open, at most: ``CYLIST_DATABASE_POOL_SIZE``."""
    max_overflow: int
    """Connections lent beyond :attr:`size` under load, at most."""
    in_use: int
    """Connections checked out right now, overflow included."""
    waiting: int
    """Checkouts blocked on a connection right now."""
    waits: int
    wait_seconds: float
    """Every checkout since the pool was built, and the time they took."""


class Database:
    """Owns the connection pool for the lifetime of the application."""

    def __init__(
        self,
        url: str,
        *,
        echo: bool = False,
        pool_size: int = 10,
        max_overflow: int = 10,
        pool_timeout: float = 10.0,
        statement_timeout: float = 30.0,
    ) -> None:
        self._engine: AsyncEngine = create_async_engine(
            url,
            echo=echo,
            # A statement that fails is logged as it prints, and would print what it
            # was writing: a comment, a password, what somebody said in a meeting.
            # This keeps out the parameters and no more. PostgreSQL's own DETAIL may
            # still quote the row that broke a constraint.
            hide_parameters=True,
            pool_pre_ping=True,  # survive a Postgres restart without a failed request
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_timeout=pool_timeout,
            poolclass=_MeasuredPool,
            # Set on the connection as it opens, so it holds for every
            # statement on it without a round trip per transaction.
            connect_args={
                "server_settings": {"statement_timeout": str(round(statement_timeout * 1000))}
            },
        )
        self._waits = PoolWaits()
        self._pool().waits = self._waits
        self._max_overflow = max_overflow
        self._session_factory = async_sessionmaker(
            self._engine,
            expire_on_commit=False,  # attributes stay readable after commit
            autoflush=False,
        )
        self._publish: Callable[[Event], None] | None = None
        """Where committed events go. ``None`` until something is listening,
        which is the honest default: a pool can exist before there is anyone
        to tell, and every test that does not care about pushes gets silence
        for free."""

    @classmethod
    def configured(cls, settings: Settings) -> Database:
        """The pool these settings describe."""
        return cls(
            settings.database_url,
            echo=settings.database_echo,
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
            pool_timeout=settings.database_pool_timeout_seconds,
            statement_timeout=settings.database_statement_timeout_seconds,
        )

    @property
    def engine(self) -> AsyncEngine:
        return self._engine

    def _pool(self) -> _MeasuredPool:
        pool = self._engine.sync_engine.pool
        assert isinstance(pool, _MeasuredPool)
        return pool

    def pool_status(self) -> PoolStatus:
        """How full the pool is, read on demand — cheap, and no I/O."""
        pool = self._pool()
        return PoolStatus(
            size=pool.size(),
            max_overflow=self._max_overflow,
            in_use=pool.checkedout(),
            waiting=self._waits.waiting,
            waits=self._waits.count,
            wait_seconds=self._waits.seconds,
        )

    def publish_to(self, publish: Callable[[Event], None] | None) -> None:
        """Send committed events here from now on.

        Set by whoever owns both the pool and the audience — the application's
        lifespan in production, a fixture in tests. Kept off the constructor
        because the two are built in different orders in those two places, and
        a database that has to know its hub up front cannot be reused by an
        app that builds one later.
        """
        self._publish = publish

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Yield a session wrapped in a transaction, then tell the news.

        The outbox is drained *after* the commit, so nothing is announced that
        another connection cannot yet read. A rollback discards it untold.
        """
        async with self._session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise
            else:
                await session.commit()
                self._drain(session)

    async def release(self, session: AsyncSession) -> None:
        """Commit what ``session`` has done so far, tell its news, and give its
        connection back to the pool.

        For a request about to wait on somebody else's network — jev reading a
        question, a hook's receiver answering a test. A pool is a handful of
        connections, and one held idle for the length of that wait is one that
        ``/health`` and every other request cannot have: fifteen slow doc
        questions used to be enough to fail the container's healthcheck
        (CYLIST-131). Whatever the request needs afterwards it gets on a fresh
        connection, in a transaction of its own that commits as usual.

        Only for a request whose work up to here may stand alone, since a
        failure after this point cannot take it back: what came before is read,
        or bookkeeping such as the credential's ``last_used_at``.
        """
        await session.commit()
        self._drain(session)

    def _drain(self, session: AsyncSession) -> None:
        """Publish what the committed transaction queued.

        Never allowed to fail the request it belongs to: the write has already
        landed, and a board that missed a nudge refetches on its next one.
        """
        events = session.info.pop(OUTBOX, [])
        if not events or self._publish is None:
            return
        for event in events:
            try:
                self._publish(event)
            except Exception:  # pragma: no cover - defensive
                logger.exception("Failed to publish a committed event")

    async def dispose(self) -> None:
        """Close every pooled connection. Called on shutdown."""
        await self._engine.dispose()


def database_of(request: Request) -> Database:
    """The app's pool, for a route that has to :meth:`~Database.release` its
    session before it waits on the network."""
    database: Database = request.app.state.database
    return database


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency returning the request-scoped session.

    Depend on :data:`SessionDependency` rather than on this directly.
    """
    async with database_of(request).session() as session:
        yield session


SessionDependency = Depends(get_session, scope="function")
"""The session, committed before the response leaves.

``scope="function"`` is the whole point. FastAPI closes a ``yield``
dependency at one of two moments: at the end of the *function*, before the
response is sent, or at the end of the *request*, after it has already gone
out — and the second is the default. Since the commit lives in that closing
code, the default means a client can be holding a 201 for a row no other
connection can see yet.

That is not a theoretical window. It is exactly what a browser does: a
mutation succeeds, its success handler immediately refetches the list, and the
list comes back without the thing that was just created — until the page is
reloaded and it appears, having committed in the meantime.
"""

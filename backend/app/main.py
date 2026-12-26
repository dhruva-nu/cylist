"""Application entry point.

Run with::

    uvicorn app.main:app --reload

The API is mounted under ``/api/v1``. Its OpenAPI document at
``/api/v1/openapi.json`` is the contract every client is built from — the
React app's TypeScript types, and later the CLI and MCP server.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
    suppress,
)

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.auth.throttle import SignInThrottle
from app.config import VOQALIZE_ORIGIN, Settings, get_settings
from app.core.base_path import BasePathMiddleware
from app.core.body_limit import BodyLimitMiddleware
from app.core.clock import epoch, now
from app.core.crypto import configured_cipher
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, describe_destination
from app.core.metrics import Metrics, MetricsMiddleware
from app.core.prometheus import (
    METRICS_PATH,
    Prometheus,
    PrometheusMiddleware,
    Sources,
    serving,
)
from app.core.request_log import RequestLogMiddleware
from app.core.security_headers import SecurityHeadersMiddleware
from app.core.tracing import Tracing, describe_tracing
from app.db import Database, PoolStatus
from app.mcp import mount_mcp
from app.realtime.bus import Bus
from app.realtime.events import Event, HooksQueued, PushQueued
from app.realtime.hub import Hub
from app.routers import api_router
from app.services import agent_prompts, agent_reports, blobs, consequences
from app.services.doc_engine import engine_for
from app.services.docs import CorpusCache
from app.services.hook_delivery import Courier
from app.services.meetings import hearing, meetings
from app.services.push.delivery import Pusher
from app.services.push.fcm import PushSender, sender_for
from app.services.retention import Retention
from app.services.voice import sessions as voice_sessions
from app.services.voice.gateway import voqalize_for
from app.spa import mount_spa
from app.storage import LocalBlobStore

API_PREFIX = "/api/v1"

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]

logger = logging.getLogger(__name__)

DESCRIPTION = """
Cylist keeps a project's **board**, **files**, **vault** and **people** in one
place — for you in the browser, and for your agents over the same HTTP API.

Authenticate with either an `Authorization: Bearer cyl_…` header or the
session cookie set by `POST /auth/login`. Tokens carry scopes; read each
endpoint's description to see which one it needs.
""".strip()


def build_lifespan(settings: Settings, tracing: Tracing | None = None) -> Lifespan:
    """Create the startup/shutdown handler for a given configuration."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # The first line in the file after a restart, and the one that answers
        # "which build, pointed at what?" — the question every investigation
        # of a deployment starts with, and the one a log without it cannot.
        logger.info(
            "Cylist starting",
            extra={
                "context": {
                    "environment": settings.environment,
                    "database": settings.safe_database_url,
                    "data_dir": settings.data_dir,
                    "log_level": settings.log_level,
                    "log_to": describe_destination(settings),
                    "tracing": describe_tracing(settings),
                }
            },
        )
        settings.blob_dir.mkdir(parents=True, exist_ok=True)
        app.state.database = Database.configured(settings)
        if tracing is not None:
            tracing.instrument_engine(app.state.database.engine)
        # Committed changes reach the boards watching them, and queued hook
        # deliveries wake the courier. Both were built in the factory; this is
        # where they start being listened to.
        app.state.database.publish_to(_publisher(app))
        # One sender, and so one HTTP client to FCM, for the process's life;
        # closed below, once the pusher that uses it has stopped.
        push_sender: PushSender = app.state.push_sender or sender_for(
            settings.fcm_service_account_file
        )
        pusher = asyncio.create_task(
            app.state.pusher.run(app.state.database, push_sender), name="cylist-pusher"
        )
        # The line to every other process of this deployment, if there are
        # any; harmless if there are not.
        bus = asyncio.create_task(app.state.bus.run(settings.database_url), name="cylist-bus")

        # No sweep of open sessions here, though there was one. A process that
        # has just started holds no sockets, but another process may, and a
        # daemon whose socket went down with the last one is reconnecting as
        # this runs. Sessions nobody reconnects to are the reaper's.
        reaper = asyncio.create_task(_reap_forever(app), name="cylist-reaper")
        courier = asyncio.create_task(
            app.state.courier.run(
                app.state.database,
                settings.vault_keyring,
                app.state.hook_transport,
                instrument=tracing.instrument_client if tracing is not None else None,
            ),
            name="cylist-hook-courier",
        )
        # The only thing that deletes uploaded bytes — see blobs.sweep.
        sweeper = asyncio.create_task(_sweep_blobs_forever(app), name="cylist-blob-sweeper")
        try:
            async with AsyncExitStack() as running:
                # The MCP tools at /mcp answer nothing until their session
                # managers are running, and those live for exactly this long.
                await running.enter_async_context(app.state.mcp.run())
                # /metrics, on its own port and only if asked for — see
                # app/core/prometheus.py. Never on the port this app serves.
                prometheus: Prometheus | None = app.state.prometheus
                if prometheus is not None:
                    port = await running.enter_async_context(
                        serving(prometheus, host=settings.metrics_host, port=settings.metrics_port)
                    )
                    logger.info(
                        "Serving metrics",
                        extra={"context": {"host": settings.metrics_host, "port": port}},
                    )
                yield
        finally:
            for task in (reaper, courier, sweeper, pusher, bus):
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            await push_sender.aclose()
            await app.state.database.dispose()
            # Last, so the spans of everything above stopping are among those
            # it sends before its thread ends. In a thread, because the final
            # export is a blocking POST.
            if tracing is not None:
                await asyncio.to_thread(tracing.shutdown)
            # Logged after the pool is closed, so the line is a statement that
            # shutdown finished rather than that it was attempted.
            logger.info("Cylist stopped")

    return lifespan


def _publisher(app: FastAPI) -> Callable[[Event], None]:
    """Where a committed transaction's news goes: hook deliveries to the
    courier, agent-session pushes to the pusher, everything else to the
    boards — this process's and every other's.

    The courier and the pusher are told only here, in the process that
    committed: a hook delivery is a row any process's courier may claim, and
    a push is sent once, by whoever made it news."""
    bus: Bus = app.state.bus
    courier: Courier = app.state.courier
    pusher: Pusher = app.state.pusher

    def publish(event: Event) -> None:
        if isinstance(event, HooksQueued):
            courier.wake()
        elif isinstance(event, PushQueued):
            pusher.notify(event)
        else:
            bus.publish(event)

    return publish


async def _reap_forever(app: FastAPI) -> None:
    """End open rows that have gone quiet and hold no socket.

    Also closes the prompts nothing else will — see
    :func:`app.services.agent_prompts.sweep` — and stops the meetings nobody is
    looking after: :func:`app.services.meetings.meetings.pause_overdue` and
    :func:`app.services.meetings.meetings.end_forgotten`.

    The backstop for a client that reports over HTTP and then dies, and for a
    session whose socket went down with its process: a socket closing says so
    at once, a PUT that stops coming says nothing. A session a socket has
    vouched for lately is witnessed however long it has been silent, so only
    the unwitnessed are considered — see
    :func:`app.services.agent_reports.reap_unwitnessed`.

    Every process runs one, and one pass at a time does the work: the pass
    that takes the lease reaps, and the rest find it held and wait for the
    next — see :data:`app.services.agent_reports.REAPER_LEASE`.

    Never allowed to die of one bad pass: a sweep that raises is logged and
    the loop carries on, because the alternative is a task that quietly stops
    and a board that quietly stops being right.
    """
    settings: Settings = app.state.settings
    while True:
        await asyncio.sleep(settings.agent_reap_every.total_seconds())
        try:
            async with app.state.database.session() as session:
                if not await agent_reports.take_reaper_lease(session):
                    continue
                await agent_reports.reap_unwitnessed(
                    session,
                    quiet_after=settings.agent_quiet_after,
                    witnessed_for=settings.agent_socket_witnesses_for,
                )
                # Questions and permissions whose time ran out with nobody
                # looking, and questions whose tool is no longer polling.
                await agent_prompts.sweep(session)
            # Voice sessions nobody is holding, which pauses the meetings heard
            # through them. The worker sweeps too, unless it is what died.
            async with app.state.database.session() as session:
                await voice_sessions.sweep_lost(session)
                await hearing.give_up_on_abandoned(
                    session, over_before=now() - 2 * voice_sessions.FINISH_WITHIN
                )
            # Meetings a dead process left live, and ones somebody paused and walked
            # away from. After the lease has been let go of, because each is a
            # transaction of its own: another process doing the same finds it done.
            await meetings.pause_overdue(app.state.database)
            await meetings.end_forgotten(app.state.database)
            # After a pass that did the work, not one that found the lease
            # taken: the timestamp is for noticing that reaping has stopped.
            prometheus: Prometheus | None = app.state.prometheus
            if prometheus is not None:
                prometheus.reaper_last_run.set(epoch())
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("The agent-session reaper failed a pass")


async def _sweep_blobs_forever(app: FastAPI) -> None:
    """Take bytes off the disk that no row refers to any more, once an hour.

    A delete only removes rows (CYLIST-129), so this is where the content of
    deleted files actually goes, along with what a rolled-back upload left and
    any upload abandoned part-way. One process sweeps a pass; the rest find
    the lease taken. Never dies of one bad pass, for the reaper's reason.
    """
    settings: Settings = app.state.settings
    store = LocalBlobStore(settings.blob_dir)
    while True:
        await asyncio.sleep(settings.blob_sweep_every.total_seconds())
        try:
            await blobs.sweep_if_first(
                app.state.database, store, idle_for=settings.blob_sweep_idle_for
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("The blob sweeper failed a pass")


def create_app(settings: Settings | None = None, *, tracing: Tracing | None = None) -> FastAPI:
    """Build the application.

    Taking settings as an argument keeps the factory testable: a test can build
    an app pointed at a throwaway database without touching the environment.
    ``tracing`` likewise: a test hands in one that exports to memory, and
    otherwise it is whatever the settings describe — nothing, by default.
    """
    settings = settings or get_settings()

    # Before anything else in the factory: whatever the rest of it has to say,
    # including a complaint about the configuration, should already be going
    # to the places this deployment asked for.
    configure_logging(settings)
    tracing = tracing or Tracing.configured(settings)

    app = FastAPI(
        title="Cylist",
        version="0.5.2",
        description=DESCRIPTION,
        lifespan=build_lifespan(settings, tracing),
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
    )

    # Set eagerly, not in the lifespan: tests build an app without running the
    # lifespan, and every request needs to reach this configuration.
    app.state.settings = settings

    consequences.subscribe_all()

    # Beside the metrics, and for the same reason — but the reason is sharper
    # here. The test suite builds apps without running the lifespan, so
    # anything created only there does not exist in a test; the hub has to be
    # reachable from a route whether or not startup ran. The background work
    # that uses it does live in the lifespan, where it belongs.
    app.state.hub = Hub()
    # The hub's reach beyond this process. Built here for the hub's reason;
    # its line to the others opens in the lifespan.
    app.state.bus = Bus(app.state.hub)

    # For the hub's reason too. The courier's loop starts in the lifespan; the
    # object exists here so a route can wake it. The transport is None — the
    # real network — except in a test, which answers in a receiver's place.
    app.state.courier = Courier(Retention.of(settings))
    app.state.hook_transport = None

    # One cipher for the process, so no request pays to expand the keys. Or the
    # reason there is none: the vault refuses, the rest of the app does not.
    app.state.vault_cipher = configured_cipher(settings.vault_keyring)

    # For the courier's reason: the publisher hands it pushes from the first
    # commit, and its loop starts in the lifespan. The sender is None — built
    # from the settings when the loop starts — except in a test, which hands
    # it a fake FCM.
    app.state.pusher = Pusher()
    app.state.push_sender = None

    # jev-docs: which section answers a question, and where a new fact goes.
    # None without a key, which every caller treats as jev being unavailable.
    # Here for the hub's reason: a test replaces it with a fake on an app it
    # built.
    app.state.doc_engine = engine_for(settings)
    # What it reads, kept between questions until the docs change. Here so
    # each app the tests build starts with nothing kept.
    app.state.doc_corpora = CorpusCache()

    # The way to Voqalize, or None with voice off, which is what the voice
    # routes refuse on. Here for the hub's reason: a test answers in its place.
    app.state.voqalize = voqalize_for(settings)

    # Read by GET /health/requests. Set on app.state, not module-level, so each
    # app built by the test suite starts its own counters.
    app.state.metrics = Metrics()

    # Innermost, so the 413 it answers with is counted, logged and given
    # CORS headers like any other response. Handed the live route list, which
    # it reads when the stack is built on the first request — after every
    # router below is included — to find the routes marked as uploads.
    app.add_middleware(
        BodyLimitMiddleware,
        routes=app.router.routes,
        upload_bytes=settings.max_upload_bytes,
        request_bytes=settings.max_request_bytes,
    )
    app.add_middleware(MetricsMiddleware, metrics=app.state.metrics)

    # Prometheus's counts, when they are asked for (CYLIST-195); None, and no
    # middleware at all, when they are not. Beside the dashboard's counters
    # and for the same reason, and handed the route list for the body limit's.
    app.state.prometheus = _prometheus(app) if settings.metrics_enabled else None
    if app.state.prometheus is not None:
        app.add_middleware(
            PrometheusMiddleware, prometheus=app.state.prometheus, routes=app.router.routes
        )

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,  # required for the session cookie
            allow_methods=["*"],
            allow_headers=["*"],
        )

    # Who has been trying to sign in, and how often (CYLIST-121). On
    # app.state for the hub's reason: a test replaces it so one test's
    # refusals do not spill into the next.
    app.state.sign_in_throttle = SignInThrottle()

    # Added last, so it is the outermost middleware: it times the whole stack
    # including CORS, and it binds the request id before anything inside can
    # log without one.
    app.add_middleware(
        RequestLogMiddleware, api_prefix=API_PREFIX, trusted_proxies=settings.trusted_proxies
    )

    # Outside the request log, so the 500 it sends for an unhandled error
    # carries the headers too; inside the base path, so the docs pages are
    # recognised under a dev slot's prefix as well as at the root.
    app.add_middleware(
        SecurityHeadersMiddleware,
        hsts=settings.is_deployed,
        docs_paths=frozenset(
            path for path in (app.docs_url, app.swagger_ui_oauth2_redirect_url) if path
        ),
        voice_origin=VOQALIZE_ORIGIN if settings.voice_enabled else None,
    )

    # Outside even that, so the request it logs is already under the base path
    # whichever way it arrived. Absent at the site root, which is production.
    if settings.base_path:
        app.add_middleware(BasePathMiddleware, base_path=settings.base_path)

    register_exception_handlers(app)
    app.include_router(api_router, prefix=API_PREFIX)
    # Before the SPA for the same reason the router is: it claims "/".
    app.state.mcp = mount_mcp(app)

    # Last, because it claims "/": in the production image the built SPA is
    # served from this same process, and in development there is nothing to
    # serve and this does nothing.
    # /metrics is reserved with the API: it is served on its own port, and
    # here a 404 says so where index.html would have said 200.
    mount_spa(
        app,
        settings.web_dir,
        reserved=(API_PREFIX, METRICS_PATH),
        base_path=settings.base_path,
    )

    # Wraps the stack as it is built on the first request, outside every
    # middleware above, so where it is called among them does not matter.
    if tracing is not None:
        tracing.instrument_app(app)
    return app


def _prometheus(app: FastAPI) -> Prometheus:
    """The app's metrics, reading what they report from ``app.state`` when
    scraped — so they follow whatever the lifespan, or a test, puts there."""

    def pool() -> PoolStatus | None:
        database: Database | None = getattr(app.state, "database", None)
        return None if database is None else database.pool_status()

    return Prometheus(
        Sources(
            counters=lambda: app.state.metrics,
            realtime=lambda: app.state.hub.stats(),
            pool=pool,
            listening=lambda: app.state.bus.listening.is_set(),
            blob_dir=lambda: app.state.settings.blob_dir,
        )
    )


app = create_app()

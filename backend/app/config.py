"""Application settings, loaded once from the environment.

Every setting is prefixed with ``CYLIST_`` so the process environment stays
readable next to unrelated variables. See ``.env.example`` for the full list.
"""

from __future__ import annotations

import ipaddress
import re
from datetime import timedelta
from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from fastapi import Request
from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from starlette.requests import HTTPConnection

from app.core.crypto import VaultKeys

Environment = Literal["dev", "test", "preview", "staging", "prod"]

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
"""Named rather than free text so a typo is refused at startup.

``CYLIST_LOG_LEVEL=INFOO`` would otherwise be read by :mod:`logging` as level
zero and turn every logger all the way up, which is the opposite of what
whoever typed it meant.
"""

LogFormat = Literal["text", "json"]
"""``text`` for a person reading a terminal, ``json`` for anything parsing.

One object per line, so ``jq`` and any log shipper can read the file without a
multi-line grammar for tracebacks.
"""

SESSION_COOKIE = "cylist_session"
"""The session cookie's name in production. Every other deployment on the host
carries a suffix — see :attr:`Settings.session_cookie_name`."""


VOQALIZE_ORIGIN = "https://signal.voqalize.com"
"""Where a voice session is asked for, by the server, and where the browser
then sends its WebRTC offer. The one host the content policy opens for voice —
see :func:`app.core.security_headers.spa_policy`."""


class Settings(BaseSettings):
    """Runtime configuration.

    Secrets (``password_hash``, ``vault_key``) default to empty so the app can
    boot in development before they are generated; the endpoints that need them
    fail loudly rather than silently accepting everything — an empty
    ``password_hash`` refuses every bootstrap login rather than accepting
    every one.
    """

    model_config = SettingsConfigDict(
        env_prefix="CYLIST_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Environment = "dev"

    # --- Database ---------------------------------------------------------
    database_url: str = "postgresql+asyncpg://cylist:cylist@localhost:5432/cylist"
    database_echo: bool = False

    # --- Database pool ----------------------------------------------------
    # Each process holds its own pool, so a deployment's connections are these
    # times its workers, plus one each for the event bus. Spelled out rather
    # than left to SQLAlchemy because its defaults wait 30 s for a connection
    # and let a statement run forever, and between them a few stuck requests
    # starve /health until the container is restarted (CYLIST-131).
    database_pool_size: int = Field(default=10, gt=0)
    """Connections kept open once made."""

    database_max_overflow: int = Field(default=10, ge=0)
    """Connections opened beyond the pool under load, and closed again after."""

    database_pool_timeout_seconds: float = Field(default=10.0, gt=0)
    """How long a request waits for a free connection before it fails. Shorter
    than a healthcheck's patience, so an exhausted pool shows as failed
    requests rather than a container that stops answering."""

    database_statement_timeout_seconds: float = Field(default=30.0, ge=0)
    """The longest one statement may run before Postgres cancels it; 0 turns it
    off. No query a request makes should come near it — it is the backstop for
    the one that does, which would otherwise hold its connection forever."""

    # --- Storage ----------------------------------------------------------
    data_dir: Path = Path("./data")
    max_upload_mb: int = Field(default=200, gt=0)
    max_request_kb: int = Field(default=4096, gt=0)
    """The largest body any route but an upload accepts (CYLIST-123).

    Every other route takes JSON, and the biggest honest one is a doc of
    200,000 characters — under a megabyte even escaped. Four leaves room for
    that and refuses a body nobody could have meant before it is read. Upload
    routes are capped at :attr:`max_upload_mb` instead — see
    :mod:`app.core.body_limit`.
    """

    # --- The web app ------------------------------------------------------
    # Where the built SPA lives, relative to the working directory. The
    # production image builds it here; in development it does not exist and the
    # app is served by Vite instead, so the default is simply never found.
    web_dir: Path = Path("./web")

    base_path: str = ""
    """The path prefix this deployment is served under — ``/dev_1`` — or empty.

    Empty is the site root, which is what production and staging are. A dev
    slot shares one host and port with four others, each behind ``tailscale
    serve --set-path /dev_N``, so everything the browser is handed has to say
    ``/dev_N/`` in front: the SPA's assets, its API calls, its socket and its
    session cookie. See :mod:`app.core.base_path` for how a request is read,
    which works whether or not the proxy left the prefix on.
    """

    # --- Secrets ----------------------------------------------------------
    password_hash: str = ""
    """Argon2 hash of the *bootstrap* password — see :mod:`app.routers.auth`.

    Not anybody's password. It is accepted at ``POST /auth/login`` only while
    no person in the directory has one of their own, which makes it the way a
    fresh deployment is opened and nothing else. Everyday passwords live on
    ``person.password_hash`` and never pass through configuration.
    """

    vault_key: str = ""
    """Vault key version 1 — the one every deployment started with.

    Still the only key most deployments have. Later keys go in
    :attr:`vault_keys`; once every row has been resealed onto one of them
    (``python -m app.cli vault-reseal``) this may be emptied, which is what
    retiring the first key means. See :attr:`vault_keyring`.
    """

    vault_keys: dict[int, str] = Field(default_factory=dict)
    """Further vault keys by version, as JSON: ``CYLIST_VAULT_KEYS={"2": "…"}``.

    The highest version seals everything written from now on; every version
    listed, plus :attr:`vault_key` as version 1, can still open what it sealed.
    Version 1 may be given here too, in place of :attr:`vault_key` rather than
    beside it with a different value.
    """

    # --- Timings ----------------------------------------------------------
    # The clocks the background loops and sockets run on. Seconds, like the
    # pool's, so one environment variable means the same thing everywhere; the
    # `timedelta` each is read as is a property below. Protocol constants stay
    # beside the code that depends on them (a permission's wait, the poll window
    # a prompt is abandoned after) because they are bargains with a client's own
    # timeouts, not tuning.
    agent_socket_idle_seconds: float = Field(default=300.0, gt=0)
    """How long an agent's socket may say nothing before the server closes it.

    Measured on *application* messages. Protocol pongs are answered below the
    ASGI layer and never reach the handler, which is what makes this mean "the
    agent has nothing to say" rather than "the TCP connection is quiet".

    The client keeps the socket warm for as long as the session is open,
    working or waiting alike — a single tool call can run for twenty minutes
    without a hook event, and a person can leave a prompt unanswered for an
    afternoon. So this window closing means one thing only: *the daemon has
    gone*. It is not how the board learns that a human has wandered off, and
    it never was a good way to: it used to be read as both, and a session
    waiting on its human was closed at five minutes and had its card put out
    while the conversation was still on screen (CYLIST-74). Comfortably more
    than the client's sixty-second keepalive, so five missed in a row is the
    threshold rather than one unlucky one.
    """

    agent_socket_stamp_seconds: float = Field(default=60.0, gt=0)
    """How often a socket writes down that it still holds its session.

    On connect, and then on the first frame after this has passed — the
    client's keepalive is sixty seconds, so a live socket stamps about once a
    minute. One indexed UPDATE per socket per minute is the price of any
    process being able to tell whether a session is witnessed.
    """

    agent_quiet_seconds: float = Field(default=600.0, gt=0)
    """How long an *unwitnessed* session may go quiet before it is ended.

    For the clients that report over HTTP and hold no socket. A socket closing
    says the session is over; a PUT that stops coming says nothing at all, so
    something has to go looking. A session holding a socket is exempt however
    long it has been silent — it is witnessed, which is better evidence than a
    timestamp. It is also how a session whose socket's process died is ended
    (CYLIST-133): its socket stops vouching for it, and once it has been quiet
    this long it is unwitnessed and quiet like any other.
    """

    agent_reap_every_seconds: float = Field(default=60.0, gt=0)
    """How often to go looking for sessions to end. Cheap — one indexed query
    over the open rows."""

    invite_ttl_days: int = Field(default=7, gt=0)
    """How long an invitation link stays valid.

    Long enough to survive a weekend and a forwarded email, short enough that
    an address that has stopped being read does not leave a way in open for
    months. Re-inviting mints a fresh one and invalidates the old.
    """

    blob_sweep_idle_seconds: float = Field(default=3600.0, ge=0)
    """How long bytes on disk must have gone untouched before a sweep looks at
    them. A margin, not the safety — the digest lock is that — but it keeps a
    sweep away from an upload still arriving into its temporary file, which
    holds no lock until it has finished."""

    blob_sweep_every_seconds: float = Field(default=3600.0, gt=0)
    """How often the application sweeps. Deleted content stays on disk at most
    about this plus :attr:`blob_sweep_idle_seconds`; ``python -m app.cli blobs
    gc`` is the way to reclaim it sooner."""

    # --- Agents on the server -----------------------------------------------
    dispatcher_token: SecretStr = SecretStr("")
    """What the dispatcher signs in with: the program that starts a container
    for each run people ask for on the server. See
    app/services/server_runs.py.

    Empty — the default — means there is none, and running agents on the
    server cannot be switched on. Whoever holds it can claim runs, and with
    them people's API keys, so it is a secret of the vault key's class and goes
    to that one program alone.
    """

    server_run_slots: int = Field(default=2, gt=0)
    """How many agents run on the server at once, across every project."""

    server_run_limit_minutes: int = Field(default=120, gt=0)
    """How long one of them may take before it is stopped."""

    # --- Jev ----------------------------------------------------------------
    # TypeSafe's System One model, which jev-docs asks which section of a
    # project's docs answers an agent's question, and where a new fact belongs
    # — see app/services/doc_engine.py. Here rather than in the MCP server, so
    # the key lives in one place and every client gets the same answer.
    jev_api_key: str = Field(
        default="", validation_alias=AliasChoices("CYLIST_JEV_API_KEY", "JEV_API_KEY")
    )
    """Read as ``JEV_API_KEY``, the name the SDK itself uses, as well as the
    prefixed one. Empty means jev is not asked at all: every question comes
    back unanswered, so the agent reads the code, and a doc written without a
    topic is refused with the topics to choose from — the same answers as when
    jev is down."""

    jev_model: str = "jev-latest"

    jev_timeout_seconds: float = Field(default=10.0, gt=0)
    """Per request; a question is about five of them. Short, because a question
    sits in front of an agent's work, and reading the code is a better answer
    than a long wait."""

    doc_relevance_threshold: float = Field(default=0.7, ge=0, le=1)
    """How likely jev must think a section answers the question, having read it,
    before the answer is ``ok`` rather than ``unverified``. jev-docs' calibrated
    cut: its correct routes score 0.86 and up, its wrong ones 0.5 to 0.65."""

    # --- Voice ------------------------------------------------------------
    # Talking to the board, and Cylist listening to a meeting
    # (docs/specs/voice-layer.md). Voqalize carries the audio and turns speech
    # into text; Gemini is the language model. All four of these or none of
    # it: see `voice_enabled`. An agent at Voqalize has one brain address, so
    # two environments must never share one agent's key.
    voqalize_api_key: str = Field(default="", repr=False)
    """The agent's secret ``sk_…`` key: starts sessions, and lets the worker
    answer them. Never leaves the server; a browser is handed only its own
    session's short-lived token."""

    voqalize_agent_id: str = ""

    voqalize_cortex_url: str = ""
    """The relay the voice worker dials out to, as Voqalize gave it:
    ``wss://…/agent``."""

    gemini_api_key: str = Field(default="", repr=False)

    voice_model: str = "gemini-3.1-flash-lite"
    """Picked for how soon it starts to answer, which on a call is what counts:
    `scripts/voice_phrases.py` is how to compare another."""

    voice_backup_model: str = "gemini-3.5-flash"
    """Asked as well when `voice_model` is slow to start, and whichever answers
    first is heard. Another model, as a slow spell is one model's. Empty asks
    `voice_model` again instead."""

    voice_meeting_model: str = "gemini-2.5-flash"
    """Reads what is said in a meeting. Nobody waits to hear it, so it is picked
    for what it understands: `scripts/meeting_phrases.py` compares another."""

    # --- Push notifications ---------------------------------------------
    fcm_service_account_file: Path | None = None
    """A Firebase service-account key (JSON), for pushing to the phone app.

    Set as ``CYLIST_FCM_SERVICE_ACCOUNT_FILE``: the *path* to the key, never
    the key itself, so it can be mounted as a secret file and never sits in an
    environment listing. The Firebase project to send through is the key's own
    ``project_id``. Unset, every push is a debug line and nothing else — see
    :mod:`app.services.push.fcm`. A key that cannot be read turns pushes off
    with an error in the log rather than refusing to start.
    """

    # --- HTTP -------------------------------------------------------------
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])
    session_ttl_hours: int = Field(default=720, gt=0)

    trusted_proxy_cidrs: list[str] = Field(default_factory=list)
    """The networks a request may arrive from with a forwarded address to be
    believed (CYLIST-122): ``["172.16.0.0/12"]`` for a container behind a
    proxy on the host.

    Empty — the default — means no header is ever read and every request's
    client is the socket's peer, which is right for a server reached
    directly and safe for one that is not: the worst case is a log full of
    the proxy's address, which is what it was before. Set it, and a request
    from inside one of these networks has its client taken from
    ``CF-Connecting-IP`` or ``X-Forwarded-For`` instead — see
    :func:`app.core.request_log.resolve_client`. Never widen it to a network
    clients sit on: anything inside it can name any address it likes.
    """

    client_urls: list[str] = Field(default_factory=list)
    """Every address this deployment can be reached at, most local first.

    Handed to clients by ``GET /setup`` so that a CLI or an MCP server keeps
    the whole list and tries them in order. One address is enough for a server
    reached one way; a machine on a tailnet with a public funnel in front of
    it has three, and which of them works depends on where the laptop is
    sitting at the time rather than on anything either end can decide once.

    Order is the order a client will try them in, so put the cheapest first:
    ``["http://localhost:8000", "https://box.tailnet.ts.net"]``.
    """

    # --- Logging ----------------------------------------------------------
    # What the process says about itself, and where. See app/core/logging.py
    # for what is written; these decide how much of it and to where.
    log_level: LogLevel = "INFO"
    log_format: LogFormat = "text"

    log_to_file: bool = False
    """Whether to also write the log to a file on the server.

    Off by default because the log's first home is stderr, which is where a
    container's output belongs and what ``make prod-logs`` follows. Turning
    this on *adds* a file; it never silences stderr, so switching it on can
    never make a deployment quieter than it was.
    """

    log_file: Path | None = None
    """Where that file goes, when :attr:`log_to_file` is set.

    Left unset it is :attr:`log_dir` ``/cylist.log``, which is inside the data
    directory and therefore inside the one volume every deployment already
    mounts and backs up — so enabling the file needs one variable rather than
    a variable and a mount.
    """

    log_file_max_mb: int = Field(default=10, gt=0)
    log_file_backups: int = Field(default=5, ge=0)
    """How much log to keep: ``log_file_backups`` rolled files of
    ``log_file_max_mb`` each, plus the live one. Rotation is not optional —
    an unbounded log file on a server is a disk that fills up quietly and
    takes Postgres down with it, which is a far worse outage than the missing
    logs it was meant to prevent.
    """

    # --- Metrics ----------------------------------------------------------
    # Prometheus's view of the process — see app/core/prometheus.py. Served on
    # a listener of its own, never on the app's port: whatever publishes the
    # app to the internet publishes that port and nothing else.
    metrics_enabled: bool = False
    """Whether to count for Prometheus and serve ``/metrics``. Off, the
    process neither counts nor opens the port."""

    metrics_host: str = "0.0.0.0"  # noqa: S104 - a scraper in another container has to reach it
    """Where the metrics listener binds. Every interface, because Prometheus
    scrapes from outside the container; what keeps it off the internet is that
    nothing publishes this port, not the address it binds."""

    metrics_port: int = Field(default=9090, ge=0, le=65535)
    """The metrics listener's port. Zero takes any free one, for tests."""

    # --- Tracing ----------------------------------------------------------
    # OpenTelemetry traces of requests, their statements and outbound hooks.
    # See app/core/tracing.py.
    otlp_endpoint: str = ""
    """The OTLP/HTTP receiver spans are sent to: its base address, such as
    ``http://alloy.monitoring:4318``, to which ``/v1/traces`` is appended.

    Empty — the default — turns tracing off altogether: no SDK, no exporter
    thread, nothing sent. Protobuf over HTTP, not gRPC, so the port is the
    receiver's 4318 rather than 4317.
    """

    trace_sample_ratio: float = Field(default=1.0, ge=0, le=1)
    """The share of requests traced, decided once per trace from its id.

    Every request by default, which is right where traffic is light — a dev
    slot, staging. Production sets 0.2. A request's statements and the spans
    under it follow the request's decision, so a trace is always whole or
    absent, never a request with half its queries missing.
    """

    # --- Retention --------------------------------------------------------
    # How long the tables that only ever grow keep what they hold. Applied
    # once an hour by the hook courier's prune pass — see
    # app/services/retention.py. Zero means keep forever.
    agent_session_retention_days: int = Field(default=30, ge=0)
    """How long a *dismissed* agent session is kept, with its feed and its
    prompts, counted from when it was dismissed.

    Only a session that has finished and been cleared off its card is ever
    taken: an open one — working, or waiting on a person — is never touched,
    however old, and neither is a finished one still showing on its card.
    Thirty days because a dismissed session is drawn nowhere; the month is for
    whoever goes looking in the database after something went wrong. What the
    agent *did* is on the activity trail, which this does not touch.
    """

    activity_retention_days: int = Field(default=365, ge=0)
    """How long the activity trail keeps a row before moving it to
    ``activity_archive``.

    Moved, not deleted: the trail is the audit record, so an old row goes to a
    cold table nothing reads in the ordinary course and stays there. What
    stops showing is a card's history, the feed and day reports from further
    back than this — a year, so the archive is for the cards nobody is
    working any more.
    """

    meeting_line_retention_days: int = Field(default=90, ge=0)
    """How long what was said in a meeting is kept, counted from its end.

    The words go; the meeting, what it changed and what it asked stay, with the
    time each was heard. Everyone in the room is told the number before
    listening starts, so shortening this is always safe and lengthening it
    breaks a promise made to people already heard.
    """

    @field_validator("voqalize_api_key", "voqalize_agent_id", "gemini_api_key")
    @classmethod
    def _strip_voice_values(cls, value: str) -> str:
        """A key pasted with a space or newline round it, or one that is only
        that, would otherwise count as present and be refused at every use."""
        return value.strip()

    @field_validator("voqalize_cortex_url")
    @classmethod
    def _require_relay_address(cls, value: str) -> str:
        """Refuse a relay address that is not a WebSocket's at startup, where
        the worker would otherwise retry it forever."""
        cleaned = value.strip()
        if not cleaned:
            return ""
        parts = urlsplit(cleaned)
        if parts.scheme not in ("ws", "wss") or not parts.netloc:
            raise ValueError("voqalize_cortex_url is not a WebSocket address such as wss://…/agent")
        return cleaned

    @field_validator("database_url")
    @classmethod
    def _require_async_driver(cls, value: str) -> str:
        """Guard against the sync driver, which would block the event loop."""
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("database_url must use the postgresql+asyncpg:// driver")
        return value

    @field_validator("otlp_endpoint")
    @classmethod
    def _require_http_endpoint(cls, value: str) -> str:
        """Refuse a receiver address that is not ``http(s)://host…`` at startup.

        The exporter would otherwise take it, fail every export in its own
        thread, and leave a deployment that believes it is traced.
        """
        cleaned = value.strip()
        if not cleaned:
            return ""
        parts = urlsplit(cleaned)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError(
                f"otlp_endpoint is {cleaned!r}, which is not an http(s) address such as "
                "http://alloy.monitoring:4318"
            )
        return cleaned

    @field_validator("trusted_proxy_cidrs")
    @classmethod
    def _require_networks(cls, value: list[str]) -> list[str]:
        """Refuse anything that is not a network at startup, not at the first
        request from behind it."""
        for cidr in value:
            try:
                ipaddress.ip_network(cidr.strip(), strict=False)
            except ValueError as exc:
                raise ValueError(
                    f"trusted_proxy_cidrs holds {cidr!r}, which is not a network such as "
                    "172.16.0.0/12 or 127.0.0.1/32"
                ) from exc
        return [cidr.strip() for cidr in value]

    @field_validator("dispatcher_token")
    @classmethod
    def _require_long_token(cls, value: SecretStr) -> SecretStr:
        """Short enough to guess is worse than none: it opens people's keys."""
        token = value.get_secret_value().strip()
        if token and len(token) < 32:
            raise ValueError("dispatcher_token must be at least 32 characters")
        return SecretStr(token)

    @field_validator("vault_keys")
    @classmethod
    def _require_positive_versions(cls, value: dict[int, str]) -> dict[int, str]:
        """Versions are stored in an integer column and compared by size; zero
        or less would sort below the key every deployment already has."""
        for version in value:
            if version < 1:
                raise ValueError(f"vault_keys has version {version}; versions start at 1")
        return value

    @model_validator(mode="after")
    def _one_key_per_version(self) -> Self:
        """Refuse two different version-1 keys at startup.

        Whichever one won, the secrets sealed under the other would read as
        tampered with, which is a far more alarming message than the truth.
        """
        listed = self.vault_keys.get(1, "").strip()
        if listed and self.vault_key.strip() and listed != self.vault_key.strip():
            raise ValueError(
                "vault_key and vault_keys both give a version 1 key, and they differ. "
                "Keep one of them."
            )
        return self

    @property
    def voice_enabled(self) -> bool:
        """Whether this deployment has voice: every key it takes is here.

        The whole off switch. With any of them missing the app runs as if the
        feature had never been written — no mic, no Meetings, no wider content
        policy — rather than offering something that fails when pressed.
        """
        return bool(
            self.voqalize_api_key
            and self.voqalize_agent_id
            and self.voqalize_cortex_url
            and self.gemini_api_key
        )

    @property
    def agent_socket_idle_after(self) -> timedelta:
        return timedelta(seconds=self.agent_socket_idle_seconds)

    @property
    def agent_socket_stamp_every(self) -> timedelta:
        return timedelta(seconds=self.agent_socket_stamp_seconds)

    @property
    def agent_socket_witnesses_for(self) -> timedelta:
        """How long a stamp vouches for a session.

        A live socket cannot go quieter than the idle window without being
        closed, and its latest stamp is never more than one stamp interval
        older than its latest frame; so a socket that is still open has always
        stamped within the two together. A stamp older than that belongs to a
        socket that is gone, whichever process held it.
        """
        return self.agent_socket_idle_after + self.agent_socket_stamp_every

    @property
    def agent_quiet_after(self) -> timedelta:
        return timedelta(seconds=self.agent_quiet_seconds)

    @property
    def agent_reap_every(self) -> timedelta:
        return timedelta(seconds=self.agent_reap_every_seconds)

    @property
    def server_runs_available(self) -> bool:
        """Whether anything is there to start a run on the server."""
        return bool(self.dispatcher_token.get_secret_value())

    @property
    def server_run_limit(self) -> timedelta:
        return timedelta(minutes=self.server_run_limit_minutes)

    @property
    def invite_ttl(self) -> timedelta:
        return timedelta(days=self.invite_ttl_days)

    @property
    def blob_sweep_idle_for(self) -> timedelta:
        return timedelta(seconds=self.blob_sweep_idle_seconds)

    @property
    def blob_sweep_every(self) -> timedelta:
        return timedelta(seconds=self.blob_sweep_every_seconds)

    @property
    def vault_keyring(self) -> VaultKeys:
        """Every vault key this deployment holds, by version, oldest first.

        :attr:`vault_key` is version 1; :attr:`vault_keys` adds the rest. Empty
        when neither is set, which the cipher turns into a loud refusal — see
        :class:`app.core.crypto.VaultCipher`.
        """
        keys = dict(self.vault_keys)
        if self.vault_key.strip():
            keys[1] = self.vault_key
        return tuple(sorted(keys.items()))

    @property
    def trusted_proxies(self) -> tuple[IPv4Network | IPv6Network, ...]:
        """:attr:`trusted_proxy_cidrs`, parsed."""
        return tuple(ipaddress.ip_network(cidr, strict=False) for cidr in self.trusted_proxy_cidrs)

    @field_validator("base_path")
    @classmethod
    def _normalise_base_path(cls, value: str) -> str:
        """``/dev_1``: one leading slash, none trailing, and ``/`` means none.

        Written into HTML, a cookie and a regular expression's neighbourhood,
        so anything beyond a plain path is refused at startup rather than
        escaped in three places.
        """
        cleaned = value.strip().strip("/")
        if not cleaned:
            return ""
        if not re.fullmatch(r"[A-Za-z0-9._~-]+(/[A-Za-z0-9._~-]+)*", cleaned):
            raise ValueError(
                "base_path must be a plain path such as /dev_1 — letters, digits, '.', '_', "
                "'~', '-' and '/'"
            )
        return f"/{cleaned}"

    @property
    def session_cookie_name(self) -> str:
        """The session cookie's name, which differs per deployment on a host.

        Production (:443), staging (:8443) and the dev slots (:9443) share one
        host, and a browser keys cookies on host and name, not port — a cookie
        set on :8443 is sent to :443 too. With one name between them, signing
        in to staging overwrote production's session and the other way round
        (CYLIST-81). So a dev slot is named for its base path, staging and a
        root-served preview for their environment, and only production — and
        someone's own machine — keeps the bare name, so production sessions
        survive the change.
        """
        if self.base_path:
            suffix = re.sub(r"[^A-Za-z0-9]+", "_", self.base_path).strip("_")
        elif self.environment in ("staging", "preview"):
            suffix = self.environment
        else:
            return SESSION_COOKIE
        return f"{SESSION_COOKIE}_{suffix}"

    @property
    def flag_cookie_name(self) -> str:
        """The ``/featureflag`` page's own cookie, one per deployment like the
        session's (CYLIST-219)."""
        return f"{self.session_cookie_name}_flags"

    @property
    def session_cookie_path(self) -> str:
        """The session cookie's path: the base path, so it goes nowhere else."""
        return self.base_path or "/"

    @property
    def blob_dir(self) -> Path:
        """Where uploaded file contents live, addressed by digest."""
        return self.data_dir / "blobs"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def max_request_bytes(self) -> int:
        return self.max_request_kb * 1024

    @property
    def log_dir(self) -> Path:
        """Where log files live when they are written at all."""
        return self.data_dir / "logs"

    @property
    def log_file_path(self) -> Path:
        """The file the log is written to, configured or derived."""
        return self.log_file if self.log_file is not None else self.log_dir / "cylist.log"

    @property
    def log_file_max_bytes(self) -> int:
        return self.log_file_max_mb * 1024 * 1024

    @property
    def safe_database_url(self) -> str:
        """The database URL with its password blanked out, for logging.

        The configured URL carries the password in it, so it can never be
        written to a log or shown on a status page as it stands. What is left
        after redaction — driver, host, port, database — is exactly the part
        worth seeing when a deployment has come up pointed at the wrong one.
        """
        try:
            return make_url(self.database_url).render_as_string(hide_password=True)
        except ArgumentError:
            # Unparseable, so nothing can be said about its shape safely.
            return "<unparseable database url>"

    @property
    def is_deployed(self) -> bool:
        """Whether this is a deployed stack rather than someone's machine.

        Preview, staging and production differ in which data they hold, not in
        how they are run: all three are one container behind ``tailscale
        serve``, reached over HTTPS, holding rows someone would miss. The
        decisions that turn on that — issuing the session cookie ``Secure``,
        refusing to seed fictional data over the top — belong here.

        ``"dev"`` stays out of this set on purpose: it is the default for
        someone's own machine, where neither of those protections should apply.
        The environment this property calls "preview" is a real deployment
        (see DEPLOY.md's Dev section) — it is just not called ``"dev"`` in
        ``CYLIST_ENVIRONMENT``, to avoid exactly this collision.
        """
        return self.environment in ("preview", "staging", "prod")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, read from the environment once."""
    return Settings()


def settings_of(connection: HTTPConnection) -> Settings:
    """The settings the app serving this request or socket was built with.

    The one way to reach them from inside the app. Code holding a connection —
    a middleware, a websocket handler, a dependency — calls this rather than
    :func:`get_settings`, whose cache is process-wide: a test that builds an
    app with its own configuration has to see that configuration, not whatever
    is in the environment.
    """
    settings: Settings = connection.app.state.settings
    return settings


def app_settings(request: Request) -> Settings:
    """:func:`settings_of`, as a FastAPI dependency for a route to declare."""
    return settings_of(request)

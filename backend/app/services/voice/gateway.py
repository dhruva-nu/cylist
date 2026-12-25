"""Asking Voqalize to open a voice session.

One POST, made by the server because it carries the agent's secret key. What
comes back is for the browser: where to send its WebRTC offer, a token good
for this one session, and the relays it may use. It is passed on untouched and
never stored, logged or traced.

**Why a call that fails is always "try again in a minute".** A wrong key, an
empty account, a rate limit and a dead network are the same thing to somebody
who pressed a mic, and none of them is theirs to fix. They are told apart in
``details.cause`` and in the log, for whoever can.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from datetime import timedelta
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from app.config import VOQALIZE_ORIGIN, Settings
from app.core.errors import Reason, ServiceUnavailableError
from app.models.voice import VoiceKind

logger = logging.getLogger(__name__)

CONNECT_URL = f"{VOQALIZE_ORIGIN}/api/v1/sessions.connect"

TIMEOUT_SECONDS = 10.0
"""Longer than a session ever takes to open (well under one second), and short
enough that somebody watching "Connecting" is told rather than left there."""

LONGEST_SESSION = timedelta(hours=1)
"""The longest Voqalize lets a session run, and so the longest anything here can
count on being heard for without being started again."""

BOARD_IDLE_MS = 120_000
"""How long nobody speaks before board voice is told so, and ends."""

SESSION_CONFIG: Mapping[VoiceKind, Mapping[str, Any]] = {
    VoiceKind.BOARD: {"record": False, "idle": {"timeout_ms": BOARD_IDLE_MS}},
    # Everything Voqalize would say of its own accord, off: the "mm-hm" while
    # somebody talks, the line that covers a slow answer, the prompt when a
    # room goes quiet. A meeting is listened to and never spoken in.
    VoiceKind.MEETING: {
        "record": False,
        "idle": {"timeout_ms": 0},
        "ack": {"enabled": False},
        "late": {"enabled": False},
    },
}
"""What each kind of session is opened with. ``record`` is said every time and
not left to Voqalize's default, which is a setting on their side of the line."""


class Cause(StrEnum):
    REFUSED = "refused"
    """Voqalize said no: a wrong key, an unknown agent, an account out of credit."""

    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    UNREACHABLE = "unreachable"
    """No connection, or a failure of Voqalize's own."""


class VoiceUnavailableError(ServiceUnavailableError):
    """Voice is set up here, and could not be started just now."""

    def __init__(self, cause: Cause, *, retry_after: int | None = None) -> None:
        self.retry_after = retry_after
        details: dict[str, Any] = {"cause": cause.value}
        if retry_after is not None:
            details["retry_after"] = retry_after
        super().__init__(
            "Voice isn't available right now. Try again in a minute.",
            details=details,
            reason=Reason.VOICE_UNAVAILABLE,
        )

    @property
    def headers(self) -> dict[str, str]:
        return {} if self.retry_after is None else {"Retry-After": str(self.retry_after)}


class Voqalize:
    """The one thing the app asks of Voqalize."""

    def __init__(
        self, api_key: str, agent_id: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._api_key = api_key
        self._agent_id = agent_id
        self._transport = transport
        """``None`` is the real network; a test answers in Voqalize's place."""

    async def connect(self, voice_session_id: UUID, kind: VoiceKind) -> dict[str, Any]:
        """Open a session, and return Voqalize's answer as it gave it.

        Our row's id is the only thing attached. It is how the worker finds out
        who is calling, and it means nothing to anybody without our database.

        Raises:
            VoiceUnavailableError: whatever the reason; see :class:`Cause`.
        """
        body = {
            "agent_id": self._agent_id,
            "init": {"voice_session_id": str(voice_session_id)},
            "config": SESSION_CONFIG[kind],
        }
        try:
            async with httpx.AsyncClient(
                timeout=TIMEOUT_SECONDS, transport=self._transport
            ) as client:
                response = await client.post(
                    CONNECT_URL, json=body, headers={"Authorization": f"Bearer {self._api_key}"}
                )
        except httpx.TimeoutException:
            raise _failed(voice_session_id, Cause.TIMEOUT, {}) from None
        except httpx.HTTPError as exc:
            raise _failed(
                voice_session_id, Cause.UNREACHABLE, {"error": type(exc).__name__}
            ) from None
        if response.is_success:
            return _answer(voice_session_id, response)
        raise _refusal(voice_session_id, response)


def _answer(voice_session_id: UUID, response: httpx.Response) -> dict[str, Any]:
    """The body, once it is known to hold what the page and the worker need."""
    body = _object(response)
    offer = body.get("webrtc_request_params")
    endpoint = offer.get("endpoint") if isinstance(offer, dict) else None
    if not isinstance(body.get("session_id"), str) or not isinstance(endpoint, str):
        raise _failed(voice_session_id, Cause.UNREACHABLE, {"error": "unexpected answer"})
    parts = urlsplit(endpoint)
    if f"{parts.scheme}://{parts.netloc}" != VOQALIZE_ORIGIN:
        # The docs allow the address to vary. The browser will refuse it, as
        # the content policy names one host, and this line is what says why.
        logger.error(
            "Voqalize sent the browser to a host the content policy does not allow",
            extra={"context": {"voice_session_id": str(voice_session_id), "host": parts.hostname}},
        )
    return body


def _refusal(voice_session_id: UUID, response: httpx.Response) -> VoiceUnavailableError:
    error = _object(response).get("error")
    said = error.get("code") if isinstance(error, dict) else None
    context: dict[str, object] = {
        "status": response.status_code,
        # Voqalize's own short code. Never its message, which can quote back
        # what was sent.
        "code": said if isinstance(said, str) else None,
        "correlation_id": _object(response).get("correlation_id"),
    }
    if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
        return _failed(voice_session_id, Cause.RATE_LIMITED, context, _seconds(response))
    if response.is_server_error:
        return _failed(voice_session_id, Cause.UNREACHABLE, context)
    return _failed(voice_session_id, Cause.REFUSED, context)


def _failed(
    voice_session_id: UUID,
    cause: Cause,
    context: Mapping[str, object],
    retry_after: int | None = None,
) -> VoiceUnavailableError:
    # A refusal will be the same answer to the next person until somebody
    # changes a key or pays a bill; the others pass on their own.
    logger.log(
        logging.ERROR if cause is Cause.REFUSED else logging.WARNING,
        "Voqalize did not open a voice session",
        extra={
            "context": {
                "voice_session_id": str(voice_session_id),
                "cause": cause.value,
                **{key: value for key, value in context.items() if value is not None},
            }
        },
    )
    return VoiceUnavailableError(cause, retry_after=retry_after)


def _object(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _seconds(response: httpx.Response) -> int | None:
    """``Retry-After`` in whole seconds, or None when it is missing or a date."""
    try:
        return max(1, math.ceil(float(response.headers["Retry-After"])))
    except (KeyError, ValueError, OverflowError):
        return None


def voqalize_for(settings: Settings) -> Voqalize | None:
    """The gateway this deployment is configured for, or None with voice off."""
    if not settings.voice_enabled:
        return None
    return Voqalize(settings.voqalize_api_key, settings.voqalize_agent_id)

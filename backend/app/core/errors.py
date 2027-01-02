"""Domain errors and their HTTP translation.

Services raise these; routers stay free of status codes and error shaping.
Every error reaches the client as::

    {"error": {"code": "not_found", "reason": null, "message": "...", "details": {...}}}
"""

from __future__ import annotations

import logging
import math
from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, IntegrityError

logger = logging.getLogger(__name__)


class Reason(StrEnum):
    """Why a request was refused, for a client that must branch on it.

    ``code`` says which class of refusal this is — it follows the HTTP status,
    and is the same for every conflict. A client that wants to tell a taken
    name from a board at its column limit used to match on the message. The
    reason is that distinction as a value: stable, never reworded, and null on
    an error nobody has needed to tell apart. Add a member when a client has to
    branch; never rename one, because clients hold the old spelling.
    """

    DUPLICATE_NAME = "duplicate_name"
    KEY_TAKEN = "key_taken"
    EMAIL_TAKEN = "email_taken"
    ALREADY_HAS_ACCOUNT = "already_has_account"
    ALREADY_INVITED = "already_invited"
    COLUMN_LIMIT = "column_limit"
    COLUMN_MINIMUM = "column_minimum"
    COLUMN_NOT_EMPTY = "column_not_empty"
    LAST_ADMIN = "last_admin"
    LAST_SIGN_IN = "last_sign_in"
    ROLE_PROTECTED = "role_protected"
    ROLE_IN_USE = "role_in_use"
    FOLDER_CYCLE = "folder_cycle"
    FOLDER_TOO_DEEP = "folder_too_deep"
    ROOT_FOLDER_PROTECTED = "root_folder_protected"
    GOAL_HAS_OPEN_CARDS = "goal_has_open_cards"
    GOAL_ACHIEVED = "goal_achieved"
    OPEN_SUBTASKS = "open_subtasks"
    PARENT_FINISHED = "parent_finished"
    AGENT_IN_USE = "agent_in_use"
    AGENT_RUN_OPEN = "agent_run_open"
    AGENT_KEY_MISSING = "agent_key_missing"
    SERVER_RUNS_OFF = "server_runs_off"
    PROMPT_CLOSED = "prompt_closed"
    PROMPT_NOT_WAITING = "prompt_not_waiting"
    PROMPT_BAD_ANSWER = "prompt_bad_answer"
    HOOK_NOT_MANUAL = "hook_not_manual"
    HOOK_OFF = "hook_off"
    TEMPLATE_IN_USE = "template_in_use"
    TOPIC_NOT_EMPTY = "topic_not_empty"
    CHANGED_CONCURRENTLY = "changed_concurrently"
    NOT_ON_PROJECT = "not_on_project"
    MISSING_SCOPES = "missing_scopes"
    ROLE_FORBIDS = "role_forbids"
    VOICE_OFF = "voice_off"
    VOICE_UNAVAILABLE = "voice_unavailable"
    MEETING_LIVE = "meeting_live"
    MEETING_ENDED = "meeting_ended"
    QUESTION_ANSWERED = "question_answered"
    CHANGED_SINCE = "changed_since"
    LATER_CHANGE_FIRST = "later_change_first"
    CARD_GONE = "card_gone"
    ASSIGNEE_GONE = "assignee_gone"


class AppError(Exception):
    """Base class for expected, client-facing failures."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    code: str = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        log_message: str | None = None,
        reason: Reason | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}
        self.log_message = log_message or message
        """What the log says instead of ``message``. A refusal that names a
        person or quotes an address for its client sets this to the same
        sentence in ids, so the log stays pasteable into a bug report."""
        self.reason = reason

    @property
    def headers(self) -> dict[str, str]:
        """Response headers this refusal carries, beyond the envelope.

        Empty for nearly every error. The ones with something to say — a
        ``Retry-After``, a ``WWW-Authenticate`` — override this rather than
        teaching the handler about each class.
        """
        return {}


class UnauthorizedError(AppError):
    """No valid credentials were presented."""

    status_code = status.HTTP_401_UNAUTHORIZED
    code = "unauthorized"

    @property
    def headers(self) -> dict[str, str]:
        return {"WWW-Authenticate": "Bearer"}


class TooManyRequestsError(AppError):
    """The caller has tried this too often, too quickly (CYLIST-121).

    Carries ``Retry-After`` in whole seconds, both as a header and in
    ``details.retry_after``, so a client can wait exactly as long as it must.
    """

    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = "rate_limited"

    def __init__(self, message: str, *, retry_after: float, reason: Reason | None = None) -> None:
        self.retry_after = max(1, math.ceil(retry_after))
        super().__init__(message, details={"retry_after": self.retry_after}, reason=reason)

    @property
    def headers(self) -> dict[str, str]:
        return {"Retry-After": str(self.retry_after)}


class ForbiddenError(AppError):
    """Valid credentials, but *who is asking* may not do this.

    The rule (CYLIST-146): 403 is "not allowed by role" — a missing scope, a
    role that does not carry the permission, not being the project's admin,
    being nobody where a person is needed. Change the caller and the same
    request would pass. A request that no caller could make, because it would
    break an invariant, is :class:`UnprocessableRequestError` instead.
    """

    status_code = status.HTTP_403_FORBIDDEN
    code = "forbidden"


class NotFoundError(AppError):
    """The addressed resource does not exist."""

    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"


class ConflictError(AppError):
    """The request contradicts the current state (duplicate, limit reached)."""

    status_code = status.HTTP_409_CONFLICT
    code = "conflict"


class PayloadTooLargeError(AppError):
    """The request body is bigger than the configured limit allows."""

    status_code = status.HTTP_413_CONTENT_TOO_LARGE
    code = "payload_too_large"


class UnprocessableRequestError(AppError):
    """Well-formed, but it breaks a business rule.

    Whoever sent it: leaving a project with no admin, archiving the last
    person who can sign in, naming a column on another board. A refusal that
    depends on the caller is :class:`ForbiddenError`.
    """

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    code = "unprocessable"


class ServiceUnavailableError(AppError):
    """Something this request needs is not there to be asked: a feature this
    deployment has no keys for, or an outside service that did not answer.

    The one 5xx that is not a bug in Cylist, so it is logged as a refusal
    rather than an error — see :func:`_log_app_error`.
    """

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "service_unavailable"


def not_on_this_project(noun: str, **details: object) -> UnprocessableRequestError:
    """The one refusal for a request that names something not on its project.

    One status and one sentence, whether the thing is on another project or
    does not exist at all (CYLIST-146). Clients branch on ``code``, so two
    answers for one mistake meant every caller special-cased each endpoint;
    and a refusal that told the two apart would say which ids exist on
    projects the caller cannot see.

    Args:
        noun: What was named — ``column``, ``template``, ``goal``, ``task``.
        details: The offending ids, stringified, under the field they came in.
    """
    return UnprocessableRequestError(
        f"That {noun} is not on this project.",
        details={field: str(value) for field, value in details.items()},
        reason=Reason.NOT_ON_PROJECT,
    )


def error_body(
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    reason: Reason | None = None,
) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "reason": reason.value if reason else None,
            "message": message,
            "details": details or {},
        }
    }


INTERNAL_ERROR_MESSAGE = "Something went wrong on our side. Quote the request id if you report it."


def internal_error_response() -> JSONResponse:
    """The 500 every unexpected exception becomes, in the usual envelope.

    Built here and sent from two places: the ``Exception`` handler below, and
    :class:`app.core.request_log.RequestLogMiddleware`, which is the only
    layer that can still put the request id on it — Starlette runs an
    ``Exception`` handler outside every user middleware, so a response sent
    from there would leave without the header.
    """
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=error_body("internal_error", INTERNAL_ERROR_MESSAGE),
    )


_SAFE_ERROR_KEYS = ("type", "loc", "msg")
"""What of a Pydantic error reaches the client.

Not ``input``: for a model-level validator that is the whole body, so a
vault node refused for its kind would echo its plaintext secret back. Not
``ctx`` either: it can carry the rejected value, or the exception object a
custom validator raised, whose message may quote the input. ``url`` is
Pydantic's documentation link and says nothing a client needs.
"""


def _safe_validation_errors(exc: RequestValidationError) -> list[dict[str, Any]]:
    return [{key: error[key] for key in _SAFE_ERROR_KEYS if key in error} for error in exc.errors()]


def register_exception_handlers(app: FastAPI) -> None:
    """Attach handlers that render every failure in the same envelope."""

    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        _log_app_error(request, exc)
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(exc.code, exc.message, exc.details, exc.reason),
            headers=exc.headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Which fields, never their values: a rejected body is exactly where a
        # mistyped password or a vault secret is most likely to be sitting.
        logger.info(
            "Request failed validation",
            extra={"context": {"fields": [".".join(map(str, e["loc"])) for e in exc.errors()]}},
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=error_body(
                "validation_failed",
                "The request body or parameters are invalid.",
                {"fields": jsonable_encoder(_safe_validation_errors(exc))},
            ),
        )

    # The database's own refusals, for when a pre-check lost a race or a
    # value slipped past the schema. Each of these is a Cylist bug to fix where
    # it happened, so it is logged with its traceback; but the client still
    # gets the status the request deserved rather than a 500. The driver's
    # message is never echoed: it quotes the offending row's values.

    @app.exception_handler(IntegrityError)
    async def _integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
        _log_unhandled(request, exc, "Integrity error reached the handler")
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content=error_body(
                "conflict",
                "That clashes with a change made at the same moment. Try again.",
                reason=Reason.CHANGED_CONCURRENTLY,
            ),
        )

    @app.exception_handler(DataError)
    async def _data_error(request: Request, exc: DataError) -> JSONResponse:
        _log_unhandled(request, exc, "Data error reached the handler")
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=error_body("unprocessable", "A value is too long or out of range."),
        )

    @app.exception_handler(OSError)
    async def _os_error(request: Request, exc: OSError) -> JSONResponse:
        # The blob store's disk, or the database's socket: either way the
        # request was fine and the server could not get at what it needed.
        _log_unhandled(request, exc, "Storage unavailable")
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=error_body(
                "service_unavailable", "Storage is unavailable right now. Try again shortly."
            ),
        )

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, __: Exception) -> JSONResponse:
        # A backstop only. RequestLogMiddleware catches, logs and answers
        # everything raised inside it; this sees only what escapes the base
        # path middleware outside it, so logging here would be a second line.
        return internal_error_response()


def _log_unhandled(request: Request, exc: Exception, message: str) -> None:
    logger.error(
        message,
        exc_info=exc,
        extra={"context": {"method": request.method, "path": request.url.path}},
    )


def _log_app_error(request: Request, exc: AppError) -> None:
    """Record why a request was refused.

    The access line in :mod:`app.core.request_log` already carries the status
    and grades the level by it; what it cannot carry is the reason. This adds
    that, at INFO, and leaves the grading alone — so ``grep WARNING`` still
    lists exactly the refused requests, one line each, and the request id on
    that line leads to this one for the explanation.

    A 5xx is different in kind: an :class:`AppError` that renders as a server
    error is a bug in Cylist rather than a client's mistake, so it is logged
    at ERROR with the traceback that produced it. Except a
    :class:`ServiceUnavailableError`, which is an answer and not a failure;
    whoever raised it has already logged what the outside service did.
    """
    context = {
        "code": exc.code,
        "status": exc.status_code,
        "method": request.method,
        "path": request.url.path,
    }
    if exc.status_code >= 500 and not isinstance(exc, ServiceUnavailableError):
        logger.error(
            "Request failed: %s", exc.log_message, exc_info=exc, extra={"context": context}
        )
    else:
        logger.info("Request refused: %s", exc.log_message, extra={"context": context})

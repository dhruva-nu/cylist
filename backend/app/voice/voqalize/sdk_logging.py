"""The SDK's log lines, in our log, without what was said in them.

The SDK writes to loguru, which prints to stderr by itself in a format of its
own, tracebacks annotated with the value of every variable in them. In a
brain, those values are what somebody just said and what their cards say.

So loguru is given one sink, which passes lines on to :mod:`logging`, and
passes on the *text* only of lines known to hold ids, counts and durations.
From anywhere else — a tool that failed quotes its error, a message that did
not parse quotes the message — it says where the line came from, and no more.
"""

from __future__ import annotations

import logging
import traceback
from typing import TYPE_CHECKING

from loguru import logger as loguru_logger

if TYPE_CHECKING:
    from loguru import Message, Record

logger = logging.getLogger("voqalize")

_PLUMBING = frozenset(
    {
        "voqalize.sdk.brain",
        "voqalize.sdk.engine",
        "voqalize.sdk.outbound",
        "voqalize.sdk.wire.serializer",
        "voqalize.sdk.wire.transport",
    }
)
"""The modules whose every line is about sockets, sessions and turns."""

_TURN_COST = ("voqalize.sdk.voice", "_log_turn")
"""The one line of the model's half worth having: tokens and milliseconds."""


def forward_sdk_logs() -> None:
    """Replace loguru's own output with :mod:`logging`'s. Safe to call again."""
    loguru_logger.remove()
    loguru_logger.add(_forward, level="DEBUG", format="{message}", backtrace=False, diagnose=False)
    # At DEBUG these print whole messages, handshake headers and the key in
    # them included, so they are never let that low.
    for chatty in ("websockets", "google_genai", "httpcore"):
        logging.getLogger(chatty).setLevel(logging.INFO)


def _forward(message: Message) -> None:
    record = message.record
    context: dict[str, object] = {"voqalize_session_id": record["extra"].get("session_id")}
    if record["exception"] is not None:
        context["error"] = _raised(record)
    logger.log(
        record["level"].no,
        _text(record),
        extra={"context": {key: value for key, value in context.items() if value}},
    )


def _text(record: Record) -> str:
    where = (record["name"] or "", record["function"])
    if where[0] in _PLUMBING or where == _TURN_COST:
        return record["message"]
    return f"{where[0]}.{where[1]} line {record['line']}: text withheld"


def _raised(record: Record) -> str:
    """The exception's type and where it came from. Not its message, which can
    be anything."""
    exception = record["exception"]
    if exception is None or exception.type is None:
        return "unknown"
    name = exception.type.__name__
    frames = traceback.extract_tb(exception.traceback)
    return f"{name} at {frames[-1].filename}:{frames[-1].lineno}" if frames else name

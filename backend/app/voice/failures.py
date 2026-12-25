"""How an exception is named in the log of a voice call.

By its type and where it was raised, and never by its message or a traceback's
last line. A database error quotes the statement's parameters, a model's error
quotes the request, and in a call either can be what somebody just said.
"""

from __future__ import annotations

import traceback
from types import TracebackType


def described(error: BaseException) -> str:
    """``ValueError at /app/brain.py:12``."""
    return located(type(error), error.__traceback__)


def located(kind: type[BaseException], trace: TracebackType | None) -> str:
    """The same, of an exception that came apart into its type and traceback."""
    frames = traceback.extract_tb(trace)
    where = f" at {frames[-1].filename}:{frames[-1].lineno}" if frames else ""
    return kind.__name__ + where

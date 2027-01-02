"""What a model is shown of a meeting, and the only things it can answer.

There is no way to say "move", "finish", "cancel" or "delete" in a :class:`Reading`,
so there is nothing to be talked into. An answer that is not one, whole, is thrown
away rather than picked over.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any, Final, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ATTEMPTS: Final = 3
"""How often one line is put to the model before it is left unread."""

ATTEMPT_SECONDS: Final = 15.0

BACKOFF_SECONDS: Final = 2.0
"""Before the second attempt, and twice as long before each one after."""

LONGEST_WAIT_SECONDS: Final = 20.0
"""The longest a line is worth holding up the ones behind it for."""


class Kind(StrEnum):
    NEW_TASK = "new_task"
    COMMENT = "comment"
    CHECKLIST_ITEM = "checklist_item"
    DUE_DATE = "due_date"
    ASSIGN = "assign"
    BLOCK = "block"
    UNBLOCK = "unblock"
    ANSWER_AGENT = "answer_agent"
    WHICH_CARD = "which_card"
    """The answer to an open question about which card was meant."""


_Short = Annotated[str, StringConstraints(max_length=200)]
_Long = Annotated[str, StringConstraints(max_length=1000)]


class Item(BaseModel):
    """One thing a line led to, as a model puts it. All of it is checked."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    kind: Kind
    quote: _Long = Field(description="The words of the line it is from, copied exactly.")
    cards: list[_Short] = Field(
        default_factory=list,
        max_length=6,
        description="The refs of every listed card that fits, likeliest first. Not for new_task.",
    )
    text: _Long = Field(
        default="",
        description="new_task and checklist_item: a short title. comment: what was said of the "
        "card. block: why. answer_agent: the answer.",
    )
    who: _Short = Field(
        default="",
        description="The name of the person who will do it, or for block who it waits on, as it "
        "was said. Empty if no name was said.",
    )
    when: _Short = Field(
        default="", description='The words for the day, as they were said: "Tuesday".'
    )
    question: _Short = Field(
        default="", description="The id of the open or agent question this answers, if it does."
    )


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    items: list[Item] = Field(max_length=8)


@dataclass(frozen=True)
class Page:
    """What a model is shown to read one line: plain JSON, every word of it data."""

    shown: dict[str, Any]


def question_handle(index: int) -> str:
    """What an open question is called where a model can see it: never its id."""
    return f"Q{index + 1}"


def agent_handle(index: int) -> str:
    """What an agent's question is called there."""
    return f"A{index + 1}"


def handle_in(answered: str) -> str:
    """The id in what a model gave for one, which it sometimes goes on writing after:
    "A1_or_Q1_not_in_json"."""
    found = re.match(r"[AQ]\d+", answered.strip())
    return found.group() if found else ""


class Reader(Protocol):
    async def read(self, page: Page) -> Reading:
        """Say what the line leads to.

        Raises:
            ReaderBusyError: if asking again in a while may work.
            ReaderFailedError: if it will not.
        """


class ReaderFailedError(Exception):
    """The line could not be read. Says what kind of failure, and never quotes."""


class ReaderBusyError(ReaderFailedError):
    def __init__(self, what: str, *, retry_after: float | None = None) -> None:
        super().__init__(what)
        self.retry_after = retry_after


class PatientReader:
    """Asks a reader again when it is busy, for as long as a line is worth waiting for.

    One for the whole worker, because a rate limit is the whole account's: while one
    is being waited out nobody else asks either, and a line that would have to wait
    too long is given up on without asking.
    """

    def __init__(self, reader: Reader) -> None:
        self._reader = reader
        self._not_before = 0.0

    async def read(self, page: Page) -> Reading:
        for attempt in range(1, ATTEMPTS + 1):
            await self._wait()
            try:
                async with asyncio.timeout(ATTEMPT_SECONDS):
                    return await self._reader.read(page)
            except TimeoutError:
                busy = ReaderBusyError("timeout")
            except ReaderBusyError as error:
                busy = error
            pause = max(busy.retry_after or 0.0, BACKOFF_SECONDS * 2 ** (attempt - 1))
            self._not_before = max(self._not_before, _clock() + pause)
        raise busy

    async def _wait(self) -> None:
        wait = self._not_before - _clock()
        if wait > LONGEST_WAIT_SECONDS:
            raise ReaderBusyError("rate limited", retry_after=wait)
        if wait > 0:
            await asyncio.sleep(wait)


def _clock() -> float:
    return asyncio.get_running_loop().time()

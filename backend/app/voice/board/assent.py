"""Whether somebody said yes, decided by the words and never by a model.

A yes writes to the board, so the whole of what was said has to be one: every
word is part of a way of agreeing, or is nothing at all, like "um". "Yes, but
make it Review" has words left over and is a new request. So is anything else
that is neither: when in doubt nothing is written, and asking again costs a
sentence.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from enum import StrEnum
from typing import Final


class Reply(StrEnum):
    YES = "yes"
    NO = "no"

    AGAIN = "again"
    """Nothing to go on, or they did not catch it. Worth reading out again."""

    SOMETHING_ELSE = "something else"


PRESSED: Final = "i pressed the button"
"""What the page says for a person who decided with the button, so that there is
a turn to answer in. Never a yes: it is a reason to look how the change ended."""

_WORD: Final = re.compile(r"\w+(?:'\w+)?")
"""In any script, so that a word nobody here knows is still one left over."""


def _phrases(*said: str) -> tuple[tuple[str, ...], ...]:
    """Longest first, so that "go ahead" is not a "go" with something after it."""
    return tuple(sorted((tuple(one.split()) for one in said), key=len, reverse=True))


_NOTHING: Final = _phrases(
    *("um", "umm", "uh", "er", "erm", "ah", "oh", "hm", "hmm", "mm", "mhm", "well", "so"),
    *("ok", "okay", "alright", "all right", "right", "please", "thanks", "thank you", "now"),
)
"""Said on the way to something. "Okay" is among them: people say it to show
they are listening, which is not agreeing."""

_ROUND_A_YES: Final = _phrases(
    *("um", "uh", "oh", "ok", "okay", "alright", "please", "thanks", "thank you"),
)
"""The few of those that leave a yes a yes. "Yeah, right" is not one."""

_YES: Final = _phrases(
    *("yes", "yeah", "yep", "yup", "sure", "confirm", "correct", "that's right"),
    *("go ahead", "do it"),
)
"""Every way of agreeing there is. Something missing here costs a sentence, and
something wrong here writes to the board, so it is short and stays short."""

_YES_TO: Final = {
    "move": _phrases("move it"),
    "comment": _phrases("add it", "post it"),
    "create_card": _phrases("create it", "add it"),
    "answer_agent": _phrases("send it"),
    "unblock": _phrases("unblock it"),
    "run_agent": _phrases("run it", "start it"),
    "run_workflow": _phrases("run it", "start it"),
    "approve_step": _phrases("approve", "approved", "approve it"),
}
"""And of agreeing to one kind of change, by saying what it is."""

_NO: Final = _phrases(
    *("no", "nope", "nah", "no way", "not now", "don't", "do not", "don't do it", "do not do it"),
    *("don't do that", "do not do that", "cancel", "cancel it", "cancel that", "stop", "stop it"),
    *("never mind", "nevermind", "forget it", "forget that", "forget about it", "leave it"),
    *("drop it", "scrap that", "scrap it"),
)

_AGAIN: Final = _phrases(
    *("what", "sorry", "pardon", "pardon me", "excuse me", "huh", "come again", "what was that"),
    *("say that again", "say it again", "repeat that", "repeat it", "can you repeat that"),
    *("could you repeat that", "what did you say", "i didn't catch that", "i didn't hear that"),
    *("again", "one more time"),
)


def reply(said: str, kind: str) -> Reply:
    """What somebody answered to a change of this ``kind`` being read back to them."""
    words = _words(said)
    if not _left(words, _NOTHING):
        return Reply.AGAIN
    if not _left(words, _NO, _NOTHING):
        return Reply.NO
    if not _left(words, _YES, _YES_TO.get(kind, ()), _ROUND_A_YES):
        # "Yes?" is somebody asking whether they were spoken to.
        return Reply.AGAIN if "?" in said else Reply.YES
    if not _left(words, _AGAIN, _NOTHING):
        return Reply.AGAIN
    return Reply.SOMETHING_ELSE


def pressed_the_button(said: str) -> bool:
    return " ".join(_words(said)) == PRESSED


def _words(said: str) -> list[str]:
    return _WORD.findall(said.lower().replace("\N{RIGHT SINGLE QUOTATION MARK}", "'"))


def _left(words: list[str], *known: Iterable[tuple[str, ...]]) -> bool:
    """Whether anything is left of ``words`` once these phrases are taken away."""
    phrases = [phrase for some in known for phrase in some]
    at = 0
    while at < len(words):
        fits = [phrase for phrase in phrases if tuple(words[at : at + len(phrase)]) == phrase]
        if not fits:
            return True
        at += max(map(len, fits))
    return False

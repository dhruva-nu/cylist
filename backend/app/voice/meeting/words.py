"""Words, for telling whether two people are talking about the same thing."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator
from typing import Final

_TOKEN: Final = re.compile(r"#?\d+|[^\W\d_]+(?:'[^\W\d_]+)?")

_SHORTENED: Final = re.compile(r"'(ll|ve|m|re|d)\b")
_WHOLE: Final = {"ll": " will", "ve": " have", "m": " am", "re": " are", "d": " would"}

_UNITS: Final = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
)
_SMALL: Final = {word: value for value, word in enumerate(_UNITS.split())}
_DECADES: Final = "twenty thirty forty fifty sixty seventy eighty ninety"
_TENS: Final = {word: value * 10 for value, word in enumerate(_DECADES.split(), start=2)}

_LITTLE_WORDS: Final = (
    "a about add after again all also an and any are as at be been but by can card change "
    "check could did do does doing done fix for from get go going good had has have he her "
    "him his how i if in into is it item its just let like look make me more must my need new "
    "no not now of off ok okay on one or our out over please put really set she should so "
    "some still task than that the their them then there they thing this ticket to too up "
    "update us use was we well were what when which who will with work would write yes yet "
    "you your"
)
SAYS_NOTHING: Final = frozenset(
    # Little words, and the ones a title is wrapped in: "fix the", "add a card for".
    _LITTLE_WORDS.split()
)
"""Words two things can share without being the same thing."""


def fold(text: str) -> str:
    """Lower case, no accents, straight apostrophes: for comparing what was heard with
    what was typed."""
    apart = unicodedata.normalize("NFKD", text.casefold().replace("\u2019", "'"))
    return "".join(letter for letter in apart if not unicodedata.combining(letter))


def tokens(text: str) -> list[str]:
    """Every word and number, folded. A possessive is the word itself, and "I'll" is
    the two it stands for."""
    whole = _SHORTENED.sub(lambda cut: _WHOLE[cut[1]], fold(text))
    return [match.group().removesuffix("'s") for match in _TOKEN.finditer(whole)]


def telling(text: str) -> frozenset[str]:
    """The words that say what a thing is about, less their endings."""
    return frozenset(
        _stem(token)
        for token in tokens(text)
        if token not in SAYS_NOTHING
        and not token.endswith("n't")
        and (len(token) > 1 or token.isdecimal())
    )


def _stem(word: str) -> str:
    """Enough for "tests", "testing" and "tested" to be the test on the card, and for
    "renewal" to be the one that says "renew"."""
    for ending, least in (("ing", 4), ("al", 5), ("ed", 4), ("es", 4), ("s", 3), ("e", 4)):
        if word.endswith(ending) and len(word) - len(ending) >= least and not word.endswith("ss"):
            return word[: -len(ending)]
    return word


DOING: Final = frozenset(
    {"take", "take on", "take over", "take care of", "own", "handle", "do", "run", "start", "begin"}
    | {"finish", "lead", "pick up", "carry out", "look after", "sort out", "perform"}
)
"""Doing a piece of work, whatever the work is: "run the load test" is the load test."""
_DOES: Final = telling(
    "take taking own owning handle run start begin finish pick carry sort perform"
)
_WHAT_IS_DONE: Final = frozenset(
    {"add", "change", "check", "fix", "get", "look", "make", "put", "set", "update", "write"}
)
"""Little words that are most of what a piece of work is, when it is called by them."""


def work_in(title: str) -> frozenset[str]:
    """What a piece of work is: what is done and what to, unless it is only being done.
    Checking the docs is not updating them, and running the load test is the load test."""
    done = frozenset(tokens(title)) & _WHAT_IS_DONE
    return (nouns_in(title) | done) or telling(title)


def nouns_in(title: str) -> frozenset[str]:
    """What a piece of work is done to, as far as that can be told."""
    return telling(title) - _DOES


def numbers(said: Iterable[str]) -> frozenset[int]:
    """The numbers in some words, however they were written down: "195", "one ninety
    five" and "one hundred and ninety five" are one card."""
    found: set[int] = set()
    for run in _runs(said):
        found.update(_values(run))
    return frozenset(found)


def _runs(said: Iterable[str]) -> Iterator[list[str]]:
    run: list[str] = []
    for word in said:
        if word.isdecimal() and len(word) < 10:
            if run:
                yield run
                run = []
            yield [word]
        elif (
            word in _SMALL
            or word in _TENS
            or (word == "hundred" and run)
            or (word == "and" and run[-1:] == ["hundred"])
        ):
            run.append(word)
        elif run:
            yield run
            run = []
    if run:
        yield run


def _values(run: list[str]) -> Iterator[int]:
    if run[0].isdecimal():
        yield int(run[0])
        return
    pieces: list[int] = []
    for word in run:
        if word == "and":
            continue
        if word == "hundred":
            pieces.append((pieces.pop() if pieces else 1) * 100)
        elif word in _TENS:
            _add(pieces, _TENS[word], room=100)
        else:
            _add(pieces, _SMALL[word], room=10 if _SMALL[word] < 10 else 100)
    if pieces:
        yield int("".join(str(piece) for piece in pieces)[:9])


def _add(pieces: list[int], value: int, *, room: int) -> None:
    """ "ninety" then "five" is ninety-five, and "one" then "ninety" is one, ninety."""
    if pieces and value and pieces[-1] and pieces[-1] % room == 0:
        pieces[-1] += value
    else:
        pieces.append(value)

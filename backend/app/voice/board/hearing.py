"""Which card, goal or project somebody meant, from what a transcriber made of it.

"CYLIST-195" said aloud arrives as "cylist one ninety five", "list 195" or "see
why list one ninety five". So a reference is worked out from the one part that
survives, which is the number, and from the board the person is on; the word in
front of it counts only when it is another project of theirs. Nothing here says
that a card exists: whoever asks looks that up, and asks the person when it is
not one card.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from difflib import SequenceMatcher
from typing import Final

from app.services import references

_UNITS: Final = {
    word: number
    for number, word in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
        ]
    )
}
_TENS: Final = {
    word: number * 10
    for number, word in enumerate(
        ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"], start=2
    )
}
_NUMBER_WORDS: Final = _UNITS.keys() | _TENS.keys() | {"hundred"}

_WRITTEN: Final = re.compile(r"\b([a-z][a-z0-9]*)-(\d{1,9})(?:-(\d{1,9}))?\b", re.IGNORECASE)
_TOKEN: Final = re.compile(r"[a-z]+|\d+")

THIS: Final = frozenset(
    {"", "it", "this", "that", "here", "this one", "that one", "this card", "that card", "the card"}
    | {"this goal", "that goal", "the goal", "current", "the current card", "same card", "the same"}
)
"""What people call the thing in front of them."""

_FILLER: Final = frozenset(
    [
        "a",
        "about",
        "an",
        "and",
        "board",
        "called",
        "card",
        "cards",
        "epic",
        "for",
        "goal",
        "in",
        "is",
        "it",
        "my",
        "named",
        "of",
        "on",
        "one",
        "open",
        "our",
        "please",
        "project",
        "show",
        "task",
        "that",
        "the",
        "this",
        "ticket",
        "to",
    ]
)
"""Words that say what kind of thing is meant and not which."""

GOOD_ENOUGH: Final = 0.6
"""How much of what was said a title has to answer to be what was meant."""

SAID: Final = 1.0
"""What a title scores when the words said are in it, one after another."""

AS_GOOD: Final = 0.15
"""How far behind the best match another still counts as just as likely."""


def is_this(text: str) -> bool:
    return " ".join(words_of(text)) in THIS


def words_of(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def compact(text: str) -> str:
    """Letters and digits only, with spoken digits written: "K three S" is "k3s"."""
    return "".join(str(_UNITS.get(word, word)) for word in words_of(text))


def _number_at(words: Sequence[str], start: int) -> tuple[int, int] | None:
    """The number spoken from ``start``, and where it ends.

    People read a reference as a year or a phone number as often as a quantity,
    so the parts are written side by side unless "hundred" joins them: "one
    ninety five", "one nine five" and "one hundred and ninety five" are all 195.
    """
    if words[start].isdigit():
        return (int(words[start]), start + 1) if len(words[start]) <= 9 else None
    written, at = "", start
    hundreds = 0
    while at < len(words):
        word = words[at]
        if word in _TENS:
            value = _TENS[word]
            unit = _UNITS.get(words[at + 1], 0) if at + 1 < len(words) else 0
            if 0 < unit < 10:
                value, at = value + unit, at + 1
            written += str(value)
        elif word in _UNITS:
            written += str(_UNITS[word])
        elif word in ("oh", "o") and written:
            written += "0"
        elif word == "hundred" and written and not hundreds:
            hundreds, written = int(written) * 100, ""
            if at + 2 < len(words) and words[at + 1] == "and" and words[at + 2] in _NUMBER_WORDS:
                at += 1
        else:
            break
        at += 1
    if not written and not hundreds:
        return None
    number = hundreds + int(written or 0)
    return (number, at) if number < 10**9 else None


def _called(projects: Mapping[str, str]) -> dict[str, str]:
    """Every way of saying a project, and the key of the one it means."""
    names = {compact(name): key for key, name in projects.items() if compact(name)}
    return names | {compact(key): key for key in projects}


def written_references(text: str, projects: Mapping[str, str], here: str | None) -> list[str]:
    """The cards ``text`` names in full, as ``CYLIST-195``, none of them checked.

    A key that is no project of theirs is taken for a mishearing of the one in
    front of them. ``projects`` is the key and name of every project the person
    is on, and ``here`` the key of that one.
    """
    called = _called(projects)
    found = []
    for written in _WRITTEN.finditer(text):
        parsed = references.task_reference(written.group())
        key = called.get(parsed.key.lower(), here) if parsed else None
        if parsed is not None and key is not None:
            sub = f"-{parsed.sub_number}" if parsed.sub_number else ""
            found.append(f"{key}-{parsed.number}{sub}")
    return list(dict.fromkeys(found))


def spoken_references(text: str, projects: Mapping[str, str], here: str | None) -> list[str]:
    """The cards the numbers in ``text`` may name, none of them checked."""
    called = _called(projects)
    words = words_of(_WRITTEN.sub(" ", text))
    found = []
    at = 0
    while at < len(words):
        number = _number_at(words, at)
        if number is None:
            at += 1
            continue
        named = next(
            (
                called[said]
                for taking in (4, 3, 2, 1)
                if taking <= at and (said := "".join(words[at - taking : at])) in called
            ),
            here,
        )
        if named is not None and number[0]:
            found.append(f"{named}-{number[0]}")
        at = number[1]
    return list(dict.fromkeys(found))


def projects_in(text: str, projects: Mapping[str, str]) -> list[str]:
    """The projects ``text`` names outright."""
    words = words_of(text)
    said = {
        "".join(words[start:end])
        for start in range(len(words))
        for end in range(start + 1, min(start + 5, len(words)) + 1)
    }
    return list(dict.fromkeys(key for name, key in _called(projects).items() if name in said))


_WEEKDAYS: Final = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
_ISO: Final = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def day_named(text: str, today: date) -> date | None:
    """The day ``text`` names. A weekday is the last one there was."""
    if written := _ISO.search(text):
        try:
            return date.fromisoformat(written.group())
        except ValueError:
            return None
    said = words_of(text)
    if "yesterday" in said:
        return today - timedelta(days=2 if "before" in said else 1)
    if "today" in said:
        return today
    for number, name in enumerate(_WEEKDAYS):
        if name in said:
            return today - timedelta(days=(today.weekday() - number) % 7)
    return None


def _alike(said: str, title: str) -> float:
    """How well a title answers to what was said, from 0 to 1."""
    if compact(said) == compact(title):
        return 2.0  # said in full, so nothing else is as likely
    wanted = [word for word in words_of(said) if word not in _FILLER]
    if not wanted:
        return 0.0
    squeezed = compact(" ".join(wanted))
    # Not digits alone: 195 is a card's number, whatever "1950" is part of.
    if len(squeezed) >= 3 and not squeezed.isdigit() and squeezed in compact(title):
        return 1.0
    has = words_of(title)
    return sum(max((_same(word, other) for other in has), default=0.0) for word in wanted) / len(
        wanted
    )


def _same(word: str, other: str) -> float:
    if word == other:
        return 1.0
    if word.isdigit() or other.isdigit():
        return 0.0
    # Squared, so that a few letters in common do not add up to a word.
    return SequenceMatcher(None, word, other).ratio() ** 2


def titled[T](
    said: str, among: Iterable[tuple[T, str]], *, at_least: float = GOOD_ENOUGH
) -> list[T]:
    """The things whose title answers to ``said``, best first: one if it is
    clear which was meant, several if it is not, none if nothing is close."""
    scored = sorted(
        ((_alike(said, title), at, thing) for at, (thing, title) in enumerate(among)),
        key=lambda entry: (-entry[0], entry[1]),
    )
    if not scored or scored[0][0] < at_least:
        return []
    best = scored[0][0]
    return [thing for score, _, thing in scored if score >= best - AS_GOOD]

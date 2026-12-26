"""Which card, goal or project somebody meant, from what a transcriber made of it.

"CYLIST-195" said aloud arrives as "cylist one ninety five", "list 195" or "see
why list one ninety five". So a reference is worked out from the one part that
survives, which is the number, and from the board the person is on. But people
also say numbers that are no reference, as in "the phase two card" or "the
deployment one", so a :class:`Numbered` keeps the other words said with it, and
one that has any is not to be opened on its number alone. Nothing here says that
a card exists: whoever asks looks that up, and asks the person when it is not
one card.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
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
        "number",
        "of",
        "on",
        "one",
        "open",
        "our",
        "please",
        "project",
        "show",
        "task",
        "tasks",
        "that",
        "the",
        "this",
        "ticket",
        "tickets",
        "to",
    ]
)
"""Words that say what kind of thing is meant and not which."""

GOOD_ENOUGH: Final = 0.6
"""How much of what was said a title has to answer to be what was meant."""

IN_FULL: Final = 2.0
"""What a title scores when it is exactly what was said."""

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


_KINDS: Final = frozenset({"card", "number", "task", "ticket"})
_COUNTED: Final = frozenset({"cards", "tasks", "tickets", "of"})
"""What follows a number of things, as in "the two cards"."""

_SPELLED: Final = {"see": "c", "sea": "c", "why": "y"}
"""Letters, as a transcriber writes them: "see why list" is "cylist"."""

_PART: Final = 4
"""The fewest letters of a project's name that are taken for it."""


@dataclass(frozen=True)
class Numbered:
    """The numbers somebody said, and whatever else they said with them."""

    references: tuple[str, ...] = ()
    """The cards those numbers may name, none of them checked."""

    numbers: frozenset[int] = frozenset()

    rest: str = ""
    """The other words that say which card, if any do. With some, a number may
    be part of a title, or no more than how many."""

    loosely: str = ""
    """What was taken for a project's name without being one: "list 195"."""

    one: bool = False
    """Whether "one" was said as in "the pager one", or "phase one"."""


def by_number(text: str, projects: Mapping[str, str], here: str | None) -> Numbered:
    """The numbers in ``text``, on the project named beside each or else ``here``."""
    called = _called(projects)
    words = words_of(text)
    spans: list[tuple[int, int, int]] = []
    passed: set[int] = set()
    one = False
    at = 0
    while at < len(words):
        number = _number_at(words, at)
        if number is None:
            at += 1
            continue
        value, end = number
        if end < len(words) and words[end] in _COUNTED:
            passed.update(range(at, end))
        elif words[at:end] == ["one"] and not _is_a_number(words, at, called):
            passed.add(at)
            one = True
        else:
            spans.append((at, end, value))
        at = end

    found: list[tuple[str | None, int]] = []
    rest: list[str] = []
    loosely: list[str] = []
    said_from = 0
    for start, end, value in spans:
        before = [words[n] for n in range(said_from, start) if n not in passed]
        key, others, loose = _project_before(before, called, here)
        found.append((key, value))
        rest += others
        loosely += loose
        said_from = end
    after = [words[n] for n in range(said_from, len(words)) if n not in passed]
    named = projects_in(" ".join(after), projects)
    if found and found[-1][0] is None and len(named) == 1:
        # "Seven on atlas billing."
        found[-1] = (named[0], found[-1][1])
        after = _without(after, called)
    rest += after
    keys = ((key or here, value) for key, value in found)
    return Numbered(
        references=tuple(
            dict.fromkeys(f"{key}-{value}" for key, value in keys if key is not None and value)
        ),
        numbers=frozenset(value for _, value in found),
        rest=" ".join(word for word in rest if word not in _FILLER),
        loosely=" ".join(loosely),
        one=one,
    )


def _is_a_number(words: Sequence[str], at: int, called: Mapping[str, str]) -> bool:
    """Whether the "one" there is the number: "card one", and not "the pager one"."""
    if at == 0:
        return set(_without(list(words[1:]), called)) <= {"please", "on", "in"}
    return words[at - 1] in _KINDS or _named_at_the_end(words[:at], called) is not None


def _named_at_the_end(words: Sequence[str], called: Mapping[str, str]) -> tuple[str, int] | None:
    """The project the last of ``words`` name outright, and how many of them do."""
    for taking in range(min(4, len(words)), 0, -1):
        tail = words[-taking:]
        for said in ("".join(tail), "".join(_SPELLED.get(word, word) for word in tail)):
            if said in called:
                return called[said], taking
    return None


def _project_before(
    words: list[str], called: Mapping[str, str], here: str | None
) -> tuple[str | None, list[str], list[str]]:
    """The project the words before a number name, the words that are not part of
    that, and those that were only close to it."""
    while words:
        if (named := _named_at_the_end(words, called)) is not None:
            return named[0], words[: -named[1]], []
        if words[-1] not in _FILLER:
            break
        words = words[:-1]
    left = [word for word in words if word not in _FILLER]
    said = "".join(left)
    # The board they are on first: it is the likelier of two that sound alike.
    for name, key in sorted(called.items(), key=lambda entry: entry[1] != here):
        if len(said) >= _PART and (
            name.startswith(said)
            or name.endswith(said)
            or SequenceMatcher(None, said, name).ratio() >= 0.8
        ):
            return key, [], left
    return None, left, []


def _without(words: list[str], called: Mapping[str, str]) -> list[str]:
    """``words`` with the project they name taken out."""
    for end in range(len(words), 0, -1):
        if (named := _named_at_the_end(words[:end], called)) is not None:
            return words[: end - named[1]] + words[end:]
    return words


def spoken_references(text: str, projects: Mapping[str, str], here: str | None) -> list[str]:
    """The cards the numbers in ``text`` may name, none of them checked."""
    return list(by_number(_WRITTEN.sub(" ", text), projects, here).references)


def numbers_in(text: str) -> set[int]:
    words, found, at = words_of(text), set(), 0
    while at < len(words):
        number = _number_at(words, at)
        if number is not None:
            found.add(number[0])
        at = number[1] if number else at + 1
    return found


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
        return IN_FULL  # so nothing else is as likely
    wanted = [word for word in words_of(said) if word not in _FILLER]
    if not wanted:
        return 0.0
    squeezed = compact(" ".join(wanted))
    # Not digits alone: 195 is a card's number, whatever "1950" is part of.
    if len(squeezed) >= 3 and not squeezed.isdigit() and squeezed in compact(title):
        return 1.0
    has = words_of(title)
    alike = [max((_same(word, other) for other in has), default=0.0) for word in wanted]
    score = sum(alike) / len(alike)
    # A number in common does not make up for words that are not.
    named = [
        near
        for word, near in zip(wanted, alike, strict=True)
        if not word.isdigit() and word not in _NUMBER_WORDS
    ]
    return min(score, sum(named) / len(named)) if named else score


def _same(word: str, other: str) -> float:
    word, other = (str(_UNITS.get(each, each)) for each in (word, other))
    if word == other:
        return 1.0
    # Of a few letters, one that differs makes another word: "two" and "to".
    if word.isdigit() or other.isdigit() or min(len(word), len(other)) < 4:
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

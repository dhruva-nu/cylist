"""Which day was meant, worked out from the words and today's date by rule.

"Tuesday" is the next Tuesday after today. Anything that could be two days is
none: a date nobody can place is left off, where somebody will see it is missing.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from typing import Final

from app.voice.meeting.words import numbers, tokens

_WEEKDAYS: Final = {
    name[:cut].lower(): day
    for day, name in enumerate(calendar.day_name)
    for cut in (3, 4, 5, len(name))
}
_MONTHS: Final = {
    name[:cut].lower(): month
    for month, name in enumerate(calendar.month_name)
    if name
    for cut in (3, 4, len(name))
}
_ORDINAL_WORDS: Final = (
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth "
    "thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth"
)
_ORDINALS: Final = {
    word: value
    for value, word in enumerate(
        _ORDINAL_WORDS.split(),
        start=1,
    )
} | {"thirtieth": 30}

_ROUND_A_DAY: Final = (
    "a an at be before by close cob coming due end eod for in it latest make morning "
    "afternoon evening night noon midday of on or say that the this till until next"
)
_FILLER: Final = frozenset(_ROUND_A_DAY.split())
"""What is said round a day without changing which one it is. "Next Tuesday" is
the next Tuesday, as "Tuesday" is."""

_ISO: Final = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_AT_A_TIME: Final = re.compile(r"\bat (?:\d+|[a-z]+)\b", re.IGNORECASE)
_WRITTEN_ORDINAL: Final = re.compile(r"(?<=\d)(st|nd|rd|th)\b", re.IGNORECASE)


def meant(when: str, today: date, said: Sequence[str]) -> date | None:
    """The day some words name, or None if they name none, or were not said."""
    aloud = {token for line in said for token in _words(line)}
    words = _words(when)
    if not words or any(word not in aloud for word in words):
        return None
    return resolve(when, today)


def is_a_day(word: str) -> bool:
    """Whether a word is one that days are named with."""
    named = {"today", "tonight", "tomorrow", "week", "weeks", "month", "day", "days"}
    return bool(
        word in named
        or word in _WEEKDAYS
        or word in _MONTHS
        or word in _ORDINALS
        or word in _FILLER
        or numbers([word])
    )


def names(words: Sequence[str]) -> frozenset[str]:
    """What says which day in some words that are all of a day, "by" and "on" and the
    hour aside. Empty if they are not."""
    said = _AT_A_TIME.sub(" ", " ".join(words)).removeprefix(", ")
    if not re.fullmatch(r"(?:by |on |before )?(?:the )?day after tomorrow", said):
        left = re.sub(r"^to | from (?:now|today)$", " ", said).split()
        if not all(is_a_day(word) for word in left):
            return frozenset()
    return frozenset(said.split()) - _FILLER - {"to"}


_COUNTS: Final = {word: str(number) for word, number in _ORDINALS.items()}


def cardinal(text: str) -> str:
    """ "The 28" for "the 28th", so that it is a number and not a number and a word."""
    return _WRITTEN_ORDINAL.sub("", text)


def count(word: str) -> str:
    """ "2" for "second", so that it is the one number however it was put."""
    return _COUNTS.get(word, word)


def _words(text: str) -> list[str]:
    return tokens(cardinal(text))


def resolve(when: str, today: date) -> date | None:
    """:func:`meant`, of words that were said. Never a day that has passed."""
    iso = _ISO.search(when)
    if iso:
        day = _day(int(iso[1]), int(iso[2]), int(iso[3]))
    else:
        when = _AT_A_TIME.sub(" ", when)
        # "The 5th" is a day. "By five" is as likely to be a time.
        numbered = bool(_WRITTEN_ORDINAL.search(when)) or bool(_ORDINALS.keys() & set(tokens(when)))
        day = _from_words(_words(when), today, numbered=numbered)
    return day if day is not None and day >= today else None


def _from_words(words: list[str], today: date, *, numbered: bool = True) -> date | None:
    said = " ".join(words)
    if re.search(r"\bday after tomorrow\b", said):
        return today + timedelta(days=2)
    ending = re.search(r"\bend of (?:the |this |next )?(week|month)\b", said)
    if ending:
        return _end_of(ending[1], today, following="next" in words)
    span = re.search(r"\bin (.+) (day|days|week|weeks)$", said) or re.search(
        r"^(?:by )?(.+) (day|days|week|weeks) from (?:now|today)$", said
    )
    if span:
        return _in(span[1], span[2], today)
    away = re.search(r"\b(week|fortnight) (?:from|on) (.+)$", said)
    if away:
        return _later(resolve(away[2], today), 14 if away[1] == "fortnight" else 7)

    in_a_week = re.search(r"\bnext week\b", said)
    if in_a_week:
        words = _without(words, "next", "week")
    if re.search(r"\bend of (?:the )?day\b", said):
        words = _without(words, "day")
        if all(word in _FILLER for word in words):
            return today
    left = [word for word in words if word not in _FILLER]
    if in_a_week or (len(left) == 2 and left[1] == "week"):
        # "Tuesday next week" is in the week after this one, and "Tuesday week" the
        # Tuesday after the next.
        if left[:1] == [] or left[0] not in _WEEKDAYS or len(left) > (1 if in_a_week else 2):
            return None
        if in_a_week:
            return today + timedelta(days=7 - today.weekday() + _WEEKDAYS[left[0]])
        return _next(_WEEKDAYS[left[0]], today) + timedelta(days=7)
    if left in (["today"], ["tonight"]):
        return today
    if left == ["tomorrow"]:
        return today + timedelta(days=1)
    weekdays = [_WEEKDAYS[word] for word in left if word in _WEEKDAYS]
    rest = [word for word in left if word not in _WEEKDAYS]
    if len(weekdays) > 1:
        return None
    if not rest:
        return _next(weekdays[0], today) if weekdays else None
    if not numbered and not any(word in _MONTHS for word in rest):
        return None
    day = _calendar_day(rest, today)
    if day is not None and weekdays and day.weekday() != weekdays[0]:
        return None
    return day


def _without(words: list[str], *these: str) -> list[str]:
    return [word for word in words if word not in these]


def _next(weekday: int, today: date) -> date:
    return today + timedelta(days=(weekday - today.weekday() - 1) % 7 + 1)


def _later(day: date | None, days: int) -> date | None:
    return day + timedelta(days=days) if day is not None else None


def _in(count: str, unit: str, today: date) -> date | None:
    how_many = {1} if count in ("a", "an") else numbers(count.split())
    if len(how_many) != 1:
        return None
    [number] = how_many
    days = number * (7 if unit.startswith("week") else 1)
    return today + timedelta(days=days) if days <= 366 else None


def _end_of(unit: str, today: date, *, following: bool) -> date:
    """The Friday of a week, and the last day of a month."""
    if unit == "week":
        if following:
            return today + timedelta(days=4 - today.weekday() + 7)
        return today + timedelta(days=(4 - today.weekday()) % 7)
    month = today.replace(day=1)
    if following:
        month = (month + timedelta(days=31)).replace(day=1)
    return month.replace(day=calendar.monthrange(month.year, month.month)[1])


def _calendar_day(words: list[str], today: date) -> date | None:
    months = [_MONTHS[word] for word in words if word in _MONTHS]
    rest = [word for word in words if word not in _MONTHS]
    years = [int(word) for word in rest if word.isdecimal() and len(word) == 4]
    days = _day_numbers(word for word in rest if not (word.isdecimal() and len(word) == 4))
    if days is None or len(months) > 1 or len(years) > 1:
        return None
    if not months:
        return None if years else _next_numbered(days, today)
    if years:
        return _day(years[0], months[0], days)
    this_year = _day(today.year, months[0], days)
    if this_year is not None and this_year >= today:
        return this_year
    return _day(today.year + 1, months[0], days)


def _day_numbers(words: Iterable[str]) -> int | None:
    """One day of the month, from "5", "fifth" or "twenty first"; None for anything else."""
    left = list(words)
    ordinal = _ORDINALS.get(left[-1]) if left else None
    if ordinal is not None:
        left = left[:-1]
        if not left:
            return ordinal
        if left in (["twenty"], ["thirty"]) and ordinal < 10:
            return ordinal + (20 if left == ["twenty"] else 30)
        return None
    found = numbers(left)
    known = all(word.isdecimal() or numbers([word]) for word in left)
    return next(iter(found)) if len(found) == 1 and known else None


def _next_numbered(day: int, today: date) -> date | None:
    """ "The 5th": this month's, or the next month's once that has gone."""
    this = _day(today.year, today.month, day)
    if this is not None and this > today:
        return this
    after = (today.replace(day=1) + timedelta(days=31)).replace(day=1)
    return _day(after.year, after.month, day)


def _day(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None

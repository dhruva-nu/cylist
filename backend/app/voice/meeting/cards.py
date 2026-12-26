"""Which card something is about. One, or the ones it could be.

A model reads the sentence and says which card. That is a suggestion: a card is only
the one if words somebody said point at it, and at no other card as well. "It" is
whatever card was last pointed at.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import Final
from uuid import UUID

from app.services.commands.meetings import MAX_CARD_CHOICES
from app.services.meetings.surroundings import OpenCard
from app.voice.meeting.words import DOING, fold, numbers, telling, tokens

_BY_NUMBER: Final = 100
"""How well a card's own number says which it is, beside any words of its title."""

_CALLED: Final = frozenset({"card", "ticket", "number", "task"})
_BETWEEN: Final = frozenset({"of", "the", "those", "these", "two", "three", "our"})
_THEM: Final = frozenset({"them", "cards", "tickets", "tasks"})
_PULL: Final = re.compile(r"(?:#|\bpr\s*#?|\bpull request\s*#?)(\d+)")


@dataclass(frozen=True)
class Which:
    """The cards something could be about, the likeliest first."""

    cards: list[OpenCard]
    sure: bool
    """What was said says so: it is this one, or each of these."""


@dataclass(frozen=True)
class _Said:
    """One line, taken apart once however many cards it is held against."""

    telling: frozenset[str]
    called: frozenset[int]
    """The numbers something was called by: "card 195"."""
    numbers: frozenset[int]
    """Those, and every other that is not a small one."""
    pulls: frozenset[int]

    @classmethod
    def of(cls, line: str, key: str) -> _Said:
        words = tokens(_PULL.sub(" ", fold(line)))
        called: set[int] = set()
        for index, word in enumerate(words):
            if word in _CALLED or word == fold(key):
                called |= _leading(words[index + 1 :])
        return cls(
            telling=telling(line),
            called=frozenset(called),
            numbers=frozenset(called | {number for number in numbers(words) if number >= 10}),
            pulls=frozenset(int(number) for number in _PULL.findall(fold(line))),
        )


@dataclass(frozen=True)
class Talk:
    """What was said lately, as far as it says which card is being talked about."""

    key: str
    lines: Sequence[str]
    """Oldest first, the one being read last."""
    dealt_with: Sequence[Collection[UUID]] = field(default=())
    """The cards each of those lines already led to something on."""

    names: frozenset[str] = frozenset()
    """The people's, which a title can have in it. "Rahul will take it" is not about
    the card called "Interview Rahul"."""

    @cached_property
    def _said(self) -> list[_Said]:
        return [_Said.of(line, self.key) for line in self.lines]

    @cached_property
    def _titles(self) -> dict[str, frozenset[str]]:
        return {}

    def about(self, card: OpenCard) -> frozenset[str]:
        """The telling words of a card's title."""
        if card.title not in self._titles:
            self._titles[card.title] = telling(card.title) - self.names
        return self._titles[card.title]

    def points_at(self, card: OpenCard, *, bare: bool = False) -> list[int]:
        """How much each line has of this card in it, in the order of ``lines``.

        ``bare`` is for a card already thought to be meant: a number with nothing in
        front of it is then its own, where otherwise it may be a day or a count.
        """
        about = self.about(card)
        found = []
        for index, line in enumerate(self._said):
            score = len(about & line.telling)
            if (
                card.number in (line.numbers if bare else line.called)
                or card.pull_requests & line.pulls
            ):
                score = _BY_NUMBER
            elif index < len(self.dealt_with) and card.id in self.dealt_with[index]:
                score = max(score, 1)
            found.append(score)
        return found

    def points_at_each(self, group: Sequence[OpenCard]) -> bool:
        """Whether the line being read means all of these, and not one of them.

        "Staging and production certificates" has a word for each that is not the
        other's, and "both certificates" says so. "The certificate" does neither,
        whatever else is in the sentence.
        """
        if len(group) < 2:
            return False
        said = self._said[-1]
        shared = frozenset.intersection(*(self.about(card) for card in group))
        if all(
            self.points_at(card, bare=True)[-1] == _BY_NUMBER
            or said.telling
            & self.about(card).difference(*(self.about(one) for one in group if one != card))
            for card in group
        ):
            return True
        words = tokens(self.lines[-1])
        for index, word in enumerate(words):
            if word == "all" or (word == "both" and len(group) == 2):
                rest = [one for one in words[index + 1 :] if one not in _BETWEEN][:1]
                if rest and (rest[0] in _THEM or telling(rest[0]) & shared):
                    return True
        return False


def which(
    named: Sequence[str],
    cards: Sequence[OpenCard],
    talk: Talk,
    *,
    besides: Collection[UUID] = (),
) -> Which:
    """The card among ``cards`` these references mean.

    Args:
        named: References a model gave, likeliest first. One that is not on the list
            it was shown is nothing.
        besides: Cards the same line says the same of, by :meth:`Talk.points_at_each`,
            which are therefore not rivals for this one.
    """
    by_reference = {fold(card.reference): card for card in cards}
    wanted = [by_reference[fold(ref)] for ref in named if fold(ref) in by_reference]
    wanted = list(dict.fromkeys(wanted))
    if not wanted:
        return Which([], sure=False)
    points = {card.id: talk.points_at(card, bare=card in wanted) for card in cards}
    if len(wanted) > 1 and all(card.id in besides for card in wanted):
        return Which(wanted, sure=True)

    numbered = [card for card in wanted if points[card.id][-1] == _BY_NUMBER]
    if len(numbered) == 1:
        return Which(numbered, sure=True)
    if len(wanted) > 1:
        return Which(wanted[:MAX_CARD_CHOICES], sure=False)

    [card] = wanted
    rivals = _rivals(card, [one for one in cards if one.id not in besides], points)
    pointed_at = any(points[card.id])
    return Which([card, *rivals][:MAX_CARD_CHOICES], sure=pointed_at and not rivals)


def _rivals(
    card: OpenCard, cards: Sequence[OpenCard], points: Mapping[UUID, list[int]]
) -> list[OpenCard]:
    """Other cards the same words point at as well as they point at this one, or
    that have been pointed at since, best first."""
    mine = points[card.id]
    if not any(mine):
        return []
    last = max(index for index, score in enumerate(mine) if score)
    found: list[tuple[int, OpenCard]] = []
    for other in cards:
        if other.id == card.id:
            continue
        theirs = points[other.id]
        as_well = theirs[last] >= mine[last]
        since = max(theirs[last + 1 :], default=0)
        # A word in passing is not a change of subject. Half of a title is.
        if as_well or (since and since * 2 >= max(2, len(work_in(other.title)))):
            found.append((max(theirs[last], since), other))
    return [other for _, other in sorted(found, key=lambda pair: -pair[0])]


def same_work(one: str, other: str) -> bool:
    """Whether two titles are for the same piece of work, by their words."""
    about = work_in(one)
    return bool(about) and about == work_in(other)


def like_work(one: str, other: str) -> bool:
    """Whether one title has all of the other in it, and may be more of the same."""
    a, b = work_in(one), work_in(other)
    return bool(a and b) and (a <= b or b <= a)


def work_in(title: str) -> frozenset[str]:
    """What a piece of work is, less the words for doing it, unless it has no others."""
    return telling(title) - DOING or telling(title)


def _leading(words: list[str]) -> frozenset[int]:
    """The number some words begin with."""
    for length in range(min(6, len(words)), 0, -1):
        if all(word in ("hundred", "and") or numbers([word]) for word in words[:length]):
            return numbers(words[:length]) if words[length - 1] != "and" else frozenset()
    return frozenset()

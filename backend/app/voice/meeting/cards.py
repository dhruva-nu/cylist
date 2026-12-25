"""Which card something is about. One, or the ones it could be.

A model reads the sentence and says which card. That is a suggestion: a card is only
the one if words somebody said point at it, and at no other card as well. "It" is
whatever card was last pointed at.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final
from uuid import UUID

from app.services.commands.meetings import MAX_CARD_CHOICES
from app.services.meetings.surroundings import OpenCard
from app.voice.meeting.words import fold, numbers, telling, tokens

_BY_NUMBER: Final = 100
"""How well a card's own number says which it is, beside any words of its title."""

_CALLED: Final = frozenset({"card", "ticket", "number", "task"})
_PULL: Final = re.compile(r"(?:#|\bpr\s*#?|\bpull request\s*#?)(\d+)")


@dataclass(frozen=True)
class Which:
    """The cards something could be about, the likeliest first."""

    cards: list[OpenCard]
    sure: bool
    """There is one, and what was said says so."""


@dataclass(frozen=True)
class Talk:
    """What was said lately, as far as it says which card is being talked about."""

    key: str
    lines: Sequence[str]
    """Oldest first, the one being read last."""
    dealt_with: Sequence[Collection[UUID]] = field(default=())
    """The cards each of those lines already led to something on."""

    def points_at(self, card: OpenCard, *, bare: bool = False) -> list[int]:
        """How much each line has of this card in it, in the order of ``lines``.

        ``bare`` is for a card already thought to be meant: a number with nothing in
        front of it is then its own, where otherwise it may be a day or a count.
        """
        about = telling(card.title)
        found = []
        for index, line in enumerate(self.lines):
            score = len(about & telling(line))
            if card.number in _card_numbers(
                line, self.key, bare=bare
            ) or card.pull_requests & _pulls(line):
                score = _BY_NUMBER
            elif index < len(self.dealt_with) and card.id in self.dealt_with[index]:
                score = max(score, 1)
            found.append(score)
        return found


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
        besides: Cards the same sentence says the same of, as in "both of them",
            which are therefore not rivals for this one.
    """
    by_reference = {fold(card.reference): card for card in cards}
    wanted = [by_reference[fold(ref)] for ref in named if fold(ref) in by_reference]
    wanted = list(dict.fromkeys(wanted))
    if not wanted:
        return Which([], sure=False)
    points = {card.id: talk.points_at(card, bare=card in wanted) for card in cards}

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
        if as_well or (since and since * 2 >= max(2, len(telling(other.title)))):
            found.append((max(theirs[last], since), other))
    return [other for _, other in sorted(found, key=lambda pair: -pair[0])]


def same_work(one: str, other: str) -> bool:
    """Whether two titles are for the same piece of work, by their words."""
    about = telling(one)
    return bool(about) and about == telling(other)


def _card_numbers(line: str, key: str, *, bare: bool) -> frozenset[int]:
    """The card numbers said in a line. "#238" is a pull request, and a number alone
    counts only if asked for and if it is not a small one, as in "this one"."""
    words = tokens(_PULL.sub(" ", fold(line)))
    found: set[int] = set()
    called = _CALLED | {fold(key)}
    for index, word in enumerate(words):
        if word in called:
            found |= _leading(words[index + 1 :])
    if bare:
        found |= {number for number in numbers(words) if number >= 10}
    return frozenset(found)


def _leading(words: list[str]) -> frozenset[int]:
    """The number some words begin with."""
    for length in range(min(6, len(words)), 0, -1):
        if all(word in ("hundred", "and") or numbers([word]) for word in words[:length]):
            return numbers(words[:length]) if words[length - 1] != "and" else frozenset()
    return frozenset()


def _pulls(line: str) -> frozenset[int]:
    return frozenset(int(number) for number in _PULL.findall(fold(line)))

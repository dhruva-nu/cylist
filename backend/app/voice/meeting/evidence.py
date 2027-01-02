"""Whether what a model proposes was said, in one of the ways that may be written on.

:mod:`app.voice.meeting.forms` has the ways. Here is what fits their slots for one
proposal: this person, a card by this title, that day.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache, cached_property
from itertools import pairwise
from typing import Final

from app.services.meetings.surroundings import OpenCard, Somebody
from app.voice.meeting import cards, dates, forms, people
from app.voice.meeting.cards import Talk
from app.voice.meeting.clauses import Clause, clauses
from app.voice.meeting.forms import Fits, Found, Says, Words
from app.voice.meeting.words import DOING, tokens

_CORRECTS: Final = re.compile(r"(?<=[.!?,;]\s)(?:no|actually|sorry)\b", re.IGNORECASE)
_ORDERS: Final = frozenset(
    {"finish", "complete", "close", "mark", "move", "ship", "cancel", "drop", "archive"}
    | {"delete", "remove", "get rid of", "scrap", "trash", "bin", "kill"}
)
"""For the four things a meeting does not do to a card. Missing one here is a question
that need not have been asked, and never a write."""
_STARTS: Final = frozenset(
    {"start", "starts", "started", "starting", "begin", "begins", "beginning"}
)
_LONGEST_DAY: Final = 10
_WHERE: Final = frozenset({"on", "for", "in", "at", "with", "of", "some", "next"})
"""What may follow a piece of work somebody takes: "the load test on staging", "some
time next month"."""


@dataclass(frozen=True)
class Work:
    """A piece of work a proposal is about: cards, or only what it would be called."""

    cards: Sequence[OpenCard] = ()
    title: str = ""

    @cached_property
    def titles(self) -> list[str]:
        called = [f"{card.title} {card.number}" for card in self.cards]
        return [self.title, *called] if self.title else called


@dataclass(frozen=True)
class Evidence:
    line: str
    unread: Sequence[str]
    """Earlier lines nothing has come of yet, which this one may be finishing."""
    asked: str
    """The line this one can be a yes to, if there is one."""
    people: Sequence[Somebody]
    talk: Talk

    def says(
        self,
        kind: Says,
        work: Work,
        *,
        person: Somebody | None = None,
        when: str | None = None,
        line: str | None = None,
    ) -> list[Found]:
        """Where the line says this of that work, with this person and this day."""
        fits = self._fits(work, person, when)
        return list(forms.find(kind, line or self.line, fits, self._anyone, work.titles))

    def gives(self, work: Work, person: Somebody, *, answers: bool) -> bool:
        """Whether it was said, in a form that says so, that this is theirs.

        Args:
            answers: Somebody has asked whose it is.
        """
        return (
            self.corrected(work) == person
            or bool(self.says(Says.OWNER, work, person=person))
            or (answers and bool(self.says(Says.ANSWER, work, person=person)))
            or self.agreed(work) == person
            or any(
                not cards.is_it(one["WORK"])
                for line in self.unread
                for one in self.says(Says.OWNER, work, person=person, line=line)
            )
        )

    def corrected(self, work: Work) -> Somebody | None:
        """Whose it is by the end of the line, if that is not who it began with: "Rahul
        will take it. No, Aditi will."."""
        for word in reversed(list(_CORRECTS.finditer(self.line))):
            before, after = self.line[: word.start()], self.line[word.start() :].lstrip(".!?,; ")
            if any(self.says(Says.OWNER, work, person=one, line=before) for one in self.people):
                for person in self.people:
                    for kind in (Says.OWNER, Says.ANSWER):
                        if self.says(kind, work, person=person, line=after):
                            return person
        return None

    def agreed(self, work: Work) -> Somebody | None:
        """Whoever was asked by name to do this, if the very next thing said was a plain
        yes. "I'll do it" has nobody's name in it, and one microphone cannot tell whose
        "I" that is, but he was named, and asked, and it was agreed."""
        starts = {clause.sentence: clause.start for clause in reversed(clauses(self.line))}
        for start in starts.values():
            before = self.line[:start] if start else self.asked
            reply = self.line[start:].rstrip(" .!")
            request = clauses(before)
            if not request or "?" in reply:
                continue
            first = next(one for one in request if one.sentence == request[-1].sentence)
            question = forms.words_of(before[first.start :].rstrip(" .?!"))
            answer = forms.words_of(re.sub(r"[.!]\s", ", ", reply))
            for person in self.people:
                fits = self._fits(work, person)
                if (
                    forms.is_one(Says.ASSENT, answer, fits)
                    and forms.is_one(Says.REQUEST, question, fits)
                    and people.meant(person.name, self.people, [before]) == person
                ):
                    return person
        return None

    def due(self, work: Work, when: str) -> list[Found]:
        """Where it is said to be due on the day these words name."""
        found = self.says(Says.DUE, work, when=when)
        for person in self.people:
            for kind in (Says.OWNER, Says.ANSWER):
                found += self.says(kind, work, person=person, when=when)
        return [one for one in found if "DAY" in one]

    def ends_in(self, when: str) -> bool:
        """Whether a clause at least ends in that day, and neither asks nor denies it.
        Enough to put beside a question, and not to write."""
        return any(
            not (clause.is_question or clause.is_negated) for clause in self._ending_in(when)
        )

    def starts(self, clause: str) -> bool:
        """Whether a clause is of starting something, or of its starting some day. The
        verb, that is: not the start page, nor the getting started guide."""
        words = forms.words_of(clause)
        return any(
            word in _STARTS and (cards.stands_round(after) or dates.names(words[at:]))
            for at, (word, after) in enumerate(pairwise(words), start=1)
        )

    def is_no_due_day(self, work: Work, when: str) -> bool:
        """Whether that day is only the one it starts on, or was put right: "Friday. No,
        Monday."."""
        ending = self._ending_in(when)
        if any(_STARTS & set(clause.words) for clause in ending):
            found = self.due(work, when)
            if found and all(one.get("VERB") in (("start",), ("begin",)) for one in found):
                return True
            if not found and all(self.starts(clause.text) for clause in ending):
                return True
        wanted = dates.names(forms.words_of(when))
        fits = {**self._anyone, "THING": cards.is_it, "WORK": cards.is_it}
        return any(
            when_said and when_said != wanted
            for word in _CORRECTS.finditer(self.line)
            if set(wanted) <= set(tokens(self.line[: word.start()]))
            for one in forms.find(Says.DUE, self.line[word.start() :], fits, self._anyone)
            for when_said in [dates.names(one.get("DAY", ()))]
        )

    def _ending_in(self, when: str) -> list[Clause]:
        """The clauses that end in a day, and not in "after" it."""
        is_day = self._fits(Work(), None, when)["DAY"]
        return [
            clause
            for line in [*self.unread, self.line]
            for clause in clauses(line)
            for words in [forms.words_of(clause.text)[-_LONGEST_DAY:]]
            if any(
                is_day(words[at:]) and (at == 0 or words[at - 1] not in ("after", "since", "from"))
                for at in range(len(words))
            )
        ]

    def names(self, work: Work) -> bool:
        """Whether the line is little more than what this is called."""
        words = forms.words_of(self.line.rstrip(" .!"))
        return "?" not in self.line and any(
            not cards.is_it(one["THING"])
            for one in forms.matches(Says.CARD, words, self._fits(work))
        )

    def remarks(self, work: Work, clause: str) -> bool:
        """Whether a clause is a short remark on this: "the load test passed"."""
        return forms.is_one(Says.REMARK, forms.words_of(clause), self._fits(work))

    def orders(self, work: Work, *, any_verb: bool = False) -> set[int]:
        """Where the clauses start that order what a meeting does not do to a card, or
        with ``any_verb`` tell somebody to do anything at all to it."""

        def verb(words: Words) -> bool:
            return " ".join(words) in _ORDERS or (
                any_verb and len(words) == 1 and not cards.stands_round(words[0])
            )

        fits = {**self._fits(work), "ORDER": verb}
        said = {clause.start: forms.words_of(clause.text) for clause in clauses(self.line)}
        return {
            start
            for start, words in said.items()
            if forms.is_one(Says.ORDER, words, fits)
            # "Mark it as blocked" is not one of them.
            and not forms.is_one(Says.BLOCKED, words, fits)
        }

    def _fits(self, work: Work, person: Somebody | None = None, when: str | None = None) -> Fits:
        """What fills each slot."""
        name = frozenset(tokens(person.name)) if person else self._names
        wanted = dates.names(forms.words_of(when)) if when else None
        opens = {word for title in work.titles for word in tokens(title)[:1]}
        is_called = cards.called(work.titles, self.talk)

        # A long line asks about the same few words over and over, in every form there
        # is, and everybody else's meetings wait while it does.
        @cache
        def verb(words: Words) -> bool:
            return " ".join(words) in DOING or (len(words) == 1 and words[0] in opens)

        @cache
        def thing(words: Words) -> bool:
            return (
                cards.is_it(words)
                or is_called(words)
                or any(cards.is_numbered(words, card) for card in work.cards)
            )

        @cache
        def day(words: Words) -> bool:
            said = dates.names(words)
            return bool(said) and (not wanted or said == wanted)

        return {
            "NAME": lambda words: name.issuperset(words),
            "VERB": verb,
            "THING": thing,
            "WORK": cache(self._with_more(thing)),
            "DAY": day,
        }

    def _with_more(self, thing: Callable[[Words], bool]) -> Callable[[Words], bool]:
        """A thing, and more about it that is not about anybody else."""

        def fits(words: Words) -> bool:
            return thing(words) or any(
                thing(words[:at]) and not self._names & set(words[at:]) and "," not in words[at:]
                for at, word in enumerate(words)
                if at and word in _WHERE
            )

        return fits

    @cached_property
    def _names(self) -> frozenset[str]:
        return frozenset(word for person in self.people for word in tokens(person.name))

    @cached_property
    def _anyone(self) -> Fits:
        """Whoever's, whatever: for knowing a statement when it is not the one looked for."""
        who = self._names | {"i", "we", "he", "she", "they"}
        return {
            "NAME": lambda words: who.issuperset(words),
            "VERB": lambda words: len(words) == 1,
            "THING": lambda words: not who & set(words),
            "WORK": lambda words: not who & set(words),
            "DAY": lambda words: bool(dates.names(words)),
        }

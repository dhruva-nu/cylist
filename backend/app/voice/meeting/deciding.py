"""From what a model proposes to what the board is asked for.

Every rule a meeting has to keep is kept here, by code, whatever the model said:
a name is one member of the project or it is a question; a card is one card or it is
a question; a day is worked out and not taken on trust; a new card has somebody's
name on it; an agent is never told anything, only asked about. A quote is words of
the line, or the thing it was for did not come from this line and is not done.

**A write needs evidence.** Words in the line for its card, its person and its value,
in a clause that states it: see :mod:`app.voice.meeting.clauses`. With less than that
it becomes the question that fits, since a question nobody needed costs a tap and a
guess costs trust. Nothing at all is only for what is clearly nothing.

**Nothing is done twice.** A sentence that goes on after a breath is a line of its
own, so a line is read beside the few before it, and a model that has just read
"Rahul will take the load test" may say so again. What an earlier line did is left
alone unless this one has something of its own to say about it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from functools import cached_property
from typing import Final
from uuid import UUID

from app.models.meeting import TITLE_MAX_LENGTH, ChangeStatus, QuestionStatus
from app.services.commands.meetings import (
    MAX_CARD_CHOICES,
    AgentQuestion,
    AssigneePart,
    BlockedPart,
    CardChange,
    CardQuestion,
    ChecklistPart,
    CommentPart,
    DueDatePart,
    NewCard,
    Outcome,
    OwnerQuestion,
    Part,
    UnblockedPart,
)
from app.services.meetings.hearing import Lately
from app.services.meetings.surroundings import AgentWaiting, OpenCard, Somebody, Surroundings
from app.services.readmodels.meetings import (
    MeetingChangeRead,
    MeetingLineRead,
    MeetingPartRead,
    MeetingQuestionRead,
    PartKind,
)
from app.voice.meeting import cards, dates, people
from app.voice.meeting.cards import Talk, Which, like_work, same_work
from app.voice.meeting.clauses import around, clauses, is_agreed, negated
from app.voice.meeting.reading import Item, Kind, Reading, agent_handle, handle_in, question_handle
from app.voice.meeting.words import fold, numbers, telling, tokens

_SOMEBODY_SAID: Final = (
    r"(?:said|says|say|thinks|think|mentioned|mentions|noted|notes|reported|reports|"
    r"confirmed|confirms|suggested|suggests|added|adds|asked|asks|reviewed it and said)"
)
_IN_THE_FIRST_PERSON: Final = re.compile(r"\b(i|i'm|i'll|i've|i'd|me|my|mine|myself)\b")
_PREFIX: Final = re.compile(r"^from the meeting\b[^:]*:\s*", re.IGNORECASE)


@dataclass(frozen=True)
class Scene:
    """One line, with everything there is to read it by."""

    line: MeetingLineRead
    lately: Lately
    around: Surroundings
    today: date
    """Where whoever started the meeting is."""

    @cached_property
    def earlier(self) -> list[MeetingLineRead]:
        """The lines before this one. Any after it have not been said yet, as far as
        reading this one goes."""
        ids = [line.id for line in self.lately.lines]
        until = ids.index(self.line.id) if self.line.id in ids else len(ids)
        return self.lately.lines[:until]

    @cached_property
    def said(self) -> list[str]:
        return [line.text for line in [*self.earlier, self.line]]

    @cached_property
    def before(self) -> list[MeetingChangeRead]:
        """What the earlier lines did. Not what this one did when it was shorter,
        which it is being asked about again."""
        earlier = {line.id for line in self.earlier}
        return [change for change in self.lately.changes if change.line_id in earlier]

    @cached_property
    def cards(self) -> list[OpenCard]:
        """The cards something can be about: not one this very line made."""
        own = {
            change.task_id
            for change in self.lately.changes
            if change.line_id == self.line.id and change.is_new_card
        }
        return [card for card in self.around.cards if card.id not in own]

    @cached_property
    def talk(self) -> Talk:
        return Talk(
            key=self.around.key,
            lines=self.said,
            names=frozenset(telling(" ".join(person.name for person in self.around.people))),
            dealt_with=[
                {c.task_id for c in self.before if c.line_id == line.id and c.task_id is not None}
                for line in self.earlier
            ],
        )

    @cached_property
    def questions(self) -> list[MeetingQuestionRead]:
        """What this line could settle: the open questions, and again whatever it
        settled itself when it was shorter. Named again, that stays settled."""
        own = {
            change.question_id
            for change in self.lately.changes
            if change.line_id == self.line.id and change.question_id
        }
        ours = {asked.id for asked in self.lately.questions if asked.line_id == self.line.id}
        return [
            asked
            for asked in self.lately.questions
            if asked.line_id != self.line.id
            and (
                asked.status is QuestionStatus.OPEN
                or asked.id in own
                or (asked.status is QuestionStatus.SETTLED and asked.replaced_by in ours)
            )
        ]


def decide(scene: Scene, reading: Reading) -> list[Outcome]:
    """What a line leads to, in the order it was said."""
    return _Decision(scene, reading).outcomes()


class _Decision:
    def __init__(self, scene: Scene, reading: Reading) -> None:
        self._scene = scene
        self._items = [
            (item, quote)
            for item in reading.items
            if (quote := exactly(scene.line.text, item.quote)) is not None
        ]
        self._clauses = clauses(scene.line.text)
        titles = [scene.talk.about(card) for card in scene.cards]
        self._orders = {one.start for one in self._clauses if one.is_order(titles)}
        """The clauses that order what a meeting does not do."""
        self._dated_orders = {
            one.start for one in self._clauses if one.is_order(titles, dated=True)
        }
        """Those that still do with a day in them."""
        came_of = {one.line_id for one in scene.before}
        came_of |= {one.line_id for one in scene.lately.questions}
        self._open_lines = [line.text for line in scene.earlier if line.id not in came_of]
        """Earlier lines nothing has come of yet, which this one may be finishing."""
        self._out: list[Outcome] = []

    def outcomes(self) -> list[Outcome]:
        does: dict[Kind, Callable[[Item, str], None]] = {
            Kind.NEW_TASK: self._task,
            Kind.WHICH_CARD: self._which_card,
            Kind.ANSWER_AGENT: self._agent,
        }
        for item, quote in self._items:
            does.get(item.kind, self._to_a_card)(item, quote)
        self._take_back()
        return self._out

    # --- A piece of work ---

    def _task(self, item: Item, quote: str) -> None:
        scene = self._scene
        asked = self._asked(item, "owner")
        if asked and item.text and asked.title and not telling(asked.title) & telling(item.text):
            asked = None  # it is another piece of work, whatever question it was tied to
        asked = asked or self._same_question(item.text)
        title = _title(asked.title if asked and asked.title else item.text)
        if not title or (asked is None and not self._was_said(title, scene.said)):
            return
        person = self._person(item) if item.who else self._who_agreed(title)
        if item.who and not self._takes(item, title, answers=asked is not None):
            person = None
        due, is_firm = self._day(item)
        due = due if is_firm else None
        orders = self._orders if due is None else self._dated_orders
        if person is None and orders:
            named = any(like_work(card.title, title) for card in scene.cards)
            if named or self._is_order(quote, orders):
                return

        if asked is None:
            there = self._on_the_board(title)
            if there:
                parts: list[Part] = []
                if person is not None:
                    parts.append(AssigneePart(person_id=person.id))
                if due is not None:
                    parts.append(DueDatePart(due_date=due))
                self._write(Which(there, sure=len(there) == 1), parts, item, quote, None)
                return
            if self._may_be_more_of_the_same(title):
                person = None
        self._work(
            title,
            person,
            due or (asked.due_date if asked else None),
            quote,
            asked,
            names_somebody=bool(item.who),
        )

    def _work(
        self,
        title: str,
        person: Somebody | None,
        due: date | None,
        quote: str,
        asked: MeetingQuestionRead | None,
        *,
        names_somebody: bool,
    ) -> None:
        """A card, or who is to have it."""
        for index, one in enumerate(self._out):
            if isinstance(one, NewCard | OwnerQuestion) and same_work(one.title, title):
                # The same work twice in one line. "Rahul will. No, Aditi will.": whoever
                # was named last, or what is known already if nobody was.
                whose = person.id if person else None
                if whose is None and not names_somebody and isinstance(one, NewCard):
                    whose = one.assignee_id
                self._out[index] = _piece_of_work(
                    one.title,
                    whose,
                    due or one.due_date,
                    self._span(one.quote, quote),
                    one.settles or (asked.id if asked else None),
                )
                return
        settles = asked.id if asked else None
        if person is None:
            if asked is not None:
                # Still nobody's. Worth asking again only if there is more to ask.
                if due is None or due == asked.due_date:
                    return
            elif self._was_asked(title):
                return
        elif asked is None and self._undone(title) and not self._says(title):
            return
        self._add(_piece_of_work(title, person.id if person else None, due, quote, settles))

    def _on_the_board(self, title: str) -> list[OpenCard]:
        """The cards that are this work already, very likely because an earlier line
        put one there: "He'll run the load test on staging" is more of the same."""
        same = [card for card in self._scene.cards if same_work(card.title, title)]
        if same:
            made = [card for card in same if card.id in self._made]
            return (made if len(made) == 1 else same)[:MAX_CARD_CHOICES]
        if self._names_nobody:
            like = [card for card in self._scene.cards if like_work(card.title, title)]
            return [card for card in like if card.id in self._made][:MAX_CARD_CHOICES]
        return []

    def _may_be_more_of_the_same(self, title: str) -> bool:
        """Whether this could be a card just made, told more about, or another beside
        it: "Rahul will take the load test." "Aditi will write the load test docs."."""
        return any(
            card.id in self._made and like_work(card.title, title) for card in self._scene.cards
        )

    @cached_property
    def _made(self) -> set[UUID]:
        """The cards the lines before this one made."""
        before = self._scene.before
        return {one.task_id for one in before if one.is_new_card and one.task_id is not None}

    @cached_property
    def _names_nobody(self) -> bool:
        names = {word for one in self._scene.around.people for word in tokens(one.name)}
        return not names & set(tokens(self._scene.line.text))

    def _undone(self, title: str) -> bool:
        return any(
            change.is_new_card
            and change.status is ChangeStatus.UNDONE
            and same_work(change.task_title, title)
            for change in self._scene.before
        )

    def _was_asked(self, title: str) -> bool:
        """Whether an earlier line has asked about this, whatever came of it."""
        return any(
            asked.title and asked.line_id != self._scene.line.id and same_work(asked.title, title)
            for asked in self._scene.lately.questions
        )

    def _same_question(self, title: str) -> MeetingQuestionRead | None:
        return next(
            (
                asked
                for asked in self._scene.questions
                if asked.title and same_work(asked.title, title)
            ),
            None,
        )

    # --- A card there is ---

    def _to_a_card(self, item: Item, quote: str) -> None:
        which = self._which(item)
        if not which.cards:
            return
        found = self._part(item, quote, which.cards[0])
        if found is None:
            return
        part, is_firm = found
        if item.kind is Kind.COMMENT and not which.sure and len(which.cards) == 1:
            return  # a remark a model has hung on a card nobody mentioned
        self._write(
            Which(which.cards, which.sure and is_firm),
            [part],
            item,
            quote,
            self._asked(item, "card"),
        )

    def _part(self, item: Item, quote: str, card: OpenCard) -> tuple[Part, bool] | None:
        """What to write, and whether it was said so that it can be."""
        here = around(self._scene.line.text, quote)
        match item.kind:
            case Kind.DUE_DATE:
                day, is_firm = self._day(item)
                if day is None or self._is_order(quote, self._dated_orders):
                    return None
                return DueDatePart(due_date=day), is_firm
            case Kind.ASSIGN:
                person = self._person(item)
                if person is None:
                    return None
                return AssigneePart(person_id=person.id), self._takes(item, card.title)
            case Kind.UNBLOCK:
                if self._is_order(quote) or (self._orders and not self._adds(quote, card)):
                    return None
                return UnblockedPart(), any(clause.says_so for clause in here)
            case Kind.BLOCK:
                return self._blocked(item, quote, card)
            case Kind.COMMENT:
                text = self._stated(item.text)
                if self._is_order(quote) or not text or not self._adds(text, card):
                    return None
                return CommentPart(text=self._comment(text, quote)), True
            case Kind.CHECKLIST_ITEM:
                title = _title(item.text)
                if not title or self._is_order(quote) or not self._adds(title, card):
                    return None
                return ChecklistPart(title=title), True
            case _:
                return None

    def _blocked(self, item: Item, quote: str, card: OpenCard) -> tuple[Part, bool] | None:
        if self._is_order(quote):
            return None
        reason, was_said = _sentence(item.text), self._adds(item.text, card)
        if not was_said:
            if self._orders:
                return None
            # In a model's words and not the room's. The room's will do, if they are at
            # least about the same thing.
            reason = self._sentences(quote)
            was_said = bool(telling(item.text) & telling(reason) - self._scene.talk.about(card))
        here = around(self._scene.line.text, quote)
        denied = any(c.is_question or (c.is_negated and "blocked" in c.words) for c in here)
        person = self._person(item)
        waiting = person is not None and people.waited_on(item.who, self._scene.line.text)
        return (
            BlockedPart(reason=reason, waiting_on=[person.id] if person and waiting else []),
            was_said and not denied,
        )

    def _write(
        self,
        which: Which,
        parts: Sequence[Part],
        item: Item,
        quote: str,
        asked: MeetingQuestionRead | None,
    ) -> None:
        """Write these to the card, or to each, or ask which it is."""
        if which.sure:
            for card in which.cards:
                self._change(card, parts, item, quote, asked)
            return
        new = [part for part in parts if not self._is_done(which.cards[0], part, item)]
        if not new or self._is_being_asked(new):
            return
        question = CardQuestion(
            candidates=[card.id for card in which.cards],
            parts=new,
            quote=quote,
            settles=asked.id if asked else None,
        )
        # Two things said of a card nobody can place are one question about it.
        for index, one in enumerate(self._out):
            if isinstance(one, CardQuestion) and set(one.candidates) == set(question.candidates):
                self._out[index] = one.model_copy(
                    update={
                        "parts": _together(one.parts, new),
                        "quote": self._span(one.quote, quote),
                    }
                )
                return
        self._add(question)

    def _change(
        self,
        card: OpenCard,
        parts: Sequence[Part],
        item: Item,
        quote: str,
        asked: MeetingQuestionRead | None,
    ) -> None:
        """Write these to a card, in one block with whatever else this line says of it."""
        new = [part for part in parts if not self._is_done(card, part, item)]
        if not new:
            return
        settles = asked.id if asked else None
        for index, one in enumerate(self._out):
            if (
                isinstance(one, CardChange)
                and one.task_id == card.id
                and (settles is None or one.settles in (None, settles))
            ):
                self._out[index] = one.model_copy(
                    update={
                        "parts": _together(one.parts, new),
                        "quote": self._span(one.quote, quote),
                        "settles": one.settles or settles,
                    }
                )
                return
        self._add(CardChange(task_id=card.id, parts=new, quote=quote, settles=settles))

    def _is_done(self, card: OpenCard, part: Part, item: Item) -> bool:
        """Whether an earlier line did this, and this one only has it from there.

        Saying so again in so many words is something else: "Friday, as I said",
        after somebody has undone it, is Friday.
        """
        done = [
            row
            for change in self._scene.before
            if change.task_id == card.id
            for row in change.parts
        ]
        match part:
            case CommentPart():
                return _is_repeat(part.text, [row for row in done if row.kind is PartKind.COMMENT])
            case ChecklistPart():
                return _is_repeat(
                    part.title, [row for row in done if row.kind is PartKind.CHECKLIST]
                )
            case DueDatePart():
                return not self._says(item.when) and any(
                    row.kind is PartKind.DUE_DATE and row.after == part.due_date.isoformat()
                    for row in done
                )
            case AssigneePart():
                return not self._says(item.who) and any(
                    row.kind is PartKind.ASSIGNEE for row in done
                )
            case BlockedPart():
                return any(
                    row.kind is PartKind.STATUS and row.after == "blocked" for row in done
                ) and not self._says(part.reason)
            case UnblockedPart():
                return False

    # --- An answer to a question ---

    def _which_card(self, item: Item, quote: str) -> None:
        """ "The certificate one", to "Which card is this about?"."""
        asked = self._asked(item, "card")
        if asked is None:
            return
        which = self._which(item)
        wants = self._scene.lately.asked.get(asked.id)
        if which.sure and isinstance(wants, CardQuestion):
            self._add(
                CardChange(
                    task_id=which.cards[0].id, parts=wants.parts, quote=quote, settles=asked.id
                )
            )

    def _agent(self, item: Item, quote: str) -> None:
        """An answer for an agent. It is always asked about first."""
        agents = self._scene.around.agents
        named = handle_in(item.question)
        agent = next(
            (one for index, one in enumerate(agents) if agent_handle(index) == named),
            agents[0] if len(agents) == 1 else None,  # there is only one it could be for
        )
        if agent is None:
            return
        text = _sentence(item.text)
        if (
            not text
            or negated(text) != negated(self._sentences(quote))
            or not self._was_said(text, self._scene.said)
        ):
            text = self._sentences(quote)
        asked = self._already_offered(agent)
        offered = self._scene.lately.asked.get(asked.id) if asked else None
        if isinstance(offered, AgentQuestion) and not _adds_to(offered.text, text):
            return
        self._add(
            AgentQuestion(
                task_id=agent.task_id,
                prompt_id=agent.prompt_id,
                text=text,
                quote=quote,
                settles=asked.id if asked else None,
            )
        )

    def _take_back(self) -> None:
        """Offer no answer that has just been taken back, whether or not the model
        noticed. "Tell the agent: page ops?" is a press away from doing it."""
        for asked in self._scene.questions:
            offered = self._scene.lately.asked.get(asked.id)
            if not isinstance(offered, AgentQuestion) or negated(offered.text):
                continue
            about = telling(offered.text) | telling(asked.quote or "")
            for clause in self._clauses:
                if clause.is_negated and clause.telling and clause.telling <= about:
                    self._add(
                        AgentQuestion(
                            task_id=offered.task_id,
                            prompt_id=offered.prompt_id,
                            text=self._sentences(clause.text),
                            quote=clause.text,
                            settles=asked.id,
                        )
                    )
                    break

    def _already_offered(self, agent: AgentWaiting) -> MeetingQuestionRead | None:
        for asked in self._scene.questions:
            wants = self._scene.lately.asked.get(asked.id)
            if isinstance(wants, AgentQuestion) and wants.prompt_id == agent.prompt_id:
                return asked
        return None

    # --- What was meant ---

    def _asked(self, item: Item, kind: str) -> MeetingQuestionRead | None:
        """The question a model says this answers, if there is one and it is that kind."""
        return next(
            (
                asked
                for index, asked in enumerate(self._scene.questions)
                if question_handle(index) == handle_in(item.question) and asked.kind.value == kind
            ),
            None,
        )

    def _person(self, item: Item) -> Somebody | None:
        """The one member a model says was named, if one was. Whether anything is
        theirs is :meth:`_takes`."""
        return people.meant(item.who, self._scene.around.people, self._scene.said)

    def _takes(self, item: Item, title: str, *, answers: bool = False) -> bool:
        line, work = self._scene.line.text, telling(title)
        if people.takes(item.who, line, work, just_named=answers):
            return True
        named = set(tokens(item.who)) & {word for one in self._scene.said for word in tokens(one)}
        if is_agreed(line, self._before, named, work):
            return True
        return any(
            work & telling(earlier) and people.takes(item.who, earlier, work)
            for earlier in self._open_lines
        )

    def _who_agreed(self, title: str) -> Somebody | None:
        """Whoever was asked by name to do this, if this line is a plain yes to it."""
        line, before = self._scene.line.text, self._before
        asked: set[str] = set()
        for person in self._scene.around.people:
            named = set(tokens(person.name)) & set(tokens(f"{before} {line}"))
            if named and is_agreed(line, before, named, telling(title)):
                asked |= named
        return people.meant(" ".join(asked), self._scene.around.people, [before, line])

    @property
    def _before(self) -> str:
        return self._scene.earlier[-1].text if self._scene.earlier else ""

    def _day(self, item: Item) -> tuple[date | None, bool]:
        """The day some words name, and whether it was agreed on: not only asked
        about, and not the one it is not."""
        lines = [*self._open_lines, self._scene.line.text]
        day = dates.meant(item.when, self._scene.today, lines) if item.when else None
        if day is None:
            return None, False
        words = telling(item.when) or frozenset(tokens(item.when))
        return day, any(
            clause.says_so and words & (clause.telling | set(clause.words))
            for line in lines
            for clause in clauses(line)
        )

    def _which(self, item: Item) -> Which:
        scene = self._scene
        refs = {fold(ref) for one, _ in self._items if one.kind is item.kind for ref in one.cards}
        together = [card for card in scene.cards if fold(card.reference) in refs]
        besides = {card.id for card in together} if scene.talk.points_at_each(together) else set()
        return cards.which(item.cards, scene.cards, scene.talk, besides=besides)

    def _is_being_asked(self, parts: Sequence[Part]) -> bool:
        """Whether an earlier line has asked which card this very thing is about."""
        for asked in self._scene.lately.questions:
            wants = self._scene.lately.asked.get(asked.id)
            if (
                asked.line_id != self._scene.line.id
                and isinstance(wants, CardQuestion)
                and all(part in wants.parts for part in parts)
            ):
                return True
        return False

    def _comment(self, text: str, quote: str) -> str:
        """How it is written down.

        It is written under the name of whoever started the meeting, so "I reviewed
        it" would have them say so. Those are kept as the words that were heard, and
        so is one a model has turned round: "safe", of what is "not safe".
        """
        heard = self._sentences(quote)
        if _IN_THE_FIRST_PERSON.search(fold(text)) or negated(text) != negated(heard):
            return f"“{_untagged(heard)}”"
        return _sentence(text)

    def _stated(self, text: str) -> str:
        """What was said, without who a model thinks said it."""
        names = {
            name
            for person in self._scene.around.people
            for name in (person.name, person.name.split()[0])
        }
        whoever = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
        return re.sub(
            rf"^(?:{whoever}|someone|somebody|they|he|she|we|i|the (?:speaker|team|group))\s+"
            rf"{_SOMEBODY_SAID}\s*(?:that\b|,|:)?\s*",
            "",
            _PREFIX.sub("", text.strip()),
            flags=re.IGNORECASE,
        )

    def _sentences(self, quote: str) -> str:
        """The whole of the sentences some words are in."""
        line = self._scene.line.text
        within = {clause.sentence for clause in around(line, quote)}
        ours = [clause for clause in self._clauses if clause.sentence in within]
        if not ours:
            return _untagged(quote)
        later = [one.start for one in self._clauses if one.sentence > ours[-1].sentence]
        return _untagged(line[ours[0].start : later[0] if later else len(line)].strip())

    def _is_order(self, quote: str, orders: set[int] | None = None) -> bool:
        """Whether these words are of an order to do what a meeting does not."""
        orders = self._orders if orders is None else orders
        return any(clause.start in orders for clause in around(self._scene.line.text, quote))

    def _adds(self, text: str, card: OpenCard) -> bool:
        """Whether this says something of a card, beyond its name, that was said.
        What was only ordered was not said of it."""
        said = [one.text for one in self._clauses if one.start not in self._orders]
        beyond = telling(text) - self._scene.talk.about(card)
        if not beyond:
            # "It is good", "both can go on": nothing to compare, so nothing to doubt,
            # unless the only thing said was an order.
            return bool(tokens(text)) and bool(said) and not self._orders
        return self._was_said(" ".join(beyond), [*said, *(one.text for one in self._scene.earlier)])

    def _was_said(self, text: str, lines: Sequence[str]) -> bool:
        """Whether at least half of what a model wrote is out of somebody's mouth."""
        about = telling(text)
        heard = frozenset[str]().union(*(telling(line) for line in lines))
        return len(about & heard) * 2 >= len(about)

    def _says(self, words: str) -> bool:
        """Whether this very line says these, and not only the ones before it."""
        heard = set(tokens(self._scene.line.text))
        wanted = [word for word in tokens(words) if telling(word)] or tokens(words)
        return any(word in heard for word in wanted)

    # --- Putting it together ---

    def _add(self, outcome: Outcome) -> None:
        if outcome.settles is not None and any(one.settles == outcome.settles for one in self._out):
            outcome = outcome.model_copy(update={"settles": None})
            if isinstance(outcome, OwnerQuestion | CardQuestion | AgentQuestion):
                return
        self._out.append(outcome)

    def _span(self, one: str | None, other: str) -> str:
        """The words of the line from the first of these to the last."""
        if one is None:
            return other
        line = self._scene.line.text
        starts = [line.index(one), line.index(other)]
        ends = [line.index(one) + len(one), line.index(other) + len(other)]
        return line[min(starts) : max(ends)]


def exactly(line: str, quote: str) -> str | None:
    """The words of ``line`` that ``quote`` stands for, exactly as the line has them.

    A model will tidy a capital or a comma. What it hands over with most of its
    words elsewhere is not from this line.
    """
    wanted = quote.strip()
    if wanted and wanted in line:
        return wanted
    words = [re.escape(word) for word in re.findall(r"\w+", wanted)]
    if not words:
        return None
    loosely = re.search(r"\W+".join(words), line, flags=re.IGNORECASE)
    if loosely:
        return loosely.group()
    heard = set(tokens(line))
    here = [word for word in tokens(wanted) if word in heard]
    return line.strip() if len(here) * 5 >= len(tokens(wanted)) * 4 and here else None


def _together(parts: Sequence[Part], more: Sequence[Part]) -> list[Part]:
    """One block of both. Where they set the same thing it is the later that was
    meant: "Tuesday. No, Wednesday."."""
    kept = [part for part in parts if not any(_replaces(new, part) for new in more)]
    return [*kept, *more]


def _replaces(new: Part, old: Part) -> bool:
    if new == old:
        return True
    status = {"blocked", "unblocked"}
    if new.kind in status and old.kind in status:
        return True
    return new.kind == old.kind and new.kind in ("due_date", "assignee")


def _is_repeat(text: str, done: Sequence[MeetingPartRead]) -> bool:
    """Whether the last thing like this that was written says all of it already."""
    for row in reversed(done):
        said = _PREFIX.sub("", row.text or "")
        if telling(text) <= telling(said):
            return not _adds_to(said, text)
    return False


def _adds_to(said: str, text: str) -> bool:
    """Whether ``text`` has a word, a number or a "not" that ``said`` had not."""
    return (
        not telling(text) <= telling(said)
        or not numbers(tokens(text)) <= numbers(tokens(said))
        or negated(text) != negated(said)
    )


def _piece_of_work(
    title: str, whose: UUID | None, due: date | None, quote: str, settles: UUID | None
) -> NewCard | OwnerQuestion:
    if whose is None:
        return OwnerQuestion(title=title, due_date=due, quote=quote, settles=settles)
    return NewCard(title=title, assignee_id=whose, due_date=due, quote=quote, settles=settles)


def _untagged(text: str) -> str:
    """Without tags. "@Claude go ahead" in a comment is news to an agent, and an
    agent is told nothing until somebody presses Send."""
    return re.sub(r"(?<!\w)@+", "", text)


def _title(text: str) -> str:
    text = " ".join(_untagged(text).split()).strip(" .\"'“”\u2018\u2019")
    return (text[:1].upper() + text[1:])[:TITLE_MAX_LENGTH].strip()


def _sentence(text: str) -> str:
    return " ".join(_untagged(text).split()).strip(' "“”')

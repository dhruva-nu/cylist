"""From what a model proposes to what the board is asked for.

Every rule a meeting has to keep is kept here, by code, whatever the model said:
a name is one member of the project or it is a question; a card is one card or it is
a question; a day is worked out and not taken on trust; a new card has somebody's
name on it; an agent is never told anything, only asked about. A quote is words of
the line, or the thing it was for did not come from this line and is not done.

**A write needs evidence.** What sets a card's person, its day or whether it is
blocked is said in one of the forms in :mod:`app.voice.meeting.forms`, of that card and
with that value. Said in any other way it becomes the question that fits, since a
question nobody needed costs a tap and a guess costs trust. Nothing at all is only for
what is clearly nothing.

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
from app.voice.meeting.cards import Talk, Which, like_work, may_be_same_work, same_work
from app.voice.meeting.clauses import Clause, around, clauses, negated
from app.voice.meeting.evidence import Evidence, Work
from app.voice.meeting.forms import Says
from app.voice.meeting.reading import Item, Kind, Reading, agent_handle, handle_in, question_handle
from app.voice.meeting.words import fold, numbers, telling, tokens

_SOMEBODY_SAID: Final = (
    r"(?:said|says|say|thinks|think|mentioned|mentions|noted|notes|reported|reports|"
    r"confirmed|confirms|suggested|suggests|added|adds|asked|asks|reviewed it and said)"
)
_IN_THE_FIRST_PERSON: Final = re.compile(r"\b(i|i'm|i'll|i've|i'd|me|my|mine|myself)\b")
_GOES_ON: Final = re.compile(
    r"(?:^|[.!,;]\s*)(?:(?:and|so|then|ok|okay|also|yes),? )*(?:he|she|they|it|that)\b",
    re.IGNORECASE,
)
"""A line that opens a clause with "he" or "it" has more to say of what was just said."""
_ANSWERED_WITHIN_MS: Final = 15_000
_LONGEST_SENTENCE: Final = 1000
_NO_REASON: Final = telling("mark blocked stuck")
"""What a card being blocked is called, and is not why."""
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

    @property
    def asked_just_before(self) -> str:
        """The line this one can be a yes to: the last, heard a moment ago by the same
        ears. After a pause, or a silence, nobody is answering it."""
        if not self.earlier:
            return ""
        last = self.earlier[-1]
        is_soon = self.line.heard_ms - last.heard_ms <= _ANSWERED_WITHIN_MS
        return last.text if is_soon and self.follows(last.id) else ""

    def follows(self, line_id: UUID | None) -> bool:
        """Whether this is the next thing said after that line, in one sitting."""
        voices = self.lately.voices
        return (
            bool(self.earlier)
            and self.earlier[-1].id == line_id
            and voices.get(self.earlier[-1].id) == voices.get(self.line.id)
        )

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
        came_of = {one.line_id for one in scene.before}
        came_of |= {one.line_id for one in scene.lately.questions}
        self._evidence = Evidence(
            line=scene.line.text,
            unread=[line.text for line in scene.earlier if line.id not in came_of],
            asked=scene.asked_just_before,
            people=scene.around.people,
            talk=scene.talk,
        )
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
        if asked is None:
            about = telling(title)
            heard = frozenset[str]().union(*(telling(line) for line in scene.said))
            if len(about & heard) * 2 < len(about):
                return
            if not self._is_as_said(title):
                title = _title(self._sentences(quote))
        if not title:
            return
        work = Work(title=title)
        person = self._person(item) if item.who else self._evidence.agreed(work)
        if person is not None and self._evidence.corrected(work) not in (None, person):
            return  # "No, Aditi will."
        takes = person is not None and self._evidence.gives(work, person, answers=asked is not None)
        due = self._day(item, work)
        if not takes and self._is_order(quote, title):
            return

        there = self._on_the_board(title) if asked is None else Which([], sure=False)
        if there.cards:
            if person is not None and (takes or self._says(item.who)):
                self._write(
                    Which(there.cards, there.sure and takes),
                    [AssigneePart(person_id=person.id)],
                    item,
                    quote,
                    None,
                    as_said=takes,
                )
            if due is not None:
                is_due = bool(self._evidence.due(Work(there.cards, title), item.when))
                self._write(
                    Which(there.cards, there.sure and is_due),
                    [DueDatePart(due_date=due)],
                    item,
                    quote,
                    None,
                    as_said=is_due,
                )
            return
        if due is not None and not (
            self._evidence.due(work, item.when) if takes else self._evidence.ends_in(item.when)
        ):
            due = None  # left off, and seen to be missing
        self._work(
            title,
            person if takes else None,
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
                # The same work twice in one line. "Rahul will and Aditi will" is either of
                # them, and what is known already stands if nobody was named.
                whose = person.id if person else None
                if isinstance(one, NewCard) and whose != one.assignee_id:
                    stands = whose is None and not names_somebody
                    whose = one.assignee_id if stands else None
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

    def _on_the_board(self, title: str) -> Which:
        """The card that is this work already, very likely because an earlier line put
        it there: "He'll run the load test on staging" is more of the same."""
        same = [card for card in self._scene.cards if same_work(card.title, title)]
        if not same and _GOES_ON.search(self._scene.line.text):
            like = [card for card in self._scene.cards if like_work(card.title, title)]
            same = [card for card in like if card.id in self._made]
        if same:
            made = [card for card in same if card.id in self._made]
            same = made if len(made) == 1 else same
            return Which(same[:MAX_CARD_CHOICES], sure=len(same) == 1)
        maybe = [card for card in self._scene.cards if may_be_same_work(card.title, title)]
        return Which(maybe[:MAX_CARD_CHOICES], sure=False)

    @cached_property
    def _made(self) -> set[UUID]:
        """The cards the lines before this one made."""
        before = self._scene.before
        return {one.task_id for one in before if one.is_new_card and one.task_id is not None}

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
        part = self._part(item, quote, which.cards[0])
        if part is None:
            return
        back = self._said_of(item, quote, part)
        if back is not None:
            which = self._which(item, back)
        elif item.kind is Kind.COMMENT or any(
            one.start in self._orders for one in self._sentence_of(quote)
        ):
            return
        self._write(
            Which(which.cards, which.sure and back is not None),
            [part],
            item,
            quote,
            self._asked(item, "card"),
            as_said=back is not None,
        )

    def _part(self, item: Item, quote: str, card: OpenCard) -> Part | None:
        """What to write, if it is this card's and was said so that it can be."""
        match item.kind:
            case Kind.DUE_DATE:
                day = self._day(item, Work([card]))
                return DueDatePart(due_date=day) if day is not None else None
            case Kind.ASSIGN:
                person = self._person(item)
                if person is None or self._evidence.corrected(Work([card])) not in (None, person):
                    return None
                return AssigneePart(person_id=person.id)
            case Kind.UNBLOCK:
                return UnblockedPart()
            case Kind.BLOCK:
                return self._blocked(item, quote, card)
            case Kind.COMMENT:
                text = self._stated(item.text)
                if not text or not self._adds(text, card):
                    return None
                return CommentPart(text=self._comment(text, quote, card))
            case Kind.CHECKLIST_ITEM:
                title = _title(item.text)
                if not title or not self._adds(title, card):
                    return None
                if not self._is_as_said(title, card):
                    title = _title(self._sentences(quote))
                return ChecklistPart(title=title)
            case _:
                return None

    def _said_of(self, item: Item, quote: str, part: Part) -> int | None:
        """How many lines back the card may have been named, if what is to be written was
        said as it has to be. None if it was not.

        A card named here is named here. One from before is only meant by "it", and by a
        day with nothing else, straight after.
        """
        refs = {fold(ref) for ref in item.cards}
        named = [card for card in self._scene.cards if fold(card.reference) in refs]
        work = Work([*named, *(card for card in self._together(item) if card not in named)])
        says = self._evidence.says
        match part:
            case AssigneePart():
                person = self._person(item)
                if person is not None and (
                    self._evidence.agreed(work) == person
                    or self._evidence.corrected(work) == person
                ):
                    return len(self._scene.said)
                found = says(Says.OWNER, work, person=person) if person else []
            case DueDatePart():
                found = self._evidence.due(work, item.when)
            case BlockedPart():
                found = says(Says.BLOCKED, work) if self._reason(item, named[0]) else []
            case UnblockedPart():
                found = says(Says.UNBLOCKED, work)
            case CommentPart() | ChecklistPart():
                return self._remarked(quote, work)
        if not found:
            return None
        things = [one[slot] for one in found for slot in ("THING", "WORK") if slot in one]
        if not things:
            return 1
        return len(self._scene.said) if all(cards.is_it(one) for one in things) else 0

    def _remarked(self, quote: str, work: Work) -> int | None:
        """:meth:`_said_of`, for words: whether there is enough in these of the card,
        its name aside, to be worth keeping."""
        said = [one for one in self._sentence_of(quote) if one.start not in self._ordered]
        about = frozenset[str]().union(*(self._scene.talk.about(card) for card in work.cards))
        own = frozenset[str]().union(*(one.telling for one in said)) - about
        own = frozenset(word for word in own if word.isdecimal() or not dates.is_a_day(word))
        if len(own) < 2 and not any(
            self._evidence.remarks(work, one.text) or self._evidence.starts(one.text)
            for one in said
        ):
            return None
        if any(self._scene.talk.points_at(card)[-1] for card in work.cards):
            return 0
        is_it = any(cards.is_it(one.words[:1]) or "it" in one.words for one in said)
        return len(self._scene.said) if is_it else None

    def _blocked(self, item: Item, quote: str, card: OpenCard) -> Part:
        # A reason in a model's words and not the room's is replaced by the room's.
        reason = self._reason(item, card)
        if not reason or not self._is_as_said(reason, card):
            reason = self._sentences(quote)
        person = self._person(item)
        waiting = person is not None and people.waited_on(item.who, self._scene.line.text)
        return BlockedPart(
            reason=_sentence(reason), waiting_on=[person.id] if person and waiting else []
        )

    def _reason(self, item: Item, card: OpenCard) -> str:
        """Why it is blocked, if a model says and somebody said something like it."""
        why = telling(item.text) - _NO_REASON - self._scene.talk.about(card)
        return item.text if why and self._adds(item.text, card) else ""

    def _write(
        self,
        which: Which,
        parts: Sequence[Part],
        item: Item,
        quote: str,
        asked: MeetingQuestionRead | None,
        *,
        as_said: bool,
    ) -> None:
        """Write these to the card, or to each, or ask which it is.

        Args:
            as_said: They were said as they have to be, and only the card is in doubt.
        """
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
            only_which=as_said,
            quote=quote,
            settles=asked.id if asked else None,
        )
        # Two things said of a card nobody can place are one question about it.
        for index, one in enumerate(self._out):
            if isinstance(one, CardQuestion) and set(one.candidates) == set(question.candidates):
                self._out[index] = one.model_copy(
                    update={
                        "parts": _together(one.parts, new),
                        "only_which": one.only_which and as_said,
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
        given = [part for part in new if isinstance(part, AssigneePart)]
        if given and self._is_given(card, given[0]):
            self._write(Which([card], sure=False), new, item, quote, asked, as_said=False)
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

    def _is_given(self, card: OpenCard, part: AssigneePart) -> bool:
        """Whether this line has given it to somebody else as well. If so it is neither's."""
        for index, one in enumerate(self._out):
            if isinstance(one, CardChange) and one.task_id == card.id:
                kept = [
                    row for row in one.parts if not isinstance(row, AssigneePart) or row == part
                ]
                if len(kept) < len(one.parts):
                    self._out[index : index + 1] = (
                        [one.model_copy(update={"parts": kept})] if kept else []
                    )
                    return True
        return False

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
        """ "The certificate one", said straight after "Which card is this about?".

        Of a change nobody is sure was meant it says nothing, and neither does going on
        to talk about a card. Those wait for somebody to press.
        """
        asked = self._asked(item, "card")
        if asked is None:
            return
        which = self._which(item)
        wants = self._scene.lately.asked.get(asked.id)
        if (
            which.sure
            and isinstance(wants, CardQuestion)
            and wants.only_which
            and which.cards[0].id in wants.candidates
            and self._scene.follows(asked.line_id)
            and self._evidence.names(Work(which.cards))
        ):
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
            or not self._is_as_said(text)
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

    def _day(self, item: Item, work: Work) -> date | None:
        """The day some words name, if they were said and it is one to be done by."""
        if not item.when or self._evidence.is_no_due_day(work, item.when):
            return None
        lines = [*self._evidence.unread, self._scene.line.text]
        return dates.meant(item.when, self._scene.today, lines)

    def _together(self, item: Item) -> list[OpenCard]:
        """The cards a line says the same of, if it says it of each."""
        scene = self._scene
        refs = {fold(ref) for one, _ in self._items if one.kind is item.kind for ref in one.cards}
        together = [card for card in scene.cards if fold(card.reference) in refs]
        return together if scene.talk.points_at_each(together) else []

    def _which(self, item: Item, back: int | None = None) -> Which:
        scene = self._scene
        besides = {card.id for card in self._together(item)}
        return cards.which(item.cards, scene.cards, scene.talk, besides=besides, back=back)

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

    def _comment(self, text: str, quote: str, card: OpenCard) -> str:
        """How it is written down.

        It is written under the name of whoever started the meeting, so "I reviewed
        it" would have them say so. Those are kept as the words that were heard, and
        so is one a model has added to, or turned round: "safe", of what is "not safe".
        """
        heard = self._sentences(quote)
        if (
            _IN_THE_FIRST_PERSON.search(fold(text))
            or negated(text) != negated(heard)
            or not self._is_as_said(text, card)
        ):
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

    def _sentence_of(self, quote: str) -> list[Clause]:
        """The clauses of the whole of the sentences some words are in."""
        within = {clause.sentence for clause in around(self._scene.line.text, quote)}
        return [clause for clause in self._clauses if clause.sentence in within]

    def _sentences(self, quote: str) -> str:
        """Those sentences, as they were said. Or the clauses, of one with no end to it."""
        line, ours = self._scene.line.text, self._sentence_of(quote)
        if not ours:
            return _untagged(quote)
        later = [one.start for one in self._clauses if one.sentence > ours[-1].sentence]
        whole = line[ours[0].start : later[0] if later else len(line)].strip()
        if len(whole) > _LONGEST_SENTENCE:
            near = around(line, quote)
            whole = line[near[0].start : near[-1].end].strip()[:_LONGEST_SENTENCE]
        return _untagged(whole)

    def _is_order(self, quote: str, title: str = "") -> bool:
        """Whether these words are of an order to do what a meeting does not, or what
        they are to be called is something in one."""
        if any(clause.start in self._orders for clause in around(self._scene.line.text, quote)):
            return True
        return bool(title and self._orders) and any(
            like_work(card.title, title) for card in self._scene.cards
        )

    @cached_property
    def _orders(self) -> set[int]:
        """Where the clauses start that order what a meeting does not do."""
        return self._evidence.orders(Work(self._scene.cards))

    @cached_property
    def _ordered(self) -> set[int]:
        """And those that tell somebody to do anything to a card: "trash it". That is
        not something said of it."""
        return self._evidence.orders(Work(self._scene.cards), any_verb=True)

    def _adds(self, text: str, card: OpenCard) -> bool:
        """Whether this says something of a card, beyond its name, that was said.
        What was only ordered was not said of it."""
        said = [one.text for one in self._clauses if one.start not in self._ordered]
        beyond = telling(text) - self._scene.talk.about(card)
        if not beyond:
            return bool(tokens(text)) and bool(said) and not self._ordered
        heard = [*said, *(one.text for one in self._scene.earlier)]
        return any(beyond & telling(line) for line in heard)

    def _is_as_said(self, text: str, card: OpenCard | None = None) -> bool:
        """Whether what a model wrote can stand for what was said.

        It may put one thing in a word of its own. A number, a day or somebody's name
        that nobody said it may not.
        """
        text = dates.cardinal(text)
        lines = [dates.cardinal(line) for line in self._scene.said]
        heard = {word for line in lines for word in tokens(line)}
        counted = {number for line in lines for number in _counts(line)}
        known = frozenset[str]().union(*(telling(line) for line in lines))
        if card is not None:
            known |= telling(card.title)
            heard |= set(tokens(card.title))
            counted |= _counts(dates.cardinal(card.title)) | {card.number}
        names = {word for person in self._scene.around.people for word in tokens(person.name)}
        exact = {
            word
            for word in tokens(text)
            if word in names or (dates.names([word]) and not _counts(word))
        }
        new = [word for word in telling(text) - known if not _counts(word)]
        return exact <= heard and _counts(text) <= counted and len(new) <= 1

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


def _counts(text: str) -> frozenset[int]:
    """The numbers in it, "second" among them."""
    words = tokens(text)
    return numbers(words) | numbers(count for word in words if (count := dates.count(word)) != word)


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

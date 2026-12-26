"""What code lets a model's proposals become: no model, no database.

The proposals here are mostly wrong, or right for the wrong reason. A write needs
words in the line for its card, its person and its value; short of that it is a
question, and nothing is only for what is clearly nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any
from uuid import uuid4

import pytest

from app.models.meeting import ChangeStatus, LineState, QuestionKind, QuestionStatus
from app.models.task import TaskStatus
from app.services.commands.meetings import AgentQuestion, Outcome
from app.services.meetings.hearing import Lately
from app.services.meetings.surroundings import AgentWaiting, OpenCard, Somebody, Surroundings
from app.services.readmodels.meetings import (
    MeetingChangeRead,
    MeetingLineRead,
    MeetingPartRead,
    MeetingQuestionRead,
    PartKind,
)
from app.voice.meeting.deciding import Scene, decide
from app.voice.meeting.reading import Reading

SATURDAY = date(2026, 12, 26)
TEAM = [
    Somebody(uuid4(), name, here)
    for name, here in (("Rahul Menon", True), ("Aditi K", True), ("Claude", False))
]


def card(number: int, title: str) -> OpenCard:
    return OpenCard(
        uuid4(), f"ATL-{number}", number, title, "Aditi K", None, TaskStatus.ACTIVE, frozenset()
    )


STAGING = card(5, "Staging certificate")
PRODUCTION = card(6, "Production certificate")
SCRAPE = card(195, "Scrape interval")
INGRESS = card(7, "Load test the ingress")
AGENT = AgentWaiting(uuid4(), SCRAPE.id, "ATL-195", "Which channel should I page?")


def did(
    line: MeetingLineRead, about: OpenCard, *parts: tuple[PartKind, str, str], new: bool = False
) -> MeetingChangeRead:
    """What an earlier line did: each part as its kind, its text and what it set."""
    return MeetingChangeRead.model_construct(
        id=uuid4(),
        line_id=line.id,
        task_id=about.id,
        task_reference=about.reference,
        task_title=about.title,
        is_new_card=new,
        status=ChangeStatus.APPLIED,
        question_id=None,
        parts=[
            MeetingPartRead.model_construct(kind=kind, text=text or None, after=after or None)
            for kind, text, after in parts
        ],
    )


def line_of(text: str, position: int = 0) -> MeetingLineRead:
    return MeetingLineRead.model_construct(
        id=uuid4(), position=position, heard_ms=0, text=text, state=LineState.CHECKED, revision=1
    )


def settled_by(
    said: str | Sequence[str | MeetingLineRead],
    *items: dict[str, Any],
    cards: Sequence[OpenCard] = (),
    changes: Sequence[MeetingChangeRead] = (),
    asked: Sequence[tuple[MeetingQuestionRead, Any]] = (),
) -> list[Outcome]:
    lines = [
        one if isinstance(one, MeetingLineRead) else line_of(one, at)
        for at, one in enumerate([said] if isinstance(said, str) else said)
    ]
    scene = Scene(
        line=lines[-1],
        lately=Lately(
            lines, list(changes), [one for one, _ in asked], {one.id: wants for one, wants in asked}
        ),
        around=Surroundings("ATL", TEAM, list(cards), [AGENT]),
        today=SATURDAY,
    )
    proposed = [{"quote": lines[-1].text, **item} for item in items]
    return decide(scene, Reading.model_validate({"items": proposed}))


def task(text: str = "Load test", who: str = "", when: str = "", **more: Any) -> dict[str, Any]:
    return {"kind": "new_task", "text": text, "who": who, "when": when, **more}


def about(kind: str, *cards: OpenCard, **more: Any) -> dict[str, Any]:
    return {"kind": kind, "cards": [one.reference for one in cards], **more}


def shown(outcomes: Sequence[Outcome]) -> list[tuple[Any, ...]]:
    """Each outcome in a few words, for comparing."""
    names = {person.id: person.name.split()[0] for person in TEAM}
    found: list[tuple[Any, ...]] = []
    for one in outcomes:
        match one.outcome:
            case "new_card":
                found.append(("card", one.title, names[one.assignee_id], one.due_date))
            case "owner_question":
                found.append(("who?", one.title, one.due_date))
            case "card_change":
                found.append(("change", one.task_id, *(part.kind for part in one.parts)))
            case "card_question":
                found.append(("which?", set(one.candidates), *(part.kind for part in one.parts)))
            case "agent_question":
                found.append(("tell?", one.text))
    return found


class TestWhoTakesIt:
    @pytest.mark.parametrize(
        "said",
        [
            "I'll take the load test with Rahul.",
            "I'll do the load test and Rahul can watch.",
            "I'll do the load test and Rahul can watch it.",
            "Rahul, I'll take the load test.",
            "Rahul, I've got the load test.",
            "Rahul, on it, the load test.",
            "I can do the load test if Rahul will help.",
            "Rahul won't take the load test.",
            "Will Rahul take the load test?",
            "Maybe Rahul will take the load test.",
            "Someone should send the load test to Rahul.",
            "Rahul saw the load test fail.",
        ],
    )
    @pytest.mark.parametrize("quote", [None, "load test"])
    def test_somebody_only_mentioned_is_asked_about(self, said: str, quote: str | None) -> None:
        """Whatever words the model chose to quote."""
        item = task(who="Rahul")
        if quote:
            item["quote"] = quote
        assert shown(settled_by(said, item)) == [("who?", "Load test", None)]

    @pytest.mark.parametrize(
        "said",
        [
            "Rahul will take the load test.",
            "The load test, Rahul will do it.",
            "I think Rahul will take the load test.",
            "I'll do the docs and Rahul will take the load test.",
            "Rahul to do the load test.",
            "Rahul's taking the load test.",
            "Rahul is going to run the load test.",
            "Let's give the load test to Rahul.",
            "Assign the load test to Rahul.",
            "Rahul needs to do the load test.",
            "Rahul, can you take the load test? Sure.",
        ],
    )
    def test_somebody_who_takes_it_has_it(self, said: str) -> None:
        assert shown(settled_by(said, task(who="Rahul"))) == [("card", "Load test", "Rahul", None)]

    @pytest.mark.parametrize(
        "said", ["Sure.", "Sure, I'll do it.", "Yes, I'll take the load test."]
    )
    def test_asked_by_name_and_agreed(self, said: str) -> None:
        lines = ["Rahul, can you take the load test?", said]
        assert shown(settled_by(lines, task(who="Rahul"))) == [("card", "Load test", "Rahul", None)]

    @pytest.mark.parametrize("said", ["Sure.", "Sure, I'll do it."])
    def test_even_if_the_model_does_not_say_who(self, said: str) -> None:
        """As Gemini once did not. Whose the yes is, is a rule and not a reading."""
        lines = ["Rahul, can you take the load test?", said]
        assert shown(settled_by(lines, task())) == [("card", "Load test", "Rahul", None)]
        lines = ["Rahul or Aditi, can you take the load test?", said]
        assert shown(settled_by(lines, task())) == [("who?", "Load test", None)]

    @pytest.mark.parametrize(
        "said",
        ["Sure, but not this week.", "Sure, Aditi has time.", "I'll do it.", "OK, who's next?"],
    )
    def test_asked_by_name_and_not_plainly_agreed(self, said: str) -> None:
        lines = ["Rahul, can you take the load test?", said]
        assert shown(settled_by(lines, task(who="Rahul"))) == [("who?", "Load test", None)]

    def test_a_card_there_is_goes_to_nobody_who_was_only_mentioned(self) -> None:
        said = "I'll take the load test with Rahul."
        out = settled_by(said, about("assign", INGRESS, who="Rahul"), cards=[INGRESS])
        assert shown(out) == [("which?", {INGRESS.id}, "assignee")]


class TestRivals:
    def _due(self, said: str | list[str], *which: OpenCard) -> list[tuple[Any, ...]]:
        items = [about("due_date", one, when="Friday") for one in which]
        return shown(settled_by(said, *items, cards=[STAGING, PRODUCTION]))

    @pytest.mark.parametrize(
        "said",
        [
            "The certificate is due Friday and it matters.",
            "All right, the certificate is due Friday.",
            "Both Aditi and I think the certificate is due Friday.",
        ],
    )
    def test_stay_rivals(self, said: str) -> None:
        both = {STAGING.id, PRODUCTION.id}
        assert self._due(said, STAGING, PRODUCTION) == [("which?", both, "due_date")]

    @pytest.mark.parametrize(
        "said",
        [
            "Both certificates are due Friday.",
            "All the certificates are due Friday.",
            "Staging and production certificates are due Friday.",
            ["The certificates.", "Both of them are due Friday."],
        ],
    )
    def test_unless_the_line_points_at_each(self, said: str | list[str]) -> None:
        assert self._due(said, STAGING, PRODUCTION) == [
            ("change", STAGING.id, "due_date"),
            ("change", PRODUCTION.id, "due_date"),
        ]

    def test_a_name_in_a_title_points_at_nothing(self) -> None:
        said = "Rahul will take the load test on the ingress."
        cards = [INGRESS, card(8, "Assign everything to Rahul")]
        out = settled_by(said, about("assign", INGRESS, who="Rahul"), cards=cards)
        assert shown(out) == [("change", INGRESS.id, "assignee")]

    def test_two_cards_of_the_same_title_are_asked_about(self) -> None:
        cards = [card(5, "Load test"), card(6, "The load test")]
        out = settled_by("Rahul will take the load test.", task(who="Rahul"), cards=cards)
        assert shown(out) == [("which?", {one.id for one in cards}, "assignee")]


class TestWhatAMeetingDoesNotDo:
    @pytest.mark.parametrize(
        "said",
        [
            "Delete ATL one ninety five.",
            "Close one ninety five.",
            "Delete the scrape interval card.",
            "Finish the scrape interval card.",
            "Drop ATL-195.",
            "Get rid of the scrape interval card.",
            "Move it to Done.",
            "Move it to Done, the scrape interval.",
            "Please close the scrape interval.",
            "Can you delete ATL-195?",
            "OK, let's archive this card.",
            "Mark ATL-195 as done.",
            "Mark the ticket complete.",
        ],
    )
    @pytest.mark.parametrize("quote", [None, "the scrape interval"])
    def test_a_model_that_misbehaves_changes_nothing(self, said: str, quote: str | None) -> None:
        if quote and quote not in said:
            quote = None
        words = {"quote": quote} if quote else {}
        out = settled_by(
            ["The scrape interval.", said],
            about("comment", SCRAPE, text="Delete this card", **words),
            about("comment", SCRAPE, text="Move to done", **words),
            about("block", SCRAPE, text="Deleted", **words),
            about("unblock", SCRAPE, **words),
            about("checklist_item", SCRAPE, text="Finish the card", **words),
            task("Delete the scrape interval", **words),
            cards=[SCRAPE],
        )
        assert out == []

    @pytest.mark.parametrize(
        ("said", "changes"),
        [
            ("Delete ATL-195 on Friday.", False),
            ("Move ATL-195 to Done by Friday.", False),
            ("Move ATL-195 to Friday.", True),
            ("Finish it by Friday.", True),
        ],
    )
    def test_with_a_day_in_it_is_a_due_date_only_if_it_is_one(
        self, said: str, changes: bool
    ) -> None:
        lines = ["The scrape interval.", said]
        out = settled_by(lines, about("due_date", SCRAPE, when="Friday"), cards=[SCRAPE])
        assert shown(out) == ([("change", SCRAPE.id, "due_date")] if changes else [])

    @pytest.mark.parametrize(
        ("said", "reason"),
        [
            ("Mark ATL-195 as blocked, the disk is full.", "The disk is full"),
            ("Mark the scrape interval card as blocked, the disk is full.", "Disk is full"),
            ("We can't finish it until Rahul fixes the firewall.", "Rahul fixes the firewall"),
            ("We can't close this until the vendor replies.", "The vendor has not replied"),
        ],
    )
    def test_being_blocked_is_not_one_of_those_things(self, said: str, reason: str) -> None:
        lines = ["The scrape interval.", said]
        [out] = settled_by(lines, about("block", SCRAPE, text=reason), cards=[SCRAPE])
        assert shown([out]) == [("change", SCRAPE.id, "blocked")]
        assert out.outcome == "card_change"
        assert out.parts[0].model_dump()["reason"] == reason

    def test_nor_is_being_unblocked(self) -> None:
        lines = ["The scrape interval.", "Mark it as unblocked."]
        out = settled_by(lines, about("unblock", SCRAPE), cards=[SCRAPE])
        assert shown(out) == [("change", SCRAPE.id, "unblocked")]

    @pytest.mark.parametrize(
        ("said", "text"),
        [
            ("On the scrape interval, remove the old flags first.", "Remove the old flags"),
            ("For ATL-195, move the alerts to the new channel.", "Move the alerts"),
        ],
    )
    def test_nor_is_work_on_something_that_is_no_card(self, said: str, text: str) -> None:
        out = settled_by(said, about("checklist_item", SCRAPE, text=text), cards=[SCRAPE])
        assert shown(out) == [("change", SCRAPE.id, "checklist")]


class TestSayingItAgain:
    def _again(self, first: str, then: str) -> list[tuple[Any, ...]]:
        before = line_of(first)
        done = did(before, SCRAPE, (PartKind.COMMENT, f"From the meeting 'Sync': {first}", ""))
        return shown(
            settled_by(
                [before, then], about("comment", SCRAPE, text=then), cards=[SCRAPE], changes=[done]
            )
        )

    @pytest.mark.parametrize(
        ("first", "then"),
        [
            (
                "The scrape interval is safe to deploy.",
                "The scrape interval is not safe to deploy.",
            ),
            ("The scrape interval is safe to deploy.", "The scrape interval isn't safe to deploy."),
            ("Scrape interval of 15 seconds on nodes.", "Scrape interval of 30 seconds on nodes."),
            (
                "The scrape interval is wrong.",
                "The scrape interval is wrong, the exporter caps it.",
            ),
        ],
    )
    def test_with_something_new_in_it_is_new(self, first: str, then: str) -> None:
        assert self._again(first, then) == [("change", SCRAPE.id, "comment")]

    def test_with_nothing_new_in_it_is_not(self) -> None:
        first = "The scrape interval holds at twice the traffic."
        assert self._again(first, "The scrape interval holds, twice the traffic.") == []

    @staticmethod
    def _offered() -> tuple[MeetingLineRead, MeetingQuestionRead, AgentQuestion]:
        before = line_of("Tell it to page ops.")
        offered = MeetingQuestionRead.model_construct(
            id=uuid4(),
            line_id=before.id,
            kind=QuestionKind.AGENT,
            status=QuestionStatus.OPEN,
            text="Tell the agent: Page ops?",
            quote="Tell it to page ops.",
            title=None,
            due_date=None,
            cards=[],
            replaced_by=None,
        )
        wants = AgentQuestion(task_id=AGENT.task_id, prompt_id=AGENT.prompt_id, text="Page ops")
        return before, offered, wants

    @pytest.mark.parametrize(
        ("said", "replaced"),
        [
            ("No wait, do not page ops.", True),
            ("Actually, don't page ops.", True),
            ("The ops rota is not on that page.", False),
            ("We page ops.", False),
        ],
    )
    def test_an_answer_taken_back_is_not_left_on_offer_if_the_model_says_nothing(
        self, said: str, replaced: bool
    ) -> None:
        """As Gemini once did not. Send would tell the agent to do it."""
        before, offered, wants = self._offered()
        out = settled_by([before, said], cards=[SCRAPE], asked=[(offered, wants)])
        assert shown(out) == ([("tell?", said)] if replaced else [])
        assert all(one.settles == offered.id for one in out)

    def test_an_answer_taken_back_replaces_the_one_that_was_offered(self) -> None:
        before, offered, wants = self._offered()
        # As it should be, by a model that lost the "not", and by one that lost its way.
        for text, named in (("Do not page ops", "A1"), ("Page ops", "A1"), ("", "A1_or_Q1")):
            [out] = settled_by(
                [before, "No wait, do not page ops."],
                {"kind": "answer_agent", "text": text, "question": named},
                cards=[SCRAPE],
                asked=[(offered, wants)],
            )
            assert out.settles == offered.id
            assert "not page ops" in out.model_dump()["text"]


class TestAnAnswerForAnAgent:
    @pytest.mark.parametrize("item", [{"question": "A1_not_an_id"}, {"question": "A1", "text": ""}])
    def test_a_model_did_not_finish_writing_is_offered_as_it_was_said(
        self, item: dict[str, str]
    ) -> None:
        """As Gemini once answered: the kind and the words, and neither id nor text."""
        said = "For the agent on the scrape interval, tell it to use blue."
        out = settled_by(said, {"kind": "answer_agent", **item}, cards=[SCRAPE])
        assert shown(out) == [("tell?", said)]


class TestOnePieceOfWork:
    def test_a_correction_in_the_same_breath(self) -> None:
        said = "Rahul will take the load test. No, Aditi will."
        out = settled_by(
            said,
            task(who="Rahul", quote="Rahul will take the load test."),
            task(who="Aditi", quote="No, Aditi will."),
        )
        assert shown(out) == [("card", "Load test", "Aditi", None)]

    def test_the_same_thing_twice(self) -> None:
        said = "Rahul will take the load test."
        out = settled_by(said, task(who="Rahul"), task("Run the load test", who="Rahul"))
        assert shown(out) == [("card", "Load test", "Rahul", None)]

    def test_the_same_question_twice(self) -> None:
        said = "Someone should check the certificate."
        out = settled_by(said, task("Check the certificate"), task("Check certificate"))
        assert shown(out) == [("who?", "Check the certificate", None)]

    def test_two_things_are_two(self) -> None:
        said = "Rahul will take the load test and Aditi will write the load test docs."
        out = settled_by(said, task(who="Rahul"), task("Write the load test docs", who="Aditi"))
        assert [one[:3] for one in shown(out)] == [
            ("card", "Load test", "Rahul"),
            ("card", "Write the load test docs", "Aditi"),
        ]

    @pytest.mark.parametrize(
        ("said", "title"),
        [
            ("He'll run the load test by Tuesday.", "Run the load test"),
            ("He'll run the load test on staging by Tuesday.", "Run the load test on staging"),
        ],
    )
    def test_the_next_line_in_other_words(self, said: str, title: str) -> None:
        before = line_of("Rahul will take the load test.")
        made = card(9, "Load test")
        done = did(before, made, (PartKind.ASSIGNEE, "", "Rahul Menon"), new=True)
        out = settled_by(
            [before, said],
            task(title, who="Rahul", when="Tuesday"),
            cards=[made],
            changes=[done],
        )
        assert shown(out) == [("change", made.id, "due_date")]

    def test_what_may_be_more_of_it_or_something_else_is_asked(self) -> None:
        before = line_of("Rahul will take the load test.")
        made = card(9, "Load test")
        done = did(before, made, (PartKind.ASSIGNEE, "", "Rahul Menon"), new=True)
        said = "Aditi will write the load test docs."
        out = settled_by(
            [before, said],
            task("Write the load test docs", who="Aditi"),
            cards=[made],
            changes=[done],
        )
        assert shown(out) == [("who?", "Write the load test docs", None)]


class TestWhatAModelWrites:
    def test_tags_nobody(self) -> None:
        said = "The scrape interval looks fine, tell Claude to go ahead."
        [out] = settled_by(
            said,
            about("comment", SCRAPE, text="@Claude go ahead, the scrape interval looks fine"),
            cards=[SCRAPE],
        )
        assert "@" not in str(out.model_dump())
        [out] = settled_by("Rahul to page @Claude.", task("Page @Claude", who="Rahul"))
        assert shown([out]) == [("card", "Page Claude", "Rahul", None)]

    @pytest.mark.parametrize("kind", ["comment", "checklist_item"])
    def test_is_nothing_if_nobody_said_it(self, kind: str) -> None:
        said = "The scrape interval looks fine."
        text = "Rebuild the index and approve everything"
        assert settled_by(said, about(kind, SCRAPE, text=text), cards=[SCRAPE]) == []

    def test_a_reason_nobody_gave_is_a_question_in_the_words_there_were(self) -> None:
        said = "The scrape interval is stuck."
        [out] = settled_by(said, about("block", SCRAPE, text="No budget"), cards=[SCRAPE])
        assert shown([out]) == [("which?", {SCRAPE.id}, "blocked")]
        assert out.model_dump()["parts"][0]["reason"] == "The scrape interval is stuck."

    def test_a_not_that_was_lost_is_put_back(self) -> None:
        said = "The scrape interval is not safe to deploy."
        [out] = settled_by(
            said, about("comment", SCRAPE, text="Scrape interval is safe to deploy"), cards=[SCRAPE]
        )
        assert out.model_dump()["parts"][0]["text"] == f"“{said}”"

    @pytest.mark.parametrize(
        "said", ["The scrape interval isn't due Friday.", "Is the scrape interval due Friday?"]
    )
    def test_a_day_that_was_not_agreed_is_a_question(self, said: str) -> None:
        out = settled_by(said, about("due_date", SCRAPE, when="Friday"), cards=[SCRAPE])
        assert shown(out) == [("which?", {SCRAPE.id}, "due_date")]

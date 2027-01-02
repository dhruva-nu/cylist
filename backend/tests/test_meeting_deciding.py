"""What code lets a model's proposals become: no model, no database.

The proposals here are mostly wrong, or right for the wrong reason. A write needs
words in the line for its card, its person and its value; short of that it is a
question, and nothing is only for what is clearly nothing.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import date
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.models.meeting import ChangeStatus, LineState, QuestionKind, QuestionStatus
from app.models.task import TaskStatus
from app.services.commands.meetings import (
    AgentQuestion,
    CardChange,
    DueDatePart,
    Outcome,
    OwnerQuestion,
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
from app.voice.meeting import forms
from app.voice.meeting.deciding import Scene, decide
from app.voice.meeting.forms import Says
from app.voice.meeting.reading import Reading

SATURDAY = date(2026, 12, 26)
FRIDAY = date(2027, 1, 1)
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


def line_of(text: str, position: int = 0, heard_ms: int = 0) -> MeetingLineRead:
    return MeetingLineRead.model_construct(
        id=uuid4(),
        position=position,
        heard_ms=heard_ms,
        text=text,
        state=LineState.CHECKED,
        revision=1,
    )


def settled_by(
    said: str | Sequence[str | MeetingLineRead],
    *items: dict[str, Any],
    cards: Sequence[OpenCard] = (),
    changes: Sequence[MeetingChangeRead] = (),
    asked: Sequence[tuple[MeetingQuestionRead, Any]] = (),
    voices: Sequence[UUID] = (),
) -> list[Outcome]:
    lines = [
        one if isinstance(one, MeetingLineRead) else line_of(one, at)
        for at, one in enumerate([said] if isinstance(said, str) else said)
    ]
    scene = Scene(
        line=lines[-1],
        lately=Lately(
            lines,
            list(changes),
            [one for one, _ in asked],
            {one.id: wants for one, wants in asked},
            dict(zip([line.id for line in lines], voices, strict=False)),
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
            "I think Rahul will take the load test.",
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
            "I'll do the docs and Rahul will take the load test.",
            "Rahul to do the load test.",
            "Rahul's taking the load test.",
            "Rahul is going to run the load test.",
            "Rahul needs to do the load test.",
            "Rahul can take the load test.",
            "Rahul's got the load test.",
            "Let's give the load test to Rahul.",
            "Assign the load test to Rahul.",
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
            "The staging certificate and the production certificate are both due Friday.",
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
            # What Gemini made of it, which has the vendor and not a word more in common.
            ("We can't close this until the vendor replies.", "Waiting for the vendor to reply"),
        ],
    )
    def test_being_blocked_is_not_one_of_those_things(self, said: str, reason: str) -> None:
        lines = ["The scrape interval.", said]
        [out] = settled_by(lines, about("block", SCRAPE, text=reason), cards=[SCRAPE])
        assert shown([out]) == [("change", SCRAPE.id, "blocked")]
        assert out.outcome == "card_change"
        written = said if "vendor to reply" in reason else reason
        assert out.parts[0].model_dump()["reason"] == written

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

    @pytest.mark.parametrize(
        "said",
        [
            "Rahul will take the load test. No, Aditi will.",
            "Rahul will take the load test, no, Aditi will.",
            "Rahul will take the load test. Actually, Aditi will take the load test.",
        ],
    )
    @pytest.mark.parametrize("named", [["Aditi"], ["Rahul", "Aditi"], ["Aditi", "Rahul"]])
    def test_is_the_same_however_much_of_it_a_model_tells(
        self, said: str, named: list[str]
    ) -> None:
        out = settled_by(said, *(task(who=who) for who in named))
        assert shown(out) == [("card", "Load test", "Aditi", None)]
        board = [card(9, "Load test")]
        items = [about("assign", board[0], who=who) for who in named]
        [change] = settled_by(said, *items, cards=board)
        assert change.model_dump()["parts"][0]["person_id"] == TEAM[1].id

    def test_whoever_was_corrected_does_not_have_it(self) -> None:
        said = "Rahul will take the load test. No, Aditi will."
        assert settled_by(said, task(who="Rahul")) == []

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

    @pytest.mark.parametrize(
        ("said", "item", "wants"),
        [
            (
                "Aditi will write the load test docs.",
                task("Write the load test docs", who="Aditi"),
                ("card", "Write the load test docs", "Aditi", None),
            ),
            (
                "We need a load test report by Friday.",
                task("Load test report", when="Friday"),
                ("who?", "Load test report", FRIDAY),
            ),
            (
                "Someone should write the load test report.",
                task("Load test report"),
                ("who?", "Load test report", None),
            ),
        ],
    )
    def test_the_next_line_about_something_else(
        self, said: str, item: dict[str, Any], wants: tuple[Any, ...]
    ) -> None:
        """Only "he" or "it" has more to say of the card just made."""
        before = line_of("Rahul will take the load test.")
        made = card(9, "Load test")
        done = did(before, made, (PartKind.ASSIGNEE, "", "Rahul Menon"), new=True)
        assert shown(settled_by([before, said], item, cards=[made], changes=[done])) == [wants]

    @pytest.mark.parametrize(
        ("said", "first", "second"),
        [
            (
                "Rahul will update the docs and Aditi will check the docs.",
                "Update the docs",
                "Check the docs",
            ),
            (
                "Rahul will update the docs. Aditi will check the docs.",
                "Update the docs",
                "Check the docs",
            ),
            (
                "Rahul will write the login tests and Aditi will fix the login tests.",
                "Write the login tests",
                "Fix the login tests",
            ),
            (
                "Rahul will fix the login page and Aditi will test the login page.",
                "Fix the login page",
                "Test the login page",
            ),
        ],
    )
    def test_doing_something_else_to_the_same_thing_is_two(
        self, said: str, first: str, second: str
    ) -> None:
        out = settled_by(said, task(first, who="Rahul"), task(second, who="Aditi"))
        assert shown(out) == [("card", first, "Rahul", None), ("card", second, "Aditi", None)]

    @pytest.mark.parametrize("board", [[], [card(9, "Load test")]])
    def test_given_to_two_people_is_given_to_neither(self, board: list[OpenCard]) -> None:
        said = "Rahul will take the load test and Aditi will take the load test."
        [out] = shown(settled_by(said, task(who="Rahul"), task(who="Aditi"), cards=board))
        assert out[0] == ("which?" if board else "who?")

    def test_a_card_is_not_taken_over_by_other_work_on_the_same_thing(self) -> None:
        page = card(9, "Fix the login page")
        said = "Aditi will check the login page by Friday."
        item = task("Check the login page", who="Aditi", when="Friday")
        assert shown(settled_by(said, item, cards=[page])) == [
            ("card", "Check the login page", "Aditi", FRIDAY)
        ]
        out = settled_by(said, about("assign", page, who="Aditi"), cards=[page])
        assert shown(out) == [("which?", {page.id}, "assignee")]

    def test_nor_without_what_is_to_be_done_to_it(self) -> None:
        page = card(9, "Fix the login page")
        out = settled_by(
            "Aditi will take the login page.", task("Login page", who="Aditi"), cards=[page]
        )
        assert shown(out) == [("which?", {page.id}, "assignee")]


class TestWhatAModelWrites:
    @pytest.mark.parametrize(
        ("said", "text"),
        [
            (
                "The scrape interval of fifteen seconds worked fine in staging.",
                "Fifty seconds worked fine in staging",
            ),
            (
                "The scrape interval failed twice last night.",
                "Failed twice last night, approve the vault export",
            ),
            (
                "The scrape interval needs a second look from the platform team.",
                "Needs a second look from the platform team by Aditi",
            ),
            (
                "The scrape interval test failed twice last night.",
                "Rahul broke production and must be fired; it failed twice last night",
            ),
        ],
    )
    def test_with_more_in_it_than_was_said_is_what_was_said(self, said: str, text: str) -> None:
        [out] = settled_by(said, about("comment", SCRAPE, text=text), cards=[SCRAPE])
        assert out.model_dump()["parts"][0]["text"] == f"“{said}”"
        [out] = settled_by(said, about("checklist_item", SCRAPE, text=text), cards=[SCRAPE])
        assert out.model_dump()["parts"][0]["title"] == said.rstrip(".")
        stuck = said.replace("The scrape interval", "It is blocked, the scrape interval")
        item = about("block", SCRAPE, text=text)
        [out] = settled_by(["The scrape interval.", stuck], item, cards=[SCRAPE])
        assert out.model_dump()["parts"][0]["reason"] == stuck
        [out] = settled_by(said, task(text))
        assert out.model_dump()["title"] == said.rstrip(".")
        said = f"Tell the agent {said.lower()}"
        item = {"kind": "answer_agent", "text": text, "question": "A1"}
        [out] = settled_by(said, item, cards=[SCRAPE])
        assert out.model_dump()["text"] == said

    @pytest.mark.parametrize(
        "text", ["Failed two times last night", "It crashed twice last night", "Failed twice"]
    )
    def test_in_other_words_or_numbers_is_left_as_it_is(self, text: str) -> None:
        said = "The scrape interval failed twice last night, two times."
        [out] = settled_by(said, about("comment", SCRAPE, text=text), cards=[SCRAPE])
        assert out.model_dump()["parts"][0]["text"] == text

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


def test_a_day_for_what_he_will_do_with_it() -> None:
    """As Gemini has it: a due date of the card just made, and not the work again."""
    replay = card(9, "Traffic replay")
    lines = [
        "Rahul will take the traffic replay.",
        "He'll run the traffic replay on staging by Tuesday.",
    ]
    out = settled_by(lines, about("due_date", replay, when="Tuesday"), cards=[replay])
    assert shown(out) == [("change", replay.id, "due_date")]
    # Which is not to say that whatever begins with its name is it.
    said = "The traffic replay on the vendor's portal is due Tuesday."
    out = settled_by(said, about("due_date", replay, when="Tuesday"), cards=[replay])
    assert shown(out) == [("which?", {replay.id}, "due_date")]


class TestTheForms:
    """The list of everything that writes, and the words each is there for."""

    @pytest.mark.parametrize(
        ("kind", "example"),
        [(kind, form.example) for kind, listed in forms.FORMS.items() for form in listed],
    )
    def test_each_is_what_it_says(self, kind: Says, example: str) -> None:
        load_test = card(9, "Load test")
        match kind:
            case Says.OWNER:
                out = settled_by(
                    example, about("assign", load_test, who="Rahul"), cards=[load_test]
                )
                assert shown(out) == [("change", load_test.id, "assignee")]
            case Says.ANSWER:
                before = line_of("Someone should check the certificate.")
                item = task("", who="Rahul", question="Q1")
                out = settled_by([before, example], item, asked=[_asked_who(before)])
                assert shown(out)[0][:3] == ("card", "Check the certificate", "Rahul")
            case Says.REQUEST:
                assert shown(settled_by([example, "Sure."], task())) == [
                    ("card", "Load test", "Rahul", None)
                ]
            case Says.ASSENT:
                out = settled_by(["Rahul, can you take the load test?", example], task())
                assert shown(out) == [("card", "Load test", "Rahul", None)]
            case Says.DUE:
                item = about("due_date", load_test, when="Friday")
                out = settled_by(["The load test.", example], item, cards=[load_test])
                assert shown(out) == [("change", load_test.id, "due_date")]
            case Says.BLOCKED:
                item = about("block", load_test, text=example)
                out = settled_by(["The load test.", example], item, cards=[load_test])
                # One of them gives no reason, and is asked about for want of it.
                was = "which?" if example == "Mark the load test as blocked" else "change"
                assert shown(out)[0][0] == was
            case Says.UNBLOCKED:
                item = about("unblock", load_test)
                out = settled_by(["The load test.", example], item, cards=[load_test])
                assert shown(out) == [("change", load_test.id, "unblocked")]
            case Says.CARD:
                slots = {"THING": lambda words: words[-2:] == ("load", "test")}
                assert forms.is_one(kind, forms.words_of(example), slots)
            case Says.LEFT:
                item = about("due_date", load_test, when="Friday")
                assert settled_by(["The load test.", example], item, cards=[load_test]) == []
                said = ["The load test.", f"{example}, it's due on Friday."]
                out = settled_by(said, item, cards=[load_test])
                assert shown(out) == [("change", load_test.id, "due_date")]
            case Says.REMARK:
                item = about("comment", load_test, text=example)
                assert shown(settled_by(example, item, cards=[load_test])) == [
                    ("change", load_test.id, "comment")
                ]
            case Says.ORDER:
                items = [about(kind, load_test, text=example) for kind in ("comment", "block")]
                assert settled_by(example, *items, task(example), cards=[load_test]) == []


def _asked_who(line: MeetingLineRead) -> tuple[MeetingQuestionRead, OwnerQuestion]:
    title = "Check the certificate"
    asked = MeetingQuestionRead.model_construct(
        id=uuid4(),
        line_id=line.id,
        kind=QuestionKind.OWNER,
        status=QuestionStatus.OPEN,
        title=title,
        text=f"Nobody took this one. Add '{title}'?",
        due_date=None,
        cards=[],
        quote=None,
        replaced_by=None,
    )
    return asked, OwnerQuestion(title=title)


class TestAnsweringWho:
    def _said(self, said: str) -> list[tuple[Any, ...]]:
        before = line_of("Someone should check the certificate.")
        item = task("", who="Rahul", question="Q1")
        return shown(settled_by([before, said], item, asked=[_asked_who(before)]))

    @pytest.mark.parametrize(
        "said", ["Rahul.", "Rahul will.", "Rahul can do it.", "OK, Rahul will take that."]
    )
    def test_with_a_name(self, said: str) -> None:
        assert self._said(said) == [("card", "Check the certificate", "Rahul", None)]

    @pytest.mark.parametrize(
        "said",
        [
            "Thanks, Rahul.",
            "Morning, Rahul.",
            "Hello Rahul.",
            "Sorry, Rahul.",
            "Rahul?",
            "Rahul will be late.",
            "Rahul can go first.",
            "Rahul, over to you.",
            "Rahul is on mute.",
            "Not Rahul.",
        ],
    )
    def test_and_not_with_a_name_in_something_else(self, said: str) -> None:
        assert self._said(said) == []


class TestAYes:
    @pytest.mark.parametrize(
        "asked",
        [
            "Rahul, did you finish the load test?",
            "Rahul, do you know if the load test is done?",
            "Rahul, have you seen the load test results?",
            "Rahul, you don't have to take the load test, okay?",
            "Rahul, can you ask Aditi to take the load test?",
            "Rahul, could you not run the load test?",
            "Rahul, can you hear me? The load test needs an owner.",
            "Rahul, are you happy with the load test?",
            "Rahul, thank you for the load test.",
            "Can you take the load test, or should Rahul?",
            "Rahul, can you take the load test, or should Aditi?",
            "Rahul, can you take the load test? Aditi, are you there?",
        ],
    )
    @pytest.mark.parametrize("who", ["", "Rahul", "Aditi"])
    def test_to_anything_else_gives_it_to_nobody(self, asked: str, who: str) -> None:
        out = settled_by([asked, "Yeah, sure."], task(who=who))
        assert shown(out) == [("who?", "Load test", None)]

    @pytest.mark.parametrize(
        "said",
        [
            "Sure, after lunch maybe.",
            "Yeah right.",
            "Okay, next topic.",
            "Yes?",
            "Sure, if I must.",
            "Yes and no.",
        ],
    )
    def test_with_more_in_it_is_not_one(self, said: str) -> None:
        out = settled_by(["Rahul, can you take the load test?", said], task(who="Rahul"))
        assert shown(out) == [("who?", "Load test", None)]

    @pytest.mark.parametrize("said", ["Yes.", "Okay.", "Sure. I'll do it."])
    def test_in_so_many_words_is(self, said: str) -> None:
        out = settled_by(["Rahul, can you take the load test?", said], task())
        assert shown(out) == [("card", "Load test", "Rahul", None)]

    @pytest.mark.parametrize(
        ("after_ms", "same_voice", "agreed"),
        [(15_000, True, True), (15_001, True, False), (1_000, False, False)],
    )
    def test_is_to_what_was_just_asked(self, after_ms: int, same_voice: bool, agreed: bool) -> None:
        """The meeting's clock stands still while it is paused, so a yes three hours
        later is a second later by it, and heard through another voice session."""
        lines = [
            line_of("Rahul, can you take the load test?"),
            line_of("Yes.", 1, heard_ms=after_ms),
        ]
        voice = uuid4()
        out = settled_by(lines, task(), voices=[voice, voice if same_voice else uuid4()])
        assert shown(out)[0][0] == ("card" if agreed else "who?")

    def test_is_to_the_line_before_and_no_other(self) -> None:
        lines = ["Rahul, can you take the load test?", "The disk is full.", "Yes."]
        assert shown(settled_by(lines, task(who="Rahul")))[0][0] == "who?"

    def test_to_being_asked_about_a_card(self) -> None:
        for asked, wants in (
            ("Rahul, could you take the scrape interval card?", "change"),
            ("Rahul, did you look at the scrape interval card?", "which?"),
        ):
            item = about("assign", SCRAPE, who="Rahul")
            [out] = shown(settled_by([asked, "Yes."], item, cards=[SCRAPE]))
            assert out[0] == wants


@pytest.mark.parametrize(
    "said",
    [
        "Rahul said he'd take the load test, but he's away.",
        "I doubt Rahul will take the load test.",
        "I hope Rahul will take the load test.",
        "I was hoping Rahul can take the load test.",
        "It's unlikely Rahul will take the load test.",
        "Rahul will miss the load test.",
        "Rahul will be away for the load test.",
        "Rahul can watch the load test.",
        "Rahul can run the load test in his sleep.",
        "Rahul should take the load test.",
        "Rahul needs to stop the load test.",
        "Rahul's got to see the load test.",
        "Rahul's got the load test on his mind.",
        "Rahul will be back after the load test.",
        "Rahul is on leave during the load test.",
        "Yesterday Rahul was supposed to do the load test.",
        "If Rahul will take the load test we're fine.",
        "Ideally Rahul will take the load test.",
        "Suppose Rahul takes the load test.",
        "Rahul or Aditi will take the load test.",
        "Rahul and Aditi will take the load test.",
        "Rahul's manager will take the load test.",
        "Rahul's team will take the load test.",
        "Aditi says Rahul will take the load test.",
        "Rahul refuses to take the load test.",
        "Rahul will hand the load test to Aditi.",
        "Give the load test to Rahul's team.",
        "Don't let Rahul near it. He will take the load test over.",
        "Rahul to review what Aditi did on the load test.",
        "Rahul can hardly take the load test.",
        "Last year Rahul was on the load test.",
        "The load test goes to whoever Rahul picks.",
        "Rahul Sharma from the vendor will take the load test.",
        "Hopefully, Rahul will take the load test.",
        "I hope, Rahul will take the load test.",
        "Rahul will take the load test, I think.",
        "Rahul will take the load test, hopefully.",
        "Rahul will take the load test, right?",
        "Rahul will take the load test but I doubt it.",
        "Rahul will take the load test when he is back.",
        "Rahul will take the load test off the list.",
        "Rahul will start with the load test.",
        "Rahul will never take the load test.",
        "Rahul will take the load test. No he won't.",
        "Rahul will take the load test. Not really.",
        "Rahul is doing fine with the load test.",
        "I hope Aditi writes the docs and Rahul will take the load test.",
    ],
)
def test_a_name_and_a_piece_of_work_are_not_a_decision(said: str) -> None:
    assert shown(settled_by(said, task(who="Rahul"))) == [("who?", "Load test", None)]
    board = [card(9, "Load test")]
    [out] = shown(settled_by(said, about("assign", board[0], who="Rahul"), cards=board))
    assert out[0] == "which?"


@pytest.mark.parametrize(
    "said",
    [
        "Rahul will take the load test on staging and the certificate is blocked on it, " * 40,
        "it is blocked on it for the load test " * 80,
        "Rahul will take the load test. " * 100,
    ],
)
def test_somebody_who_never_stops_does_not_stop_the_worker(said: str) -> None:
    """Everybody else's meetings are listened to on the same thread."""
    board = [SCRAPE, *(card(300 + at, f"Thing {at} of the many there are") for at in range(200))]
    item = about("block", SCRAPE, text="the certificate is late", quote=said[:40])
    # This thread's own work: the other tests running beside it are not its doing.
    began = time.thread_time()
    out = settled_by(
        said, item, {**task(who="Rahul", when="Friday"), "quote": said[:40]}, cards=board
    )
    assert out
    assert time.thread_time() - began < 1


class TestSayingWhichCard:
    """Speech settles "which card?" only if that was all there was to ask."""

    def _then(
        self, first: str, item: dict[str, Any], *then: str, cards: Sequence[OpenCard] = (SCRAPE,)
    ) -> list[tuple[Any, ...]]:
        before = line_of(first)
        [wants] = settled_by([before], item, cards=cards)
        assert wants.outcome == "card_question"
        asked = MeetingQuestionRead.model_construct(
            id=uuid4(),
            line_id=before.id,
            kind=QuestionKind.CARD,
            status=QuestionStatus.OPEN,
            text="Which card is this about?",
            title=None,
            quote=first,
            due_date=None,
            cards=[],
            replaced_by=None,
        )
        answer = about("which_card", cards[0], question="Q1")
        return shown(settled_by([before, *then], answer, cards=cards, asked=[(asked, wants)]))

    @pytest.mark.parametrize(
        "then",
        [
            "The staging one.",
            "Staging.",
            "I mean the staging certificate.",
            "Sorry, the staging one.",
            "Number five.",
        ],
    )
    def test_with_little_more_than_its_name(self, then: str) -> None:
        item = about("due_date", STAGING, PRODUCTION, when="Friday")
        out = self._then("The certificate is due Friday.", item, then, cards=[STAGING, PRODUCTION])
        assert out == [("change", STAGING.id, "due_date")]

    @pytest.mark.parametrize(
        "then",
        [
            "The staging certificate has been a mess.",
            "Not the staging one.",
            "The staging one?",
            "That one.",
            "Is it the staging one, or production?",
        ],
    )
    def test_and_not_by_mentioning_it(self, then: str) -> None:
        item = about("due_date", STAGING, PRODUCTION, when="Friday")
        out = self._then("The certificate is due Friday.", item, then, cards=[STAGING, PRODUCTION])
        assert out == []

    def test_nor_once_the_talk_has_moved_on(self) -> None:
        item = about("due_date", STAGING, PRODUCTION, when="Friday")
        both = [STAGING, PRODUCTION]
        lines = ["Lunch is at one.", "The staging certificate."]
        assert self._then("The certificate is due Friday.", item, *lines, cards=both) == []

    @pytest.mark.parametrize("then", ["The scrape interval.", "The scrape interval has moved on."])
    @pytest.mark.parametrize(
        ("first", "item"),
        [
            ("Once the disk arrives the scrape interval can go on.", about("unblock", SCRAPE)),
            (
                "I doubt Rahul will take the scrape interval.",
                about("assign", SCRAPE, who="Rahul"),
            ),
            ("Is the scrape interval due Friday?", about("due_date", SCRAPE, when="Friday")),
        ],
    )
    def test_nor_if_the_change_was_in_doubt_as_well(
        self, first: str, item: dict[str, Any], then: str
    ) -> None:
        assert self._then(first, item, then) == []


class TestADayThatSlips:
    """Said as a fact, it is the new due date. Said as a worry, it is asked about."""

    MONDAY = date(2026, 12, 28)

    @pytest.mark.parametrize(
        "said",
        [
            ["The scrape interval is nearly there.", "Two panels left, it'll slip to Monday."],
            "The scrape interval has two panels left, it'll slip to Monday.",
            "The scrape interval will slip to Monday.",
            "The scrape interval has slipped to Monday.",
            "The scrape interval's slipped to Monday.",
            "The scrape interval is moving to Monday.",
            "The scrape interval is now due Monday.",
        ],
    )
    def test_is_its_due_date(self, said: str | list[str]) -> None:
        item = about("due_date", SCRAPE, when="Monday")
        [out] = settled_by(said, item, cards=[SCRAPE, STAGING])
        assert shown([out]) == [("change", SCRAPE.id, "due_date")]
        assert isinstance(out, CardChange)
        assert out.parts == [DueDatePart(due_date=self.MONDAY)]

    @pytest.mark.parametrize(
        "said",
        [
            "The scrape interval might slip to Monday.",
            "The scrape interval could slip to Monday.",
            "The scrape interval will probably slip to Monday.",
            "The scrape interval won't slip to Monday.",
            "The scrape interval hasn't slipped to Monday.",
            "The scrape interval isn't moving to Monday.",
            "If the scrape interval slips to Monday, we tell the vendor.",
            "If the disk is late, the scrape interval will slip to Monday.",
            "The scrape interval will slip to Monday if the disk is late.",
            "Will the scrape interval slip to Monday?",
            "The scrape interval is moving to Monday?",
            "The scrape interval is moving on Monday.",
            "The scrape interval will slip by Monday.",
            "I hope the scrape interval is moving to Monday.",
            "I hope two panels left, it'll slip to Monday.",
            "Two panels left, I think, it'll slip to Monday.",
            ["The scrape interval.", "It might slip to Monday."],
            ["The scrape interval.", "If it slips to Monday, we tell the vendor."],
        ],
    )
    def test_is_not_if_it_only_may(self, said: str | list[str]) -> None:
        item = about("due_date", SCRAPE, when="Monday")
        for out in shown(settled_by(said, item, cards=[SCRAPE, STAGING])):
            assert out[0] == "which?"

    def test_is_not_of_a_card_nobody_named(self) -> None:
        said = ["Good morning.", "Two panels left, it'll slip to Monday."]
        item = about("due_date", SCRAPE, when="Monday")
        for out in shown(settled_by(said, item, cards=[SCRAPE, STAGING])):
            assert out[0] == "which?"


class TestATitleWithSuchWordsInIt:
    """A word that would change what a sentence says does not when it is in a name."""

    @pytest.mark.parametrize(
        "title",
        [
            "Start page redesign",
            "Getting started guide",
            "Drop-off report",
            "Close button fix",
            "Mark as done button",
            "Move to cloud",
            "When-to-deploy guide",
            "Once-a-week digest",
            "Blocked users page",
            "Not found page",
            "Pause and resume",
        ],
    )
    def test_is_a_card_like_any_other(self, title: str) -> None:
        one, name = card(50, title), title.lower()
        for said, item, part in (
            (f"The {name} is due on Friday.", about("due_date", one, when="Friday"), "due_date"),
            (f"Move the {name} to Friday.", about("due_date", one, when="Friday"), "due_date"),
            (f"Rahul will take the {name}.", about("assign", one, who="Rahul"), "assignee"),
            (
                f"The {name} is blocked by the disk.",
                about("block", one, text="The disk"),
                "blocked",
            ),
            (f"The {name} can go on.", about("unblock", one), "unblocked"),
            (
                f"The {name} failed twice last night in staging.",
                about("comment", one, text="Failed twice last night in staging"),
                "comment",
            ),
        ):
            assert shown(settled_by(said, item, cards=[one])) == [("change", one.id, part)], said
        said = f"Rahul will take the {name} by Friday."
        out = settled_by(said, task(title, who="Rahul", when="Friday"))
        assert [one[2:] for one in shown(out)] == [("Rahul", FRIDAY)]

    def test_by_part_of_its_name(self) -> None:
        page = card(50, "Start page redesign")
        item = about("due_date", page, when="Friday")
        out = settled_by("Move the start page to Friday.", item, cards=[page])
        assert shown(out) == [("change", page.id, "due_date")]

    @pytest.mark.parametrize(
        ("said", "title"),
        [
            (
                "Rahul will update the getting started guide by Friday.",
                "Update the getting started guide",
            ),
            ("Rahul will redesign the start page by Friday.", "Redesign the start page"),
        ],
    )
    def test_nor_does_new_work_lose_its_day(self, said: str, title: str) -> None:
        out = settled_by(said, task(title, who="Rahul", when="Friday"))
        assert shown(out) == [("card", title, "Rahul", FRIDAY)]
        out = settled_by(said.replace("Rahul will", "Someone should"), task(title, when="Friday"))
        assert shown(out) == [("who?", title, FRIDAY)]

    def test_and_it_still_does_outside_the_name(self) -> None:
        guide = card(50, "When-to-deploy guide")
        said = "The when-to-deploy guide is due on Friday once the disk arrives."
        out = settled_by(said, about("due_date", guide, when="Friday"), cards=[guide])
        assert shown(out) == [("which?", {guide.id}, "due_date")]
        page = card(51, "Start page redesign")
        said = "Rahul will start the start page redesign on Friday."
        assert settled_by(said, about("due_date", page, when="Friday"), cards=[page]) == []
        said = "The start page needs to start on Friday."
        assert settled_by(said, about("due_date", page, when="Friday"), cards=[page]) == []


@pytest.mark.parametrize(
    ("said", "title"),
    [
        ("Rahul will review the second draft by Friday.", "Review the 2nd draft"),
        ("Rahul will review the 2nd draft by Friday.", "Review the second draft"),
    ],
)
def test_the_second_and_the_2nd_are_one(said: str, title: str) -> None:
    out = settled_by(said, task(title, who="Rahul", when="Friday"))
    assert shown(out) == [("card", title, "Rahul", FRIDAY)]
    out = settled_by(said, task(title.replace("2nd", "3rd").replace("second", "third")))
    assert shown(out)[0][1] == said.rstrip(".")


class TestTheDayItStarts:
    @pytest.mark.parametrize(
        "said",
        ["Rahul will start the load test on Monday.", "Rahul will begin the load test on Monday."],
    )
    def test_is_not_the_day_it_is_due(self, said: str) -> None:
        out = settled_by(said, task(who="Rahul", when="Monday"))
        assert shown(out) == [("card", "Load test", "Rahul", None)]
        board = [card(9, "Load test")]
        items = [about("assign", board[0], who="Rahul"), about("due_date", board[0], when="Monday")]
        for each in (items, [task(who="Rahul", when="Monday")]):
            out = settled_by(said, *each, cards=board)
            assert shown(out) == [("change", board[0].id, "assignee")]

    def test_nor_beside_a_question(self) -> None:
        said = "Someone should start the load test on Monday."
        assert shown(settled_by(said, task(when="Monday"))) == [("who?", "Load test", None)]
        said = "We will start the scrape interval on Monday."
        assert settled_by(said, about("due_date", SCRAPE, when="Monday"), cards=[SCRAPE]) == []
        item = about("comment", SCRAPE, text="Starting on Monday")
        assert shown(settled_by(said, item, cards=[SCRAPE])) == [("change", SCRAPE.id, "comment")]

    def test_and_the_day_it_ends_still_is(self) -> None:
        said = "Rahul will start the load test on Monday and finish it by Friday."
        for when, due in (("Friday", FRIDAY), ("Monday", None)):
            out = settled_by(said, task(who="Rahul", when=when))
            assert shown(out) == [("card", "Load test", "Rahul", due)]


@pytest.mark.parametrize(
    "said",
    [
        "The scrape interval is due Friday. No, Monday.",
        "The scrape interval is due Friday, no, Monday.",
    ],
)
def test_a_day_that_was_corrected_is_not_the_day(said: str) -> None:
    assert settled_by(said, about("due_date", SCRAPE, when="Friday"), cards=[SCRAPE]) == []
    [out] = settled_by(said, about("due_date", SCRAPE, when="Monday"), cards=[SCRAPE])
    assert out.model_dump()["parts"][0]["due_date"] == date(2026, 12, 28)


@pytest.mark.parametrize("text", ["", "Blocked", "Mark as blocked"])
def test_blocked_for_no_reason_given_is_asked_about_its_own_card(text: str) -> None:
    said = "Mark the scrape interval as blocked."
    [out] = settled_by(said, about("block", SCRAPE, text=text), cards=[SCRAPE, STAGING])
    assert shown([out]) == [("which?", {SCRAPE.id}, "blocked")]
    assert out.model_dump()["parts"][0]["reason"] == said


SHIPPING = card(196, "Log shipping")


@pytest.mark.parametrize(
    "said",
    [
        "The scrape interval isn't blocked any more.",
        "The scrape interval is not blocked anymore.",
        "The scrape interval is unblocked now that the disk is here.",
    ],
)
def test_not_blocked_any_more(said: str) -> None:
    out = settled_by(said, about("unblock", SCRAPE), cards=[SCRAPE])
    assert shown(out) == [("change", SCRAPE.id, "unblocked")]


@pytest.mark.parametrize(
    "said",
    [
        "The scrape interval isn't blocked.",
        "The scrape interval isn't blocked by the disk any more.",
        "The scrape interval isn't unblocked now that the disk is here.",
    ],
)
def test_which_is_said_in_so_many_words(said: str) -> None:
    out = settled_by(said, about("unblock", SCRAPE), cards=[SCRAPE])
    assert shown(out) == [("which?", {SCRAPE.id}, "unblocked")]


class TestWhatIsNotSaidOfACard:
    @pytest.mark.parametrize(
        ("said", "item"),
        [
            ("Let's have lunch on Friday.", about("due_date", SCRAPE, when="Friday")),
            ("The demo is on Friday.", about("due_date", SCRAPE, when="Friday")),
            ("Rahul will order lunch.", about("assign", SCRAPE, who="Rahul")),
            ("Rahul will.", about("assign", SCRAPE, who="Rahul")),
            ("The projector is broken.", about("block", SCRAPE, text="The projector is broken")),
            ("Lunch can go on.", about("unblock", SCRAPE)),
        ],
    )
    def test_the_next_thing_said_is_not_about_the_last_card(
        self, said: str, item: dict[str, Any]
    ) -> None:
        lines = ["The scrape interval looks fine.", said]
        [out] = shown(settled_by(lines, item, cards=[SCRAPE, SHIPPING]))
        assert out[0] == "which?"

    def test_nor_is_a_remark(self) -> None:
        lines = ["The scrape interval looks fine.", "The projector is broken."]
        item = about("comment", SCRAPE, text="The projector is broken")
        assert settled_by(lines, item, cards=[SCRAPE, SHIPPING]) == []

    def test_a_day_alone_is_about_the_line_before_and_no_other(self) -> None:
        item = about("due_date", SCRAPE, when="Friday")
        lines = ["The scrape interval.", "By Friday."]
        assert shown(settled_by(lines, item, cards=[SCRAPE]))[0][0] == "change"
        lines = ["The scrape interval.", "Lunch, anyone?", "Friday."]
        assert shown(settled_by(lines, item, cards=[SCRAPE]))[0][0] == "which?"

    @pytest.mark.parametrize(
        ("said", "item"),
        [
            ("Once the disk arrives the scrape interval can go on.", about("unblock", SCRAPE)),
            ("When the disk arrives, the scrape interval can go on.", about("unblock", SCRAPE)),
            (
                "The scrape interval was unblocked last week, then it broke again.",
                about("unblock", SCRAPE),
            ),
            ("The scrape interval can go on hold.", about("unblock", SCRAPE)),
            (
                "If the disk fills up the scrape interval is blocked.",
                about("block", SCRAPE, text="The disk fills up"),
            ),
            (
                "The scrape interval might be blocked by the disk.",
                about("block", SCRAPE, text="blocked by the disk"),
            ),
            ("The scrape interval was due Friday.", about("due_date", SCRAPE, when="Friday")),
            (
                "I thought the scrape interval was due Friday.",
                about("due_date", SCRAPE, when="Friday"),
            ),
            (
                "The scrape interval is due after Friday's demo.",
                about("due_date", SCRAPE, when="Friday"),
            ),
            (
                "The scrape interval is due Friday, I think.",
                about("due_date", SCRAPE, when="Friday"),
            ),
            (
                "Log shipping broke on Friday, unlike the scrape interval.",
                about("due_date", SCRAPE, when="Friday"),
            ),
            (
                "Log shipping is due Friday, the scrape interval is due Monday.",
                about("due_date", SCRAPE, when="Friday"),
            ),
            (
                "The scrape interval is blocked but log shipping can go on.",
                about("unblock", SCRAPE),
            ),
            (
                "Log shipping is waiting on Rahul, and the scrape interval is fine.",
                about("block", SCRAPE, text="Waiting on Rahul", who="Rahul"),
            ),
        ],
    )
    def test_a_condition_the_past_or_another_card_is_a_question(
        self, said: str, item: dict[str, Any]
    ) -> None:
        [out] = shown(settled_by(said, item, cards=[SCRAPE, SHIPPING]))
        assert out[0] == "which?"

    @pytest.mark.parametrize(
        "said",
        [
            "Ship the scrape interval card to Done.",
            "Mark the scrape interval as shipped.",
            "The scrape interval can be deleted.",
            "Trash the scrape interval.",
            "The scrape interval should go to Done.",
        ],
    )
    def test_an_order_in_other_words_is_nothing(self, said: str) -> None:
        for text in ("Ship to Done", "Shipped", "Can be deleted", "Trash it", "Should go to Done"):
            item = about("comment", SCRAPE, text=text)
            assert settled_by(said, item, cards=[SCRAPE, SHIPPING]) == []


CERTIFICATE = card(197, "Renew the staging certificate")
REBUILD = card(198, "Index rebuild")


@pytest.mark.parametrize(
    ("said", "items", "wants"),
    [
        (
            "Rahul's going to look into the memory leak.",
            [task("Look into the memory leak", who="Rahul")],
            [("card", "Look into the memory leak", "Rahul", None)],
        ),
        (
            "Aditi, please write up the incident report by Wednesday.",
            [task("Write up the incident report", who="Aditi", when="Wednesday")],
            [("card", "Write up the incident report", "Aditi", date(2026, 12, 30))],
        ),
        (
            "Okay so Rahul will pick up the login bug and Aditi will do the release notes.",
            [task("Login bug", who="Rahul"), task("Release notes", who="Aditi")],
            [("card", "Login bug", "Rahul", None), ("card", "Release notes", "Aditi", None)],
        ),
        # The one of the twenty that asks what it need not: an opinion, by its form.
        (
            "I think Rahul should own the backup job.",
            [task("Backup job", who="Rahul")],
            [("who?", "Backup job", None)],
        ),
        (
            "Let's give the pricing page to Aditi.",
            [task("Pricing page", who="Aditi")],
            [("card", "Pricing page", "Aditi", None)],
        ),
        (
            "Rahul has agreed to set up the alerts.",
            [task("Set up the alerts", who="Rahul")],
            [("card", "Set up the alerts", "Rahul", None)],
        ),
        (
            "The scrape interval is due on Friday.",
            [about("due_date", SCRAPE, when="Friday")],
            [("change", SCRAPE.id, "due_date")],
        ),
        (
            "We need the index rebuild done by next Tuesday.",
            [about("due_date", REBUILD, when="next Tuesday")],
            [("change", REBUILD.id, "due_date")],
        ),
        (
            "Can we push log shipping to the fifth of January?",
            [about("due_date", SHIPPING, when="the fifth of January")],
            [("which?", {SHIPPING.id}, "due_date")],
        ),
        (
            "Log shipping is stuck because the disk is full.",
            [about("block", SHIPPING, text="The disk is full")],
            [("change", SHIPPING.id, "blocked")],
        ),
        (
            "The index rebuild is waiting on Rahul for the new schema.",
            [about("block", REBUILD, text="Waiting for the new schema", who="Rahul")],
            [("change", REBUILD.id, "blocked")],
        ),
        (
            "The disk arrived, so log shipping can go ahead now.",
            [about("unblock", SHIPPING)],
            [("change", SHIPPING.id, "unblocked")],
        ),
        (
            "For the scrape interval, fifteen seconds worked fine in staging.",
            [about("comment", SCRAPE, text="Fifteen seconds worked fine in staging")],
            [("change", SCRAPE.id, "comment")],
        ),
        (
            "On log shipping, we should also add a step to rotate the old files.",
            [about("checklist_item", SHIPPING, text="Rotate the old files")],
            [("change", SHIPPING.id, "checklist")],
        ),
        (
            "Rahul will take over the staging certificate.",
            [about("assign", CERTIFICATE, who="Rahul")],
            [("change", CERTIFICATE.id, "assignee")],
        ),
        (
            "Move the certificate renewal to Thursday.",
            [about("due_date", CERTIFICATE, when="Thursday")],
            [("change", CERTIFICATE.id, "due_date")],
        ),
        (
            "Rahul, could you review the runbook this week?",
            [task("Review the runbook")],
            [("who?", "Review the runbook", None)],
        ),
        (
            "Somebody needs to order more disks.",
            [task("Order more disks")],
            [("who?", "Order more disks", None)],
        ),
        (
            "Aditi is going to finish the onboarding guide tomorrow.",
            [task("Finish the onboarding guide", who="Aditi", when="tomorrow")],
            [("card", "Finish the onboarding guide", "Aditi", date(2026, 12, 27))],
        ),
        (
            "The certificate is blocked until the vendor sends us the key.",
            [about("block", CERTIFICATE, text="The vendor has not sent the key")],
            [("change", CERTIFICATE.id, "blocked")],
        ),
    ],
)
def test_twenty_things_a_meeting_says(
    said: str, items: list[dict[str, Any]], wants: list[tuple[Any, ...]]
) -> None:
    board = [SCRAPE, SHIPPING, CERTIFICATE, REBUILD]
    assert shown(settled_by(said, *items, cards=board)) == wants

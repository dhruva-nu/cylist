"""Who, when and which, worked out from words by rule: no model, no database."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from uuid import uuid4

import pytest

from app.core.ids import uuid7
from app.models.task import TaskStatus
from app.services.meetings.surroundings import OpenCard, Somebody
from app.voice.meeting import cards, dates, people
from app.voice.meeting.cards import Talk, Which
from app.voice.meeting.deciding import exactly
from app.voice.meeting.words import numbers, telling, tokens

SATURDAY = date(2026, 12, 26)


class TestNumbers:
    @pytest.mark.parametrize(
        ("said", "meant"),
        [
            ("195", {195}),
            ("one ninety five", {195}),
            ("one nine five", {195}),
            ("one hundred and ninety five", {195}),
            ("two hundred", {200}),
            ("twelve", {12}),
            ("twenty one", {21}),
            ("two and three", {2, 3}),
            ("7 and eighteen", {7, 18}),
            ("no number at all", set()),
        ],
    )
    def test_however_they_were_written_down(self, said: str, meant: set[int]) -> None:
        assert numbers(tokens(said)) == meant

    def test_words_share_their_endings_and_not_the_little_ones(self) -> None:
        assert telling("Test the certificates") == telling("we are testing that certificate")
        assert telling("Add it to the card") == frozenset()


class TestWhichDay:
    """Said on Saturday 26 December 2026."""

    @pytest.mark.parametrize(
        ("when", "day"),
        [
            ("Tuesday", "2026-12-29"),
            ("by next Tuesday", "2026-12-29"),
            ("on Saturday", "2027-01-02"),  # after today, and not today
            ("today", "2026-12-26"),
            ("by end of day", "2026-12-26"),
            ("tomorrow morning", "2026-12-27"),
            ("the day after tomorrow", "2026-12-28"),
            ("Tuesday next week", "2026-12-29"),
            ("Tuesday week", "2027-01-05"),
            ("a week on Tuesday", "2027-01-05"),
            ("in two weeks", "2027-01-09"),
            ("three days from now", "2026-12-29"),
            ("the end of the week", "2027-01-01"),
            ("end of the month", "2026-12-31"),
            ("the end of next month", "2027-01-31"),
            ("the 5th", "2027-01-05"),
            ("the twenty eighth", "2026-12-28"),
            ("5 January", "2027-01-05"),
            ("January fifth", "2027-01-05"),
            ("the 30th of December", "2026-12-30"),
            ("Tuesday the 29th", "2026-12-29"),
            ("3 March 2027", "2027-03-03"),
        ],
    )
    def test_one_that_can_be_told(self, when: str, day: str) -> None:
        assert dates.meant(when, SATURDAY, [f"Let's say {when}, then."]) == date.fromisoformat(day)

    @pytest.mark.parametrize(
        "when",
        [
            "soon",
            "next week",
            "Tuesday or Wednesday",
            "Monday the 29th",  # a Tuesday
            "after Tuesday",
            "the 31st of February",
            "in January",
            "3 March 2020",
            "in a couple of weeks",
            "Q1",
            "",
        ],
    )
    def test_one_that_cannot(self, when: str) -> None:
        assert dates.meant(when, SATURDAY, [when]) is None

    def test_one_nobody_said(self) -> None:
        """A model that works a date out, or makes one up, has not been told one."""
        assert dates.meant("Tuesday", SATURDAY, ["By the end of the week."]) is None
        assert dates.meant("2026-12-29", SATURDAY, ["By Tuesday."]) is None

    def test_tuesday_said_on_a_tuesday(self) -> None:
        assert dates.resolve("Tuesday", date(2026, 12, 29)) == date(2027, 1, 5)


def _people(*names: str, here: Sequence[str] = ()) -> list[Somebody]:
    return [Somebody(uuid4(), name, name in here) for name in names]


class TestWhoWasNamed:
    def _named(self, who: str, team: list[Somebody], *said: str) -> str | None:
        found = people.meant(who, team, said or (f"{who} will do it.",))
        return found.name if found else None

    def test_one_member(self) -> None:
        team = _people("Rahul Menon", "Aditi K", "José")
        assert self._named("Rahul", team) == "Rahul Menon"
        assert self._named("Rahul Menon", team) == "Rahul Menon"
        assert self._named("Jose", team) == "José"
        assert self._named("Aditi's", team) == "Aditi K"

    @pytest.mark.parametrize(
        "who", ["Priya", "I", "me", "Someone", "Rahul and Aditi", "the team", ""]
    )
    def test_nobody_in_particular(self, who: str) -> None:
        assert self._named(who, _people("Rahul", "Aditi K", "Ian Someone")) is None

    def test_two_of_a_name_are_nobody_unless_one_is_here(self) -> None:
        both = ("Rahul Menon", "Rahul Shah")
        assert self._named("Rahul", _people(*both)) is None
        assert self._named("Rahul", _people(*both, here=both)) is None
        assert self._named("Rahul", _people(*both, here=["Rahul Shah"])) == "Rahul Shah"
        assert self._named("Rahul Menon", _people(*both, here=["Rahul Shah"])) == "Rahul Menon"

    def test_a_surname_nobody_said_does_not_settle_it(self) -> None:
        """The model picked one of two Rahuls. The room did not."""
        team = _people("Rahul Menon", "Rahul Shah")
        assert self._named("Rahul Shah", team, "Rahul will take it.") is None
        assert self._named("Rahul", team[:1], "Someone will take it.") is None

    @pytest.mark.parametrize(
        ("line", "who", "takes"),
        [
            ("I'll take the load test.", "Rahul", True),
            ("Rahul, I'll take it.", "Rahul", True),
            ("I\u2019ll do that, thanks Rahul.", "Rahul", True),
            ("I'll do it, Rahul.", "Rahul", True),
            ("Rahul will take it.", "Rahul", False),
            ("Rahul will take the tests and I'll do the docs.", "Rahul", False),
            ("I think Rahul will take it, I'll check.", "Rahul", False),
        ],
    )
    def test_whoever_i_is_is_not_known(self, line: str, who: str, takes: bool) -> None:
        assert people.speaker_takes_it(line, line, who) is takes


def _card(number: int, title: str, *pulls: int) -> OpenCard:
    return OpenCard(
        id=uuid7(),
        reference=f"ATL-{number}",
        number=number,
        title=title,
        assignee="Aditi K",
        due_date=None,
        status=TaskStatus.ACTIVE,
        pull_requests=frozenset(pulls),
    )


INGRESS = _card(195, "Load test the new ingress")
CERTIFICATE = _card(196, "Renew the staging certificate")
METRICS = _card(28, "Scrape metrics from the ingress", 238)
CHECK = _card(41, "Check the production certificate")
BOARD = [INGRESS, CERTIFICATE, METRICS, CHECK]


class TestWhichCard:
    def _which(self, named: str | list[str], *lines: str) -> Which:
        refs = [named] if isinstance(named, str) else named
        return cards.which(refs, BOARD, Talk("ATL", lines))

    @pytest.mark.parametrize(
        ("card", "lines"),
        [
            (INGRESS, ["The load test is blocked."]),
            (INGRESS, ["ATL-195 is due Friday."]),
            (INGRESS, ["Atlas one ninety five is due Friday."]),
            (INGRESS, ["Number 195, that's blocked on the certificate."]),
            (METRICS, ["#238 is good, wants the interval in the docs."]),
            (METRICS, ["PR 238 is good."]),
            (INGRESS, ["How is the load test?", "It's due Friday."]),
            (INGRESS, ["The load test is due on the 28th."]),  # a day, and not ATL-28
            (CERTIFICATE, ["The load test is fine.", "The staging certificate has expired."]),
        ],
    )
    def test_one_that_the_words_point_at(self, card: OpenCard, lines: list[str]) -> None:
        found = self._which(card.reference, *lines)
        assert (found.sure, found.cards) == (True, [card])

    def test_two_that_fit_equally_are_a_question_however_sure_the_model_was(self) -> None:
        found = self._which("ATL-196", "The certificate is due Friday.")
        assert not found.sure
        assert found.cards == [CERTIFICATE, CHECK]

    def test_so_are_two_the_model_offers(self) -> None:
        found = self._which(["ATL-196", "ATL-41"], "The certificate is due Friday.")
        assert not found.sure
        assert found.cards == [CERTIFICATE, CHECK]

    def test_unless_one_of_them_was_called_by_its_number(self) -> None:
        found = self._which(["ATL-41", "ATL-196"], "196, the certificate, is due Friday.")
        assert (found.sure, found.cards) == (True, [CERTIFICATE])

    def test_a_subject_that_has_changed_since_is_a_question(self) -> None:
        found = self._which("ATL-195", "The load test.", "Production certificate next.", "Friday.")
        assert not found.sure
        assert found.cards == [INGRESS, CHECK]

    def test_one_nothing_points_at_is_not_sure(self) -> None:
        found = self._which("ATL-195", "It's due Friday.")
        assert (found.sure, found.cards) == (False, [INGRESS])

    def test_one_that_is_not_on_the_list_is_none(self) -> None:
        assert self._which(["ATL-999", "drop table"], "ATL-999 is due Friday.").cards == []

    def test_both_of_them(self) -> None:
        talk = Talk("ATL", ["Both certificates are due Friday."])
        together = {CERTIFICATE.id, CHECK.id}
        for card in (CERTIFICATE, CHECK):
            assert cards.which([card.reference], BOARD, talk, besides=together).sure


class TestQuotes:
    LINE = "So, Rahul will take the load test. Tuesday, OK?"

    @pytest.mark.parametrize(
        ("quote", "exact"),
        [
            ("Rahul will take the load test.", "Rahul will take the load test."),
            ("rahul will take the load test, tuesday", "Rahul will take the load test. Tuesday"),
            ("Rahul should take the load test Tuesday OK", LINE),
            ("Aditi will do the certificate", None),
            ("", None),
        ],
    )
    def test_are_words_of_the_line_or_nothing(self, quote: str, exact: str | None) -> None:
        assert exactly(self.LINE, quote) == exact

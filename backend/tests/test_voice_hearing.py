"""What somebody meant, from what a transcriber made of it, and where a reply
is cut to point at what it is about. No model, no call and no database."""

from __future__ import annotations

from datetime import date

import pytest

from app.voice.board import hearing
from app.voice.board.answers import Subject, card_subject
from app.voice.board.pacing import Begin, End, Pacer, Say, Spotter, by_subject, for_the_ear

PROJECTS = {"CYLIST": "Cylist", "HWL": "Home Wi-Fi Lab", "ATL": "Atlas Billing"}


class TestACardsNumber:
    @pytest.mark.parametrize(
        "said",
        [
            "see why list one ninety five",
            "open cylist 195",
            "List 195",
            "card one nine five",
            "silo list one hundred ninety five",
            "one hundred and ninety five please",
            "195",
        ],
    )
    def test_is_heard_however_it_was_transcribed(self, said: str) -> None:
        assert hearing.spoken_references(said, PROJECTS, "CYLIST") == ["CYLIST-195"]

    @pytest.mark.parametrize(
        ("said", "meant"),
        [
            ("two oh four", ["CYLIST-204"]),
            ("forty one", ["CYLIST-41"]),
            ("nineteen", ["CYLIST-19"]),
            ("two hundred", ["CYLIST-200"]),
            ("H W L twelve", ["HWL-12"]),
            ("atlas billing seven and card nine", ["ATL-7", "CYLIST-9"]),
            ("the hundred metre card", []),
            ("zero", []),
            ("99999999999999", []),
        ],
    )
    def test_other_numbers_and_other_projects(self, said: str, meant: list[str]) -> None:
        assert hearing.spoken_references(said, PROJECTS, "CYLIST") == meant

    def test_written_in_full_keeps_its_project_and_its_sub_task(self) -> None:
        written = hearing.written_references
        assert written("why is hwl-12-2 stuck", PROJECTS, "CYLIST") == ["HWL-12-2"]
        assert written("CYLYST-195", PROJECTS, "CYLIST") == ["CYLIST-195"]
        assert written("CYLYST-195", PROJECTS, None) == []


class TestATitle:
    CARDS = (
        ("CYLIST-195", "Set the scrape interval"),
        ("CYLIST-196", "Scrape retention on the K3s node"),
        ("CYLIST-197", "Rebuild the search index"),
    )

    def test_is_found_from_some_of_its_words(self) -> None:
        assert hearing.titled("the scrape interval card", self.CARDS) == ["CYLIST-195"]
        assert hearing.titled("search indexes", self.CARDS) == ["CYLIST-197"]

    def test_is_found_through_how_a_name_is_spoken(self) -> None:
        assert hearing.titled("k three s", self.CARDS) == ["CYLIST-196"]

    def test_more_than_one_is_said_to_be_more_than_one(self) -> None:
        assert hearing.titled("scrape", self.CARDS) == ["CYLIST-195", "CYLIST-196"]

    def test_nothing_close_is_nothing(self) -> None:
        assert hearing.titled("the payroll export", self.CARDS) == []
        assert hearing.titled("the card", self.CARDS) == []

    def test_a_number_is_the_same_said_or_written_and_like_no_other_word(self) -> None:
        cards = [("CYLIST-1", "Fix the 5 day view"), ("CYLIST-2", "Move to the new disk")]
        assert hearing.titled("view for five", cards) == ["CYLIST-1"]
        assert hearing.titled("the two cards", cards) == []

    def test_digits_are_not_part_of_a_title(self) -> None:
        assert hearing.titled("195", [("CYLIST-1", "Fix the 1950 rounding")]) == []


@pytest.mark.parametrize(
    ("said", "day"),
    [
        ("yesterday", date(2026, 12, 22)),
        ("the day before yesterday", date(2026, 12, 21)),
        ("today", date(2026, 12, 23)),
        ("Monday", date(2026, 12, 21)),
        ("wednesday", date(2026, 12, 23)),
        ("thursday", date(2026, 12, 17)),
        ("2026-12-01", date(2026, 12, 1)),
        ("2026-13-41", None),
        ("whenever", None),
    ],
)
def test_a_day_is_the_last_one_of_that_name(said: str, day: date | None) -> None:
    assert hearing.day_named(said, date(2026, 12, 23)) == day


@pytest.mark.parametrize(
    ("written", "read_out"),
    [
        ("CYLIST-195 is blocked.", "Cylist 195 is blocked."),
        ("See HWL-12-2.", "See H W L 12 dash 2."),
        ("CYLIST-G3 is late", "Cylist goal 3 is late"),
        ("**Two** cards on `2026-12-01`", "Two cards on 2026-12-01"),
    ],
)
def test_a_reference_is_written_as_it_is_said(written: str, read_out: str) -> None:
    assert for_the_ear(written) == read_out


SCRAPE = card_subject("CYLIST-195", "Scrape interval")
INDEX = card_subject("CYLIST-197", "Index rebuild")
PAGER = card_subject("CYLIST-20", "Pager rota")


class TestWhatASentenceIsAbout:
    def spotter(self) -> Spotter:
        spotter = Spotter()
        spotter.know([SCRAPE, INDEX, PAGER])
        return spotter

    @pytest.mark.parametrize(
        "sentence",
        [
            "CYLIST-195 waits on Rahul.",
            "Cylist 195 waits on Rahul.",
            "The scrape interval, waits on Rahul.",
            "Card 195 waits on Rahul.",
        ],
    )
    def test_is_known_by_number_or_by_name(self, sentence: str) -> None:
        assert by_subject(sentence, self.spotter()) == [(sentence, SCRAPE)]

    def test_a_number_inside_another_is_not_it(self) -> None:
        assert by_subject("CYLIST-1955 is new.", self.spotter()) == [("CYLIST-1955 is new.", None)]

    def test_is_cut_where_it_moves_on(self) -> None:
        said = "Scrape interval, which is late, index rebuild and pager rota are blocked."
        assert by_subject(said, self.spotter()) == [
            ("Scrape interval, which is late, ", SCRAPE),
            ("index rebuild ", INDEX),
            ("and pager rota are blocked.", PAGER),
        ]

    def test_stays_whole_where_there_is_no_place_to_pause(self) -> None:
        said = "Scrape interval blocks index rebuild."
        assert by_subject(said, self.spotter()) == [(said, SCRAPE)]


class TestPacing:
    def pacer(self) -> tuple[Pacer, list[Subject]]:
        looked: list[Subject] = []
        pacer = Pacer(looked.append)
        pacer.spotter.know([SCRAPE, INDEX])
        return pacer, looked

    def test_looks_at_each_as_the_one_before_it_has_been_heard(self) -> None:
        pacer, looked = self.pacer()
        pacer.begin()
        steps = pacer.write("Two are blocked. Scrape interval waits on Rahul. Index re")
        steps += pacer.write("build needs a disk.") + pacer.end()

        assert steps == [
            Begin(1),
            Say("Two are blocked. "),
            End(),
            Begin(2),
            Say("Scrape interval waits on Rahul. "),
            End(),
            Begin(3),
            Say("Index rebuild needs a disk."),
            End(),
        ]
        assert looked == []
        pacer.played(1, "Two are blocked. ", interrupted=False)
        assert looked == [SCRAPE]
        assert pacer.heard() == []
        pacer.played(2, "Scrape interval waits on Rahul. ", interrupted=False)
        assert looked == [SCRAPE, INDEX]
        pacer.played(3, "Index rebuild needs a disk.", interrupted=False)
        assert pacer.heard() == [
            "Two are blocked. Scrape interval waits on Rahul. Index rebuild needs a disk."
        ]
        assert pacer.heard() == []

    def test_looks_at_once_at_what_it_opens_with(self) -> None:
        pacer, looked = self.pacer()
        pacer.begin()
        pacer.write("Scrape interval is fine. It is in review. ")
        assert looked == [SCRAPE]

    def test_what_nobody_let_it_say_is_not_pointed_at(self) -> None:
        pacer, looked = self.pacer()
        pacer.begin()
        pacer.write("Two are blocked. Scrape interval is one. Index rebuild is another. ")
        pacer.cut_short()
        pacer.played(1, "Two are", interrupted=True)
        # The second is never reported; the third says so by coming after it.
        pacer.played(3, "", interrupted=True)
        assert looked == []
        assert pacer.heard() == ["Two are"]

    def test_a_reply_cut_before_a_word_of_it_went_out_was_not_heard(self) -> None:
        pacer, _ = self.pacer()
        pacer.begin()
        assert pacer.write("Two are") == []
        pacer.cut_short()
        assert pacer.heard() == [""]

"""The desk: where each spoken command sends the page, with no voice in it."""

from __future__ import annotations

import pytest

from cylist_voice import core
from cylist_voice.core import Desk, Go, OpenCard, Project

PROJECTS = [Project("CYLIST", "Cylist"), Project("ATL", "Atlas")]


@pytest.fixture
def desk() -> Desk:
    return Desk(projects=list(PROJECTS), path="/p/ATL/board")


class TestCards:
    @pytest.mark.parametrize(
        ("said", "reference"),
        [
            ("ATL-41", "ATL-41"),
            ("atl 41", "ATL-41"),
            ("A T L 41", "ATL-41"),
            ("Atlas 41", "ATL-41"),
            ("ATL41", "ATL-41"),
            ("ATL-41-2", "ATL-41-2"),
            ("cylist 207", "CYLIST-207"),
        ],
    )
    def test_opens_a_card_however_it_was_said(self, desk: Desk, said: str, reference: str) -> None:
        answer = desk.open_card(said)

        assert answer.act == OpenCard(reference.split("-")[0], reference)
        assert answer.line.startswith("Done:")

    @pytest.mark.parametrize("said", ["FOO-3", "41", "atlas", "ATL-four"])
    def test_refuses_what_is_not_a_card_on_their_projects(self, desk: Desk, said: str) -> None:
        answer = desk.open_card(said)

        assert answer.act is None
        assert answer.line.startswith("NOT DONE:")


class TestPages:
    def test_opens_a_page_of_the_project_on_screen(self, desk: Desk) -> None:
        assert desk.open_area("goals").act == Go("/p/ATL/goals")

    def test_opens_a_page_of_a_named_project(self, desk: Desk) -> None:
        assert desk.open_area("docs", "cylist").act == Go("/p/CYLIST/docs")

    def test_home_needs_no_project(self) -> None:
        nowhere = Desk(projects=list(PROJECTS))

        assert nowhere.open_area("home").act == Go("/")

    def test_asks_which_project_when_none_is_open(self) -> None:
        nowhere = Desk(projects=list(PROJECTS))

        answer = nowhere.open_area("board")

        assert answer.act is None
        assert "Cylist" in answer.line and "Atlas" in answer.line

    def test_one_project_is_the_project(self) -> None:
        alone = Desk(projects=[Project("ATL", "Atlas")])

        assert alone.open_area("board").act == Go("/p/ATL/board")

    def test_an_unknown_project_is_refused(self, desk: Desk) -> None:
        answer = desk.open_area("board", "Zebra")

        assert answer.act is None
        assert answer.line.startswith("NOT DONE:")

    def test_there_is_no_vault(self, desk: Desk) -> None:
        assert desk.open_area("vault").act is None
        assert "vault" not in core.AREA_IDS

    def test_search_quotes_the_query(self, desk: Desk) -> None:
        assert desk.search_board("voice mic").act == Go("/p/ATL/board?q=voice%20mic")


class TestGoals:
    @pytest.mark.parametrize(
        ("said", "path"),
        [
            ("CYLIST-G14", "/p/CYLIST/goals/CYLIST-G14"),
            ("cylist g 14", "/p/CYLIST/goals/CYLIST-G14"),
            ("G3", "/p/ATL/goals/ATL-G3"),
            ("3", "/p/ATL/goals/ATL-G3"),
        ],
    )
    def test_opens_a_goal(self, desk: Desk, said: str, path: str) -> None:
        assert desk.open_goal(said).act == Go(path)


class TestWhere:
    def test_follows_the_page(self, desk: Desk) -> None:
        desk.page_changed("/p/CYLIST/docs")

        assert "Cylist (CYLIST)" in desk.where()

    def test_ignores_an_address_that_is_not_a_path(self, desk: Desk) -> None:
        desk.page_changed("https://elsewhere.example/p/X/board")

        assert desk.path == "/p/ATL/board"

    def test_reports_a_failure_until_the_page_moves(self, desk: Desk) -> None:
        desk.command_failed("open_card: no such card")
        assert "failed" in desk.where()

        desk.page_changed("/p/ATL/goals")
        assert "failed" not in desk.where()


class TestInit:
    def test_reads_projects_and_skips_what_is_malformed(self) -> None:
        init = {"projects": [{"key": "atl", "name": "Atlas"}, {"name": "no key"}, "junk"]}

        assert core.projects_from_init(init) == [Project("ATL", "Atlas")]

    def test_prompt_names_the_projects_and_not_the_vault(self, desk: Desk) -> None:
        prompt = desk.prompt()

        assert "Atlas (key ATL)" in prompt
        assert "- vault" not in prompt


def test_spells_short_keys_and_leaves_long_ones() -> None:
    assert core.spell("ATL-41-2") == "A T L 41 2"
    assert core.spell("CYLIST-G14") == "CYLIST G 14"

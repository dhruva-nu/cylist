"""Board voice putting team agents on a card, and approving what they hand over."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from app.db import Database
from app.models.person import Person
from tests.test_voice_board import OnBoard
from tests.test_voice_board_writes import flat, presses
from tests.test_voice_changes import Asked, with_four_columns
from tests.voice_model import Call

THIS = {"card": "CYL-4"}
START = Call("run_workflow", {**THIS, "workflow": "design"})
APPROVE = Call("approve_handover", THIS)
READ = Call("read_agent_work", THIS)


class Team(Asked):
    """The board, with UX, Dev and QA on it and a workflow that stops after UX."""

    agents: dict[str, str]

    async def fill(self) -> None:
        self.agents = {}
        for name in ("UX", "Dev", "QA"):
            made = await self.board.post(
                "/projects/CYL/agents", {"name": name, "instructions": f"You are {name}."}
            )
            self.agents[name] = made["id"]
        await self.workflow("Design first")

    async def workflow(self, name: str) -> None:
        steps = [{"agent_id": id_, "approve": who == "UX"} for who, id_ in self.agents.items()]
        await self.board.post("/projects/CYL/agent-workflows", {"name": name, "steps": steps})

    async def plays(self, handover: str) -> dict[str, Any]:
        """A runner takes the next run and ends it. What it was given."""
        offer = {"harnesses": ["claude"]}
        answer = await self.board.client.post("/projects/CYL/agent-runs/claim", json=offer)
        claimed: dict[str, Any] = answer.json()["claimed"]
        ended = await self.board.client.post(
            f"/agent-runs/{claimed['run']['id']}/finish",
            json={"state": "done", "handover": handover},
        )
        assert ended.status_code == 200, ended.text
        return claimed

    async def runs(self) -> list[tuple[str, str]]:
        """Oldest first."""
        listed = await self.board.client.get("/tasks/CYL-4/agent-runs")
        return [(run["agent_name"], run["state"]) for run in reversed(listed.json()["items"])]

    async def flow(self) -> dict[str, Any]:
        listed = await self.board.client.get("/tasks/CYL-4/agent-flows")
        return dict(listed.json()["items"][0])


@pytest.fixture
async def team(database: Database, signed_in: AsyncClient, owner: Person) -> Team:
    made = Team(database, await with_four_columns(signed_in, owner), owner.id)
    await made.fill()
    return made


@pytest.fixture
def worker(database: Database) -> OnBoard:
    return OnBoard(database)


class TestStarting:
    async def test_a_workflow_is_read_back_and_starts_on_a_yes(
        self, team: Team, worker: OnBoard
    ) -> None:
        async with worker.on(team.who) as voice:
            assert await flat(voice, "Run the design workflow", [START]) == (
                "Start the workflow “Design first” on “Pager wiring”, C Y L 4? The agents are "
                "UX, then Dev, then QA. It waits for approval after UX. Shall I?"
            )
            assert await team.runs() == []
            assert await flat(voice, "Yes") == (
                "The workflow has started. UX is queued on “Pager wiring”, C Y L 4, and begins "
                "when your runner picks it up."
            )
        assert await team.runs() == [("UX", "queued")]
        assert (await team.flow())["requested_by"] == str(team.who)

    async def test_the_only_workflow_need_not_be_named(self, team: Team, worker: OnBoard) -> None:
        unnamed = Call("run_workflow", THIS)
        async with worker.on(team.who) as voice:
            assert "“Design first”" in await flat(voice, "Run the workflow", [unnamed])
            await team.workflow("Quick fix")
            assert await flat(voice, "Run the workflow", [unnamed]) == (
                "Which workflow do you mean? There is “Design first”, “Quick fix”."
            )
        assert await team.runs() == []

    async def test_one_agent_by_itself(self, team: Team, worker: OnBoard) -> None:
        async with worker.on(team.who) as voice:
            said = await flat(voice, "Run QA", [Call("run_agent", {**THIS, "agent": "qa"})])
            assert said == "Put the QA agent on “Pager wiring”, C Y L 4?"
            await presses(voice, team)
        assert await team.runs() == [("QA", "queued")]

    async def test_an_agent_there_is_not_is_asked_about(self, team: Team, worker: OnBoard) -> None:
        async with worker.on(team.who) as voice:
            said = await flat(voice, "Run it", [Call("run_agent", {**THIS, "agent": "Legal"})])
            assert said == "Which agent do you mean? There is “Dev”, “QA”, “UX”."
            assert voice.told("propose") == []

    async def test_a_card_with_an_agent_is_refused(self, team: Team, worker: OnBoard) -> None:
        await team.board.post("/tasks/CYL-4/agent-runs", {"agent_id": team.agents["QA"]})
        async with worker.on(team.who) as voice:
            assert "already has an agent" in await flat(voice, "Run it", [START])
            assert voice.told("propose") == []

    async def test_a_workflow_changed_since_is_read_back_again(
        self, team: Team, worker: OnBoard
    ) -> None:
        listed = await team.board.client.get("/projects/CYL/agent-workflows")
        [workflow] = listed.json()["items"]
        async with worker.on(team.who) as voice:
            await flat(voice, "Run it", [START])
            changed = await team.board.client.patch(
                f"/agent-workflows/{workflow['id']}",
                json={"steps": [{"agent_id": team.agents["Dev"]}]},
            )
            assert changed.status_code == 200, changed.text
            said = await flat(voice, "Yes")
        assert said.startswith("That has changed since.")
        assert "The agents are Dev. Shall I?" in said
        assert await team.runs() == []


class TestApproving:
    @pytest.fixture(autouse=True)
    async def _ux_is_done(self, team: Team) -> None:
        listed = await team.board.client.get("/projects/CYL/agent-workflows")
        [workflow] = listed.json()["items"]
        await team.board.post("/tasks/CYL-4/agent-flows", {"workflow_id": workflow["id"]})
        await team.plays("A search box above the board.")

    async def test_sends_the_card_on_with_the_note_after_a_yes(
        self, team: Team, worker: OnBoard
    ) -> None:
        noted = Call("approve_handover", {**THIS, "note": "Keep it small."})
        async with worker.on(team.who) as voice:
            assert await flat(voice, "Approve it", [noted]) == (
                "Approve what UX handed over on “Pager wiring”, C Y L 4? Dev goes next. "
                "With the note: “Keep it small.” Shall I?"
            )
            [asked] = voice.told("propose")
            assert asked["confirm_label"] == "Approve"
            shown = {field["label"]: field["to"] for field in asked["fields"]}
            assert shown["Handover"] == "A search box above the board."
            assert (await team.flow())["state"] == "waiting"

            said = await flat(voice, "Approve it")
            assert said == "Approved. Dev is next on “Pager wiring”, C Y L 4."
        assert await team.runs() == [("UX", "done"), ("Dev", "queued")]
        assert (await team.plays("Built."))["run"]["note"] == "Keep it small."

    async def test_a_no_leaves_it_waiting(self, team: Team, worker: OnBoard) -> None:
        async with worker.on(team.who) as voice:
            await flat(voice, "Approve it", [APPROVE])
            await flat(voice, "No")
        assert (await team.flow())["state"] == "waiting"

    async def test_a_step_done_again_meanwhile_is_not_approved_unheard(
        self, team: Team, worker: OnBoard
    ) -> None:
        async with worker.on(team.who) as voice:
            await flat(voice, "Approve it", [APPROVE])
            flow = await team.flow()
            await team.board.post(f"/agent-flows/{flow['id']}/resume", {"again": True})
            await team.plays("Something else entirely.")
            assert (await flat(voice, "Yes")).startswith("That has changed since.")
            shown = {f["label"]: f["to"] for f in voice.told("propose")[-1]["fields"]}
            assert shown["Handover"] == "Something else entirely."
        assert (await team.flow())["state"] == "waiting"

    async def test_approved_on_the_card_meanwhile_is_not_approved_twice(
        self, team: Team, worker: OnBoard
    ) -> None:
        async with worker.on(team.who) as voice:
            await flat(voice, "Approve it", [APPROVE])
            await team.board.post(f"/agent-flows/{(await team.flow())['id']}/resume", {})
            assert "waits for approval" in await flat(voice, "Yes")
        assert await team.runs() == [("UX", "done"), ("Dev", "queued")]

    async def test_what_was_handed_over_can_be_asked(self, team: Team, worker: OnBoard) -> None:
        async with worker.on(team.who) as voice:
            await voice.ask("What did UX say?", [READ], ["A search box."])
            [answer] = worker.model.results
        assert "is waiting for a person to approve what UX handed over. Dev is next." in answer
        assert "- UX has finished. It handed over: 'A search box above the board.'" in answer


class TestSideBySide:
    """A workflow is a tree: branches go on at once, and a person may look at any point."""

    async def _sent(self, team: Team, *steps: dict[str, Any]) -> None:
        await team.board.post("/tasks/CYL-4/agent-flows", {"steps": list(steps)})

    async def _reads_only(self, team: Team, *names: str) -> None:
        """Agents that may change files take turns. These may not, so they need not."""
        for name in names:
            changed = await team.board.client.patch(
                f"/agents/{team.agents[name]}", json={"abilities": []}
            )
            assert changed.status_code == 200, changed.text

    def _agent(self, team: Team, name: str) -> dict[str, Any]:
        return {"kind": "agent", "agent_id": team.agents[name]}

    async def test_is_read_back_as_it_goes(self, team: Team, worker: OnBoard) -> None:
        both = {
            "kind": "parallel",
            "branches": [[self._agent(team, "UX")], [self._agent(team, "Dev")]],
        }
        steps = [both, {"kind": "human"}, self._agent(team, "QA")]
        await team.board.post("/projects/CYL/agent-workflows", {"name": "Wide", "steps": steps})
        await self._reads_only(team, "UX", "Dev")
        async with worker.on(team.who) as voice:
            start = Call("run_workflow", {**THIS, "workflow": "wide"})
            assert await flat(voice, "Run the wide one", [start]) == (
                "Start the workflow “Wide” on “Pager wiring”, C Y L 4? The agents are UX "
                "alongside Dev, then QA. It waits for approval after UX and Dev. Shall I?"
            )
            assert await flat(voice, "Yes") == (
                "The workflow has started. UX and Dev are queued on “Pager wiring”, C Y L 4, "
                "and begin when your runner picks it up."
            )
            await team.plays("Drawn.")
            await team.plays("Built.")
            assert "Approve what UX and Dev handed over" in await flat(
                voice, "Approve it", [APPROVE]
            )
            shown = {f["label"]: f["to"] for f in voice.told("propose")[-1]["fields"]}
            assert shown["Handover"] == "UX: Drawn.\n\nDev: Built."
            assert shown["Next"] == "QA"

    async def test_a_branch_that_waits_while_another_works(
        self, team: Team, worker: OnBoard
    ) -> None:
        await self._reads_only(team, "UX", "Dev")
        looked_at = [self._agent(team, "UX"), {"kind": "human"}]
        await self._sent(
            team,
            {"kind": "parallel", "branches": [looked_at, [self._agent(team, "Dev")]]},
            self._agent(team, "QA"),
        )
        await team.plays("Drawn.")
        async with worker.on(team.who) as voice:
            await voice.ask("How is it going?", [READ], ["Well."])
            assert (
                "has Dev at work now. It is waiting for a person to approve what UX handed over"
                in worker.model.results[-1]
            )
            assert await flat(voice, "Approve it", [APPROVE]) == (
                "Approve what UX handed over on “Pager wiring”, C Y L 4? "
                "It goes on when the agents at work are done. Shall I?"
            )
            assert await flat(voice, "Yes") == "Approved on “Pager wiring”, C Y L 4."
        await team.plays("Built.")
        assert (await team.runs())[-1] == ("QA", "queued")

    async def test_two_that_wait_are_seen_to_on_the_card(self, team: Team, worker: OnBoard) -> None:
        check = {"kind": "human"}
        await self._reads_only(team, "UX", "Dev")
        await self._sent(
            team,
            {
                "kind": "parallel",
                "branches": [[self._agent(team, "UX"), check], [self._agent(team, "Dev"), check]],
            },
        )
        await team.plays("Drawn.")
        await team.plays("Built.")
        async with worker.on(team.who) as voice:
            assert "More than one step" in await flat(voice, "Approve it", [APPROVE])
            assert voice.told("propose") == []

    async def test_a_check_at_either_end(self, team: Team, worker: OnBoard) -> None:
        check = {"kind": "human"}
        await self._sent(team, check, self._agent(team, "UX"), check)
        async with worker.on(team.who) as voice:
            assert await flat(voice, "Approve it", [APPROVE]) == (
                "Approve the start on “Pager wiring”, C Y L 4? UX goes next. Shall I?"
            )
            assert "UX is next" in await flat(voice, "Yes")
            await team.plays("Drawn.")
            assert "The workflow is finished. Shall I?" in await flat(
                voice, "Approve it", [APPROVE]
            )
            await flat(voice, "Yes")
        assert (await team.flow())["state"] == "done"


async def test_nothing_to_approve_or_tell(team: Team, worker: OnBoard) -> None:
    async with worker.on(team.who) as voice:
        assert await flat(voice, "Approve it", [APPROVE]) == (
            "Nothing on “Pager wiring”, C Y L 4, waits for approval."
        )
        assert voice.told("propose") == []
        await voice.ask("What did UX say?", [READ], ["Nothing yet."])
        assert "No team agent has been put on it." in worker.model.results[-1]

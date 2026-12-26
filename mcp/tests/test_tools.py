"""The tool layer, exercised through ``MCPServer.call_tool``."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest
from mcp.server.mcpserver import MCPServer

from cylist_mcp.client import ApiClient
from cylist_mcp.server import INSTRUCTIONS_SEEN, build_server, local_timezone
from tests import fake_api
from tests.conftest import call

EXPECTED_TOOLS = {
    "list_projects",
    "get_project",
    "list_tasks",
    "get_task",
    "ask_human",
    "read_task_history",
    "create_task",
    "create_subtask",
    "update_task",
    "finish_subtask",
    "add_checklist_item",
    "set_checklist_item",
    "move_task",
    "set_task_status",
    "list_goals",
    "get_goal",
    "create_goal",
    "set_task_goal",
    "set_goal_status",
    "add_comment",
    "list_people",
    "list_files",
    "add_link",
    "list_agents",
    "set_task_agent",
    "list_skills",
    "read_skill",
    "download_skill",
    "list_docs",
    "read_doc",
    "ask_docs",
    "place_doc",
    "write_doc",
    "list_vault",
    "read_activity",
    "day_report",
}


# --- What is on offer ------------------------------------------------------


async def test_every_documented_tool_is_registered(server: MCPServer) -> None:
    names = {tool.name for tool in await server.list_tools()}
    assert names >= EXPECTED_TOOLS


async def test_reveal_secret_is_absent_without_the_scope(server: MCPServer) -> None:
    """A tool that would always 403 is worse than no tool at all."""
    names = {tool.name for tool in await server.list_tools()}
    assert "reveal_secret" not in names


async def test_reveal_secret_appears_with_the_scope(
    make_server: Callable[..., MCPServer],
) -> None:
    scoped = make_server(scopes=("read", "write", "vault:read", "vault:reveal"))
    names = {tool.name for tool in await scoped.list_tools()}
    assert "reveal_secret" in names


async def test_vault_read_alone_is_not_enough(make_server: Callable[..., MCPServer]) -> None:
    """vault:read sees structure; only vault:reveal decrypts."""
    scoped = make_server(scopes=("read", "write", "vault:read"))
    names = {tool.name for tool in await scoped.list_tools()}
    assert "list_vault" in names
    assert "reveal_secret" not in names


async def test_vault_writes_are_absent_without_vault_read(server: MCPServer) -> None:
    """The API wants ``vault:read`` beside ``write`` to put anything in the vault."""
    names = {tool.name for tool in await server.list_tools()}
    assert not names & {"add_secret", "update_secret"}


async def test_vault_writes_appear_with_write_and_vault_read(
    make_server: Callable[..., MCPServer],
) -> None:
    scoped = make_server(scopes=("read", "write", "vault:read"))
    names = {tool.name for tool in await scoped.list_tools()}
    assert {"add_secret", "update_secret"} <= names

    read_only = make_server(scopes=("read", "vault:read"))
    names = {tool.name for tool in await read_only.list_tools()}
    assert not names & {"add_secret", "update_secret"}


async def test_every_tool_has_a_description_and_documented_arguments(
    make_server: Callable[..., MCPServer],
) -> None:
    scoped = make_server(scopes=("read", "write", "vault:read", "vault:reveal"))
    for tool in await scoped.list_tools():
        assert tool.description, f"{tool.name} has no description"
        assert len(tool.description) > 80, f"{tool.name}'s description is too thin to act on"
        properties = tool.input_schema.get("properties", {})
        for argument, schema in properties.items():
            assert schema.get("description"), f"{tool.name}.{argument} is undocumented"


# --- Reading ---------------------------------------------------------------


async def test_list_projects_returns_structured_content(server: MCPServer) -> None:
    result = await call(server, "list_projects")
    assert not result.is_error
    assert result.data["projects"][0]["key"] == "ATL"


async def test_get_project_includes_the_columns(server: MCPServer) -> None:
    """So a model can name a column in move_task without a second guess."""
    result = await call(server, "get_project", project="ATL")
    assert not result.is_error
    assert result.data["project"]["task_count"] == 1
    assert [column["name"] for column in result.data["columns"]] == ["Backlog", "In progress"]


async def test_list_tasks_filters_by_status(server: MCPServer) -> None:
    result = await call(server, "list_tasks", project="ATL", status="blocked")
    assert not result.is_error
    assert result.data["tasks"] == []


async def test_list_tasks_rejects_a_status_that_is_not_one(server: MCPServer) -> None:
    result = await call(server, "list_tasks", project="ATL", status="stuck")
    assert result.is_error
    assert "'active', 'hold', 'blocked'" in result.text


async def test_get_task_returns_the_task(server: MCPServer) -> None:
    result = await call(server, "get_task", task="ATL-2")
    assert not result.is_error
    assert result.data["task"]["reference"] == "ATL-2"


async def test_list_people_scoped_to_a_project(server: MCPServer) -> None:
    result = await call(server, "list_people", project="ATL", kind="client")
    assert not result.is_error
    assert {person["name"] for person in result.data["people"]} == {"Lena W", "Leo Wren"}


async def test_list_files_without_a_path_gives_the_top_level(server: MCPServer) -> None:
    result = await call(server, "list_files", project="ATL")
    assert not result.is_error
    assert result.data["folders"][0]["name"] == "Contracts"


async def test_list_files_walks_a_path(server: MCPServer) -> None:
    result = await call(server, "list_files", project="ATL", path="Contracts/2026")
    assert not result.is_error
    assert result.data["items"][0]["name"] == "Signed MSA"


async def test_read_task_history_says_what_changed_and_who_changed_it(
    server: MCPServer,
) -> None:
    result = await call(server, "read_task_history", task="ATL-2")

    assert not result.is_error
    entry = result.data["history"]["entries"][0]
    assert entry["summary"] == "Moved from To do to In progress."
    assert entry["actor_label"] == "board-tidy agent"
    assert entry["channel"] == "api"
    assert entry["changes"][0]["from"] == "To do"
    assert result.data["history"]["pages"] == 1


async def test_read_activity_passes_the_project_key_straight_through(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    """No key-to-id round trip: the feed accepts a key directly."""
    result = await call(server, "read_activity", project="ATL", limit=5)
    assert not result.is_error
    query = recorder.sent("GET", "/activity").url.params
    assert query["project"] == "ATL"
    assert query["limit"] == "5"
    assert recorder.count("GET", "/projects/ATL") == 0


async def test_day_report_asks_for_the_day_in_a_named_zone(
    server: MCPServer, recorder: fake_api.Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TZ", "Asia/Kolkata")

    result = await call(server, "day_report", project="ATL", date="2026-02-03")

    assert not result.is_error
    query = recorder.sent("GET", "/projects/ATL/reports/day").url.params
    assert query["date"] == "2026-02-03"
    assert query["timezone"] == "Asia/Kolkata"
    assert result.data["report"]["finished"] == ["ATL-2"]


async def test_day_report_prefers_the_zone_it_was_given(
    server: MCPServer, recorder: fake_api.Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The machine's zone is a default, not a rule: an agent may be asked for
    the day as somebody else lived it."""
    monkeypatch.setenv("TZ", "Asia/Kolkata")

    result = await call(server, "day_report", project="ATL", timezone="Europe/Berlin")

    assert not result.is_error
    assert recorder.sent("GET", "/projects/ATL/reports/day").url.params["timezone"] == (
        "Europe/Berlin"
    )


async def test_day_report_carries_the_note_the_server_wrote(server: MCPServer) -> None:
    """The wording is the server's, so every client tells the same story."""
    result = await call(server, "day_report", project="ATL")

    assert result.data["report"]["markdown"].startswith("# Atlas migration")


async def test_the_local_zone_comes_from_tz_when_it_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A leading colon is legal in TZ and is not part of the name."""
    monkeypatch.setenv("TZ", ":Europe/Berlin")

    assert local_timezone() == "Europe/Berlin"


def test_the_local_zone_is_read_off_etc_localtime_without_tz(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`tzname()` would say "IST", which no zone database can be looked up by."""
    monkeypatch.delenv("TZ", raising=False)

    zone = local_timezone()

    # Whatever this machine is set to, it is either a nameable zone or nothing
    # at all — never an abbreviation, and never a path.
    assert zone is None or ("/" in zone or zone.isalpha())


# --- Writing ---------------------------------------------------------------


async def test_create_task_resolves_the_assignee(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server,
        "create_task",
        project="ATL",
        title="Draft the cutover plan",
        description="A written plan with dates.",
        task_type="chore",
        due_date="2026-04-01",
        assignee="Aditi K",
    )
    assert not result.is_error
    body = recorder.body("POST", "/tasks")
    assert body["assignee_id"] == fake_api.ADITI_ID
    assert body["type"] == "chore"


async def test_create_task_without_an_assignee_leaves_it_to_the_server(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    """CYLIST-47. The card goes to whoever the token belongs to.

    Said by leaving the field out rather than by resolving a name: the tool
    does not know who it is, and the server does.
    """
    result = await call(
        server,
        "create_task",
        project="ATL",
        title="Draft the cutover plan",
        description="A written plan with dates.",
        task_type="chore",
    )
    assert not result.is_error
    assert "assignee_id" not in recorder.body("POST", "/tasks")


async def test_create_subtask_without_an_assignee_leaves_it_to_the_server(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server,
        "create_subtask",
        task="ATL-2",
        title="Drain the old queue",
        description="Nothing left in it.",
        task_type="chore",
    )
    assert not result.is_error
    assert "assignee_id" not in recorder.body("POST", "/tasks/ATL-2/subtasks")


async def test_create_task_omits_a_due_date_it_was_not_given(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    """CYLIST-17. An absent date is left out of the body rather than sent as
    null: the card is simply undated, which is what the caller said."""
    result = await call(
        server,
        "create_task",
        project="ATL",
        title="Draft the cutover plan",
        description="A written plan with dates.",
        task_type="chore",
        assignee="Aditi K",
    )
    assert not result.is_error
    assert "due_date" not in recorder.body("POST", "/tasks")


async def test_create_subtask_omits_a_due_date_it_was_not_given(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server,
        "create_subtask",
        task="ATL-2",
        title="Drain the old queue",
        description="Nothing is left in it before the cutover.",
        task_type="chore",
        assignee="Aditi K",
    )
    assert not result.is_error
    assert "due_date" not in recorder.body("POST", "/tasks/ATL-2/subtasks")


async def test_update_task_sends_only_the_fields_passed(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "update_task", task="ATL-2", description="The real spec.")
    assert not result.is_error
    assert recorder.body("PATCH", "/tasks/ATL-2") == {"description": "The real spec."}


async def test_update_task_resolves_the_assignee_and_type(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "update_task", task="ATL-2", assignee="Aditi K", task_type="bug")
    assert not result.is_error
    assert recorder.body("PATCH", "/tasks/ATL-2") == {
        "assignee_id": fake_api.ADITI_ID,
        "type": "bug",
    }


async def test_update_task_clears_a_due_date_with_null(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "update_task", task="ATL-2", clear_due_date=True)
    assert not result.is_error
    assert recorder.body("PATCH", "/tasks/ATL-2") == {"due_date": None}


async def test_update_task_rejects_a_non_member_assignee(server: MCPServer) -> None:
    result = await call(server, "update_task", task="ATL-2", assignee="Nobody Here")
    assert result.is_error


async def test_update_task_rejects_an_invented_type(server: MCPServer) -> None:
    result = await call(server, "update_task", task="ATL-2", task_type="epic")
    assert result.is_error


async def test_update_task_with_nothing_to_change_is_refused(server: MCPServer) -> None:
    result = await call(server, "update_task", task="ATL-2")
    assert result.is_error


async def test_update_task_works_on_a_subtask(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "update_task", task="ATL-2-1", title="Drain the queue")
    assert not result.is_error
    assert recorder.body("PATCH", "/tasks/ATL-2-1") == {"title": "Drain the queue"}


async def test_create_task_rejects_an_invented_type(server: MCPServer) -> None:
    result = await call(
        server,
        "create_task",
        project="ATL",
        title="x",
        description="y",
        task_type="epic",
        due_date="2026-04-01",
        assignee="Aditi K",
    )
    assert result.is_error
    assert "'feature', 'bug', 'chore'" in result.text


# --- Sub-tasks -------------------------------------------------------------


async def test_create_subtask_posts_under_the_parent(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server,
        "create_subtask",
        task="ATL-2",
        title="Drain the old queue",
        description="Nothing is left in it before the cutover.",
        task_type="chore",
        due_date="2026-03-20",
        assignee="Aditi K",
    )
    assert not result.is_error
    assert result.data["task"]["reference"] == "ATL-2-1"
    assert recorder.body("POST", "/tasks/ATL-2/subtasks")["assignee_id"] == fake_api.ADITI_ID


async def test_create_subtask_resolves_the_assignee_against_the_right_project(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    """The parent's key comes off the front of its reference, not the back.

    'ATL-2-1' rsplit on a dash would ask for the members of a project called
    'ATL-2', which does not exist.
    """
    result = await call(
        server,
        "create_subtask",
        task="ATL-2",
        title="Drain the old queue",
        description="Nothing is left in it before the cutover.",
        task_type="chore",
        due_date="2026-03-20",
        assignee="Aditi K",
    )
    assert not result.is_error
    assert recorder.sent("GET", "/projects/ATL/members")


async def test_a_subtask_is_addressed_by_its_own_reference(server: MCPServer) -> None:
    result = await call(server, "get_task", task="ATL-2-1")
    assert not result.is_error
    assert result.data["task"]["parent_reference"] == "ATL-2"
    # Not on the board, which is the one thing that tells it from a card.
    assert result.data["task"]["column_id"] is None


async def test_finish_subtask_ticks_it_off(server: MCPServer, recorder: fake_api.Recorder) -> None:
    result = await call(server, "finish_subtask", task="ATL-2-1")
    assert not result.is_error
    assert result.data["task"]["finished_at"] is not None
    assert recorder.body("POST", "/tasks/ATL-2-1/finish") == {"finished": True}


async def test_finish_subtask_reopens_one(server: MCPServer, recorder: fake_api.Recorder) -> None:
    result = await call(server, "finish_subtask", task="ATL-2-1", finished=False)
    assert not result.is_error
    assert result.data["task"]["finished_at"] is None
    assert recorder.body("POST", "/tasks/ATL-2-1/finish") == {"finished": False}


async def test_add_checklist_item_posts_the_title(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "add_checklist_item", task="ATL-2", title="Tell support")
    assert not result.is_error
    assert result.data["item"]["state"] == "open"
    assert recorder.body("POST", "/tasks/ATL-2/checklist") == {"title": "Tell support"}


async def test_set_checklist_item_ticks_it(server: MCPServer, recorder: fake_api.Recorder) -> None:
    result = await call(server, "set_checklist_item", item=fake_api.CHECKLIST_ITEM_ID, state="done")
    assert not result.is_error
    assert result.data["item"]["state"] == "done"
    assert recorder.body("PATCH", f"/checklist/{fake_api.CHECKLIST_ITEM_ID}") == {"state": "done"}


async def test_set_checklist_item_rejects_a_state_that_is_not_one(server: MCPServer) -> None:
    result = await call(
        server, "set_checklist_item", item=fake_api.CHECKLIST_ITEM_ID, state="ticked"
    )
    assert result.is_error
    assert "'open', 'done', 'cancelled'" in result.text


async def test_set_checklist_item_needs_something_to_change(server: MCPServer) -> None:
    result = await call(server, "set_checklist_item", item=fake_api.CHECKLIST_ITEM_ID)
    assert result.is_error
    assert "Nothing to change" in result.text


async def test_cancelled_is_a_status_a_task_can_take(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server,
        "set_task_status",
        task="ATL-2",
        status="cancelled",
        reason="The vendor withdrew the endpoint.",
    )
    assert not result.is_error
    assert recorder.body("POST", "/status")["status"] == "cancelled"


async def test_cancelling_without_a_reason_is_refused_locally(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "set_task_status", task="ATL-2", status="cancelled")
    assert result.is_error
    assert recorder.count("POST", "/status") == 0


async def test_move_task_accepts_a_column_name(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "move_task", task="ATL-2", column="Backlog", position=0)
    assert not result.is_error
    assert recorder.body("POST", "/move") == {"column_id": fake_api.BACKLOG_ID, "position": 0}


async def test_move_task_names_the_columns_that_exist(server: MCPServer) -> None:
    result = await call(server, "move_task", task="ATL-2", column="Shipped")
    assert result.is_error
    assert "No column called 'Shipped'" in result.text
    assert "Backlog, In progress" in result.text


async def test_set_task_status_requires_a_reason_locally(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    """The model is told what to do, without spending a round trip on a 422."""
    result = await call(server, "set_task_status", task="ATL-2", status="blocked")
    assert result.is_error
    assert "A reason is required" in result.text
    assert result.data["error"]["details"]["field"] == "reason"
    assert not any(path.endswith("/status") for path in recorder.paths())


async def test_set_task_status_sends_the_reason_and_tags(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server,
        "set_task_status",
        task="ATL-2",
        status="blocked",
        reason="waiting for the finance sign-off",
        waiting_on=["Lena W"],
    )
    assert not result.is_error
    assert recorder.body("POST", "/status") == {
        "status": "blocked",
        "waiting_on": [fake_api.LENA_ID],
        "reason": "waiting for the finance sign-off",
    }


async def test_add_comment_posts_as_the_agent_by_default(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "add_comment", task="ATL-2", body="Chased finance again.")
    assert not result.is_error
    assert recorder.body("POST", "/comments") == {"body": "Chased finance again."}


async def test_add_link_resolves_the_folder_path(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server,
        "add_link",
        project="ATL",
        folder="Contracts/2026",
        name="Signed MSA",
        url="https://example.invalid/msa",
        source="sharepoint",
    )
    assert not result.is_error
    assert recorder.body("POST", "/links")["source"] == "sharepoint"


async def test_add_link_rejects_upload_as_a_source(server: MCPServer) -> None:
    """'upload' means bytes we hold; a link never has those."""
    result = await call(
        server,
        "add_link",
        project="ATL",
        folder="Contracts/2026",
        name="x",
        url="https://example.invalid/x",
        source="upload",
    )
    assert result.is_error
    assert "source must be one of" in result.text


# --- Name resolution -------------------------------------------------------


async def test_an_ambiguous_name_is_refused_with_the_candidates(server: MCPServer) -> None:
    result = await call(
        server, "set_task_status", task="ATL-2", status="hold", reason="x", waiting_on=["Le"]
    )
    assert result.is_error
    assert "matches more than one person" in result.text
    assert "Lena W" in result.text
    assert "Leo Wren" in result.text


async def test_an_unknown_name_lists_what_exists(server: MCPServer) -> None:
    result = await call(
        server, "set_task_status", task="ATL-2", status="hold", reason="x", waiting_on=["Nobody"]
    )
    assert result.is_error
    assert "No person called 'Nobody'" in result.text
    assert "Aditi K" in result.text


# --- The vault -------------------------------------------------------------


async def test_list_vault_never_carries_a_value(server: MCPServer) -> None:
    result = await call(server, "list_vault", project="ATL", tree="Logins")
    assert not result.is_error
    assert fake_api.STRIPE_SECRET not in result.text
    assert "billing@example.com" in result.text


async def test_reveal_secret_returns_the_value_when_scoped(
    make_server: Callable[..., MCPServer],
) -> None:
    scoped = make_server(scopes=("read", "vault:read", "vault:reveal"))
    result = await call(scoped, "reveal_secret", project="ATL", path="Logins/Billing/Stripe")
    assert not result.is_error
    assert result.data["secret"]["value"] == fake_api.STRIPE_SECRET


async def test_reveal_secret_refuses_a_branch(make_server: Callable[..., MCPServer]) -> None:
    scoped = make_server(scopes=("read", "vault:reveal"))
    result = await call(scoped, "reveal_secret", project="ATL", path="Logins/Billing")
    assert result.is_error
    assert "is a branch" in result.text


VAULT_WRITER = ("read", "write", "vault:read")


async def test_add_secret_files_it_under_an_existing_branch(
    make_server: Callable[..., MCPServer], recorder: fake_api.Recorder
) -> None:
    scoped = make_server(scopes=VAULT_WRITER)
    result = await call(
        scoped,
        "add_secret",
        project="ATL",
        path="Logins/Billing/Paddle",
        value="pdl_do_not_log_me",
        username="ops@example.com",
    )
    assert not result.is_error, result.text
    assert recorder.count("POST", "/vault/nodes") == 1
    assert recorder.body("POST", "/vault/nodes") == {
        "tree_id": fake_api.TREE_ID,
        "parent_id": fake_api.BILLING_ID,
        "name": "Paddle",
        "kind": "secret",
        "secret": {"value": "pdl_do_not_log_me", "notes": "", "username": "ops@example.com"},
    }
    assert result.data["path"] == "Logins/Billing/Paddle"
    assert result.data["created_branches"] == []
    assert "pdl_do_not_log_me" not in result.text


async def test_add_secret_makes_the_branches_it_is_missing(
    make_server: Callable[..., MCPServer], recorder: fake_api.Recorder
) -> None:
    scoped = make_server(scopes=VAULT_WRITER)
    result = await call(
        scoped, "add_secret", project="ATL", path="Logins/Staging/Admin", value="hunter2"
    )
    assert not result.is_error, result.text
    posted = [
        json.loads(request.content)
        for request in recorder.requests
        if request.method == "POST" and request.url.path.endswith("/vault/nodes")
    ]
    assert [(body["name"], body["kind"]) for body in posted] == [
        ("Staging", "branch"),
        ("Admin", "secret"),
    ]
    assert posted[0]["parent_id"] is None
    # The secret goes under the branch just made, by the id the API gave it
    # (the fake numbers a new node by the length of its name).
    assert posted[1]["parent_id"] == f"0192f3c4-0007-7000-8000-{len('Staging'):012d}"
    assert result.data["created_branches"] == ["Logins/Staging"]


async def test_add_secret_does_not_take_a_near_miss_for_a_branch(
    make_server: Callable[..., MCPServer], recorder: fake_api.Recorder
) -> None:
    """'Bill' is not 'Billing': a write that guessed would file it in the wrong place."""
    scoped = make_server(scopes=VAULT_WRITER)
    result = await call(scoped, "add_secret", project="ATL", path="Logins/Bill/Paddle", value="x")
    assert not result.is_error, result.text
    assert result.data["created_branches"] == ["Logins/Bill"]


async def test_add_secret_refuses_a_path_that_is_taken(
    make_server: Callable[..., MCPServer], recorder: fake_api.Recorder
) -> None:
    scoped = make_server(scopes=VAULT_WRITER)
    result = await call(
        scoped, "add_secret", project="ATL", path="logins/billing/stripe", value="sk_new"
    )
    assert result.is_error
    assert "'Logins/Billing/Stripe' already exists" in result.text
    assert "update_secret" in result.text
    assert recorder.count("POST", "/vault/nodes") == 0


async def test_add_secret_refuses_to_file_under_a_secret(
    make_server: Callable[..., MCPServer], recorder: fake_api.Recorder
) -> None:
    scoped = make_server(scopes=VAULT_WRITER)
    result = await call(
        scoped, "add_secret", project="ATL", path="Logins/Billing/Stripe/Webhook", value="whsec"
    )
    assert result.is_error
    assert "is a secret, so nothing can be filed under it" in result.text
    assert recorder.count("POST", "/vault/nodes") == 0


async def test_add_secret_does_not_make_a_tree(
    make_server: Callable[..., MCPServer], recorder: fake_api.Recorder
) -> None:
    scoped = make_server(scopes=VAULT_WRITER)
    result = await call(scoped, "add_secret", project="ATL", path="Keys/Stripe", value="sk")
    assert result.is_error
    assert "No vault tree called 'Keys'" in result.text
    assert "Logins" in result.text
    assert recorder.count("POST", "/vault/nodes") == 0


async def test_add_secret_checks_sensitivity_before_writing_anything(
    make_server: Callable[..., MCPServer], recorder: fake_api.Recorder
) -> None:
    scoped = make_server(scopes=VAULT_WRITER)
    result = await call(
        scoped,
        "add_secret",
        project="ATL",
        path="Logins/Staging/Admin",
        value="x",
        sensitivity="secret",
    )
    assert result.is_error
    assert "'restricted'" in result.text
    assert recorder.count("POST", "/vault/nodes") == 0


async def test_update_secret_sends_only_what_changes(
    make_server: Callable[..., MCPServer], recorder: fake_api.Recorder
) -> None:
    scoped = make_server(scopes=VAULT_WRITER)
    result = await call(
        scoped,
        "update_secret",
        project="ATL",
        path="Logins/Billing/Stripe",
        value="sk_rotated_do_not_log_me",
        notes="Rotated after the staging test.",
    )
    assert not result.is_error, result.text
    assert recorder.body("PATCH", f"/vault/nodes/{fake_api.STRIPE_ID}") == {
        "secret": {"value": "sk_rotated_do_not_log_me", "notes": "Rotated after the staging test."}
    }
    assert result.data["changed"] == ["notes", "value"]
    assert "sk_rotated_do_not_log_me" not in result.text


async def test_update_secret_needs_something_to_change(
    make_server: Callable[..., MCPServer], recorder: fake_api.Recorder
) -> None:
    scoped = make_server(scopes=VAULT_WRITER)
    result = await call(scoped, "update_secret", project="ATL", path="Logins/Billing/Stripe")
    assert result.is_error
    assert "Nothing to change" in result.text
    assert recorder.count("PATCH", f"/vault/nodes/{fake_api.STRIPE_ID}") == 0


async def test_update_secret_refuses_a_branch(make_server: Callable[..., MCPServer]) -> None:
    scoped = make_server(scopes=VAULT_WRITER)
    result = await call(
        scoped, "update_secret", project="ATL", path="Logins/Billing", notes="Card payments"
    )
    assert result.is_error
    assert "'Logins/Billing' is a branch" in result.text


async def test_update_secret_matches_the_whole_name(
    make_server: Callable[..., MCPServer], recorder: fake_api.Recorder
) -> None:
    scoped = make_server(scopes=VAULT_WRITER)
    result = await call(
        scoped, "update_secret", project="ATL", path="Logins/Billing/Str", value="sk"
    )
    assert result.is_error
    assert "Nothing called 'Str' in Logins/Billing" in result.text
    assert "Stripe" in result.text
    assert recorder.count("PATCH", f"/vault/nodes/{fake_api.STRIPE_ID}") == 0


# --- Failures --------------------------------------------------------------


async def test_an_api_error_becomes_a_readable_result_not_an_exception(
    make_server: Callable[..., MCPServer],
) -> None:
    server = make_server(
        overrides={
            ("GET", "/projects/ATL/summary"): httpx.Response(
                404,
                json={
                    "error": {
                        "code": "not_found",
                        "message": "No project matches 'ATL'.",
                        "details": {},
                    }
                },
            )
        }
    )
    result = await call(server, "get_project", project="ATL")
    assert result.is_error
    assert result.text == "No project matches 'ATL'."
    assert result.data["error"]["status"] == 404


async def test_a_403_says_the_token_needs_reissuing(
    make_server: Callable[..., MCPServer],
) -> None:
    """Retrying a scope failure is wasted turns; the model should be told."""
    server = make_server(
        scopes=("read", "write", "vault:reveal"),
        overrides={
            ("POST", f"/vault/nodes/{fake_api.STRIPE_ID}/reveal"): httpx.Response(
                403,
                json={
                    "error": {
                        "code": "forbidden",
                        "message": "This token does not hold `vault:reveal`.",
                        "details": {},
                    }
                },
            )
        },
    )
    result = await call(server, "reveal_secret", project="ATL", path="Logins/Billing/Stripe")
    assert result.is_error
    assert "reissued rather than retried" in result.text


async def test_an_unreachable_server_is_a_result_too() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = ApiClient(
        "http://cylist.test", "cyl_test_token", transport=httpx.MockTransport(refuse)
    )
    try:
        server = build_server(client, frozenset({"read"}))
        result = await call(server, "list_projects")
        assert result.is_error
        assert "Cannot reach the Cylist API" in result.text
    finally:
        await client.aclose()


async def test_calling_a_tool_that_is_not_registered_raises(server: MCPServer) -> None:
    """The SDK's own guard: an absent tool is not a silent no-op."""
    with pytest.raises(Exception, match="reveal_secret"):
        await server.call_tool("reveal_secret", {"project": "ATL", "path": "Logins/x"})


async def test_a_name_error_quotes_the_project_key_not_a_uuid(server: MCPServer) -> None:
    """A UUID in an error tells the model nothing it can act on."""
    result = await call(server, "move_task", task="ATL-2", column="Shipped")
    assert result.is_error
    assert "ATL's board" in result.text
    assert fake_api.PROJECT_ID not in result.text


# --- Goals -----------------------------------------------------------------


async def test_list_goals_returns_their_progress(server: MCPServer) -> None:
    result = await call(server, "list_goals", project="ATL")
    assert not result.is_error
    goal = result.data["goals"][0]
    assert goal["reference"] == "ATL-G1"
    assert goal["progress"]["done"] == 1


async def test_list_goals_can_ask_for_the_open_ones(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "list_goals", project="ATL", open_only=True)
    assert not result.is_error
    assert recorder.sent("GET", "/goals").url.params["open_only"] == "true"


async def test_get_goal_takes_the_name_off_the_screen(server: MCPServer) -> None:
    """The point of resolving names: a model reads "Ledger cutover" and can
    use it without first finding a reference."""
    result = await call(server, "get_goal", project="ATL", goal="Ledger cutover")
    assert not result.is_error
    assert result.data["goal"]["reference"] == "ATL-G1"
    assert result.data["goal"]["tasks"][0]["reference"] == "ATL-2"


async def test_get_goal_takes_a_reference_too(server: MCPServer) -> None:
    result = await call(server, "get_goal", project="ATL", goal="ATL-G1")
    assert not result.is_error
    assert result.data["goal"]["name"] == "Ledger cutover"


async def test_an_unknown_goal_names_the_ones_that_exist(server: MCPServer) -> None:
    result = await call(server, "get_goal", project="ATL", goal="Nothing like it")
    assert result.is_error
    assert "Ledger cutover" in result.text


async def test_create_goal_resolves_the_owner_by_name(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "create_goal", project="ATL", name="Search revamp", owner="Aditi")
    assert not result.is_error
    body = recorder.body("POST", "/goals")
    assert body["owner_id"] == fake_api.ADITI_ID
    # Nothing invented: no colour, no date, no description sent unasked.
    assert set(body) == {"name", "owner_id"}


async def test_set_task_goal_sends_the_goals_id(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "set_task_goal", task="ATL-2", goal="Ledger cutover")
    assert not result.is_error
    assert recorder.body("PATCH", "/tasks/ATL-2") == {"goal_id": fake_api.GOAL_ID}
    assert result.data["task"]["goal_reference"] == "ATL-G1"


async def test_set_task_goal_with_no_goal_takes_the_card_off(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "set_task_goal", task="ATL-2")
    assert not result.is_error
    assert recorder.body("PATCH", "/tasks/ATL-2") == {"goal_id": None}
    assert result.data["task"]["goal_id"] is None


async def test_list_agents_gives_each_ones_prompt_and_actions(server: MCPServer) -> None:
    result = await call(server, "list_agents", project="ATL")
    assert result.data["agents"] == [fake_api.AGENT]


async def test_set_task_agent_finds_the_agent_by_name(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "set_task_agent", task="ATL-2", agent="reviewer")
    assert not result.is_error
    assert recorder.body("PATCH", "/tasks/ATL-2") == {"agent_id": fake_api.AGENT["id"]}


async def test_set_task_agent_with_no_agent_takes_the_card_off(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "set_task_agent", task="ATL-2")
    assert not result.is_error
    assert recorder.body("PATCH", "/tasks/ATL-2") == {"agent_id": None}


async def test_an_unknown_agent_names_the_ones_that_exist(server: MCPServer) -> None:
    result = await call(server, "set_task_agent", task="ATL-2", agent="Nobody")
    assert result.is_error
    assert "Reviewer" in result.text


async def test_set_goal_status_rejects_a_word_that_is_not_a_status(server: MCPServer) -> None:
    result = await call(server, "set_goal_status", project="ATL", goal="ATL-G1", status="done")
    assert result.is_error
    assert "'open', 'achieved'" in result.text


async def test_set_goal_status_sends_the_status(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "set_goal_status", project="ATL", goal="ATL-G1", status="achieved")
    assert not result.is_error
    assert recorder.body("PATCH", "/goals/ATL-G1") == {"status": "achieved"}


async def test_create_task_can_name_the_goal_it_is_written_under(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server,
        "create_task",
        project="ATL",
        title="Backfill the index",
        description="So search has something to search.",
        task_type="chore",
        assignee="Aditi",
        goal="Ledger cutover",
    )
    assert not result.is_error
    assert recorder.body("POST", "/tasks")["goal_id"] == fake_api.GOAL_ID


# --- Skills ----------------------------------------------------------------


async def test_read_skill_returns_a_markdown_skills_text(server: MCPServer) -> None:
    result = await call(server, "read_skill", project="ATL", name="board-tidy.md")
    assert not result.is_error
    assert result.data["content"] == fake_api.TIDY_TEXT


async def test_read_skill_reads_a_zip_as_its_skill_md(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    """The zip's bytes are no use to a model; the instructions inside it are."""
    result = await call(server, "read_skill", project="ATL", name="release-kit.zip")
    assert not result.is_error
    assert result.data["content"].endswith("Run ./cut.sh\n")
    assert result.data["files"] == ["SKILL.md", "cut.sh"]
    assert recorder.count("GET", f"/skills/{fake_api.KIT_ID}/download") == 0


async def test_download_skill_gives_the_folder_and_how_to_install_it(server: MCPServer) -> None:
    result = await call(server, "download_skill", project="ATL", name="release-kit.zip")
    assert not result.is_error
    assert result.data["folder"] == "release-kit"
    assert [one["path"] for one in result.data["files"]] == ["SKILL.md", "cut.sh"]
    assert result.data["install"] == {
        "command": "cylist skills pull ATL release-kit.zip",
        "directory": ".claude/skills/release-kit/",
    }


async def test_download_skill_names_the_skills_there_are(server: MCPServer) -> None:
    result = await call(server, "download_skill", project="ATL", name="release")
    assert result.is_error
    assert "board-tidy.md, release-kit.zip" in result.text


# --- Docs --------------------------------------------------------------------


async def test_the_instructions_say_to_ask_the_docs_first_and_teach_them_what_they_miss(
    server: MCPServer,
) -> None:
    """The ask has to be in what every client is sent, not only in a README —
    and inside the part of it a client actually shows. Claude Code cuts the
    instructions off at 2048 characters; the scratchpad's paragraph once
    started at 2047, which is why agents only kept it when reminded."""
    seen = " ".join((server.instructions or "")[:INSTRUCTIONS_SEEN].split())
    assert "Whenever you would open the repo to answer a question" in seen
    assert "`ask_docs` it first" in seen
    assert "`ok` hands you the one section that answers it" in seen
    assert "Find the answer in the code, then straight away" in seen
    assert "`place_doc` what you found" in seen
    assert "make the edits it plans with `write_doc`" in seen
    assert "Topics are made by people, never agents" in seen
    tools = {tool.name: tool.description or "" for tool in await server.list_tools()}
    assert "read_scratchpad" not in tools and "note_learned" not in tools
    assert "before you open the code" in tools["ask_docs"]
    assert "Nothing is written" in tools["place_doc"]
    assert "ask_docs" in tools["get_task"]
    assert "not at the end of the session" in tools["write_doc"]


async def test_get_task_is_the_card_alone(server: MCPServer, recorder: fake_api.Recorder) -> None:
    result = await call(server, "get_task", task="ATL-2")

    assert not result.is_error
    assert list(result.data) == ["task"]
    assert not any("/docs" in path for path in recorder.paths())


async def test_ask_docs_sends_the_question(server: MCPServer, recorder: fake_api.Recorder) -> None:
    result = await call(
        server, "ask_docs", project="ATL", question="How much of the instructions is shown?"
    )

    assert not result.is_error, result.text
    assert result.data["status"] == "ok"
    assert result.data["found"]["path"] == "Engineering / MCP / learned.md"
    assert recorder.body("POST", "/projects/ATL/docs/ask") == {
        "question": "How much of the instructions is shown?"
    }


async def test_place_doc_sends_each_fact_and_leaves_out_what_was_not_given(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server,
        "place_doc",
        project="ATL",
        title="Instructions cutoff",
        facts=["Claude Code shows 2048 characters.", "The rest is dropped silently."],
        entities=["INSTRUCTIONS_SEEN"],
    )

    assert not result.is_error, result.text
    assert result.data["edits"][0]["doc_shape"] == "bullets"
    assert recorder.body("POST", "/projects/ATL/docs/place") == {
        "title": "Instructions cutoff",
        "facts": [
            {"text": "Claude Code shows 2048 characters."},
            {"text": "The rest is dropped silently."},
        ],
        "entities": ["INSTRUCTIONS_SEEN"],
    }


async def test_list_docs_returns_the_tree(server: MCPServer) -> None:
    result = await call(server, "list_docs", project="ATL")

    assert not result.is_error
    assert [part["label"] for part in result.data["docs"]["sections"]] == [
        "Product",
        "Engineering",
    ]


async def test_read_doc_by_path(server: MCPServer, recorder: fake_api.Recorder) -> None:
    result = await call(server, "read_doc", doc="Engineering / MCP / learned.md", project="ATL")

    assert not result.is_error
    assert result.data["doc"]["topic_name"] == "MCP"
    assert result.data["truncated"] is False
    assert recorder.count("GET", f"/docs/{fake_api.LEARNED_ID}") == 1


async def test_read_doc_by_a_title_two_topics_share_is_ambiguous(server: MCPServer) -> None:
    result = await call(server, "read_doc", doc="learned.md", project="ATL")

    assert result.is_error
    assert "Engineering / MCP / learned.md" in result.text
    assert "Product / Goals / learned.md" in result.text


async def test_read_doc_by_path_needs_the_project(server: MCPServer) -> None:
    result = await call(server, "read_doc", doc="MCP / learned.md")

    assert result.is_error
    assert "name the project" in result.text


async def test_write_doc_names_the_topic_by_its_section_and_name(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server,
        "write_doc",
        project="ATL",
        title="learned.md",
        body="- A fact.",
        topic="Engineering / MCP",
        append=True,
    )

    assert not result.is_error, result.text
    assert recorder.body("POST", "/projects/ATL/docs") == {
        "title": "learned.md",
        "body": "- A fact.",
        "append": True,
        "topic_id": fake_api.MCP_TOPIC_ID,
    }


async def test_write_doc_without_a_topic_leaves_it_to_the_server(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "write_doc", project="ATL", title="Retries", body="Three days.")

    assert not result.is_error
    assert result.data["filed_by"] == "only_topic"
    assert "topic_id" not in recorder.body("POST", "/projects/ATL/docs")


async def test_write_doc_refuses_a_topic_that_is_not_there(server: MCPServer) -> None:
    """Agents cannot make topics, and are told so rather than left to try."""
    result = await call(server, "write_doc", project="ATL", title="T", body="B", topic="Deployment")

    assert result.is_error
    assert "Topics are made by people, not agents" in result.text
    assert "Engineering / MCP" in result.text


async def test_a_missing_topic_lists_the_topics_in_the_message(
    make_server: Callable[..., MCPServer],
) -> None:
    server = make_server(
        overrides={
            ("POST", "/projects/ATL/docs"): httpx.Response(
                422,
                json={
                    "error": {
                        "code": "topic_unclear",
                        "message": "Name the topic to file this under — `place` says "
                        "which. The project's topics are attached.",
                        "details": {
                            "topics": [
                                {"id": "t1", "section": "Engineering", "name": "MCP"},
                                {"id": "t2", "section": "Product", "name": "Goals"},
                            ]
                        },
                    }
                },
            )
        }
    )

    result = await call(server, "write_doc", project="ATL", title="Retries", body="…")

    assert result.is_error
    assert "Topics: Engineering / MCP; Product / Goals." in result.text
    assert result.data["error"]["code"] == "topic_unclear"


async def test_write_doc_appends_to_a_named_doc_through_the_server(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server,
        "write_doc",
        project="ATL",
        doc=fake_api.LEARNED_ID,
        body="- Another fact.",
        append=True,
    )

    assert not result.is_error, result.text
    assert recorder.body("POST", f"/projects/{fake_api.PROJECT_ID}/docs") == {
        "title": "learned.md",
        "topic_id": fake_api.MCP_TOPIC_ID,
        "body": "- Another fact.",
        "append": True,
    }


async def test_write_doc_replaces_a_named_docs_body(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server, "write_doc", project="ATL", doc="MCP / learned.md", body="- Rewritten."
    )

    assert not result.is_error, result.text
    assert recorder.body("PATCH", f"/docs/{fake_api.LEARNED_ID}") == {"body": "- Rewritten."}


async def test_write_doc_needs_a_title_or_a_doc(server: MCPServer) -> None:
    result = await call(server, "write_doc", project="ATL", body="Orphan.")

    assert result.is_error
    assert "Give the doc a title" in result.text


async def test_create_task_takes_several_pull_requests(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    """CYLIST-63. An agent that opened a backend pull request and a frontend
    one names both on the card rather than choosing between them.

    CYLIST-76: and says how far each got. A state left off is `raised`, which
    is what an agent that has just opened one wants said."""
    result = await call(
        server,
        "create_task",
        project="ATL",
        title="Stripe webhook idempotency",
        description="Dedupe on event id.",
        task_type="bug",
        pr_refs=[
            {"url": "#212", "state": "merged"},
            {"url": "https://github.com/acme/atlas/pull/219"},
        ],
    )
    assert not result.is_error
    assert recorder.body("POST", "/tasks")["pr_refs"] == [
        {"url": "#212", "state": "merged"},
        {"url": "https://github.com/acme/atlas/pull/219", "state": "raised"},
    ]


async def test_create_task_refuses_a_pull_request_state_that_is_not_one_of_the_three(
    server: MCPServer,
) -> None:
    """The three states are declared on the tool rather than checked inside it,
    so the SDK refuses a fourth before the call is made and the model is told
    which three it may use — see the `PullRequest` model."""
    with pytest.raises(Exception, match="'raised', 'approved' or 'merged'"):
        await call(
            server,
            "create_task",
            project="ATL",
            title="Stripe webhook idempotency",
            description="Dedupe on event id.",
            task_type="bug",
            pr_refs=[{"url": "#212", "state": "draft"}],
        )


async def test_create_task_without_pull_requests_says_nothing_about_them(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    """Omitted rather than sent empty: the card has none, which is not the
    same request as "take the ones it has off"."""
    result = await call(
        server,
        "create_task",
        project="ATL",
        title="Stripe webhook idempotency",
        description="Dedupe on event id.",
        task_type="bug",
    )
    assert not result.is_error
    assert "pr_refs" not in recorder.body("POST", "/tasks")


async def test_create_subtask_takes_several_pull_requests(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    """A sub-task is work with a reference of its own, so it has its own pull
    requests too."""
    result = await call(
        server,
        "create_subtask",
        task="ATL-2",
        title="Dedupe store",
        description="Event ids, with a TTL.",
        task_type="chore",
        pr_refs=[{"url": "#44", "state": "approved"}, {"url": "#48"}],
    )
    assert not result.is_error
    assert recorder.body("POST", "/tasks/ATL-2/subtasks")["pr_refs"] == [
        {"url": "#44", "state": "approved"},
        {"url": "#48", "state": "raised"},
    ]


# --- Paged lists -----------------------------------------------------------
#
# Every list the server serves comes a page at a time (CYLIST-130). A tool
# either reads all of what it needs, or hands the model the cursor to go on.


async def test_list_tasks_gives_each_column_its_cursor(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "list_tasks", project="ATL", limit=5)
    assert not result.is_error
    assert [task["reference"] for task in result.data["tasks"]] == ["ATL-2"]
    # A summary: the description is get_task's to give.
    assert "description" not in result.data["tasks"][0]
    assert {column["name"]: column["next"] for column in result.data["columns"]} == {
        "Backlog": None,
        "In progress": None,
    }
    assert recorder.sent("GET", "/projects/ATL/tasks").url.params["limit"] == "5"


async def test_list_tasks_continues_one_column_from_its_cursor(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server, "list_tasks", project="ATL", column="In progress", after=fake_api.TASK_ID
    )
    assert not result.is_error
    sent = recorder.sent("GET", f"/columns/{fake_api.DOING_ID}/tasks")
    assert sent.url.params["after"] == fake_api.TASK_ID
    assert result.data["tasks"] == []
    assert [column["name"] for column in result.data["columns"]] == ["In progress"]


async def test_list_tasks_refuses_a_cursor_without_its_column(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(server, "list_tasks", project="ATL", after=fake_api.TASK_ID)
    assert result.is_error
    assert "'column'" in result.text
    assert recorder.paths() == []


async def test_get_task_reads_further_back_in_the_timeline(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    newest = fake_api.TIMELINE[0]["id"]
    result = await call(server, "get_task", task="ATL-2", comments_after=newest)
    assert not result.is_error
    assert recorder.sent("GET", "/tasks/ATL-2/comments").url.params["after"] == newest
    assert [entry["body"] for entry in result.data["comments"]] == ["Note 2.", "Note 1."]
    assert result.data["total"] == 3


async def test_get_goal_reads_more_cards_from_a_cursor(
    server: MCPServer, recorder: fake_api.Recorder
) -> None:
    result = await call(
        server, "get_goal", project="ATL", goal="ATL-G1", cards_after=fake_api.TASK_ID
    )
    assert not result.is_error
    sent = recorder.sent("GET", "/goals/ATL-G1/tasks")
    assert sent.url.params["after"] == fake_api.TASK_ID
    assert result.data == {"tasks": [], "next": None}


async def test_read_activity_hands_back_the_cursor_and_takes_it(
    make_server: Callable[..., MCPServer], recorder: fake_api.Recorder
) -> None:
    older = httpx.Response(200, json={"items": fake_api.ACTIVITY, "next": "cursor-1"})
    server = make_server(overrides={("GET", "/activity"): older})
    result = await call(server, "read_activity", after="cursor-0")
    assert not result.is_error
    assert result.data["next"] == "cursor-1"
    assert recorder.sent("GET", "/activity").url.params["after"] == "cursor-0"


async def test_a_lookup_reads_every_page(
    server: MCPServer, recorder: fake_api.Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A directory read a page at a time still lists the person on the last page."""
    from cylist_mcp import client

    monkeypatch.setattr(client, "PAGE_LIMIT", 1)
    result = await call(server, "list_people")
    assert not result.is_error
    assert [person["name"] for person in result.data["people"]] == ["Aditi K", "Lena W", "Leo Wren"]
    assert recorder.count("GET", "/people") == 3


async def test_an_unknown_argument_is_an_error_not_ignored(server: MCPServer) -> None:
    with pytest.raises(Exception, match="bogus"):
        await server.call_tool("list_tasks", {"project": "ATL", "bogus": "x"})

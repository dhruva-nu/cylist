"""What the migrations do to data that is already in the database.

Every other test builds its schema straight from the ORM metadata, which proves
nothing about the SQL that gets an *existing* database to that shape. These run
the real revisions against a scratch database, with rows in it, so a back-fill
is tested on the thing it was written for rather than on an empty table.

The scratch database sits beside the test one on the same server, because
``alembic_version`` and the migrations themselves would otherwise fight with
the fixtures that truncate and recreate the test schema.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from sqlalchemy import Enum, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from alembic import command
from app.auth.passwords import verify_password_sync
from app.config import get_settings
from app.models import Base
from tests.conftest import _on_maintenance_db, per_worker

BACKEND_ROOT = Path(__file__).resolve().parent.parent
SCRATCH_DATABASE = per_worker("cylist_migration_data")

BEFORE_ROOTS = "0005"
WITH_ROOTS = "0006"

PROJECTS = [
    ("ATL", "Atlas Billing Migration"),
    ("HRM", "Hermes Notifications"),
    ("ORB", "Orbit Internal Portal"),
]


@pytest.fixture
async def scratch(database_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[URL]:
    """An empty database on the test server, dropped when the test ends."""
    base = make_url(database_url)
    await _on_maintenance_db(
        base,
        [
            f'DROP DATABASE IF EXISTS "{SCRATCH_DATABASE}"',
            f'CREATE DATABASE "{SCRATCH_DATABASE}"',
        ],
    )

    url = base.set(database=SCRATCH_DATABASE)
    # env.py reads the URL from the settings, whose cache is process-wide, so
    # pointing Alembic anywhere means pointing that.
    monkeypatch.setenv("CYLIST_DATABASE_URL", url.render_as_string(hide_password=False))
    get_settings.cache_clear()
    try:
        yield url
    finally:
        get_settings.cache_clear()
        await _on_maintenance_db(base, [f'DROP DATABASE IF EXISTS "{SCRATCH_DATABASE}"'])


def _alembic_config() -> Config:
    """Alembic pointed at this repository.

    The URL is deliberately left out: ``env.py`` overwrites it from the
    settings anyway, and an embedded server's socket path arrives full of
    percent signs that ConfigParser reads as interpolation.
    """
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    return config


def _run_alembic(step: Callable[[Config, str], None]) -> Callable[[str], Awaitable[None]]:
    """Wrap an Alembic command so a test can await it.

    In a thread because ``env.py`` calls :func:`asyncio.run`, which refuses to
    start a second loop inside the one pytest-asyncio already has running.
    """
    config = _alembic_config()

    async def run(revision: str) -> None:
        target = make_url(os.environ["CYLIST_DATABASE_URL"]).database
        assert target == SCRATCH_DATABASE, f"refusing to migrate {target}"
        await asyncio.to_thread(step, config, revision)

    return run


@pytest.fixture
def migrate(scratch: URL) -> Callable[[str], Awaitable[None]]:
    """Move the scratch database forward to a revision."""
    return _run_alembic(command.upgrade)


@pytest.fixture
def rewind(scratch: URL) -> Callable[[str], Awaitable[None]]:
    """Move the scratch database back to a revision."""
    return _run_alembic(command.downgrade)


@pytest.fixture
async def connection(scratch: URL) -> AsyncIterator[AsyncConnection]:
    """A connection to the scratch database that commits what it writes."""
    engine = create_async_engine(scratch, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as open_connection:
            yield open_connection
    finally:
        await engine.dispose()


async def seed_pre_0006(connection: AsyncConnection) -> dict[str, Any]:
    """Fill the database with the shape revision 0005 allowed.

    Three projects with different problems in them: one with a nested tree and
    files, one whose top-level folder is named exactly like the project — which
    is what the old unique index would have collided with — and one with no
    folders at all.
    """
    for key, name in PROJECTS:
        await connection.execute(
            text(
                "INSERT INTO project (id, key, name, description, colour, task_counter)"
                " VALUES (gen_random_uuid(), :key, :name, '', '#1D7D46', 0)"
            ),
            {"key": key, "name": name},
        )

    async def add_folder(project_key: str, name: str, parent: str | None = None) -> str:
        row = await connection.execute(
            text(
                "INSERT INTO folder (id, project_id, parent_id, name)"
                " SELECT gen_random_uuid(), project.id, :parent, :name"
                " FROM project WHERE project.key = :key"
                " RETURNING id"
            ),
            {"key": project_key, "name": name, "parent": parent},
        )
        return str(row.scalar_one())

    architecture = await add_folder("ATL", "Architecture")
    finance = await add_folder("ATL", "Finance inputs")
    year = await add_folder("ATL", "2025", finance)
    # A top-level folder wearing the project's own name. Before 0006 that was
    # legal; the root the back-fill inserts wants the same name.
    namesake = await add_folder("HRM", "Hermes Notifications")

    digest = "a" * 64
    await connection.execute(
        text(
            "INSERT INTO blob (id, sha256, size, mime, path)"
            " VALUES (gen_random_uuid(), :sha, 42, 'application/pdf', :path)"
        ),
        {"sha": digest, "path": f"ab/cd/{digest}"},
    )
    await connection.execute(
        text(
            "INSERT INTO file_item (id, folder_id, kind, name, blob_id, source, size, mime)"
            " SELECT gen_random_uuid(), :folder, 'file', 'brief.pdf', blob.id, 'upload', 42,"
            " 'application/pdf' FROM blob WHERE blob.sha256 = :sha"
        ),
        {"folder": architecture, "sha": digest},
    )
    await connection.execute(
        text(
            "INSERT INTO file_item (id, folder_id, kind, name, url, source)"
            " VALUES (gen_random_uuid(), :folder, 'link', 'Tax portal',"
            " 'https://tax.example/atlas', 'other')"
        ),
        {"folder": year},
    )

    return {
        "architecture": architecture,
        "finance": finance,
        "year": year,
        "namesake": namesake,
    }


async def roots(connection: AsyncConnection) -> dict[str, tuple[str, str]]:
    """Every project's parentless folder, keyed by project key."""
    rows = await connection.execute(
        text(
            "SELECT project.key, folder.id, folder.name FROM folder"
            " JOIN project ON project.id = folder.project_id"
            " WHERE folder.parent_id IS NULL"
        )
    )
    return {key: (str(folder_id), name) for key, folder_id, name in rows}


async def parent_of(connection: AsyncConnection, folder_id: str) -> str | None:
    parent = await connection.scalar(
        text("SELECT parent_id FROM folder WHERE id = :id"), {"id": folder_id}
    )
    return str(parent) if parent is not None else None


class TestBackfillingRootFolders:
    """Revision 0006 against a database that already holds folders and files."""

    async def test_gives_every_project_exactly_one_root(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_ROOTS)
        await seed_pre_0006(connection)

        await migrate(WITH_ROOTS)

        assert sorted(await roots(connection)) == ["ATL", "HRM", "ORB"]

    async def test_names_each_root_after_its_project(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_ROOTS)
        await seed_pre_0006(connection)

        await migrate(WITH_ROOTS)

        found = await roots(connection)
        assert {key: name for key, (_, name) in found.items()} == dict(PROJECTS)

    async def test_gives_a_root_to_a_project_with_no_folders(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_ROOTS)
        await seed_pre_0006(connection)

        await migrate(WITH_ROOTS)

        orbit, _ = (await roots(connection))["ORB"]
        assert (
            await connection.scalar(
                text("SELECT count(*) FROM folder WHERE parent_id = :id"), {"id": orbit}
            )
            == 0
        )

    async def test_reparents_what_used_to_be_top_level(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_ROOTS)
        before = await seed_pre_0006(connection)

        await migrate(WITH_ROOTS)

        atlas, _ = (await roots(connection))["ATL"]
        assert await parent_of(connection, before["architecture"]) == atlas
        assert await parent_of(connection, before["finance"]) == atlas

    async def test_leaves_deeper_folders_where_they_were(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Only the top level moves; the shape below it is already right."""
        await migrate(BEFORE_ROOTS)
        before = await seed_pre_0006(connection)

        await migrate(WITH_ROOTS)

        assert await parent_of(connection, before["year"]) == before["finance"]

    async def test_survives_a_folder_named_after_its_own_project(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """The old unique index would have refused the root; it comes off first."""
        await migrate(BEFORE_ROOTS)
        before = await seed_pre_0006(connection)

        await migrate(WITH_ROOTS)

        hermes, name = (await roots(connection))["HRM"]
        assert name == "Hermes Notifications"
        assert await parent_of(connection, before["namesake"]) == hermes

    async def test_keeps_every_file_where_it_was(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_ROOTS)
        before = await seed_pre_0006(connection)

        await migrate(WITH_ROOTS)

        rows = await connection.execute(text("SELECT name, folder_id FROM file_item"))
        assert {name: str(folder_id) for name, folder_id in rows} == {
            "brief.pdf": before["architecture"],
            "Tax portal": before["year"],
        }

    async def test_the_index_then_refuses_a_second_root(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_ROOTS)
        await seed_pre_0006(connection)
        await migrate(WITH_ROOTS)

        with pytest.raises(IntegrityError):
            await connection.execute(
                text(
                    "INSERT INTO folder (id, project_id, parent_id, name)"
                    " SELECT gen_random_uuid(), id, NULL, 'Impostor'"
                    " FROM project WHERE key = 'ATL'"
                )
            )

    async def test_works_on_a_database_with_no_projects_at_all(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(WITH_ROOTS)

        assert await connection.scalar(text("SELECT count(*) FROM folder")) == 0


class TestUndoingRootFolders:
    async def test_puts_the_tree_back_as_it_was(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_ROOTS)
        before = await seed_pre_0006(connection)
        await migrate(WITH_ROOTS)

        await rewind(BEFORE_ROOTS)

        assert await parent_of(connection, before["architecture"]) is None
        assert await parent_of(connection, before["finance"]) is None
        assert await parent_of(connection, before["year"]) == before["finance"]

    async def test_takes_the_roots_away_again(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_ROOTS)
        await seed_pre_0006(connection)
        await migrate(WITH_ROOTS)

        await rewind(BEFORE_ROOTS)

        names = await connection.scalars(text("SELECT name FROM folder ORDER BY name"))
        assert list(names) == ["2025", "Architecture", "Finance inputs", "Hermes Notifications"]

    async def test_refuses_while_a_file_sits_in_a_root(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        """The older shape cannot hold it, and a cascade would delete it."""
        await migrate(BEFORE_ROOTS)
        await seed_pre_0006(connection)
        await migrate(WITH_ROOTS)
        atlas, _ = (await roots(connection))["ATL"]
        await connection.execute(
            text(
                "INSERT INTO file_item (id, folder_id, kind, name, url, source)"
                " VALUES (gen_random_uuid(), :folder, 'link', 'README', 'https://x.example', "
                "'other')"
            ),
            {"folder": atlas},
        )

        with pytest.raises(RuntimeError, match="sit directly in a project root"):
            await rewind(BEFORE_ROOTS)


DATED = "0011"
OPTIONALLY_DATED = "0012"


async def seed_a_task(connection: AsyncConnection, *, due_date: date | None) -> None:
    """One project, one person, one column, one card on it.

    The smallest database revision 0012 has anything to say about: it changes
    exactly one column on exactly one table, and the only question worth asking
    of it is what happens to a card that has no date when the schema goes back
    to demanding one.
    """
    await connection.execute(
        text(
            "INSERT INTO project (id, key, name, description, colour, task_counter)"
            " VALUES (gen_random_uuid(), 'ATL', 'Atlas Billing Migration', '', '#1D7D46', 1)"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO person (id, name, kind, role, responsibilities, colour)"
            " VALUES (gen_random_uuid(), 'Aditi K', 'team', 'Backend engineer', '', '#1D7D46')"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO board_column (id, project_id, name, description, position)"
            " SELECT gen_random_uuid(), project.id, 'To do', '', 0 FROM project"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO task (id, project_id, number, column_id, position, title,"
            " description, type, due_date, assignee_id, status)"
            " SELECT gen_random_uuid(), project.id, 1, board_column.id, 0,"
            " 'Stripe webhook idempotency', 'Dedupe on event id.', 'bug', :due,"
            " person.id, 'active'"
            " FROM project, board_column, person"
        ),
        {"due": due_date},
    )


async def due_dates(connection: AsyncConnection) -> list[Any]:
    return list((await connection.execute(text("SELECT due_date FROM task"))).scalars())


class TestMakingTheDueDateOptional:
    async def test_leaves_the_dates_already_there(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Nothing is back-filled and nothing is cleared: every date already on
        a card was a date somebody meant."""
        await migrate(DATED)
        await seed_a_task(connection, due_date=date(2026, 9, 1))

        await migrate(OPTIONALLY_DATED)

        assert [str(due) for due in await due_dates(connection)] == ["2026-09-01"]

    async def test_then_accepts_a_card_with_no_date(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(OPTIONALLY_DATED)

        await seed_a_task(connection, due_date=None)

        assert await due_dates(connection) == [None]


class TestUndoingTheOptionalDueDate:
    async def test_puts_a_dated_card_back_untouched(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(OPTIONALLY_DATED)
        await seed_a_task(connection, due_date=date(2026, 9, 1))

        await rewind(DATED)

        assert [str(due) for due in await due_dates(connection)] == ["2026-09-01"]

    async def test_refuses_while_a_card_has_no_date(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        """Any date it invented would show on the board as a deadline nobody
        chose, so it stops and says so instead."""
        await migrate(OPTIONALLY_DATED)
        await seed_a_task(connection, due_date=None)

        with pytest.raises(RuntimeError, match="have no due date"):
            await rewind(DATED)


# --- A reason long enough for connection_lost ------------------------------

NARROW_REASON = "0021"
WIDE_REASON = "0022"


async def seed_an_agent_session(connection: AsyncConnection, *, reason: str) -> None:
    """One card with one finished agent session on it, under a given reason."""
    await seed_a_task(connection, due_date=None)
    await connection.execute(
        text(
            "INSERT INTO agent_session (id, task_id, token_id, actor_label,"
            " client_session_id, client_name, state, reason, started_at,"
            " state_changed_at, last_seen_at, ended_at)"
            " SELECT gen_random_uuid(), task.id, NULL, 'claude code hook',"
            " 'sess-1', 'ATL-1', 'done', :reason, now(), now(), now(), now()"
            " FROM task"
        ),
        {"reason": reason},
    )


async def reasons(connection: AsyncConnection) -> list[Any]:
    return list((await connection.execute(text("SELECT reason FROM agent_session"))).scalars())


class TestWideningTheReason:
    async def test_refuses_connection_lost_before_the_widen(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Why the revision exists at all.

        ``reason`` is a VARCHAR sized to the longest member the schema knew,
        and ``connection_lost`` is two characters past it. Nothing in
        ``alembic check`` compares a column's width, so this is the only place
        the widen is proved.
        """
        await migrate(NARROW_REASON)

        with pytest.raises(DBAPIError, match=r"too long|right truncation"):
            await seed_an_agent_session(connection, reason="connection_lost")

    async def test_accepts_connection_lost_after_it(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(WIDE_REASON)

        await seed_an_agent_session(connection, reason="connection_lost")

        assert await reasons(connection) == ["connection_lost"]

    async def test_leaves_the_reasons_already_written_alone(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(NARROW_REASON)
        await seed_an_agent_session(connection, reason="session_ended")

        await migrate(WIDE_REASON)

        assert await reasons(connection) == ["session_ended"]


class TestUndoingTheWidenedReason:
    async def test_puts_a_lost_connection_back_as_an_ended_session(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        """The session is over either way; only the cause does not fit."""
        await migrate(WIDE_REASON)
        await seed_an_agent_session(connection, reason="connection_lost")

        await rewind(NARROW_REASON)

        assert await reasons(connection) == ["session_ended"]


# --- An admin for every project that predates roles ------------------------

BEFORE_ROLES = "0023"
WITH_ROLES = "0024"


async def seed_a_board_with_members(connection: AsyncConnection) -> None:
    """One project with three people on it, joined in a known order.

    The order is the whole point: the back-fill has to pick *one* of them to
    be the admin, and which one is the only interesting thing it decides.
    ``created_at`` is written by hand rather than left to ``now()``, because
    three rows inserted in one statement share a transaction timestamp and the
    question would then have no answer to test.
    """
    await connection.execute(
        text(
            "INSERT INTO project (id, key, name, description, colour, task_counter)"
            " VALUES (gen_random_uuid(), 'ATL', 'Atlas Billing Migration', '', '#1D7D46', 0)"
        )
    )
    for name, joined, archived in (
        ("Rohan T", datetime(2026, 1, 3, tzinfo=UTC), None),
        ("Aditi K", datetime(2026, 1, 1, tzinfo=UTC), None),
        ("Sanjay F", datetime(2026, 1, 2, tzinfo=UTC), None),
    ):
        await connection.execute(
            text(
                "INSERT INTO person (id, name, kind, role, responsibilities, colour,"
                " archived_at)"
                " VALUES (gen_random_uuid(), :name, 'team', 'Engineer', '', '#1D7D46',"
                " :archived)"
            ),
            {"name": name, "archived": archived},
        )
        await connection.execute(
            text(
                "INSERT INTO project_member (project_id, person_id, created_at, updated_at)"
                " SELECT project.id, person.id, :joined, :joined"
                " FROM project, person WHERE person.name = :name"
            ),
            {"name": name, "joined": joined},
        )


async def admins(connection: AsyncConnection) -> list[Any]:
    """Whoever ended up wearing the admin role, by name."""
    rows = await connection.execute(
        text(
            "SELECT person.name FROM project_member"
            " JOIN project_role ON project_role.id = project_member.role_id"
            " JOIN person ON person.id = project_member.person_id"
            " WHERE project_role.is_admin"
        )
    )
    return list(rows.scalars())


class TestBackFillingAnAdmin:
    async def test_every_project_gets_the_role(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_ROLES)
        await seed_a_board_with_members(connection)

        await migrate(WITH_ROLES)

        names = await connection.execute(text("SELECT name FROM project_role"))
        assert list(names.scalars()) == ["Admin"]

    async def test_the_longest_standing_member_wears_it(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Not the first row inserted — the earliest to have joined."""
        await migrate(BEFORE_ROLES)
        await seed_a_board_with_members(connection)

        await migrate(WITH_ROLES)

        assert await admins(connection) == ["Aditi K"]

    async def test_nobody_else_is_given_a_role(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """A role is something said about somebody. The migration says it once."""
        await migrate(BEFORE_ROLES)
        await seed_a_board_with_members(connection)

        await migrate(WITH_ROLES)

        unworn = await connection.execute(
            text("SELECT count(*) FROM project_member WHERE role_id IS NULL")
        )
        assert unworn.scalar() == 2

    async def test_a_project_with_nobody_on_it_still_gets_the_role(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Unworn until somebody joins, which the service then notices."""
        await migrate(BEFORE_ROLES)
        await connection.execute(
            text(
                "INSERT INTO project (id, key, name, description, colour, task_counter)"
                " VALUES (gen_random_uuid(), 'ORB', 'Orbit Internal Portal', '',"
                " '#3B6FC2', 0)"
            )
        )

        await migrate(WITH_ROLES)

        assert await admins(connection) == []
        roles = await connection.execute(text("SELECT count(*) FROM project_role"))
        assert roles.scalar() == 1

    async def test_the_job_title_moves_to_its_own_word(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """``person.role`` was always the job title; roles are now a real thing."""
        await migrate(BEFORE_ROLES)
        await seed_a_board_with_members(connection)

        await migrate(WITH_ROLES)

        titles = await connection.execute(text("SELECT DISTINCT title FROM person"))
        assert list(titles.scalars()) == ["Engineer"]


class TestUndoingRoles:
    async def test_puts_the_job_title_back_and_drops_the_roles(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_ROLES)
        await seed_a_board_with_members(connection)
        await migrate(WITH_ROLES)

        await rewind(BEFORE_ROLES)

        titles = await connection.execute(text("SELECT DISTINCT role FROM person"))
        assert list(titles.scalars()) == ["Engineer"]
        tables = await connection.execute(text("SELECT to_regclass('project_role') IS NULL"))
        assert tables.scalar() is True


# --- Every board comes through permitting what it already permitted --------

WITH_PERMISSIONS = "0025"

PERMISSION_COUNT = 10
"""How many permissions revision 0025 knows about. Written out rather than
imported for the reason the revision writes them out: this asserts what that
back-fill did, not what today's vocabulary happens to be."""


async def seed_a_board_with_roles(connection: AsyncConnection) -> None:
    """A project with its admin role and two the admin invented."""
    await connection.execute(
        text(
            "INSERT INTO project (id, key, name, description, colour, task_counter)"
            " VALUES (gen_random_uuid(), 'ATL', 'Atlas Billing Migration', '', '#1D7D46', 0)"
        )
    )
    for name, is_admin in (("Admin", True), ("Reviewer", False), ("QA", False)):
        await connection.execute(
            text(
                "INSERT INTO project_role (id, project_id, name, description, colour, is_admin)"
                " SELECT gen_random_uuid(), project.id, :name, '', '#1D7D46', :is_admin"
                " FROM project WHERE project.key = 'ATL'"
            ),
            {"name": name, "is_admin": is_admin},
        )


async def granted_to(connection: AsyncConnection, role: str | None) -> int:
    """How many permissions a role — or the role-less baseline — was given."""
    if role is None:
        rows = await connection.execute(
            text("SELECT count(*) FROM project_permission WHERE role_id IS NULL")
        )
    else:
        rows = await connection.execute(
            text(
                "SELECT count(*) FROM project_permission"
                " JOIN project_role ON project_role.id = project_permission.role_id"
                " WHERE project_role.name = :name"
            ),
            {"name": role},
        )
    return int(rows.scalar() or 0)


class TestBackFillingPermissions:
    async def test_every_role_keeps_being_able_to_do_everything(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Turning the fence on must not fence a board nobody has narrowed."""
        await migrate(WITH_ROLES)
        await seed_a_board_with_roles(connection)

        await migrate(WITH_PERMISSIONS)

        assert await granted_to(connection, "Reviewer") == PERMISSION_COUNT
        assert await granted_to(connection, "QA") == PERMISSION_COUNT

    async def test_and_so_does_everybody_with_no_role(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(WITH_ROLES)
        await seed_a_board_with_roles(connection)

        await migrate(WITH_PERMISSIONS)

        assert await granted_to(connection, None) == PERMISSION_COUNT

    async def test_the_admin_role_is_granted_nothing(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """It holds everything by being the admin role. Rows saying so would be
        rows somebody could delete."""
        await migrate(WITH_ROLES)
        await seed_a_board_with_roles(connection)

        await migrate(WITH_PERMISSIONS)

        assert await granted_to(connection, "Admin") == 0

    async def test_a_grant_cannot_be_written_twice(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(WITH_ROLES)
        await seed_a_board_with_roles(connection)
        await migrate(WITH_PERMISSIONS)

        with pytest.raises(IntegrityError):
            await connection.execute(
                text(
                    "INSERT INTO project_permission (id, project_id, role_id, permission)"
                    " SELECT gen_random_uuid(), project_id, role_id, permission"
                    " FROM project_permission WHERE role_id IS NOT NULL LIMIT 1"
                )
            )

    async def test_nor_can_a_baseline_one_be(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """The half a plain unique constraint would have missed: Postgres counts
        NULL role_ids as distinct from each other."""
        await migrate(WITH_ROLES)
        await seed_a_board_with_roles(connection)
        await migrate(WITH_PERMISSIONS)

        with pytest.raises(IntegrityError):
            await connection.execute(
                text(
                    "INSERT INTO project_permission (id, project_id, role_id, permission)"
                    " SELECT gen_random_uuid(), project_id, NULL, permission"
                    " FROM project_permission WHERE role_id IS NULL LIMIT 1"
                )
            )

    async def test_deleting_the_project_takes_its_grants_with_it(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """The deferred composite key must not make which cascade fires first
        decide whether a project can be deleted."""
        await migrate(WITH_ROLES)
        await seed_a_board_with_roles(connection)
        await migrate(WITH_PERMISSIONS)

        await connection.execute(text("DELETE FROM project WHERE key = 'ATL'"))

        left = await connection.execute(text("SELECT count(*) FROM project_permission"))
        assert left.scalar() == 0


class TestUndoingPermissions:
    async def test_it_drops_every_grant_and_leaves_the_roles(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(WITH_ROLES)
        await seed_a_board_with_roles(connection)
        await migrate(WITH_PERMISSIONS)

        await rewind(WITH_ROLES)

        gone = await connection.execute(text("SELECT to_regclass('project_permission') IS NULL"))
        assert gone.scalar() is True
        roles = await connection.execute(text("SELECT count(*) FROM project_role"))
        assert roles.scalar() == 3


# --- Per-object access, and the split of the goals permission --------------

WITH_PER_OBJECT = "0026"


async def granted_permissions(connection: AsyncConnection, role: str) -> list[Any]:
    rows = await connection.execute(
        text(
            "SELECT permission FROM project_permission"
            " JOIN project_role ON project_role.id = project_permission.role_id"
            " WHERE project_role.name = :name ORDER BY permission"
        ),
        {"name": role},
    )
    return list(rows.scalars())


class TestSplittingTheGoalsPermission:
    async def test_a_role_that_could_change_goals_keeps_all_three(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Until 0026 those *were* the goals permission. Granting only the
        narrow one would take two things away from everybody who had the wide
        one, which is not what splitting a word into three is for."""
        await migrate(WITH_ROLES)
        await seed_a_board_with_roles(connection)
        await migrate(WITH_PERMISSIONS)

        await migrate(WITH_PER_OBJECT)

        assert await granted_permissions(connection, "Reviewer") == [
            "agents",
            "board",
            "comments",
            "files",
            "goal_assign",
            "goal_owner",
            "goals",
            "people",
            "project",
            "tasks",
            "vault",
            "vault_reveal",
        ]

    async def test_a_role_that_could_not_gains_neither(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(WITH_PERMISSIONS)
        await seed_a_board_with_roles(connection)
        await connection.execute(
            text(
                "DELETE FROM project_permission WHERE permission = 'goals' AND role_id IS NOT NULL"
            )
        )

        await migrate(WITH_PER_OBJECT)

        assert "goal_assign" not in await granted_permissions(connection, "Reviewer")

    async def test_the_baseline_is_split_too(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(WITH_ROLES)
        await seed_a_board_with_roles(connection)
        await migrate(WITH_PERMISSIONS)

        await migrate(WITH_PER_OBJECT)

        rows = await connection.execute(
            text(
                "SELECT count(*) FROM project_permission"
                " WHERE role_id IS NULL AND permission IN ('goal_assign', 'goal_owner')"
            )
        )
        assert rows.scalar() == 2


class TestClassifyingWhatIsAlreadyStored:
    async def test_every_upload_comes_through_internal(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """The same people see the same files the day after this runs."""
        await migrate(WITH_PERMISSIONS)
        await seed_a_board_with_roles(connection)
        await connection.execute(
            text(
                "INSERT INTO folder (id, project_id, parent_id, name)"
                " SELECT gen_random_uuid(), id, NULL, 'Atlas' FROM project WHERE key = 'ATL'"
            )
        )
        await connection.execute(
            text(
                "INSERT INTO file_item (id, folder_id, kind, name, url, source)"
                " SELECT gen_random_uuid(), folder.id, 'link', 'Statement of work',"
                " 'https://example.test/sow', 'other' FROM folder"
            )
        )

        await migrate(WITH_PER_OBJECT)

        levels = await connection.execute(text("SELECT DISTINCT sensitivity FROM file_item"))
        assert list(levels.scalars()) == ["internal"]

    async def test_and_nobody_is_given_a_clearance(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """No row means no restriction, so the back-fill is the empty one."""
        await migrate(WITH_PERMISSIONS)
        await seed_a_board_with_roles(connection)

        await migrate(WITH_PER_OBJECT)

        rows = await connection.execute(text("SELECT count(*) FROM role_clearance"))
        assert rows.scalar() == 0

    async def test_nor_a_column_rule(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(WITH_PERMISSIONS)
        await seed_a_board_with_roles(connection)

        await migrate(WITH_PER_OBJECT)

        rows = await connection.execute(text("SELECT count(*) FROM role_column_rule"))
        assert rows.scalar() == 0


class TestUndoingPerObjectAccess:
    async def test_it_folds_the_goal_rights_back_and_drops_the_levels(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(WITH_ROLES)
        await seed_a_board_with_roles(connection)
        await migrate(WITH_PERMISSIONS)
        await migrate(WITH_PER_OBJECT)

        await rewind(WITH_PERMISSIONS)

        assert "goals" in await granted_permissions(connection, "Reviewer")
        assert "goal_assign" not in await granted_permissions(connection, "Reviewer")
        gone = await connection.execute(text("SELECT to_regclass('role_clearance') IS NULL"))
        assert gone.scalar() is True


# --- A name on the board that belongs to a machine -------------------------

BEFORE_THE_AGENT = "0026"
WITH_THE_AGENT = "0027"


async def seed_two_boards(connection: AsyncConnection) -> None:
    """Two projects with one person between them, as 0026 left things."""
    for key, name in (("ATL", "Atlas Billing Migration"), ("HRM", "Hermes Notifications")):
        await connection.execute(
            text(
                "INSERT INTO project (id, key, name, description, colour, task_counter)"
                " VALUES (gen_random_uuid(), :key, :name, '', '#1D7D46', 0)"
            ),
            {"key": key, "name": name},
        )
    await connection.execute(
        text(
            "INSERT INTO person (id, name, kind, title, responsibilities, colour)"
            " VALUES (gen_random_uuid(), 'Aditi K', 'team', 'Engineer', '', '#1D7D46')"
        )
    )


async def agents(connection: AsyncConnection) -> list[Any]:
    """The directory entries flagged as the machine, by name."""
    rows = await connection.execute(text("SELECT name FROM person WHERE is_agent"))
    return list(rows.scalars())


class TestPuttingAnAgentInTheDirectory:
    async def test_the_directory_gains_one_agent(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_THE_AGENT)
        await seed_two_boards(connection)

        await migrate(WITH_THE_AGENT)

        assert await agents(connection) == ["Agent"]

    async def test_it_joins_every_board_there_already_is(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Membership is what makes a name assignable, so it is not enough to
        write the row and leave every board to be told by hand."""
        await migrate(BEFORE_THE_AGENT)
        await seed_two_boards(connection)

        await migrate(WITH_THE_AGENT)

        joined = await connection.execute(
            text(
                "SELECT project.key FROM project_member"
                " JOIN project ON project.id = project_member.project_id"
                " JOIN person ON person.id = project_member.person_id"
                " WHERE person.is_agent ORDER BY project.key"
            )
        )
        assert list(joined.scalars()) == ["ATL", "HRM"]

    async def test_it_wears_no_role_and_cannot_sign_in(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_THE_AGENT)
        await seed_two_boards(connection)

        await migrate(WITH_THE_AGENT)

        row = await connection.execute(
            text(
                "SELECT person.email, person.password_hash, project_member.role_id"
                " FROM person JOIN project_member ON project_member.person_id = person.id"
                " WHERE person.is_agent LIMIT 1"
            )
        )
        assert row.one() == (None, None, None)

    async def test_a_second_agent_is_refused_by_the_index(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """ "There is one agent" is the table's answer, not a convention."""
        await migrate(WITH_THE_AGENT)

        with pytest.raises(IntegrityError):
            await connection.execute(
                text(
                    "INSERT INTO person (id, name, kind, title, responsibilities, colour,"
                    " is_agent)"
                    " VALUES (gen_random_uuid(), 'Agent 2', 'team', '', '', '#1D7D46', true)"
                )
            )


class TestUndoingTheAgent:
    async def test_it_keeps_the_entry_and_drops_the_flag(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        """Deleting it would take every card assigned to it, so it stays — as
        a colleague who never signs in, which is what it was before 0027."""
        await migrate(BEFORE_THE_AGENT)
        await seed_two_boards(connection)
        await migrate(WITH_THE_AGENT)

        await rewind(BEFORE_THE_AGENT)

        names = await connection.execute(text("SELECT name FROM person ORDER BY name"))
        assert list(names.scalars()) == ["Aditi K", "Agent"]
        gone = await connection.execute(
            text(
                "SELECT count(*) FROM information_schema.columns"
                " WHERE table_name = 'person' AND column_name = 'is_agent'"
            )
        )
        assert gone.scalar() == 0


async def columns_of(connection: AsyncConnection, table: str) -> set[str]:
    rows = await connection.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = :table"),
        {"table": table},
    )
    return set(rows.scalars())


async def indexes_of(connection: AsyncConnection, table: str) -> set[str]:
    rows = await connection.execute(
        text("SELECT indexname FROM pg_indexes WHERE tablename = :table"), {"table": table}
    )
    return set(rows.scalars())


# --- A role's rules go with it ---------------------------------------------

BEFORE_THE_CASCADE = "0027"
WITH_THE_CASCADE = "0028"


async def seed_a_narrowed_role(connection: AsyncConnection) -> None:
    """A project whose QA role, and whose baseline, each hold one of everything.

    One grant, one column rule and one clearance apiece: the three tables that
    point at a role, and the role-less rows beside them that no role's
    deletion may touch.
    """
    await connection.execute(
        text(
            "INSERT INTO project (id, key, name, description, colour, task_counter)"
            " VALUES (gen_random_uuid(), 'ATL', 'Atlas Billing Migration', '', '#1D7D46', 0)"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO board_column (id, project_id, name, description, position)"
            " SELECT gen_random_uuid(), project.id, 'Done', '', 0 FROM project"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO project_role (id, project_id, name, description, colour, is_admin)"
            " SELECT gen_random_uuid(), project.id, 'QA', '', '#1D7D46', false FROM project"
        )
    )
    # The role's rows, then the baseline's: the same three with no role.
    for with_role in (True, False):
        for statement in (
            "INSERT INTO project_permission (id, project_id, role_id, permission)"
            " SELECT gen_random_uuid(), project.id,"
            " CASE WHEN :with_role THEN (SELECT id FROM project_role) END, 'tasks' FROM project",
            "INSERT INTO role_column_rule (id, project_id, role_id, column_id, may_enter)"
            " SELECT gen_random_uuid(), project.id,"
            " CASE WHEN :with_role THEN (SELECT id FROM project_role) END, board_column.id,"
            " false FROM project, board_column",
            "INSERT INTO role_clearance (id, project_id, role_id, level)"
            " SELECT gen_random_uuid(), project.id,"
            " CASE WHEN :with_role THEN (SELECT id FROM project_role) END, 'internal'"
            " FROM project",
        ):
            await connection.execute(text(statement), {"with_role": with_role})


async def rules_held(connection: AsyncConnection) -> dict[str, tuple[int, int]]:
    """Per table, how many rows belong to a role and how many to the baseline."""
    held = {}
    for table in ("project_permission", "role_column_rule", "role_clearance"):
        row = await connection.execute(
            text(
                f"SELECT count(role_id), count(*) - count(role_id) FROM {table}"  # noqa: S608
            )
        )
        with_role, baseline = row.one()
        held[table] = (with_role, baseline)
    return held


class TestARolesRulesGoWithIt:
    async def test_every_row_survives_the_upgrade(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_THE_CASCADE)
        await seed_a_narrowed_role(connection)

        await migrate(WITH_THE_CASCADE)

        assert await rules_held(connection) == {
            "project_permission": (1, 1),
            "role_column_rule": (1, 1),
            "role_clearance": (1, 1),
        }

    async def test_deleting_the_role_takes_its_rows_and_leaves_the_baseline(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Before, this was refused at COMMIT by the rule and the clearance —
        the two tables the service had not remembered to empty first."""
        await migrate(BEFORE_THE_CASCADE)
        await seed_a_narrowed_role(connection)
        await migrate(WITH_THE_CASCADE)

        await connection.execute(text("DELETE FROM project_role WHERE name = 'QA'"))

        assert await rules_held(connection) == {
            "project_permission": (0, 1),
            "role_column_rule": (0, 1),
            "role_clearance": (0, 1),
        }

    async def test_the_baseline_is_still_held_to_one_row(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """What the pair of partial indexes was for, now said by one
        constraint with NULLS NOT DISTINCT."""
        await migrate(BEFORE_THE_CASCADE)
        await seed_a_narrowed_role(connection)
        await migrate(WITH_THE_CASCADE)

        with pytest.raises(IntegrityError):
            await connection.execute(
                text(
                    "INSERT INTO role_clearance (id, project_id, role_id, level)"
                    " SELECT gen_random_uuid(), project.id, NULL, 'public' FROM project"
                )
            )

    async def test_the_undo_refuses_the_delete_again(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_THE_CASCADE)
        await seed_a_narrowed_role(connection)
        await migrate(WITH_THE_CASCADE)

        await rewind(BEFORE_THE_CASCADE)

        assert "ix_role_clearance_project_id" in await indexes_of(connection, "role_clearance")
        with pytest.raises(IntegrityError):
            await connection.execute(text("DELETE FROM project_role WHERE name = 'QA'"))


# --- A blob's size lives on the blob ---------------------------------------

BEFORE_ONE_SIZE = "0028"
WITH_ONE_SIZE = "0029"

CONTENT_SIZE = 56


async def seed_shared_bytes(connection: AsyncConnection) -> None:
    """One blob behind two files and a skill, a link, and a blob nobody holds.

    ``cutover.txt`` says it is seven bytes longer than its blob, which nothing
    in the application can write and the upgrade still has to decide about.
    The two files were uploaded a day apart under different types, so "the
    type the first upload declared" has one answer for the downgrade to find.
    """
    await connection.execute(
        text(
            "INSERT INTO project (id, key, name, description, colour, task_counter)"
            " VALUES (gen_random_uuid(), 'ATL', 'Atlas Billing Migration', '', '#1D7D46', 0)"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO folder (id, project_id, parent_id, name)"
            " SELECT gen_random_uuid(), project.id, NULL, project.name FROM project"
        )
    )
    for digest, mime in (("a" * 64, "application/octet-stream"), ("b" * 64, "text/csv")):
        await connection.execute(
            text(
                "INSERT INTO blob (id, sha256, size, mime, path)"
                " VALUES (gen_random_uuid(), :sha, :size, :mime, :path)"
            ),
            {"sha": digest, "size": CONTENT_SIZE, "mime": mime, "path": f"aa/aa/{digest}"},
        )
    for name, size, mime, uploaded in (
        ("cutover.md", CONTENT_SIZE, "text/markdown", datetime(2026, 9, 1, tzinfo=UTC)),
        ("cutover.txt", CONTENT_SIZE + 7, "text/plain", datetime(2026, 9, 2, tzinfo=UTC)),
    ):
        await connection.execute(
            text(
                "INSERT INTO file_item (id, folder_id, kind, name, blob_id, source, size, mime,"
                " created_at, updated_at)"
                " SELECT gen_random_uuid(), folder.id, 'file', :name, blob.id, 'upload', :size,"
                " :mime, :at, :at FROM folder, blob WHERE blob.sha256 = :sha"
            ),
            {"name": name, "size": size, "mime": mime, "at": uploaded, "sha": "a" * 64},
        )
    await connection.execute(
        text(
            "INSERT INTO file_item (id, folder_id, kind, name, url, source)"
            " SELECT gen_random_uuid(), folder.id, 'link', 'Tax portal',"
            " 'https://tax.example/atlas', 'other' FROM folder"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO skill (id, project_id, name, blob_id, size, mime)"
            " SELECT gen_random_uuid(), project.id, 'cutover.md', blob.id, :size,"
            " 'text/markdown' FROM project, blob WHERE blob.sha256 = :sha"
        ),
        {"size": CONTENT_SIZE, "sha": "a" * 64},
    )


async def copied_sizes(connection: AsyncConnection) -> dict[str, int | None]:
    rows = await connection.execute(
        text(
            "SELECT name, size FROM file_item"
            " UNION ALL SELECT 'skill ' || name, size FROM skill ORDER BY 1"
        )
    )
    return dict(rows.tuples().all())


class TestABlobsSizeLivesOnTheBlob:
    async def test_the_copies_and_the_unread_type_go_and_every_row_stays(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_ONE_SIZE)
        await seed_shared_bytes(connection)

        await migrate(WITH_ONE_SIZE)

        assert "size" not in await columns_of(connection, "file_item")
        assert "size" not in await columns_of(connection, "skill")
        assert "mime" not in await columns_of(connection, "blob")
        counts = await connection.execute(
            text(
                "SELECT (SELECT count(*) FROM blob), (SELECT count(*) FROM file_item),"
                " (SELECT count(*) FROM skill)"
            )
        )
        assert counts.one() == (2, 3, 1)

    async def test_each_row_keeps_the_type_it_was_uploaded_with(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """The type is the one thing about shared bytes that is not shared."""
        await migrate(BEFORE_ONE_SIZE)
        await seed_shared_bytes(connection)

        await migrate(WITH_ONE_SIZE)

        rows = await connection.execute(
            text("SELECT name, mime FROM file_item WHERE kind = 'file' ORDER BY name")
        )
        assert rows.tuples().all() == [
            ("cutover.md", "text/markdown"),
            ("cutover.txt", "text/plain"),
        ]


class TestUndoingOneSize:
    async def test_every_copy_comes_back_from_its_blob(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        """Including the one that had drifted: it returns as the size of the
        bytes, not as the wrong number it was."""
        await migrate(BEFORE_ONE_SIZE)
        await seed_shared_bytes(connection)
        await migrate(WITH_ONE_SIZE)

        await rewind(BEFORE_ONE_SIZE)

        assert await copied_sizes(connection) == {
            "Tax portal": None,
            "cutover.md": CONTENT_SIZE,
            "cutover.txt": CONTENT_SIZE,
            "skill cutover.md": CONTENT_SIZE,
        }

    async def test_a_blob_gets_the_type_of_its_first_upload_back(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        """And a blob no row holds any more gets the upload default."""
        await migrate(BEFORE_ONE_SIZE)
        await seed_shared_bytes(connection)
        await migrate(WITH_ONE_SIZE)

        await rewind(BEFORE_ONE_SIZE)

        rows = await connection.execute(text("SELECT left(sha256, 1), mime FROM blob ORDER BY 1"))
        assert rows.tuples().all() == [("a", "text/markdown"), ("b", "application/octet-stream")]


# --- Indexes shaped like the reads -----------------------------------------

BEFORE_THE_INDEXES = "0029"
WITH_THE_INDEXES = "0030"


async def seed_a_card(connection: AsyncConnection) -> None:
    """ATL-1 in a column, assigned to Aditi — :func:`seed_a_task` for the
    directory as it has been since 0024 renamed ``role`` to ``title``."""
    await connection.execute(
        text(
            "INSERT INTO project (id, key, name, description, colour, task_counter)"
            " VALUES (gen_random_uuid(), 'ATL', 'Atlas Billing Migration', '', '#1D7D46', 1)"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO person (id, name, kind, title, responsibilities, colour)"
            " VALUES (gen_random_uuid(), 'Aditi K', 'team', 'Backend engineer', '', '#1D7D46')"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO board_column (id, project_id, name, description, position)"
            " SELECT gen_random_uuid(), project.id, 'To do', '', 0 FROM project"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO task (id, project_id, number, column_id, position, title,"
            " description, type, assignee_id, status)"
            " SELECT gen_random_uuid(), project.id, 1, board_column.id, 0,"
            " 'Stripe webhook idempotency', 'Dedupe on event id.', 'bug', person.id, 'active'"
            # By name, because 0027 put the Agent in the directory too.
            " FROM project, board_column, person WHERE person.name = 'Aditi K'"
        )
    )


class TestIndexesShapedLikeTheReads:
    async def test_a_card_number_is_still_unique_on_its_board(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """No longer partial, and no less strict: the cards are still held to
        one number each, and the sub-tasks — numbered NULL — are not held at
        all, which is what the predicate used to say."""
        await migrate(BEFORE_THE_INDEXES)
        await seed_a_card(connection)
        await migrate(WITH_THE_INDEXES)

        for sub_number in (1, 2):
            await connection.execute(
                text(
                    "INSERT INTO task (id, project_id, parent_id, sub_number, title, description,"
                    " type, assignee_id, status)"
                    " SELECT gen_random_uuid(), task.project_id, task.id, :sub, 'Split', '',"
                    " 'bug', task.assignee_id, 'active' FROM task WHERE number = 1"
                ),
                {"sub": sub_number},
            )
        with pytest.raises(IntegrityError):
            await connection.execute(
                text(
                    "INSERT INTO task (id, project_id, number, column_id, position, title,"
                    " description, type, assignee_id, status)"
                    " SELECT gen_random_uuid(), project_id, 1, column_id, 1, 'Again', '', 'bug',"
                    " assignee_id, 'active' FROM task WHERE number = 1"
                )
            )

    async def test_the_undo_puts_each_index_back(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_THE_INDEXES)
        before = await indexes_of(connection, "task")
        await migrate(WITH_THE_INDEXES)
        assert await indexes_of(connection, "task") - before == {
            "ix_task_column_id_position",
            "ix_task_goal_id",
            "ix_task_template_id",
        }

        await rewind(BEFORE_THE_INDEXES)

        assert await indexes_of(connection, "task") == before


# --- Enums the database checks ---------------------------------------------

BEFORE_THE_CHECKS = "0030"
WITH_THE_CHECKS = "0031"


class TestEnumsTheDatabaseChecks:
    async def test_a_stray_value_stops_the_upgrade_and_says_where(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Nothing guessed, nothing half-applied: the rows are named, and the
        database is left where it was."""
        await migrate(BEFORE_THE_CHECKS)
        await seed_a_card(connection)
        await connection.execute(text("UPDATE task SET status = 'done'"))

        with pytest.raises(RuntimeError, match=r"task\.status = 'done' on 1 row"):
            await migrate(WITH_THE_CHECKS)

        version = await connection.execute(text("SELECT version_num FROM alembic_version"))
        assert version.scalar() == BEFORE_THE_CHECKS

    async def test_after_it_a_stray_value_is_refused_where_it_is_written(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_THE_CHECKS)
        await seed_a_card(connection)
        await migrate(WITH_THE_CHECKS)

        with pytest.raises(IntegrityError, match="ck_task_task_status"):
            await connection.execute(text("UPDATE task SET status = 'done'"))

    async def test_every_check_lists_exactly_the_members_the_model_has(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """What autogenerate cannot see. It leaves an enum's CHECK out of the
        comparison, so a member added to a model without the migration that
        swaps the CHECK would pass ``migrate-check`` — and then be refused by
        the database on first write. This is the comparison it skips."""
        await migrate("head")

        declared = {
            f"ck_{table.name}_{column.type.name}": set(column.type.enums)
            for table in Base.metadata.tables.values()
            for column in table.columns
            if isinstance(column.type, Enum) and column.type.create_constraint
        }
        rows = await connection.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
                " WHERE contype = 'c' AND conname = ANY(:names)"
            ),
            {"names": list(declared)},
        )
        in_database = {name: set(re.findall(r"'([^']*)'", definition)) for name, definition in rows}
        assert in_database == declared

    async def test_the_undo_takes_the_checks_off(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_THE_CHECKS)
        await seed_a_card(connection)
        await migrate(WITH_THE_CHECKS)

        await rewind(BEFORE_THE_CHECKS)

        await connection.execute(text("UPDATE task SET status = 'done'"))
        rows = await connection.execute(text("SELECT status FROM task"))
        assert rows.scalar() == "done"


# --- Docs filed by section and topic ---------------------------------------

BEFORE_DOCS = "0031"
WITH_DOCS = "0032"


async def _permissions_of(connection: AsyncConnection, role: str | None) -> set[str]:
    if role is None:
        rows = await connection.execute(
            text("SELECT permission FROM project_permission WHERE role_id IS NULL")
        )
    else:
        rows = await connection.execute(
            text(
                "SELECT permission FROM project_permission"
                " JOIN project_role ON project_role.id = project_permission.role_id"
                " WHERE project_role.name = :name"
            ),
            {"name": role},
        )
    return set(rows.scalars())


async def _grant(connection: AsyncConnection, role: str | None, *permissions: str) -> None:
    for permission in permissions:
        await connection.execute(
            text(
                "INSERT INTO project_permission (id, project_id, role_id, permission)"
                " SELECT gen_random_uuid(), project.id,"
                "  (SELECT id FROM project_role WHERE name = :role), :permission"
                " FROM project WHERE project.key = 'ATL'"
            ),
            {"role": role, "permission": permission},
        )


class TestDocsFiledBySectionAndTopic:
    async def test_whoever_could_change_files_can_write_docs(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """A new word in a grant-shaped vocabulary must not lock out everybody
        who was doing the nearest thing to it the day before."""
        await migrate(BEFORE_DOCS)
        await seed_a_board_with_roles(connection)
        await _grant(connection, "Reviewer", "tasks", "files")
        await _grant(connection, "QA", "comments")
        await _grant(connection, None, "files")

        await migrate(WITH_DOCS)

        assert await _permissions_of(connection, "Reviewer") == {"tasks", "files", "docs"}
        assert await _permissions_of(connection, "QA") == {"comments"}
        assert await _permissions_of(connection, None) == {"files", "docs"}

    async def test_cylist_starts_with_its_topics_and_nobody_else_does(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_DOCS)
        for key in ("CYLIST", "ATL"):
            await connection.execute(
                text(
                    "INSERT INTO project (id, key, name, description, colour, task_counter)"
                    " VALUES (gen_random_uuid(), :key, :key, '', '#1D7D46', 0)"
                ),
                {"key": key},
            )

        await migrate(WITH_DOCS)

        rows = await connection.execute(
            text(
                "SELECT project.key, doc_topic.section, doc_topic.name FROM doc_topic"
                " JOIN project ON project.id = doc_topic.project_id"
                " ORDER BY project.key, doc_topic.section, doc_topic.position"
            )
        )
        assert [tuple(row) for row in rows] == [
            ("CYLIST", "engineering", "MCP"),
            ("CYLIST", "engineering", "CLI"),
            ("CYLIST", "engineering", "APIs"),
            ("CYLIST", "engineering", "FE"),
            ("CYLIST", "engineering", "DB schema"),
            ("CYLIST", "product", "Goals"),
            ("CYLIST", "product", "Tasks"),
            ("CYLIST", "product", "Agent docs"),
        ]

    async def test_the_undo_takes_the_tables_and_the_grant_away(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_DOCS)
        await seed_a_board_with_roles(connection)
        await _grant(connection, None, "files")
        await migrate(WITH_DOCS)

        await rewind(BEFORE_DOCS)

        assert await _permissions_of(connection, None) == {"files"}
        tables = await connection.execute(
            text("SELECT count(*) FROM pg_tables WHERE tablename IN ('doc', 'doc_topic')")
        )
        assert tables.scalar() == 0


# --- 0033: the scratchpad's notes become learned.md docs ---------------------

WITH_SCRATCHPAD = "0032"
WITHOUT_SCRATCHPAD = "0033"


@pytest.fixture
def no_jev(monkeypatch: pytest.MonkeyPatch) -> None:
    """No key configured, whatever the machine running the tests has."""
    monkeypatch.setenv("JEV_API_KEY", "")
    monkeypatch.setenv("CYLIST_JEV_API_KEY", "")
    get_settings.cache_clear()


@pytest.fixture
def fake_jev(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """A key, and jev's client answering "Engineering / MCP" to every note.

    Patched on the class, since the migration builds its own client in the
    thread Alembic runs in. Returns the states it was asked about.
    """
    from jev import ChoiceAnswer, Result, Usage

    monkeypatch.setenv("JEV_API_KEY", "test-key")
    monkeypatch.setenv("CYLIST_JEV_API_KEY", "test-key")
    get_settings.cache_clear()
    asked: list[Any] = []

    def ask(self: Any, state: Any, *questions: Any, model: Any = None) -> Result:
        (question,) = questions
        asked.append((state, question.labels()))
        probabilities = dict.fromkeys(question.labels(), 0.0)
        probabilities["Engineering / MCP"] = 1.0
        return Result(
            {"topic": ChoiceAnswer("Engineering / MCP", probabilities, 0.9)}, Usage(1), "jev"
        )

    monkeypatch.setattr("jev.Jev.ask", ask)
    return asked


async def _a_project(connection: AsyncConnection, key: str) -> str:
    row = await connection.execute(
        text(
            "INSERT INTO project (id, key, name, description, colour, task_counter)"
            " VALUES (gen_random_uuid(), :key, :key, '', '#1D7D46', 0) RETURNING id"
        ),
        {"key": key},
    )
    return str(row.scalar_one())


async def _a_note(connection: AsyncConnection, project_id: str, body: str, when: datetime) -> None:
    await connection.execute(
        text(
            "INSERT INTO agent_note (id, project_id, body, author_label, created_at)"
            " VALUES (gen_random_uuid(), :project, :body, 'claude-code prod', :when)"
        ),
        {"project": project_id, "body": body, "when": when},
    )


async def _learned(connection: AsyncConnection) -> list[tuple[str, str, str, str]]:
    rows = await connection.execute(
        text(
            "SELECT project.key, doc_topic.section, doc_topic.name, doc.body FROM doc"
            " JOIN doc_topic ON doc_topic.id = doc.topic_id"
            " JOIN project ON project.id = doc.project_id"
            " WHERE doc.title = 'learned.md' ORDER BY project.key, doc_topic.name"
        )
    )
    return [tuple(row) for row in rows]


class TestRetiringTheScratchpad:
    async def test_jev_files_each_note_into_its_topics_learned_md(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        fake_jev: list[Any],
    ) -> None:
        await migrate("0031")
        cylist = await _a_project(connection, "CYLIST")
        await migrate(WITH_SCRATCHPAD)  # seeds CYLIST's eight topics
        await _a_note(connection, cylist, "Later fact.", datetime(2026, 9, 25, tzinfo=UTC))
        await _a_note(connection, cylist, "Earlier fact.", datetime(2026, 9, 24, tzinfo=UTC))

        await migrate(WITHOUT_SCRATCHPAD)

        assert await _learned(connection) == [
            (
                "CYLIST",
                "engineering",
                "MCP",
                "- Earlier fact. — claude-code prod, 2026-09-24\n"
                "- Later fact. — claude-code prod, 2026-09-25",
            )
        ]
        state, labels = fake_jev[0]
        assert state == {"doc": {"title": "learned.md", "body": "Earlier fact."}}
        assert "Engineering / MCP" in labels and "Product / Goals" in labels

    async def test_adds_to_a_learned_md_already_there(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        fake_jev: list[Any],
    ) -> None:
        await migrate("0031")
        cylist = await _a_project(connection, "CYLIST")
        await migrate(WITH_SCRATCHPAD)
        await connection.execute(
            text(
                "INSERT INTO doc (id, project_id, topic_id, title, body, position)"
                " SELECT gen_random_uuid(), project_id, id, 'learned.md', '- Already here.', 0"
                " FROM doc_topic WHERE name = 'MCP'"
            )
        )
        await _a_note(connection, cylist, "New fact.", datetime(2026, 9, 24, tzinfo=UTC))

        await migrate(WITHOUT_SCRATCHPAD)

        ((*_, body),) = await _learned(connection)
        assert body == "- Already here.\n- New fact. — claude-code prod, 2026-09-24"

    async def test_without_jev_the_notes_go_to_an_agents_topic(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        no_jev: None,
    ) -> None:
        await migrate("0031")
        cylist = await _a_project(connection, "CYLIST")
        await migrate(WITH_SCRATCHPAD)
        bare = await _a_project(connection, "ATL")  # no topics at all
        await _a_note(connection, cylist, "A fact.", datetime(2026, 9, 24, tzinfo=UTC))
        await _a_note(connection, bare, "Another.", datetime(2026, 9, 24, tzinfo=UTC))

        await migrate(WITHOUT_SCRATCHPAD)

        assert [(key, section, name) for key, section, name, _ in await _learned(connection)] == [
            ("ATL", "engineering", "Agents"),
            ("CYLIST", "engineering", "Agents"),
        ]
        position = await connection.execute(
            text(
                "SELECT doc_topic.position FROM doc_topic JOIN project"
                " ON project.id = doc_topic.project_id"
                " WHERE project.key = 'CYLIST' AND doc_topic.name = 'Agents'"
            )
        )
        assert position.scalar_one() == 5, "at the bottom of Engineering's five"

    async def test_drops_the_table_and_the_undo_brings_it_back_empty(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
        no_jev: None,
    ) -> None:
        await migrate("0031")
        cylist = await _a_project(connection, "CYLIST")
        await migrate(WITH_SCRATCHPAD)
        await _a_note(connection, cylist, "A fact.", datetime(2026, 9, 24, tzinfo=UTC))

        await migrate(WITHOUT_SCRATCHPAD)
        gone = await connection.execute(
            text("SELECT count(*) FROM pg_tables WHERE tablename = 'agent_note'")
        )
        assert gone.scalar() == 0

        await rewind(WITH_SCRATCHPAD)

        notes = await connection.execute(text("SELECT count(*) FROM agent_note"))
        assert notes.scalar() == 0
        assert len(await _learned(connection)) == 1, "the filed notes stay where they went"


# --- Every pull request a card names ---------------------------------------

ONE_PR = "0033"
MANY_PRS = "0034"


async def seed_cards_with_prs(connection: AsyncConnection, *refs: str | None) -> None:
    """One card per reference given, numbered from 1, on one project's board.

    ``None`` is a card that never named a pull request and ``""`` one whose
    form field was submitted empty — the two shapes revision 0034 has to tell
    apart from a real reference, because only one of them is worth carrying
    over.
    """
    await connection.execute(
        text(
            "INSERT INTO project (id, key, name, description, colour, task_counter)"
            " VALUES (gen_random_uuid(), 'ATL', 'Atlas Billing Migration', '', '#1D7D46',"
            " :count)"
        ),
        {"count": len(refs)},
    )
    await connection.execute(
        text(
            "INSERT INTO person (id, name, kind, title, responsibilities, colour)"
            " VALUES (gen_random_uuid(), 'Aditi K', 'team', 'Backend engineer', '', '#1D7D46')"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO board_column (id, project_id, name, description, position)"
            " SELECT gen_random_uuid(), project.id, 'To do', '', 0 FROM project"
        )
    )
    for number, ref in enumerate(refs, start=1):
        await connection.execute(
            text(
                "INSERT INTO task (id, project_id, number, column_id, position, title,"
                " description, type, assignee_id, status, pr_ref)"
                " SELECT gen_random_uuid(), project.id, :number, board_column.id,"
                " :number, :title, 'Work.', 'bug', person.id, 'active', :ref"
                " FROM project, board_column, person WHERE person.name = 'Aditi K'"
            ),
            {"number": number, "title": f"Card {number}", "ref": ref},
        )


async def pr_refs_by_number(connection: AsyncConnection) -> dict[int, list[str]]:
    rows = await connection.execute(text("SELECT number, pr_refs FROM task ORDER BY number"))
    return {number: list(refs) for number, refs in rows}


async def pr_ref_by_number(connection: AsyncConnection) -> dict[int, str | None]:
    rows = await connection.execute(text("SELECT number, pr_ref FROM task ORDER BY number"))
    return dict(rows.all())


async def add_pr_refs(connection: AsyncConnection, number: int, refs: list[str]) -> None:
    await connection.execute(
        text("UPDATE task SET pr_refs = :refs WHERE number = :number"),
        {"number": number, "refs": refs},
    )


class TestACardNamesEveryPullRequest:
    """Revision 0034 against a database whose cards already name one each."""

    async def test_carries_every_reference_over(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """The whole point of the revision: nothing somebody typed is lost."""
        await migrate(ONE_PR)
        await seed_cards_with_prs(
            connection,
            "#212",
            "https://github.com/acme/atlas/pull/219",
            None,
        )

        await migrate(MANY_PRS)

        assert await pr_refs_by_number(connection) == {
            1: ["#212"],
            2: ["https://github.com/acme/atlas/pull/219"],
            3: [],
        }

    async def test_a_card_with_no_reference_gets_the_empty_list_not_a_null(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """There is one way to say "no pull request" afterwards, not two."""
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, None)

        await migrate(MANY_PRS)

        nulls = await connection.execute(text("SELECT count(*) FROM task WHERE pr_refs IS NULL"))
        assert nulls.scalar() == 0
        assert await pr_refs_by_number(connection) == {1: []}

    async def test_a_blank_reference_does_not_become_an_empty_entry(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """An empty string in the old column was an untouched form field, and
        carrying it over would put a blank row in the card's new list."""
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, "", "   ")

        await migrate(MANY_PRS)

        assert await pr_refs_by_number(connection) == {1: [], 2: []}

    async def test_then_takes_several_on_one_card(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, None)
        await migrate(MANY_PRS)

        await add_pr_refs(connection, 1, ["#212", "#219", "#231"])

        assert await pr_refs_by_number(connection) == {1: ["#212", "#219", "#231"]}

    async def test_refuses_more_than_the_ceiling(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """The cap is the database's, so it holds for every writer rather than
        only for the ones that went through the API."""
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, None)
        await migrate(MANY_PRS)

        with pytest.raises(IntegrityError, match="pr_ref_max_count"):
            await add_pr_refs(connection, 1, [f"#{n}" for n in range(21)])


class TestUndoingTheManyPullRequests:
    async def test_puts_a_single_reference_back_where_it_was(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, None, None)
        await migrate(MANY_PRS)
        await add_pr_refs(connection, 1, ["#212"])

        await rewind(ONE_PR)

        assert await pr_ref_by_number(connection) == {1: "#212", 2: None}

    async def test_refuses_while_a_card_names_more_than_one(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        """Dropping all but the first is a choice nobody made, so it stops and
        says which cards are in the way instead — as 0009 and 0012 do."""
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, None)
        await migrate(MANY_PRS)
        await add_pr_refs(connection, 1, ["#212", "#219"])

        with pytest.raises(RuntimeError, match="name more than one pull request"):
            await rewind(ONE_PR)


# --- How far each pull request got -----------------------------------------

WITH_PR_STATES = "0036"


async def pr_refs_with_states(connection: AsyncConnection) -> dict[int, list[dict[str, str]]]:
    """Each card's pull requests as the JSON document holds them.

    Cast to text and parsed here rather than handed to asyncpg's own JSON
    decoding: a ``text()`` query carries no type information, so what comes
    back depends on which codecs happen to be registered on the connection.
    """
    rows = await connection.execute(text("SELECT number, pr_refs::text FROM task ORDER BY number"))
    return {number: json.loads(document) for number, document in rows}


async def set_pr_refs(connection: AsyncConnection, number: int, refs: list[dict[str, str]]) -> None:
    await connection.execute(
        text("UPDATE task SET pr_refs = CAST(:refs AS jsonb) WHERE number = :number"),
        {"number": number, "refs": json.dumps(refs)},
    )


class TestAPullRequestSaysHowFarItGot:
    """Revision 0036 against a database whose cards name pull requests already."""

    async def test_every_reference_arrives_as_raised(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Raised is true of a reference nobody has said anything else about,
        and it is the state a new one starts in."""
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, None, None)
        await migrate(MANY_PRS)
        await add_pr_refs(connection, 1, ["#212", "#219"])
        await add_pr_refs(connection, 2, ["https://github.com/acme/atlas/pull/231"])

        await migrate(WITH_PR_STATES)

        assert await pr_refs_with_states(connection) == {
            1: [
                {"url": "#212", "state": "raised"},
                {"url": "#219", "state": "raised"},
            ],
            2: [{"url": "https://github.com/acme/atlas/pull/231", "state": "raised"}],
        }

    async def test_the_order_a_card_named_them_in_survives(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """A card's first pull request is usually its main one, and an
        aggregate left to itself may return the objects in any order."""
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, None)
        await migrate(MANY_PRS)
        await add_pr_refs(connection, 1, ["#9", "#1", "#5"])

        await migrate(WITH_PR_STATES)

        assert [ref["url"] for ref in (await pr_refs_with_states(connection))[1]] == [
            "#9",
            "#1",
            "#5",
        ]

    async def test_a_card_with_none_keeps_an_empty_list_not_a_null(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """Most cards name no pull request, and every reader loops over the
        column — so it has to be an array even when it is empty."""
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, None)

        await migrate(WITH_PR_STATES)

        shapes = await connection.execute(text("SELECT jsonb_typeof(pr_refs) FROM task"))
        assert shapes.scalars().all() == ["array"]
        assert await pr_refs_with_states(connection) == {1: []}

    async def test_refuses_a_document_that_is_not_a_list(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """One object here would read as a card with one unnamed pull request
        everywhere the column is looped over."""
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, None)
        await migrate(WITH_PR_STATES)

        with pytest.raises(IntegrityError, match="pr_refs_array"):
            await connection.execute(
                text("""UPDATE task SET pr_refs = '{"url": "#212", "state": "raised"}'::jsonb""")
            )

    async def test_refuses_more_than_the_ceiling(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        """The cap survives the change of type: counted with
        ``jsonb_array_length`` now, and still the database's own."""
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, None)
        await migrate(WITH_PR_STATES)

        with pytest.raises(IntegrityError, match="pr_ref_max_count"):
            await set_pr_refs(
                connection,
                1,
                [{"url": f"#{number}", "state": "raised"} for number in range(21)],
            )


class TestUndoingThePullRequestStates:
    async def test_puts_every_reference_back_and_drops_the_states(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        """Unlike 0034's own downgrade, this one does not refuse a card with
        several: no pull request is lost on the way back, only the states that
        0034's shape has nowhere to put."""
        await migrate(ONE_PR)
        await seed_cards_with_prs(connection, None, None)
        await migrate(WITH_PR_STATES)
        await set_pr_refs(
            connection,
            1,
            [
                {"url": "#212", "state": "merged"},
                {"url": "#219", "state": "approved"},
            ],
        )

        await rewind(MANY_PRS)

        assert await pr_refs_by_number(connection) == {1: ["#212", "#219"], 2: []}


# --- Cold storage ------------------------------------------------------------

WITH_COLD_STORAGE = "0041"


async def seed_board_for_cold_storage(connection: AsyncConnection) -> None:
    """One board of two columns: card 1 in To do, cards 2 and 3 in Done."""
    await connection.execute(
        text(
            "INSERT INTO project (id, key, name, description, colour, task_counter)"
            " VALUES (gen_random_uuid(), 'ATL', 'Atlas Billing Migration', '', '#1D7D46', 3)"
        )
    )
    await connection.execute(
        text(
            "INSERT INTO person (id, name, kind, title, responsibilities, colour)"
            " VALUES (gen_random_uuid(), 'Aditi K', 'team', 'Backend engineer', '', '#1D7D46')"
        )
    )
    for position, name in enumerate(["To do", "Done"]):
        await connection.execute(
            text(
                "INSERT INTO board_column (id, project_id, name, description, position)"
                " SELECT gen_random_uuid(), project.id, :name, '', :position FROM project"
            ),
            {"name": name, "position": position},
        )
    for number, column, position in [(1, "To do", 0), (2, "Done", 0), (3, "Done", 1)]:
        await connection.execute(
            text(
                "INSERT INTO task (id, project_id, number, column_id, position, title,"
                " description, type, assignee_id, status)"
                " SELECT gen_random_uuid(), project.id, :number, board_column.id, :position,"
                " :title, 'Work.', 'bug', person.id, 'active'"
                " FROM project, board_column, person"
                " WHERE person.name = 'Aditi K' AND board_column.name = :column"
            ),
            {"number": number, "column": column, "position": position, "title": f"Card {number}"},
        )


async def placed_by_number(connection: AsyncConnection) -> dict[int, tuple[str | None, int | None]]:
    rows = await connection.execute(
        text(
            "SELECT task.number, board_column.name, task.position FROM task"
            " LEFT JOIN board_column ON board_column.id = task.column_id ORDER BY task.number"
        )
    )
    return {number: (column, position) for number, column, position in rows}


class TestColdStorage:
    """Revision 0041: a card can leave the board without leaving the database."""

    async def test_every_card_stays_on_the_board(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate("0040")
        await seed_board_for_cold_storage(connection)

        await migrate(WITH_COLD_STORAGE)

        stored = await connection.execute(
            text("SELECT count(*) FROM task WHERE archived_at IS NOT NULL")
        )
        assert stored.scalar() == 0
        assert await placed_by_number(connection) == {
            1: ("To do", 0),
            2: ("Done", 0),
            3: ("Done", 1),
        }

    async def test_a_live_card_still_needs_a_column(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate("0040")
        await seed_board_for_cold_storage(connection)
        await migrate(WITH_COLD_STORAGE)

        with pytest.raises(IntegrityError, match="placed_by_parentage"):
            await connection.execute(
                text("UPDATE task SET column_id = NULL, position = NULL WHERE number = 1")
            )

    async def test_the_undo_puts_stored_cards_at_the_bottom_of_the_last_column(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        """Which is where restoring them by hand, one after another, would have."""
        await migrate("0040")
        await seed_board_for_cold_storage(connection)
        await migrate(WITH_COLD_STORAGE)
        await connection.execute(
            text(
                "UPDATE task SET archived_at = now() - (number || ' minutes')::interval,"
                " column_id = NULL, position = NULL WHERE number IN (1, 2)"
            )
        )
        # Closing the gap card 2 left, as the service does when it stores one.
        await connection.execute(text("UPDATE task SET position = 0 WHERE number = 3"))

        await rewind("0040")

        assert await placed_by_number(connection) == {
            1: ("Done", 2),
            2: ("Done", 1),
            3: ("Done", 0),
        }


SPARSE_POSITIONS = "0049"


class TestSparsePositions:
    """Revision 0047: positions are sort keys with room between them, unique
    within a column (CYLIST-127)."""

    async def _with_a_tie(self, connection: AsyncConnection) -> None:
        """The board above, plus card 4 sharing card 3's place — what two
        unlocked moves at once could leave behind."""
        await seed_board_for_cold_storage(connection)
        await connection.execute(
            text(
                "INSERT INTO task (id, project_id, number, column_id, position, title,"
                " description, type, assignee_id, status)"
                " SELECT gen_random_uuid(), project_id, 4, column_id, position, 'Card 4',"
                " description, type, assignee_id, status FROM task WHERE number = 3"
            )
        )

    async def test_every_card_keeps_its_place_and_a_tie_is_broken(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate("0048")
        await self._with_a_tie(connection)

        await migrate(SPARSE_POSITIONS)

        placed = await placed_by_number(connection)
        assert placed[1] == ("To do", 65536)
        assert placed[2] == ("Done", 65536)
        assert {placed[3], placed[4]} == {("Done", 131072), ("Done", 196608)}

    async def test_two_cards_can_no_longer_share_a_place(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate("0048")
        await self._with_a_tie(connection)
        await migrate(SPARSE_POSITIONS)

        with pytest.raises(IntegrityError, match="uq_task_column_id_position"):
            await connection.execute(
                text(
                    "UPDATE task SET position = (SELECT position FROM task WHERE number = 2)"
                    " WHERE number = 3"
                )
            )

    async def test_the_undo_numbers_each_column_from_zero(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate("0048")
        await seed_board_for_cold_storage(connection)
        await migrate(SPARSE_POSITIONS)
        # A card dropped between two others, as the service now does.
        await connection.execute(text("UPDATE task SET position = 100000 WHERE number = 1"))
        await connection.execute(
            text(
                "UPDATE task SET column_id = (SELECT column_id FROM task WHERE number = 2)"
                " WHERE number = 1"
            )
        )

        await rewind("0048")

        assert await placed_by_number(connection) == {
            1: ("Done", 1),
            2: ("Done", 0),
            3: ("Done", 2),
        }


class TestColdStorageByFinish:
    """Revision 0050: cold storage is paged by when its cards finished, so every
    stored card has to say when that was."""

    async def _stored(self, connection: AsyncConnection) -> None:
        await seed_board_for_cold_storage(connection)
        # Card 2 was stored before Cylist kept the moment it finished; card 3 says.
        await connection.execute(
            text(
                "UPDATE task SET archived_at = '2026-10-01T09:00:00Z', column_id = NULL,"
                " position = NULL, finished_at = CASE WHEN number = 3"
                " THEN timestamptz '2026-09-30T12:00:00Z' END WHERE number IN (2, 3)"
            )
        )

    async def test_a_stored_card_without_a_finish_takes_the_moment_it_was_stored(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate("0049")
        await self._stored(connection)

        await migrate("0050")

        rows = await connection.execute(
            text("SELECT number, finished_at FROM task ORDER BY number")
        )
        assert dict(rows.tuples().all()) == {
            1: None,
            2: datetime(2026, 10, 1, 9, tzinfo=UTC),
            3: datetime(2026, 9, 30, 12, tzinfo=UTC),
        }

    async def test_then_a_stored_card_cannot_lose_it(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate("0049")
        await self._stored(connection)
        await migrate("0050")

        with pytest.raises(IntegrityError, match="archived_only_when_finished"):
            await connection.execute(text("UPDATE task SET finished_at = NULL WHERE number = 3"))

    async def test_the_undo_lifts_the_rule(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate("0049")
        await self._stored(connection)
        await migrate("0050")

        await rewind("0049")

        await connection.execute(text("UPDATE task SET finished_at = NULL WHERE number = 3"))


class TestRunningInProcess:
    """A migration run inside a process that has its own logging."""

    async def test_leaves_the_apps_loggers_alone(
        self, migrate: Callable[[str], Awaitable[None]]
    ) -> None:
        """Not disabled, and the root still hands records to the same handlers.

        ``fileConfig`` with its defaults did both: every ``app.*`` logger that
        existed went silent, and a test that ran after this one on the same
        worker could no longer see what the push sender logged.
        """
        existing = logging.getLogger("app.services.push.fcm")
        root = logging.getLogger()
        handlers, level = list(root.handlers), root.level

        await migrate(BEFORE_ROOTS)

        assert not existing.disabled
        assert root.handlers == handlers
        assert root.level == level


# --- Somewhere for old activity to go (CYLIST-139) --------------------------

BEFORE_THE_ARCHIVE = "0047"
WITH_THE_ARCHIVE = "0048"


class TestUndoingTheActivityArchive:
    async def test_archived_rows_go_back_on_the_trail(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        """The audit record survives a downgrade; a reference to something that
        has gone since is nulled on the way, as the trail's own keys would."""
        await migrate(WITH_THE_ARCHIVE)
        await seed_a_card(connection)
        await connection.execute(
            text(
                "INSERT INTO activity_archive (id, occurred_at, actor_token_id, actor_person_id,"
                " actor_label, channel, verb, entity_type, entity_id, project_id, payload)"
                " SELECT gen_random_uuid(), now() - interval '2 years', gen_random_uuid(),"
                " person.id, 'claude', 'api', 'task.created', 'task', task.id, project.id,"
                ' \'{"title": "Stripe webhook idempotency"}\'::jsonb'
                " FROM project, task, person WHERE person.name = 'Aditi K'"
            )
        )

        await rewind(BEFORE_THE_ARCHIVE)

        rows = await connection.execute(
            text(
                "SELECT activity.verb, activity.actor_token_id IS NULL,"
                " activity.actor_person_id = person.id, activity.project_id = project.id,"
                " activity.payload ->> 'title'"
                " FROM activity, person, project WHERE person.name = 'Aditi K'"
            )
        )
        assert rows.tuples().all() == [
            ("task.created", True, True, True, "Stripe webhook idempotency")
        ]
        archive = await connection.scalar(text("SELECT to_regclass('activity_archive')"))
        assert archive is None


# --- Workflows become trees --------------------------------------------------

BEFORE_TREES = "0057"
WITH_TREES = "0058"


class TestWorkflowsBecomeTrees:
    async def test_a_card_half_way_through_keeps_its_place_both_ways(
        self,
        connection: AsyncConnection,
        migrate: Callable[[str], Awaitable[None]],
        rewind: Callable[[str], Awaitable[None]],
    ) -> None:
        await migrate(BEFORE_TREES)
        await seed_a_card(connection)
        agent = "00000000-0000-7000-8000-000000000001"
        steps = [
            {"agent_id": agent, "agent_name": name, "approve": approve}
            for name, approve in (("PM", True), ("UX", True), ("Coding", True))
        ]
        await connection.execute(
            text(
                "INSERT INTO agent_workflow (id, project_id, name, steps) "
                "SELECT gen_random_uuid(), id, 'Feature', CAST(:steps AS jsonb) FROM project"
            ),
            {
                "steps": json.dumps(
                    [{"agent_id": s["agent_id"], "approve": s["approve"]} for s in steps]
                )
            },
        )
        await connection.execute(
            text(
                "INSERT INTO agent_flow (id, task_id, name, steps, position, state) "
                "SELECT gen_random_uuid(), id, 'Feature', CAST(:steps AS jsonb), 1, 'waiting' "
                "FROM task LIMIT 1"
            ),
            {"steps": json.dumps(steps)},
        )

        await migrate(WITH_TREES)

        saved = await connection.scalar(text("SELECT steps FROM agent_workflow"))
        assert [step["kind"] for step in saved] == ["agent", "human", "agent", "human", "agent"]
        flow = await connection.scalar(text("SELECT steps FROM agent_flow"))
        assert [(step["step"], step["state"]) for step in flow] == [
            (0, "done"),
            (3, "done"),
            (1, "done"),
            (4, "waiting"),
            (2, "ahead"),
        ]

        await rewind(BEFORE_TREES)

        back = (await connection.execute(text("SELECT steps, position FROM agent_flow"))).one()
        assert back.position == 1
        # After the last agent there was never anything to hold up.
        assert back.steps == [*steps[:2], {**steps[2], "approve": False}]


class TestSeedingTheFeatureFlagPassword:
    async def test_the_page_opens_with_the_password_the_card_names(
        self, migrate: Callable[[str], Awaitable[None]], connection: AsyncConnection
    ) -> None:
        await migrate("0061")

        [stored] = (
            await connection.execute(text("SELECT password_hash FROM feature_flag_password"))
        ).scalars()

        assert verify_password_sync("cylist-flag-dev", stored)
        assert not verify_password_sync("cylist-flag", stored)

"""Feature flags and the page that manages them (CYLIST-219)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import hash_password_sync
from app.db import Database
from app.models.feature_flag import FeatureFlagPassword
from app.services import feature_flags

PASSWORD = "cylist-flag-dev"
ATLAS = {"key": "ATL", "name": "Atlas Billing Migration"}


@pytest.fixture(autouse=True)
async def flag_password(database: Database, clean_tables: None) -> None:
    """The row migration 0061 seeds; the tests build the schema without it."""
    async with database.session() as session:
        session.add(FeatureFlagPassword(password_hash=hash_password_sync(PASSWORD)))


async def _open_flags(client: AsyncClient) -> None:
    response = await client.post("/featureflag/session", json={"password": PASSWORD})
    assert response.status_code == 200, response.text


async def _flag(client: AsyncClient, key: str = "new-board") -> dict[str, Any]:
    response = await client.post(
        "/featureflag/flags", json={"key": key, "description": "The new board."}
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def _target(client: AsyncClient, flag: dict[str, Any], **subject: str) -> dict[str, Any]:
    response = await client.post(f"/featureflag/flags/{flag['id']}/targets", json=subject)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _targets(client: AsyncClient, flag: dict[str, Any], **params: Any) -> dict[str, Any]:
    response = await client.get(f"/featureflag/flags/{flag['id']}/targets", params=params)
    assert response.status_code == 200, response.text
    return dict(response.json())


async def _search(client: AsyncClient, flag: dict[str, Any], what: str, q: str = "") -> list[Any]:
    response = await client.get(f"/featureflag/flags/{flag['id']}/{what}", params={"q": q})
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


async def _on(client: AsyncClient, project: str | None = None) -> list[str]:
    response = await client.get("/features", params={"project": project} if project else {})
    assert response.status_code == 200, response.text
    return list(response.json()["keys"])


async def _me(client: AsyncClient) -> str:
    return str((await client.get("/me")).json()["person"]["id"])


async def _atlas(client: AsyncClient) -> str:
    response = await client.post("/projects", json=ATLAS)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


class TestTheDoor:
    async def test_the_password_opens_it(self, client: AsyncClient) -> None:
        assert (await client.get("/featureflag/flags")).status_code == 401

        await _open_flags(client)

        assert (await client.get("/featureflag/flags")).json() == {"items": [], "next": None}

    async def test_a_wrong_password_does_not(self, client: AsyncClient) -> None:
        response = await client.post("/featureflag/session", json={"password": "cylist"})

        assert response.status_code == 401
        assert (await client.get("/featureflag/flags")).status_code == 401

    async def test_guessing_is_limited(self, client: AsyncClient) -> None:
        answers = [
            (await client.post("/featureflag/session", json={"password": "no"})).status_code
            for _ in range(6)
        ]

        assert answers == [401] * 5 + [429]

    async def test_signing_out_shuts_it_for_a_copy_of_the_cookie_too(
        self, client: AsyncClient
    ) -> None:
        await _open_flags(client)
        cookies = dict(client.cookies)

        assert (await client.delete("/featureflag/session")).status_code == 200

        client.cookies.update(cookies)
        assert (await client.get("/featureflag/flags")).status_code == 401

    async def test_a_cylist_session_does_not_open_it(self, signed_in: AsyncClient) -> None:
        assert (await signed_in.get("/featureflag/flags")).status_code == 401

    async def test_its_cookie_opens_nothing_else(self, client: AsyncClient) -> None:
        await _open_flags(client)
        [token] = client.cookies.values()

        for path in ("/me", "/projects", "/people", "/features"):
            assert (await client.get(path)).status_code == 401, path
        # Nor dressed up as the credentials the rest of the API takes.
        client.cookies.clear()
        bearer = await client.get("/me", headers={"Authorization": f"Bearer {token}"})
        assert bearer.status_code == 401
        client.cookies.set("cylist_session", token)
        assert (await client.get("/me")).status_code == 401


class TestManaging:
    async def test_a_key_is_used_once(self, client: AsyncClient) -> None:
        await _open_flags(client)
        await _flag(client)

        again = await client.post(
            "/featureflag/flags", json={"key": "new-board", "description": "Again."}
        )

        assert again.status_code == 409
        assert again.json()["error"]["reason"] == "duplicate_name"

    async def test_a_key_is_lower_case_words(self, client: AsyncClient) -> None:
        await _open_flags(client)

        for key in ("New Board", "-board", ""):
            response = await client.post(
                "/featureflag/flags", json={"key": key, "description": "x"}
            )
            assert response.status_code == 422, key

    async def test_targets_are_named_and_added_once(self, signed_in: AsyncClient) -> None:
        project_id = await _atlas(signed_in)
        await _open_flags(signed_in)
        flag = await _flag(signed_in)

        await _target(signed_in, flag, person_id=await _me(signed_in))
        await _target(signed_in, flag, project_id=project_id)
        shown = await _target(signed_in, flag, project_id=project_id)

        assert (shown["people_count"], shown["project_count"]) == (1, 1)
        newest = await _targets(signed_in, flag, limit=1)
        assert [target["name"] for target in newest["items"]] == ["Atlas Billing Migration"]
        rest = await _targets(signed_in, flag, after=newest["next"])
        assert [target["name"] for target in rest["items"]] == ["Dhruva N"]
        assert rest["next"] is None

    async def test_a_target_is_one_thing_that_exists(self, client: AsyncClient) -> None:
        await _open_flags(client)
        flag = await _flag(client)
        nobody = "00000000-0000-7000-8000-000000000000"

        for subject in (
            {},
            {"person_id": nobody, "project_id": nobody},
            {"person_id": nobody},
            {"project_id": nobody},
        ):
            response = await client.post(f"/featureflag/flags/{flag['id']}/targets", json=subject)
            assert response.status_code == 422, subject

    async def test_what_can_be_picked_is_a_name_and_an_id(self, signed_in: AsyncClient) -> None:
        await _atlas(signed_in)
        await _open_flags(signed_in)

        flag = await _flag(signed_in)

        people = await _search(signed_in, flag, "people")
        projects = await _search(signed_in, flag, "projects")

        assert [person["name"] for person in people] == ["Dhruva N"], "not the Agent"
        assert [project["name"] for project in projects] == ["Atlas Billing Migration"]
        assert set(people[0]) == set(projects[0]) == {"id", "name", "target_id"}

    async def test_a_search_is_by_name_and_says_who_it_is_on_for(
        self, signed_in: AsyncClient
    ) -> None:
        await _atlas(signed_in)
        await _open_flags(signed_in)
        flag, other = await _flag(signed_in), await _flag(signed_in, "other")
        await _target(signed_in, flag, person_id=await _me(signed_in))

        [found] = await _search(signed_in, flag, "people", "HRUV")
        assert found["target_id"] == (await _targets(signed_in, flag))["items"][0]["id"]
        [found] = await _search(signed_in, other, "people", "hruv")
        assert found["target_id"] is None, "on for another flag, not this one"
        assert [p["name"] for p in await _search(signed_in, flag, "projects", "billing")] == [
            "Atlas Billing Migration"
        ]
        assert await _search(signed_in, flag, "people", "%") == [], "not a wildcard"

    async def test_a_deleted_flag_takes_its_targets(self, signed_in: AsyncClient) -> None:
        await _open_flags(signed_in)
        flag = await _flag(signed_in)
        await _target(signed_in, flag, person_id=await _me(signed_in))

        assert (await signed_in.delete(f"/featureflag/flags/{flag['id']}")).status_code == 200

        assert await _on(signed_in) == []
        assert (await _flag(signed_in))["people_count"] == 0


class TestWhetherItIsOn:
    async def test_for_a_person_who_is_a_target(self, signed_in: AsyncClient) -> None:
        await _open_flags(signed_in)
        flag = await _flag(signed_in)
        assert await _on(signed_in) == [], "nobody is a target yet"

        await _target(signed_in, flag, person_id=await _me(signed_in))
        assert await _on(signed_in) == ["new-board"]

        target_id = (await _targets(signed_in, flag))["items"][0]["id"]
        assert (await signed_in.delete(f"/featureflag/targets/{target_id}")).status_code == 200
        assert await _on(signed_in) == []

    async def test_for_everyone_working_in_a_project(self, signed_in: AsyncClient) -> None:
        project_id = await _atlas(signed_in)
        await _open_flags(signed_in)
        await _target(signed_in, await _flag(signed_in), project_id=project_id)

        assert await _on(signed_in, "ATL") == ["new-board"]
        assert await _on(signed_in) == [], "outside the project it is off"

    async def test_not_when_switched_off_and_the_targets_are_kept(
        self, signed_in: AsyncClient
    ) -> None:
        await _open_flags(signed_in)
        flag = await _flag(signed_in)
        await _target(signed_in, flag, person_id=await _me(signed_in))

        off = await signed_in.patch(f"/featureflag/flags/{flag['id']}", json={"enabled": False})

        assert await _on(signed_in) == []
        assert off.json()["people_count"] == 1
        await signed_in.patch(f"/featureflag/flags/{flag['id']}", json={"enabled": True})
        assert await _on(signed_in) == ["new-board"]

    async def test_code_asks_in_one_line(
        self, signed_in: AsyncClient, session: AsyncSession
    ) -> None:
        await _open_flags(signed_in)
        me = await _me(signed_in)
        await _target(signed_in, await _flag(signed_in), person_id=me)
        person_id = UUID(me)

        assert await feature_flags.is_enabled(session, "new-board", person_id=person_id)
        assert not await feature_flags.is_enabled(session, "never-made", person_id=person_id)
        assert not await feature_flags.is_enabled(session, "new-board", person_id=None)

    async def test_a_project_you_cannot_see_is_not_found(self, signed_in: AsyncClient) -> None:
        response = await signed_in.get("/features", params={"project": "NOPE"})

        assert response.status_code == 404

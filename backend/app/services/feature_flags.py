"""Feature flags: managing them, and asking whether one is on (CYLIST-219).

Code that gates a feature calls :func:`is_enabled`. A flag is on for a caller
when it is switched on and either they are one of its targets or the project
they are working in is. A key nobody has made is off, so code can ship before
its flag exists.

The management side has its own sign-in, one shared password — see
:mod:`app.models.feature_flag`.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, delete, exists, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import dummy_hash, verify_password
from app.auth.tokens import generate_token, hash_token, looks_like_token
from app.core.clock import now
from app.core.errors import (
    ConflictError,
    NotFoundError,
    Reason,
    UnprocessableRequestError,
)
from app.db import flush_or_refuse
from app.models.feature_flag import (
    FeatureFlag,
    FeatureFlagPassword,
    FeatureFlagSession,
    FeatureFlagTarget,
)
from app.models.person import Person, PersonKind
from app.models.project import Project
from app.services.commands.feature_flags import FlagCreate, FlagTargetAdd, FlagUpdate
from app.services.paging import PageRequest, Window, keyset

logger = logging.getLogger(__name__)

SESSION_TTL = timedelta(hours=12)


@dataclass(frozen=True)
class Reach:
    """How many people and projects a flag is on for."""

    people: int = 0
    projects: int = 0


# Signing in to the flag page.


async def sign_in(session: AsyncSession, password: str) -> str | None:
    """A new flag-page session's token, or ``None`` for a wrong password."""
    stored = await session.scalar(select(FeatureFlagPassword.password_hash).limit(1))
    if not await verify_password(password, stored or dummy_hash()):
        return None
    await session.execute(delete(FeatureFlagSession).where(FeatureFlagSession.expires_at <= now()))
    plaintext, digest = generate_token()
    session.add(FeatureFlagSession(token_hash=digest, expires_at=now() + SESSION_TTL))
    await session.flush()
    return plaintext


async def is_signed_in(session: AsyncSession, token: str) -> bool:
    if not looks_like_token(token):
        return False
    live = exists().where(
        FeatureFlagSession.token_hash == hash_token(token),
        FeatureFlagSession.expires_at > now(),
    )
    return bool(await session.scalar(select(live)))


async def sign_out(session: AsyncSession, token: str) -> None:
    await session.execute(
        delete(FeatureFlagSession).where(FeatureFlagSession.token_hash == hash_token(token))
    )


# Managing flags.


async def list_flags(session: AsyncSession, page: PageRequest) -> Window[FeatureFlag]:
    return await keyset(
        session, select(FeatureFlag), keys=[FeatureFlag.key, FeatureFlag.id], page=page
    )


async def get(session: AsyncSession, flag_id: UUID) -> FeatureFlag:
    flag = await session.get(FeatureFlag, flag_id)
    if flag is None:
        raise NotFoundError("No feature flag with that id.")
    return flag


async def create(session: AsyncSession, data: FlagCreate) -> FeatureFlag:
    taken = ConflictError(f"There is already a flag {data.key!r}.", reason=Reason.DUPLICATE_NAME)
    if await session.scalar(select(exists().where(FeatureFlag.key == data.key))):
        raise taken
    flag = FeatureFlag(key=data.key, description=data.description, enabled=True)
    session.add(flag)
    await flush_or_refuse(session, taken)
    logger.info("Feature flag created", extra={"context": {"flag": flag.key}})
    return flag


async def update(session: AsyncSession, flag: FeatureFlag, data: FlagUpdate) -> FeatureFlag:
    if data.enabled is not None:
        flag.enabled = data.enabled
    if data.description is not None:
        flag.description = data.description
    await session.flush()
    logger.info(
        "Feature flag changed", extra={"context": {"flag": flag.key, "enabled": flag.enabled}}
    )
    return flag


async def remove(session: AsyncSession, flag: FeatureFlag) -> None:
    logger.info("Feature flag deleted", extra={"context": {"flag": flag.key}})
    await session.delete(flag)
    await session.flush()


async def add_target(session: AsyncSession, flag: FeatureFlag, data: FlagTargetAdd) -> None:
    """Turn the flag on for a person or a project. Adding one twice is one target."""
    subject = (
        FeatureFlagTarget.person_id == data.person_id
        if data.person_id is not None
        else FeatureFlagTarget.project_id == data.project_id
    )
    if await session.scalar(select(exists().where(FeatureFlagTarget.flag_id == flag.id, subject))):
        return
    if data.person_id is not None:
        found = await session.scalar(
            select(exists().where(Person.id == data.person_id, _targetable_person()))
        )
        if not found:
            raise UnprocessableRequestError("There is nobody to turn a flag on for with that id.")
    else:
        found = await session.scalar(
            select(exists().where(Project.id == data.project_id, Project.archived_at.is_(None)))
        )
        if not found:
            raise UnprocessableRequestError("There is no open project with that id.")
    session.add(
        FeatureFlagTarget(flag_id=flag.id, person_id=data.person_id, project_id=data.project_id)
    )
    await flush_or_refuse(
        session,
        ConflictError("That was added a moment ago.", reason=Reason.CHANGED_CONCURRENTLY),
    )
    logger.info(
        "Feature flag target added",
        extra={
            "context": {
                "flag": flag.key,
                "person_id": str(data.person_id) if data.person_id else None,
                "project_id": str(data.project_id) if data.project_id else None,
            }
        },
    )


async def remove_target(session: AsyncSession, target_id: UUID) -> None:
    target = await session.get(FeatureFlagTarget, target_id)
    if target is None:
        raise NotFoundError("No flag target with that id.")
    await session.delete(target)
    await session.flush()
    logger.info("Feature flag target removed", extra={"context": {"target_id": str(target_id)}})


def _targetable_person() -> ColumnElement[bool]:
    """Who a flag can be turned on for: someone who could sign in and see it."""
    return (Person.kind == PersonKind.TEAM) & Person.archived_at.is_(None) & ~Person.is_agent


async def search_people(session: AsyncSession, q: str, page: PageRequest) -> Window[Person]:
    """People a flag can be turned on for, whose name holds ``q``."""
    return await keyset(
        session,
        select(Person).where(_targetable_person(), Person.name.icontains(q, autoescape=True)),
        keys=[Person.name, Person.id],
        page=page,
    )


async def search_projects(session: AsyncSession, q: str, page: PageRequest) -> Window[Project]:
    """Open projects whose name holds ``q``."""
    return await keyset(
        session,
        select(Project).where(
            Project.archived_at.is_(None), Project.name.icontains(q, autoescape=True)
        ),
        keys=[Project.name, Project.id],
        page=page,
    )


async def targets_among(
    session: AsyncSession, flag: FeatureFlag, subject_ids: Sequence[UUID]
) -> dict[UUID, UUID]:
    """Which of these people or projects the flag is on for: target id by theirs."""
    subject = func.coalesce(FeatureFlagTarget.person_id, FeatureFlagTarget.project_id)
    rows = await session.execute(
        select(subject, FeatureFlagTarget.id).where(
            FeatureFlagTarget.flag_id == flag.id,
            or_(
                FeatureFlagTarget.person_id.in_(subject_ids),
                FeatureFlagTarget.project_id.in_(subject_ids),
            ),
        )
    )
    return dict(rows.tuples().all())


async def list_targets(
    session: AsyncSession, flag: FeatureFlag, page: PageRequest
) -> Window[FeatureFlagTarget]:
    """Who the flag is on for, the last added first: ids are in order of making."""
    return await keyset(
        session,
        select(FeatureFlagTarget).where(FeatureFlagTarget.flag_id == flag.id),
        keys=[FeatureFlagTarget.id],
        page=page,
        descending=True,
    )


async def reaches(session: AsyncSession, flags: Iterable[FeatureFlag]) -> dict[UUID, Reach]:
    """How many each of these flags is on for. One on for nobody is left out."""
    rows = await session.execute(
        select(
            FeatureFlagTarget.flag_id,
            func.count(FeatureFlagTarget.person_id),
            func.count(FeatureFlagTarget.project_id),
        )
        .where(FeatureFlagTarget.flag_id.in_([flag.id for flag in flags]))
        .group_by(FeatureFlagTarget.flag_id)
    )
    return {flag_id: Reach(people, projects) for flag_id, people, projects in rows.tuples()}


async def target_names(
    session: AsyncSession, targets: Sequence[FeatureFlagTarget]
) -> dict[UUID, str]:
    """The name of each of these targets' person or project, by its id."""
    names: dict[UUID, str] = {}
    for model, ids in (
        (Person, {target.person_id for target in targets if target.person_id}),
        (Project, {target.project_id for target in targets if target.project_id}),
    ):
        if ids:
            rows = await session.execute(select(model.id, model.name).where(model.id.in_(ids)))
            names.update(dict(rows.tuples().all()))
    return names


# Asking.


def _on_for(person_id: UUID | None, project_id: UUID | None) -> ColumnElement[bool]:
    subjects = [
        column == value
        for column, value in (
            (FeatureFlagTarget.person_id, person_id),
            (FeatureFlagTarget.project_id, project_id),
        )
        if value is not None
    ]
    targeted = exists().where(FeatureFlagTarget.flag_id == FeatureFlag.id, or_(false(), *subjects))
    return FeatureFlag.enabled & targeted


async def enabled_keys(
    session: AsyncSession, *, person_id: UUID | None, project_id: UUID | None = None
) -> list[str]:
    """Every flag that is on for this person, working in this project."""
    return list(
        await session.scalars(
            select(FeatureFlag.key).where(_on_for(person_id, project_id)).order_by(FeatureFlag.key)
        )
    )


async def is_enabled(
    session: AsyncSession,
    key: str,
    *,
    person_id: UUID | None,
    project_id: UUID | None = None,
) -> bool:
    """Whether the feature ``key`` is on. The one line that gates a feature.

    ``project_id`` is the project the work is in, if it is in one; the caller
    must already have checked that the person may see it.
    """
    on = exists().where(FeatureFlag.key == key, _on_for(person_id, project_id))
    return bool(await session.scalar(select(on)))

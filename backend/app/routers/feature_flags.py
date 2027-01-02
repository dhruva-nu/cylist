"""Feature flags (CYLIST-219).

Two doors. ``/featureflag/…`` manages flags and is opened by the flag page's
own password, not by a Cylist credential: no session or token reaches it, and
its cookie reaches nothing else. ``/features`` is how the app asks which flags
are on, and takes an ordinary credential.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.paging import PageQuery
from app.auth.dependencies import require
from app.auth.principal import Principal
from app.auth.scopes import Scope
from app.auth.throttle import SignInThrottle
from app.config import Settings, app_settings
from app.core.errors import UnauthorizedError
from app.core.request_log import client_address
from app.db import SessionDependency
from app.models.feature_flag import FeatureFlag
from app.models.person import Person
from app.models.project import Project
from app.schemas.common import Acknowledged
from app.schemas.feature_flags import (
    EnabledFeatures,
    FlagCreate,
    FlagPage,
    FlagPersonPage,
    FlagProjectPage,
    FlagRead,
    FlagSignIn,
    FlagSubject,
    FlagTargetAdd,
    FlagTargetPage,
    FlagTargetRead,
    FlagUpdate,
)
from app.services import feature_flags, projects
from app.services.feature_flags import Reach
from app.services.paging import PageRequest

logger = logging.getLogger(__name__)

router = APIRouter(tags=["feature flags"])

THROTTLE_ACCOUNT = "\0featureflag"
"""The account bucket every guess at the flag password is charged to."""


async def flag_session(
    request: Request,
    session: AsyncSession = SessionDependency,
    settings: Settings = Depends(app_settings),
) -> None:
    """Admit only a browser signed in to the flag page."""
    cookie = request.cookies.get(settings.flag_cookie_name)
    if not cookie or not await feature_flags.is_signed_in(session, cookie):
        raise UnauthorizedError("Sign in with the feature flag password.")


MANAGE = [Depends(flag_session)]

NameQuery = Query(default="", max_length=100, description="Only those whose name holds this.")


async def resolved_flag(flag_id: UUID, session: AsyncSession = SessionDependency) -> FeatureFlag:
    return await feature_flags.get(session, flag_id)


def _flag_read(flag: FeatureFlag, reach: Reach) -> FlagRead:
    return FlagRead(
        id=flag.id,
        key=flag.key,
        description=flag.description,
        enabled=flag.enabled,
        people_count=reach.people,
        project_count=reach.projects,
    )


async def _read(session: AsyncSession, flag: FeatureFlag) -> FlagRead:
    reaches = await feature_flags.reaches(session, [flag])
    return _flag_read(flag, reaches.get(flag.id, Reach()))


async def _subjects(
    session: AsyncSession, flag: FeatureFlag, found: Sequence[Person] | Sequence[Project]
) -> list[FlagSubject]:
    on = await feature_flags.targets_among(session, flag, [each.id for each in found])
    return [FlagSubject(id=each.id, name=each.name, target_id=on.get(each.id)) for each in found]


@router.post(
    "/featureflag/session",
    response_model=Acknowledged,
    summary="Sign in to the feature flag page",
    responses={
        401: {"description": "Wrong password."},
        429: {"description": "Too many attempts; `Retry-After` says how long to wait."},
    },
)
async def sign_in_to_flags(
    body: FlagSignIn,
    request: Request,
    response: Response,
    session: AsyncSession = SessionDependency,
    settings: Settings = Depends(app_settings),
) -> Acknowledged:
    throttle: SignInThrottle = request.app.state.sign_in_throttle
    throttle.charge(address=client_address(request), account=THROTTLE_ACCOUNT)
    token = await feature_flags.sign_in(session, body.password)
    if token is None:
        logger.warning(
            "Feature flag sign-in refused",
            extra={"context": {"client": client_address(request)}},
        )
        raise UnauthorizedError("That password is not right.")
    response.set_cookie(
        settings.flag_cookie_name,
        token,
        max_age=int(feature_flags.SESSION_TTL.total_seconds()),
        httponly=True,
        secure=settings.is_deployed,
        samesite="strict",
        path=settings.session_cookie_path,
    )
    return Acknowledged()


@router.delete(
    "/featureflag/session",
    response_model=Acknowledged,
    summary="Sign out of the feature flag page",
)
async def sign_out_of_flags(
    request: Request,
    response: Response,
    session: AsyncSession = SessionDependency,
    settings: Settings = Depends(app_settings),
) -> Acknowledged:
    cookie = request.cookies.get(settings.flag_cookie_name)
    if cookie:
        await feature_flags.sign_out(session, cookie)
    response.delete_cookie(settings.flag_cookie_name, path=settings.session_cookie_path)
    return Acknowledged()


@router.get(
    "/featureflag/flags",
    response_model=FlagPage,
    dependencies=MANAGE,
    summary="List feature flags",
)
async def list_flags(
    page: PageRequest = PageQuery, session: AsyncSession = SessionDependency
) -> FlagPage:
    window = await feature_flags.list_flags(session, page)
    reaches = await feature_flags.reaches(session, window.rows)
    return FlagPage(
        items=[_flag_read(flag, reaches.get(flag.id, Reach())) for flag in window.rows],
        next=window.next,
    )


@router.post(
    "/featureflag/flags",
    response_model=FlagRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=MANAGE,
    summary="Add a feature flag",
    responses={409: {"description": "That key is taken."}},
)
async def create_flag(body: FlagCreate, session: AsyncSession = SessionDependency) -> FlagRead:
    return await _read(session, await feature_flags.create(session, body))


@router.patch(
    "/featureflag/flags/{flag_id}",
    response_model=FlagRead,
    dependencies=MANAGE,
    summary="Switch a flag on or off, or reword it",
)
async def update_flag(
    body: FlagUpdate,
    flag: FeatureFlag = Depends(resolved_flag),
    session: AsyncSession = SessionDependency,
) -> FlagRead:
    return await _read(session, await feature_flags.update(session, flag, body))


@router.delete(
    "/featureflag/flags/{flag_id}",
    response_model=Acknowledged,
    dependencies=MANAGE,
    summary="Delete a feature flag",
)
async def delete_flag(
    flag: FeatureFlag = Depends(resolved_flag), session: AsyncSession = SessionDependency
) -> Acknowledged:
    await feature_flags.remove(session, flag)
    return Acknowledged()


@router.post(
    "/featureflag/flags/{flag_id}/targets",
    response_model=FlagRead,
    dependencies=MANAGE,
    summary="Turn a flag on for a person or a project",
)
async def add_flag_target(
    body: FlagTargetAdd,
    flag: FeatureFlag = Depends(resolved_flag),
    session: AsyncSession = SessionDependency,
) -> FlagRead:
    await feature_flags.add_target(session, flag, body)
    return await _read(session, flag)


@router.delete(
    "/featureflag/targets/{target_id}",
    response_model=Acknowledged,
    dependencies=MANAGE,
    summary="Turn a flag off for one person or project",
)
async def remove_flag_target(
    target_id: UUID, session: AsyncSession = SessionDependency
) -> Acknowledged:
    await feature_flags.remove_target(session, target_id)
    return Acknowledged()


@router.get(
    "/featureflag/flags/{flag_id}/targets",
    response_model=FlagTargetPage,
    dependencies=MANAGE,
    summary="Who a flag is on for, the last added first",
)
async def list_flag_targets(
    flag: FeatureFlag = Depends(resolved_flag),
    page: PageRequest = PageQuery,
    session: AsyncSession = SessionDependency,
) -> FlagTargetPage:
    window = await feature_flags.list_targets(session, flag, page)
    names = await feature_flags.target_names(session, window.rows)
    return FlagTargetPage(
        items=[
            FlagTargetRead(
                id=target.id,
                person_id=target.person_id,
                project_id=target.project_id,
                name=names.get(target.person_id or target.project_id, ""),  # type: ignore[arg-type]
            )
            for target in window.rows
        ],
        next=window.next,
    )


@router.get(
    "/featureflag/flags/{flag_id}/people",
    response_model=FlagPersonPage,
    dependencies=MANAGE,
    summary="Search the people a flag can be turned on for",
)
async def search_flag_people(
    q: str = NameQuery,
    flag: FeatureFlag = Depends(resolved_flag),
    page: PageRequest = PageQuery,
    session: AsyncSession = SessionDependency,
) -> FlagPersonPage:
    window = await feature_flags.search_people(session, q, page)
    return FlagPersonPage(items=await _subjects(session, flag, window.rows), next=window.next)


@router.get(
    "/featureflag/flags/{flag_id}/projects",
    response_model=FlagProjectPage,
    dependencies=MANAGE,
    summary="Search the projects a flag can be turned on for",
)
async def search_flag_projects(
    q: str = NameQuery,
    flag: FeatureFlag = Depends(resolved_flag),
    page: PageRequest = PageQuery,
    session: AsyncSession = SessionDependency,
) -> FlagProjectPage:
    window = await feature_flags.search_projects(session, q, page)
    return FlagProjectPage(items=await _subjects(session, flag, window.rows), next=window.next)


@router.get(
    "/features",
    response_model=EnabledFeatures,
    summary="The feature flags that are on for you",
)
async def read_features(
    project: str | None = Query(
        default=None,
        description="The project being worked in, by key or id. Adds the flags on for it.",
        examples=["ATL"],
    ),
    principal: Principal = Depends(require(Scope.READ)),
    session: AsyncSession = SessionDependency,
) -> EnabledFeatures:
    project_id = None
    if project is not None:
        project_id = (await projects.resolve_reachable(session, project, principal)).id
    keys = await feature_flags.enabled_keys(
        session, person_id=principal.person_id, project_id=project_id
    )
    return EnabledFeatures(keys=keys)

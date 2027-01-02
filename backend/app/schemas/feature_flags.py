"""Bodies and responses for feature flags (CYLIST-219)."""

from __future__ import annotations

from uuid import UUID

from pydantic import Field

from app.schemas.common import Page, Schema
from app.services.commands.feature_flags import FlagCreate, FlagTargetAdd, FlagUpdate

__all__ = [
    "EnabledFeatures",
    "FlagCreate",
    "FlagPage",
    "FlagPersonPage",
    "FlagProjectPage",
    "FlagRead",
    "FlagSignIn",
    "FlagSubject",
    "FlagTargetAdd",
    "FlagTargetPage",
    "FlagTargetRead",
    "FlagUpdate",
]


class FlagSignIn(Schema):
    password: str = Field(min_length=1, max_length=256)


class FlagTargetRead(Schema):
    id: UUID
    person_id: UUID | None
    project_id: UUID | None
    name: str = Field(description="The person's or the project's name.")


class FlagRead(Schema):
    id: UUID
    key: str
    description: str
    enabled: bool
    people_count: int = Field(description="How many people it is on for by name.")
    project_count: int = Field(description="How many projects it is on for.")


class FlagPage(Page[FlagRead]):
    pass


class FlagTargetPage(Page[FlagTargetRead]):
    pass


class FlagSubject(Schema):
    """Someone or something a flag can be turned on for. A name and an id only:
    the flag page's password is shared, so it is told nothing more."""

    id: UUID
    name: str
    target_id: UUID | None = Field(
        description="The target that turns this flag on for them; null where it is not."
    )


class FlagPersonPage(Page[FlagSubject]):
    pass


class FlagProjectPage(Page[FlagSubject]):
    pass


class EnabledFeatures(Schema):
    keys: list[str] = Field(description="The flags that are on for the caller.")

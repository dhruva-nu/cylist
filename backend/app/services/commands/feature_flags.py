"""The commands the feature-flag service takes."""

from __future__ import annotations

from typing import Self
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from app.models.feature_flag import FLAG_DESCRIPTION_MAX_LENGTH, FLAG_KEY_MAX_LENGTH
from app.services.commands.base import Command

FLAG_KEY_PATTERN = r"^[a-z0-9]+([._-][a-z0-9]+)*$"


def _not_blank(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("must not be blank")
    return stripped


class FlagCreate(Command):
    key: str = Field(
        max_length=FLAG_KEY_MAX_LENGTH,
        pattern=FLAG_KEY_PATTERN,
        description="What code asks for: lower-case words joined by `.`, `_` or `-`.",
        examples=["new-board"],
    )
    description: str = Field(min_length=1, max_length=FLAG_DESCRIPTION_MAX_LENGTH)

    @field_validator("description")
    @classmethod
    def _strip(cls, value: str) -> str:
        return _not_blank(value)


class FlagUpdate(Command):
    enabled: bool | None = None
    description: str | None = Field(
        default=None, min_length=1, max_length=FLAG_DESCRIPTION_MAX_LENGTH
    )

    @field_validator("description")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return None if value is None else _not_blank(value)


class FlagTargetAdd(Command):
    person_id: UUID | None = None
    project_id: UUID | None = None

    @model_validator(mode="after")
    def _one_subject(self) -> Self:
        if (self.person_id is None) == (self.project_id is None):
            raise ValueError("name a person or a project, not both")
        return self

"""The commands for running team agents on our own servers."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, SecretStr, StringConstraints

from app.models.server_run import BRANCH_MAX_LENGTH, REPO_URL_MAX_LENGTH
from app.services.commands.base import Command

SECRET_MIN_LENGTH = 20
SECRET_MAX_LENGTH = 500

RepoUrl = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        max_length=REPO_URL_MAX_LENGTH,
        # Nothing but owner and name: a user, port or query in it would change
        # where the token is sent.
        pattern=r"^https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+$",
    ),
]
Branch = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=BRANCH_MAX_LENGTH,
        # Given to git as an argument, so it may not start like an option.
        pattern=r"^[A-Za-z0-9_][A-Za-z0-9._/-]*$",
    ),
]
Secret = Annotated[SecretStr, Field(min_length=SECRET_MIN_LENGTH, max_length=SECRET_MAX_LENGTH)]


class ProjectServerSave(Command):
    """Where a project's agents work on the server, and whether they may."""

    enabled: bool = True
    repo_url: RepoUrl = Field(examples=["https://github.com/acme/atlas"])
    base_branch: Branch = Field(default="main", description="What a card's branch starts from.")
    repo_token: Secret | None = Field(
        default=None,
        description=(
            "A GitHub token for this repository alone, which may read and push it. Never "
            "shown again. Left out, the one already saved is kept, unless the repository changed."
        ),
    )


class AgentCredentialSave(Command):
    api_key: Secret = Field(description="Your own API key. Never shown again.")


class ServerRunFailed(Command):
    error: str = Field(min_length=1, max_length=2000)

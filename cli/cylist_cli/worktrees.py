"""Where an agent works: a git worktree and a branch for each card.

One per card rather than one per run, so the coding agent finds what the UX
agent left. Outside the repository, so nothing an agent does shows up in the
checkout its owner is using.
"""

from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass
from pathlib import Path

from cylist_cli import system
from cylist_cli.errors import CylistError


@dataclass(frozen=True)
class Worktree:
    repo: Path
    path: Path
    branch: str
    base: str
    """The commit the branch was at when this run began."""
    fresh: bool
    """Whether this run made it."""

    def changed(self) -> bool:
        """Whether it holds anything: uncommitted files, or commits of its own."""
        return bool(_git(self.path, "status", "--porcelain")) or (
            _git(self.path, "rev-parse", "HEAD") != self.base
        )

    def tidy(self) -> bool:
        """Take it away again if this run made it and left nothing in it."""
        if not self.fresh or self.changed():
            return False
        _git(self.repo, "worktree", "remove", str(self.path))
        _git(self.repo, "branch", "-d", self.branch)
        return True


def repository(start: Path) -> Path:
    try:
        return Path(_git(start, "rev-parse", "--show-toplevel"))
    except CylistError as exc:
        raise CylistError(
            f"{start} is not in a git repository. Agents work in a worktree of one: "
            "run this inside it, or name it with --repo."
        ) from exc


def prepare(repo: Path, reference: str, base: str) -> Worktree:
    """The card's worktree, made from ``base`` if there is none yet."""
    branch = f"agent/{reference.lower()}"
    digest = hashlib.sha256(str(repo).encode()).hexdigest()[:8]
    path = system.state_dir() / "worktrees" / f"{repo.name}-{digest}" / reference.lower()
    if path.exists():
        found = _git(path, "rev-parse", "--abbrev-ref", "HEAD")
        if found != branch:
            raise CylistError(f"{path} is on {found}, not {branch}. Move it or switch it back.")
        return Worktree(repo, path, branch, _git(path, "rev-parse", "HEAD"), fresh=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    if _git(repo, "branch", "--list", branch):
        _git(repo, "worktree", "add", str(path), branch)
        fresh = False
    else:
        _git(repo, "worktree", "add", "--no-track", "-b", branch, str(path), base)
        fresh = True
    return Worktree(repo, path, branch, _git(path, "rev-parse", "HEAD"), fresh=fresh)


def _git(where: Path, *args: str) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - fixed program, no shell
            ["git", "-C", str(where), *args],  # noqa: S607 - whichever git is theirs
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise CylistError(f"Could not run git: {exc.strerror or exc}.") from exc
    if done.returncode != 0:
        raise CylistError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout.strip()

"""The repository on the server: a main copy, somebody's clone for a card, and
getting the work out of it again.

Two directories, trusted differently:

* The **main copy** is bare, and only ever written here. The repository's token
  is used in it and nowhere else.
* A **clone** is where an agent has worked, so its configuration, hooks and
  files are whatever that agent left. Git run *inside* it can be made to run a
  program, so nothing holding the token ever does that: :func:`collect` fetches
  *from* it instead, which git keeps safe for a repository nobody vouches for
  (see SECURITY in git-upload-pack(1)).
"""

from __future__ import annotations

import base64
import contextlib
import os
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from cylist_cli.errors import CylistError
from cylist_cli.worktrees import Worktree, git

if sys.platform != "win32":
    import fcntl

_INERT = (
    "-c",
    f"core.hooksPath={os.devnull}",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "commit.gpgSign=false",
)
"""For our own git in a clone: an agent's hooks are for its own commits."""


def branch_of(reference: str) -> str:
    return f"agent/{reference.lower()}"


# --- The main copy ----------------------------------------------------------------


@dataclass(frozen=True)
class MainCopy:
    path: Path
    url: str
    token: str

    def update(self) -> None:
        """Have every branch as it is at the remote now, from nothing if need be."""
        with self._locked():
            if not (self.path / "HEAD").exists():
                git(self.path, "init", "--quiet", "--bare", env=_clean_env())
            git(
                self.path,
                *("fetch", "--quiet", "--prune", "--no-tags", "--no-auto-gc"),
                *(self.url, "+refs/heads/*:refs/heads/*"),
                env=self._signed_in(),
            )

    def collect(self, clone: Path, branch: str, base: str, run_id: str) -> bool:
        """Push what a clone's branch has that the remote has not. Whether there was any.

        Never forced: if somebody else pushed to the branch meanwhile it is
        refused, and the next run on the clone merges the two.
        """
        kept = f"refs/cylist/{run_id}"
        with self._locked():
            # An agent that never started may have left no clone, or no branch.
            if not (clone / ".git").exists() or not git(
                self.path, "ls-remote", str(clone), f"refs/heads/{branch}", env=_clean_env()
            ):
                return False
            try:
                git(
                    self.path,
                    *("-c", "fetch.fsckObjects=true"),
                    *("fetch", "--quiet", "--no-tags", "--no-auto-gc"),
                    *(str(clone), f"+refs/heads/{branch}:{kept}"),
                    env=_clean_env(),
                )
                known = branch if self._has(branch) else base
                new = git(
                    self.path,
                    *("rev-list", "--count", kept, f"^refs/heads/{known}"),
                    env=_clean_env(),
                )
                if new == "0":
                    return False
                git(
                    self.path,
                    *("push", "--quiet", self.url, f"{kept}:refs/heads/{branch}"),
                    env=self._signed_in(),
                )
                git(self.path, "update-ref", f"refs/heads/{branch}", kept, env=_clean_env())
                return True
            finally:
                with contextlib.suppress(CylistError):
                    git(self.path, "update-ref", "-d", kept, env=_clean_env())

    def _has(self, branch: str) -> bool:
        return bool(git(self.path, "branch", "--list", branch, env=_clean_env()))

    def _signed_in(self) -> dict[str, str]:
        """The token as a header for this address alone, and out of the arguments
        and the stored configuration, where other programs could read it."""
        basic = base64.b64encode(f"x-access-token:{self.token}".encode()).decode()
        return {
            **_clean_env(),
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"http.{self.url}.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        }

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        """Two of a project's runs may start or end at the same moment."""
        self.path.mkdir(parents=True, exist_ok=True)
        with (self.path / "cylist.lock").open("w") as lock:
            if sys.platform != "win32":
                fcntl.flock(lock, fcntl.LOCK_EX)
            _unlock(self.path)
            yield


def _clean_env() -> dict[str, str]:
    """Nobody's settings but git's own defaults, and nobody to ask for a password."""
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
    }


# --- A clone ----------------------------------------------------------------------


@dataclass(frozen=True)
class Opened:
    tree: Worktree
    diverged: bool
    """Whether the pushed branch has work this clone could not take in."""


def open_clone(main: Path, path: Path, reference: str, base: str, env: Mapping[str, str]) -> Opened:
    """The clone on the card's branch, with what has been pushed there since.

    Made from the main copy if there is none, with files of its own rather than
    linked ones: an agent can write to what it owns. Uncommitted files stay.
    """
    branch = branch_of(reference)
    fresh = not (path / ".git").exists()
    path.mkdir(parents=True, exist_ok=True)

    def run(*args: str) -> str:
        return git(path, *_INERT, *args, env=env)

    def commit(ref: str) -> str | None:
        with contextlib.suppress(CylistError):
            return run("rev-parse", "--quiet", "--verify", f"{ref}^{{commit}}")
        return None

    if fresh:
        run("init", "--quiet")
    # One run at a time has a card, so a lock here is from one that was killed.
    _unlock(path / ".git")
    run("config", "remote.origin.url", str(main))
    run("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
    run("fetch", "--quiet", "--prune", "--no-tags", "origin")

    pushed = commit(f"refs/remotes/origin/{branch}")
    diverged = False
    if commit(f"refs/heads/{branch}") is None:
        start = pushed or commit(f"refs/remotes/origin/{base}")
        if start is None:
            raise CylistError(f"The repository has no branch called {base}.")
        run("checkout", "--quiet", "--no-track", "-b", branch, start)
    else:
        if run("rev-parse", "--abbrev-ref", "HEAD") != branch:
            run("checkout", "--quiet", branch)
        if pushed and run("rev-list", "--count", pushed, "^HEAD") != "0":
            try:
                run("merge", "--quiet", "--no-edit", pushed)
            except CylistError:
                diverged = True
                with contextlib.suppress(CylistError):
                    run("merge", "--abort")
    return Opened(
        Worktree(main, path, branch, run("rev-parse", "HEAD"), fresh=fresh, pushed_after=True),
        diverged,
    )


def commit_rest(tree: Worktree, message: str, env: Mapping[str, str]) -> bool:
    """Commit what an agent left uncommitted, so that it is pushed with the rest.

    Not in the middle of a merge or on another branch: what is there then is
    not something anybody meant to hand on. Whether anything was committed.
    """

    def run(*args: str) -> str:
        return git(tree.path, *_INERT, *args, env=env)

    if run("rev-parse", "--abbrev-ref", "HEAD") != tree.branch or run("ls-files", "--unmerged"):
        return False
    run("add", "--all")
    if not run("diff", "--cached", "--name-only"):
        return False
    run("commit", "--quiet", "--no-verify", "-m", message)
    return True


def _unlock(git_dir: Path) -> None:
    """Take away the lock files of a git that was killed, which would stop every
    later one. Only where nothing else can be using the repository."""
    for lock in (*git_dir.glob("*.lock"), *(git_dir / "refs").rglob("*.lock")):
        if lock.name != "cylist.lock":
            lock.unlink(missing_ok=True)

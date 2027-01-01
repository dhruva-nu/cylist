"""One run of a team agent on our own servers, in three steps.

Each step is a container of its own, one after the other, because each may
hold only some of the secrets:

``fetch``
    has the repository's token. Brings the main copy up to date, and never
    looks at the clone.
``play``
    has the model's key. Opens the clone and plays the agent there, with the
    same code as ``cylist runner``. Whatever the agent finds in its container,
    the repository's token is not there.
``push``
    has the repository's token. Pushes what the agent committed, opens a draft
    pull request, and only then says the run is over: the next agent may start
    at once, and starts from what was pushed.

A step says how it went with the run, not only with its exit status: ``fetch``
stops the run where it fails, and ``play`` leaves the outcome for ``push``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import tempfile
import threading
import time
import traceback
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

from cylist_cli import clones, output, team_runner
from cylist_cli.context import Context
from cylist_cli.errors import ApiError, CylistError
from cylist_cli.harnesses import HARNESSES, Harness
from cylist_cli.presence import narrate
from cylist_cli.session_link import in_thread
from cylist_cli.team_runner import ERROR_MAX, HANDOVER_MAX, Outcome

BEAT_SECONDS = 30.0
FINISH_TRIES = 8
FINISH_WAIT = 10.0
"""Seconds between tries to say a run is over. Together longer than a deploy."""

GITHUB = "https://github.com/"
GITHUB_API = "https://api.github.com"

Json = dict[str, Any]


@dataclass(frozen=True)
class Job:
    """What the dispatcher was handed for this run, less its secrets, and where
    its container has everything."""

    claimed: Json
    main: Path
    clone: Path
    scratch: Path
    """For this run alone, and gone after it: the agent's home, and the outcome."""

    @classmethod
    def load(cls) -> Job:
        """From ``CYLIST_JOB`` and the directories named beside it."""
        where = Path(os.environ.get("CYLIST_JOB", "/job/job.json"))
        try:
            claimed = json.loads(where.read_text())
        except (OSError, ValueError) as exc:
            raise CylistError(f"Cannot read the job at {where}: {exc}") from exc
        scratch = Path(os.environ.get("CYLIST_SCRATCH", "/work/scratch"))
        clone = Path(os.environ.get("CYLIST_CLONE", "/work/clone"))
        reads_only = not team_runner.WRITING & set(claimed.get("agent", {}).get("abilities") or [])
        if claimed["run"].get("flow_id") and reads_only:
            # It may have company, and opening the card's clone is not for two at once.
            clone = scratch / "clone"
        return cls(
            claimed,
            main=Path(os.environ.get("CYLIST_MAIN", "/work/main")),
            clone=clone,
            scratch=scratch,
        )

    @property
    def run_id(self) -> str:
        return str(self.claimed["run"]["id"])

    @property
    def reference(self) -> str:
        return str(self.claimed["run"]["task_reference"])

    @property
    def branch(self) -> str:
        return clones.branch_of(self.reference)

    @property
    def repo_url(self) -> str:
        return str(self.claimed["repo"]["url"])

    @property
    def base(self) -> str:
        return str(self.claimed["repo"]["base_branch"])

    @property
    def outcome(self) -> Path:
        return self.scratch / "outcome.json"

    def main_copy(self) -> clones.MainCopy:
        return clones.MainCopy(self.main, self.repo_url, _secret("CYLIST_REPO_TOKEN"))


def _secret(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise CylistError(f"{name} is not set.")
    return value


# --- Fetch ---------------------------------------------------------------------------


def fetch(ctx: Context, job: Job) -> None:
    """Raises :class:`CylistError`, having failed the run with it."""
    try:
        with _beating(ctx, job):
            job.main_copy().update()
    except CylistError as exc:
        said = f"The repository could not be fetched. {exc.message}"
        _finish(ctx, job, Outcome("failed", error=said))
        raise


# --- Play ----------------------------------------------------------------------------


def play(ctx: Context, job: Job) -> None:
    """Never raises for a run that went wrong: ``push`` has still to be reached."""
    try:
        ended = asyncio.run(_play(ctx, job))
    except CylistError as exc:
        ended = Outcome("failed", error=_explained(exc.message, job))
    except Exception:
        # For whoever runs the server; the card is told only that it happened.
        traceback.print_exc()
        ended = Outcome("failed", error="The runner on the server stopped unexpectedly.")
    job.scratch.mkdir(parents=True, exist_ok=True)
    job.outcome.write_text(json.dumps(asdict(ended)))
    output.echo(f"{job.reference}: {ended.state}{f'. {ended.error}' if ended.error else ''}")


def _explained(said: str, job: Job) -> str:
    # ACP's own words for it, from either harness. There is no login to go and
    # do on the server, so it can only be the key.
    if "Authentication required" not in said:
        return said
    return (
        f"The API key for {job.claimed['run']['harness']} was not accepted. "
        "Check it under Agents, Server."
    )


async def _play(ctx: Context, job: Job) -> Outcome:
    run, agent = job.claimed["run"], job.claimed["agent"]
    harness = HARNESSES.get(str(run["harness"]))
    if harness is None:
        raise CylistError(f"This server's runner cannot play {run['harness']}.")
    env = agent_environment(job, harness, _secret("CYLIST_AGENT_KEY"))
    with _beating(ctx, job):
        opened = await in_thread(
            clones.open_clone, job.main, job.clone, job.reference, job.base, env
        )
    notes = []
    if opened.diverged:
        notes.append(
            f"Somebody else's work on this branch is at `origin/{job.branch}` and conflicts "
            "with what is here. Merge it before anything else, or this cannot be pushed."
        )
    limit = float(job.claimed["time_limit_seconds"])
    with tempfile.TemporaryDirectory(prefix="skills-", dir=job.scratch) as skill_dir:
        try:
            async with asyncio.timeout(limit) as clock:
                ended = await team_runner.play(
                    ctx, job.claimed, harness, opened.tree, Path(skill_dir), env=env, notes=notes
                )
        except TimeoutError:
            if not clock.expired():
                raise
            return Outcome(
                "failed", error=f"The run reached its limit of {limit / 60:.0f} minutes."
            )
    if ended.state == "done" and "edit_files" in (agent.get("abilities") or []):
        message = f"{job.reference}: work by the {agent['name']} agent"
        await in_thread(clones.commit_rest, opened.tree, message, env)
    return ended


def agent_environment(job: Job, harness: Harness, key: str) -> dict[str, str]:
    """All the agent's processes are given. Built up rather than cut down, so a
    variable this container is given later is not the agent's by accident."""
    home = job.scratch / "home"
    home.mkdir(parents=True, exist_ok=True)
    who = f"{job.claimed['agent']['name']} agent"
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "LANG": "C.UTF-8",
        "HOME": str(home),
        "CYLIST_TASK": "",
        "CYLIST_PRESENCE": "off",
        "GIT_TERMINAL_PROMPT": "0",
        **{f"GIT_{role}_NAME": who for role in ("AUTHOR", "COMMITTER")},
        **{f"GIT_{role}_EMAIL": "agents@cylist.invalid" for role in ("AUTHOR", "COMMITTER")},
        **harness.signed_in(key),
    }


# --- Push ----------------------------------------------------------------------------


def push(ctx: Context, job: Job, github: httpx.BaseTransport | None = None) -> None:
    """Push the work, whatever became of the run, and say the run is over.

    A run that failed may have committed something worth keeping, and whoever
    has it done again may be somebody else, with a clone of their own.
    """
    ended = _left_by_play(job)
    try:
        with _beating(ctx, job):
            main = job.main_copy()
            if main.collect(job.clone, job.branch, job.base, job.run_id):
                note = f"The work is pushed to branch `{job.branch}`."
                if ended.state == "done":
                    note += f" {_pull_request(ctx, job, main.token, github)}"
                ended.handover = _with_note(ended.handover, note)
    except CylistError as exc:
        kept = f"The work could not be pushed, and is kept on the server. {exc.message}"
        ended = Outcome("failed", ended.handover, " ".join(filter(None, (ended.error, kept))))
    _finish(ctx, job, ended)


def _left_by_play(job: Job) -> Outcome:
    try:
        left = json.loads(job.outcome.read_text())
        return Outcome(
            "done" if left["state"] == "done" else "failed", left["handover"], left["error"]
        )
    except (OSError, ValueError, KeyError, TypeError):
        return Outcome("failed", error="The runner on the server stopped before the agent did.")


def _with_note(handover: str | None, note: str) -> str | None:
    if not handover:
        return handover
    return f"{handover[: HANDOVER_MAX - len(note) - 2]}\n\n{note}"


def _pull_request(ctx: Context, job: Job, token: str, transport: httpx.BaseTransport | None) -> str:
    """Have a pull request for the branch, on the card too. What to say of it.

    Not having one is no reason to fail: the work is pushed, and a person can
    open it. The token may not be allowed to, or the plan not have drafts.
    """
    try:
        task = ctx.client.get(f"/tasks/{job.reference}")
        url = _open_draft(job, token, str(task.get("title") or ""), transport)
        refs = task.get("pr_refs") or []
        if url not in [ref.get("url") for ref in refs]:
            ctx.client.patch(f"/tasks/{job.reference}", {"pr_refs": [*refs, {"url": url}]})
    except (CylistError, httpx.HTTPError) as exc:
        said = exc.message if isinstance(exc, CylistError) else str(exc)
        output.warn(f"  No pull request: {said}")
        return f"It has no pull request yet: {said}"
    return f"Its pull request is {url}."


def _open_draft(job: Job, token: str, title: str, transport: httpx.BaseTransport | None) -> str:
    if not job.repo_url.startswith(GITHUB):
        raise CylistError("The repository is not on GitHub.")
    repository = job.repo_url.removeprefix(GITHUB).removesuffix(".git")
    with httpx.Client(
        base_url=GITHUB_API,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        timeout=30,
        transport=transport,
    ) as http:
        head = f"{repository.partition('/')[0]}:{job.branch}"
        found = _answer(
            http.get(f"/repos/{repository}/pulls", params={"head": head, "state": "open"})
        )
        if found:
            return str(found[0]["html_url"])
        agent = job.claimed["agent"]["name"]
        made = _answer(
            http.post(
                f"/repos/{repository}/pulls",
                json={
                    "title": f"{job.reference}: {title}"[:250],
                    "head": job.branch,
                    "base": job.base,
                    "body": f"Work on {job.reference} by the {agent} agent, run by Cylist.",
                    "draft": True,
                },
            )
        )
        return str(made["html_url"])


def _answer(response: httpx.Response) -> Any:
    if response.is_success:
        return response.json()
    try:
        said = str(response.json().get("message") or "")
    except (ValueError, AttributeError):
        said = ""
    raise CylistError(f"GitHub answered {response.status_code}. {said}".strip())


# --- Telling Cylist ------------------------------------------------------------------


@contextlib.contextmanager
def _beating(ctx: Context, job: Job) -> Iterator[None]:
    """Say the run is alive through work that has no agent to say it: a first
    fetch of a large repository outlasts the silence a run is allowed."""
    over = threading.Event()

    def beat() -> None:
        while not over.wait(BEAT_SECONDS):
            with contextlib.suppress(CylistError):
                ctx.client.post(f"/agent-runs/{job.run_id}/beat")

    beater = threading.Thread(target=beat, daemon=True)
    ctx.client  # noqa: B018 - built here, so that two threads do not both build it
    beater.start()
    try:
        yield
    finally:
        over.set()
        beater.join()


def _finish(ctx: Context, job: Job, ended: Outcome) -> None:
    """Say how it went, and keep at it: a server being deployed is back shortly,
    and what the agent handed over is nowhere else."""
    error = narrate.redact(ended.error)[:ERROR_MAX] if ended.error else None
    said = {"state": ended.state, "handover": ended.handover, "error": error}
    for tries_left in reversed(range(FINISH_TRIES)):
        try:
            ctx.client.post(f"/agent-runs/{job.run_id}/finish", said)
            return
        except ApiError as exc:
            if exc.status_code < httpx.codes.INTERNAL_SERVER_ERROR:
                # It is over already. The board had its say first.
                output.warn(f"  {exc.message}")
                return
            problem = exc.message
        except CylistError as exc:
            problem = exc.message
        output.warn(f"  Could not report the run: {problem}")
        if tries_left:
            time.sleep(FINISH_WAIT)
    raise CylistError("Cylist could not be told how the run went.")

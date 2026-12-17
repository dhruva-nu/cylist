"""What voice can do in Cylist, in Cylist's terms, with no voice vendor in it.

The brain's tools call into a :class:`Desk`, one per session, and say what it
returns. A desk never changes anything: it works out *where* the page should
go, and the page goes there as the person signed in. So nothing here needs
Cylist's API, a key, or Voqalize — swapping the voice layer leaves this file as
it is (see the plan: Product / Goals / "Voice control plan").

Every answer a tool gives the model starts ``Done:`` or ``NOT DONE:``, and the
model may say only what that answer says happened (docs.voqalize.com/rules,
"The tool result is the script").
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

COMMANDS: dict[str, Any] = json.loads(
    (Path(__file__).parent / "commands.json").read_text(encoding="utf-8")
)
AREAS: dict[str, dict[str, Any]] = {area["id"]: area for area in COMMANDS["areas"]}
AREA_IDS: tuple[str, ...] = tuple(AREAS)

_PROJECT_PATH = re.compile(r"^/p/([A-Za-z][A-Za-z0-9]{1,5})(?:/|$)")
_TOKENS = re.compile(r"[^A-Z0-9]+")


@dataclass(frozen=True, slots=True)
class Project:
    key: str
    name: str


@dataclass(frozen=True, slots=True)
class Go:
    """Open this address in the page."""

    path: str


@dataclass(frozen=True, slots=True)
class OpenCard:
    """Open this card over whatever page is showing."""

    project: str
    reference: str


@dataclass(frozen=True, slots=True)
class Answer:
    """What a tool tells the model, and what the page should do, if anything."""

    line: str
    act: Go | OpenCard | None = None

    @property
    def done(self) -> bool:
        return self.act is not None


def projects_from_init(init: dict[str, Any]) -> list[Project]:
    """The projects the backend said this person is on. Anything malformed is
    skipped rather than trusted: init is ours, but a bad row must not end a call."""
    found: list[Project] = []
    for row in init.get("projects") or []:
        if isinstance(row, dict) and isinstance(row.get("key"), str):
            key: str = row["key"]
            name = row.get("name")
            found.append(Project(key=key.upper(), name=name if isinstance(name, str) else key))
    return found


def spell(reference: str) -> str:
    """A reference as it should be read aloud: a short key letter by letter,
    numbers whole. ``ATL-41`` becomes ``A T L 41`` so the voice does not try to
    pronounce it; ``CYLIST-G14`` becomes ``CYLIST G 14``, a key long enough to
    be a word staying one."""
    head, _, rest = reference.partition("-")
    spoken = " ".join(head) if len(head) <= 4 else head
    for part in rest.split("-") if rest else []:
        spoken += " " + re.sub(r"^G(\d+)$", r"G \1", part)
    return spoken


@dataclass
class Desk:
    """One session's view of Cylist: who is on which projects, and where the
    page is now. The page reports the address after every navigation; nothing
    else is remembered about the screen."""

    projects: list[Project]
    person_id: str | None = None
    path: str = "/"
    last_failure: str | None = field(default=None)

    # ─── Where the page is ──────────────────────────────────────────────

    def page_changed(self, path: str) -> None:
        if path.startswith("/"):
            self.path = path
            self.last_failure = None

    def command_failed(self, detail: str) -> None:
        self.last_failure = detail[:200]

    def current_project(self) -> Project | None:
        match = _PROJECT_PATH.match(self.path)
        if match is not None:
            return self._by_key(match.group(1))
        if len(self.projects) == 1:
            return self.projects[0]
        return None

    def where(self) -> str:
        project = self.current_project()
        here = f"The page is at {self.path}."
        if project is not None:
            here += f" The current project is {project.name} ({project.key})."
        else:
            here += " No project is open."
        if self.last_failure:
            here += f" The last command failed: {self.last_failure}"
        return here

    # ─── The commands ───────────────────────────────────────────────────

    def open_area(self, area: str, project: str = "") -> Answer:
        spec = AREAS.get(area)
        if spec is None:
            return Answer(f"NOT DONE: there is no {area} page. Pages: {', '.join(AREA_IDS)}.")
        if not spec["project"]:
            return Answer(f"Done: opened {spec['label']}.", Go(spec["path"]))
        found = self._project_or_refusal(project)
        if isinstance(found, str):
            return Answer(found)
        path = spec["path"].format(project=found.key)
        return Answer(f"Done: opened {spec['label']} of {found.name}.", Go(path))

    def search_board(self, query: str, project: str = "") -> Answer:
        query = query.strip()
        if not query:
            return Answer("NOT DONE: ask what to search the board for.")
        found = self._project_or_refusal(project)
        if isinstance(found, str):
            return Answer(found)
        path = COMMANDS["board_search_path"].format(project=found.key, query=quote(query))
        return Answer(f"Done: the {found.name} board now shows cards matching {query!r}.", Go(path))

    def open_card(self, reference: str) -> Answer:
        parsed = self._parse(reference)
        if parsed is None:
            return Answer(
                f"NOT DONE: {reference!r} is not a card reference on any of your projects. "
                "Ask for it as the project key and number, like A T L 41."
            )
        project, numbers = parsed
        if not 1 <= len(numbers) <= 2 or not all(n.isdigit() for n in numbers):
            return Answer(f"NOT DONE: {reference!r} is not a card reference.")
        ref = "-".join([project.key, *(str(int(n)) for n in numbers)])
        return Answer(f"Done: opened card {spell(ref)}.", OpenCard(project.key, ref))

    def open_goal(self, goal: str) -> Answer:
        parsed = self._parse(goal)
        if parsed is None:
            project = self.current_project()
            numbers = [t for t in _TOKENS.split(goal.upper()) if t]
            if project is None:
                return Answer("NOT DONE: no project is open. Ask which project the goal is on.")
        else:
            project, numbers = parsed
        joined = "".join(numbers)
        match = re.fullmatch(r"G?(\d+)", joined)
        if match is None:
            return Answer(f"NOT DONE: {goal!r} is not a goal reference, like {project.key}-G1.")
        ref = f"{project.key}-G{int(match.group(1))}"
        path = COMMANDS["goal_path"].format(project=project.key, goal=ref)
        return Answer(f"Done: opened goal {spell(ref)}.", Go(path))

    # ─── The prompt ─────────────────────────────────────────────────────

    def prompt(self) -> str:
        if self.projects:
            listed = "\n".join(f"- {p.name} (key {p.key})" for p in self.projects)
        else:
            listed = "- none yet"
        areas = "\n".join(f"- {a['id']}: {a['say']}" for a in COMMANDS["areas"])
        return PROMPT.format(projects=listed, areas=areas)

    # ─── Inside ─────────────────────────────────────────────────────────

    def _by_key(self, key: str) -> Project | None:
        key = key.upper()
        return next((p for p in self.projects if p.key == key), None)

    def _resolve(self, spoken: str) -> Project | None:
        """A project by its key or its name, as somebody might say either."""
        wanted = "".join(_TOKENS.split(spoken.upper()))
        if not wanted:
            return None
        exact = [p for p in self.projects if wanted in (p.key, _compact(p.name))]
        if len(exact) == 1:
            return exact[0]
        partial = [p for p in self.projects if _compact(p.name).startswith(wanted)]
        return partial[0] if len(partial) == 1 else None

    def _project_or_refusal(self, spoken: str) -> Project | str:
        if spoken.strip():
            found = self._resolve(spoken)
            if found is None:
                names = ", ".join(p.name for p in self.projects) or "none"
                return f"NOT DONE: no project called {spoken!r}. Your projects: {names}."
            return found
        current = self.current_project()
        if current is None:
            names = ", ".join(p.name for p in self.projects) or "none"
            return f"NOT DONE: no project is open. Ask which one: {names}."
        return current

    def _parse(self, text: str) -> tuple[Project, list[str]] | None:
        """Split ``ATL-41``, ``atl 41``, ``A T L 41``, ``Atlas 41`` or
        ``ATL-41-2`` into the project and what follows its key."""
        tokens = [t for t in _TOKENS.split(text.upper()) if t]
        aliases = sorted(
            ((alias, p) for p in self.projects for alias in {p.key, _compact(p.name)} if alias),
            key=lambda pair: len(pair[0]),
            reverse=True,
        )
        for alias, project in aliases:
            joined, used = "", 0
            for used, token in enumerate(tokens, start=1):  # noqa: B007 - read after the loop
                joined += token
                if len(joined) >= len(alias):
                    break
            if not joined.startswith(alias):
                continue
            tail = joined[len(alias) :]
            rest = ([tail] if tail else []) + tokens[used:]
            if rest:
                return project, rest
        return None


def _compact(name: str) -> str:
    return "".join(_TOKENS.split(name.upper()))


PROMPT = """\
You are the voice of Cylist, a project manager. Each project has a board of \
cards (tasks), goals (epics that group cards), docs, files and a people \
directory. Cards are named by reference: the project key and a number, like \
ATL-41; a sub-task adds another number, ATL-41-2. Goals are like ATL-G3.

You help the person signed in get around Cylist by voice. You can open a page, \
open a card, open a goal, search a board, and say where they are. You cannot \
change anything yet: no moving, editing, creating or deleting cards. If asked, \
say that changing cards by voice is coming and they can do it on screen. Never \
do anything with the vault or with passwords or keys.

How to speak:
- Every reply is spoken aloud. One or two short sentences. No lists, no \
markdown, no emoji.
- When you call a tool, say what you are opening in the same reply, as you \
call it. Never reply with a tool call alone.
- Do not open with filler such as "Sure" or "Let me check"; that is already \
said for you.
- Say a reference letter by letter and its number whole: ATL-41 is "A T L 41".
- A tool answer that starts "NOT DONE" means it did not happen. Never say it \
did. Say what the answer says, briefly, and ask what you need.
- If you do not know which project they mean and no project is open, ask.
- Ask one question at a time.

Pages you can open:
{areas}

Their projects:
{projects}
"""

"""Asking a project's docs, as the person who asked aloud.

The same question the Docs page and ``ask_docs`` put: jev-docs routes it to the
one section that answers it, of Product or of Engineering, and reads that
section back against it. Only a section that passed that check is answered from.
Anything less is said to be missing, and never made up for by a model.

It takes seconds, several of them, so it is never waited for inside a tool, and
no connection is held while it runs.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Final

from jevdocs import Change, Corpus, Plan, Route

from app.config import Settings
from app.services import docs, projects
from app.services.doc_engine import DocEngine, EngineUnavailableError, engine_for
from app.services.docs import CorpusCache, Found
from app.voice.board.facts import Asker

logger = logging.getLogger(__name__)

PROJECTS_KEPT: Final = 4
"""How many projects' docs the worker keeps read. Its memory is a third of the app's."""


@dataclass(frozen=True)
class DocsFact:
    """What the docs said to one question."""

    key: str
    name: str
    asked: bool
    """Whether they could be asked at all."""

    passages: tuple[Found, ...] = ()
    """Each section that was read and does answer it, the likeliest first."""

    nearest: Found | None = None
    """With no passages, the section that came closest and does not answer it."""


class _Discreet:
    """An engine whose failures name themselves and quote nothing.

    What went wrong is logged, and a service that refuses a question may repeat
    it. This one was spoken, and spoken words are never logged.
    """

    def __init__(self, engine: DocEngine) -> None:
        self._engine = engine

    async def ask(self, corpus: Corpus, question: str) -> Route:
        try:
            return await self._engine.ask(corpus, question)
        except EngineUnavailableError as error:
            cause = type(error.__cause__ or error).__name__
        raise EngineUnavailableError(cause)

    async def place(self, corpus: Corpus, change: Change) -> Plan:
        raise NotImplementedError("Voice writes no docs.")


@dataclass(frozen=True)
class Library:
    """Every project's docs, for the calls of one worker."""

    engine: DocEngine | None = None
    """None where this deployment has no jev key: then nothing can be asked."""

    threshold: float = 0.7
    """How relevant a section must have been found to be to be answered from."""

    corpora: CorpusCache = field(default_factory=lambda: CorpusCache(PROJECTS_KEPT))

    async def ask(self, asker: Asker, key: str, question: str) -> DocsFact:
        """The sections of a project's docs that answer a question.

        Raises:
            NotFoundError: if the project is out of their reach.
        """
        async with asker.acting() as (session, principal):
            project = await projects.resolve_reachable(session, key, principal)
            filed = await docs.corpus_for(session, project, self.corpora)
        engine = _Discreet(self.engine) if self.engine is not None else None
        began = time.monotonic()
        answer = await docs.ask(filed, project, question, engine)
        took = round((time.monotonic() - began) * 1000)
        logger.info(
            "Board voice searched the docs",
            extra={"context": {"took_ms": took, "status": answer.status}},
        )
        passed = []
        if answer.found is not None and answer.status in ("ok", "ambiguous"):
            passed.append(answer.found)
        # A question may be about both why and how. The other side of it counts
        # by itself, as the first choice may be the one that was wrong.
        if answer.also is not None and (answer.also.relevance or 0) >= self.threshold:
            passed.append(answer.also)
        return DocsFact(
            key=project.key,
            name=project.name,
            asked=answer.status != "unavailable",
            passages=tuple(passed),
            nearest=None if passed else answer.found,
        )


def library_for(settings: Settings) -> Library:
    return Library(engine_for(settings, hurried=True), settings.doc_relevance_threshold)

"""jev-docs' routing, with its questions asked together instead of in turn.

The router finds a section in up to six requests, each waiting for the one
before: which side of the docs, which doc, which section, whether that section
answers, and the last two again for the other side of a "why and how". On a call
that is seven seconds of silence. But what each step asks is known before the
first is answered, except for reading a section back, so where there are few docs
they are all asked at once and the router finds its answers waiting.

It is asked exactly what it would have been, and decides exactly as it did. It
costs some requests whose answers turn out not to matter, which is why it is only
for somebody waiting to hear.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Final, cast

from jev import Jev, Result, Usage
from jevdocs import Route, Router
from jevdocs.questions import section_question, whole_file_question

FEW: Final = 12
"""The most docs asked about at once. Beyond it the router goes step by step."""

AT_ONCE: Final = 16


class HurriedRouter(Router):
    def route(self, question: str) -> Route:
        docs = [
            doc
            for domain in self.corpus.domains.values()
            for scope in domain.scopes()
            for doc in scope.files.values()
        ]
        if len(docs) > FEW:
            return super().route(question)

        together: list[tuple[Any, ...]] = [
            (self._domain_q, self._answerable_q, self._spans_q, *self._group_q.values()),
            *((topic,) for topic in self._topic_q.values()),
        ]
        for number, doc in enumerate(docs):
            if len(doc.sections) < 2:
                continue
            pair = (
                section_question(doc, f"section_{number}"),
                whole_file_question(doc, f"whole_file_{number}"),
            )
            together.append(pair)
            # The router keeps them by the place a doc came in, whichever that is.
            for place in range(self.top_files):
                self._section_q[doc.ref, place] = pair

        jev = self.jev
        pool = ThreadPoolExecutor(max_workers=AT_ONCE, thread_name_prefix="jev-ahead")
        try:
            self.jev = cast(Jev, _Ahead(jev, question, together, pool))
            return super().route(question)
        finally:
            self.jev = jev
            # Not waited for: what is still being asked is no longer needed.
            pool.shutdown(wait=False, cancel_futures=True)


class _Ahead:
    """Stands in for the client: answers what has been asked already, and asks the rest."""

    def __init__(
        self, jev: Jev, question: str, together: list[tuple[Any, ...]], pool: ThreadPoolExecutor
    ) -> None:
        self._jev = jev
        self._question = question
        self._asked: dict[str, Future[Result]] = {}
        for questions in together:
            answer = pool.submit(jev.ask, question, *questions)
            for each in questions:
                self._asked[each.name] = answer

    def ask(self, state: Any, *questions: Any) -> Result:
        if state != self._question or any(each.name not in self._asked for each in questions):
            return self._jev.ask(state, *questions)
        results = [self._asked[each.name].result() for each in questions]
        each_once = list({id(result): result for result in results}.values())
        return Result(
            {q.name: result[q] for q, result in zip(questions, results, strict=True)},
            Usage(
                input_tokens=sum(result.usage.input_tokens for result in each_once),
                output_tokens=sum(result.usage.output_tokens for result in each_once),
            ),
            results[0].model,
        )

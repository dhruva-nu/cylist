"""Gemini as the voice tests need it: saying what it is told to, and nothing else."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

from google import genai
from google.genai import types


@dataclass(frozen=True)
class Call:
    """The model calling a tool. Each takes one argument, and that is `args`."""

    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    bare: bool = False
    """Whether it sends the fields by themselves, as a real one now and then does."""


type Part = str | Call
type Reply = list[Part] | Exception
"""One response, a chunk a part, or the failure that came instead of one."""


class ScriptedModel:
    """Answers each request with the next reply of its script."""

    def __init__(self, *script: Reply) -> None:
        self._script = deque(script)
        self.requests: list[tuple[list[types.Content], types.GenerateContentConfig]] = []
        self.thinks_for = 0.0
        """Seconds before each reply: a real one takes several hundred ms, which
        is when the reads a tool collects are made."""

        self.models: list[str] = []
        """Which model each request was made of."""

        self.stalls = 0
        """How many of the next requests are never answered."""

    def then(self, *replies: Reply) -> None:
        self._script.extend(replies)

    @property
    def client(self) -> genai.Client:
        models = SimpleNamespace(generate_content_stream=self._stream)
        return cast(genai.Client, SimpleNamespace(aio=SimpleNamespace(models=models)))

    async def _stream(
        self,
        *,
        model: str,
        contents: list[types.Content],
        config: types.GenerateContentConfig,
    ) -> AsyncIterator[types.GenerateContentResponse]:
        self.requests.append((contents, config))
        self.models.append(model)
        if self.stalls:
            self.stalls -= 1
            await asyncio.Event().wait()
        await asyncio.sleep(self.thinks_for)
        reply = self._script.popleft() if self._script else ["I have nothing to say."]
        if isinstance(reply, Exception):
            raise reply
        return self._chunks(list(reply))

    async def _chunks(self, parts: list[Part]) -> AsyncIterator[types.GenerateContentResponse]:
        for at, part in enumerate(parts, start=1):
            yield types.GenerateContentResponse(
                candidates=[
                    types.Candidate(
                        content=types.Content(role="model", parts=[_part(part)]),
                        finish_reason=types.FinishReason.STOP if at == len(parts) else None,
                    )
                ]
            )

    # --- What it was asked with ------------------------------------------------

    @property
    def tools(self) -> set[str]:
        """The name of everything the last request let it do."""
        _, config = self.requests[-1]
        return {getattr(tool, "__name__", "") for tool in config.tools or []}

    @property
    def results(self) -> list[str]:
        """What each tool it called had answered, as of the last request."""
        contents, _ = self.requests[-1]
        return [
            str((part.function_response.response or {}).get("result"))
            for content in contents
            for part in content.parts or []
            if part.function_response is not None
        ]

    @property
    def said(self) -> list[tuple[str | None, str]]:
        """The conversation the last request was asked with, without the calls."""
        contents, _ = self.requests[-1]
        return [
            (content.role, part.text)
            for content in contents
            for part in content.parts or []
            if part.text
        ]


def _part(part: Part) -> types.Part:
    if isinstance(part, str):
        return types.Part(text=part)
    args = part.args if part.bare else {"args": part.args}
    return types.Part(function_call=types.FunctionCall(name=part.tool, args=args))

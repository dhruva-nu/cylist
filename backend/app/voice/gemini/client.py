"""The Gemini client, and what differs between its models."""

from __future__ import annotations

from typing import Final

from google import genai
from google.genai import types

from app.config import Settings


def client_for(settings: Settings) -> genai.Client:
    return genai.Client(
        api_key=settings.gemini_api_key,
        # Function calling and system instructions are not on every version of
        # the API, and which one is asked is otherwise the package's to change.
        http_options=types.HttpOptions(api_version="v1beta"),
    )


def least_thinking(model: str) -> types.ThinkingConfig:
    """As little thinking as a model allows: thought is silence on a call.

    2.5 takes a budget and refuses a level; the models after it are the other
    way round.
    """
    if model.startswith("gemini-2.5"):
        return types.ThinkingConfig(thinking_budget=0)
    return types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL)


_NOT_ITS_OWN: Final = b"skip_thought_signature_validator"
"""Google's word for a call another model made. A model signs its own, refuses a
call of this turn that is not signed, and cannot read another's signature."""


def from_another_model(content: types.Content) -> types.Content:
    """An entry of the conversation, as a model that did not write it may be sent it."""
    return content.model_copy(
        update={"parts": [from_another_model_part(part) for part in content.parts or []]}
    )


def from_another_model_part(part: types.Part) -> types.Part:
    signed = _NOT_ITS_OWN if part.function_call is not None else None
    if part.thought_signature == signed:
        return part
    return part.model_copy(update={"thought_signature": signed})

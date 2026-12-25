"""The Gemini client, and what differs between its models."""

from __future__ import annotations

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

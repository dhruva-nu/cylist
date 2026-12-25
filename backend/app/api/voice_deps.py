"""The way to Voqalize, for the routes that open a voice session."""

from __future__ import annotations

from fastapi import Request

from app.services.voice.gateway import Voqalize


def voqalize(request: Request) -> Voqalize | None:
    """The way to Voqalize, or None where voice is off."""
    gateway: Voqalize | None = request.app.state.voqalize
    return gateway

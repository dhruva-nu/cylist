"""An answer with nothing in it."""

from __future__ import annotations

from collections.abc import AsyncGenerator

from voqalize.sdk import Speech


async def silence() -> AsyncGenerator[Speech, None]:
    """What a turn is given when there is nothing to say. The SDK wants a
    generator back from every turn, spoken in or not."""
    nothing: tuple[Speech, ...] = ()
    for speech in nothing:
        yield speech

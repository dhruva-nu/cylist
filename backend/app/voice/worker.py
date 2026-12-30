"""The voice worker's process: ``python -m app.voice.worker``.

It accepts nothing and listens on no port. It dials out to Voqalize's relay
with the agent's key and is handed this deployment's calls over that one
connection. **Run one of it**: which of two would be handed a call is not
something Voqalize says.

Exits 1 when the relay turns the key away or it has no keys to run with, which
is for a person to fix; a dropped connection it re-dials by itself. On SIGTERM
it takes no more calls, ends the ones it has, telling each page why, writes
down what its meetings had already heard, and goes: within twenty seconds or
so, which is what the Deployment's grace period is set from.

It proves it is alive by touching :data:`HEARTBEAT_FILE`, from the same event
loop the calls run on, so a worker stuck in one of them looks as dead as it is.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
import tempfile
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Final

from voqalize.sdk import serve

from app.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db import Database
from app.models.voice import VoiceKind
from app.realtime.bus import Bus
from app.realtime.events import Event, HooksQueued, PushQueued
from app.realtime.hub import Hub
from app.services import consequences
from app.services.push.delivery import Pusher
from app.services.push.fcm import sender_for
from app.voice.board.library import library_for
from app.voice.calls import Calls
from app.voice.gemini.client import client_for
from app.voice.gemini.meeting import GeminiReader
from app.voice.meeting.listener import MeetingListener
from app.voice.meeting.reading import PatientReader
from app.voice.voqalize.board import BoardBrain
from app.voice.voqalize.meeting import MeetingBrain
from app.voice.voqalize.sdk_logging import forward_sdk_logs
from app.voice.voqalize.switchboard import BrainFor, Switchboard

logger = logging.getLogger("app.voice.worker")  # `__name__` is `__main__` when it is run

VERSION: Final = "cylist"
"""What the relay calls this brain in its own logs."""

HEARTBEAT_FILE: Final = Path(tempfile.gettempdir()) / "cylist-voice-worker.alive"
HEARTBEAT_EVERY_SECONDS: Final = 10.0

GOODBYE_SECONDS: Final = 2.0
"""How long a notice and a hang-up get to leave before the connection closes."""


def brains_for(settings: Settings) -> dict[VoiceKind, BrainFor]:
    """Which brain answers which kind of session."""
    client = client_for(settings)
    library = library_for(settings)
    reader = PatientReader(GeminiReader(client, settings.voice_meeting_model))
    return {
        VoiceKind.BOARD: lambda call: BoardBrain(
            call,
            client=client,
            model=settings.voice_model,
            backup=settings.voice_backup_model,
            library=library,
        ),
        VoiceKind.MEETING: lambda call: MeetingBrain(
            call, lambda call: MeetingListener(call, reader)
        ),
    }


async def run(settings: Settings, stop: asyncio.Event) -> int:
    """Answer calls until ``stop`` is set or the relay will not have us.

    Returns the exit status.
    """
    database = Database.configured(settings)
    bus = Bus(Hub())
    pusher = Pusher()
    push_sender = sender_for(settings.fcm_service_account_file)
    database.publish_to(_publisher(bus, pusher))
    consequences.subscribe_all()
    calls = Calls(database)
    brains = brains_for(settings)

    relay = asyncio.create_task(
        serve(
            lambda: Switchboard(calls, brains),
            version=VERSION,
            cortex_url=settings.voqalize_cortex_url,
            api_key=settings.voqalize_api_key,
        ),
        name="cylist-voice-relay",
    )
    stopping = asyncio.create_task(stop.wait(), name="cylist-voice-stop")
    background = [
        asyncio.create_task(bus.run(settings.database_url), name="cylist-bus"),
        asyncio.create_task(pusher.run(database, push_sender), name="cylist-pusher"),
        asyncio.create_task(calls.watch(), name="cylist-voice-watch"),
        asyncio.create_task(_beat(), name="cylist-voice-heartbeat"),
    ]
    models = {"board": settings.voice_model, "meeting": settings.voice_meeting_model}
    logger.info("Voice worker started", extra={"context": {"models": models}})
    try:
        await asyncio.wait({relay, stopping}, return_when=asyncio.FIRST_COMPLETED)
        cut_off = relay.done()
        if cut_off:
            _log_relay_end(relay)
        goodbye = GOODBYE_SECONDS if len(calls) and not cut_off else 0.0
        await calls.stop()
        # Before anything is torn down: what is written here is told to the
        # boards over the bus.
        await asyncio.gather(asyncio.sleep(goodbye), calls.finished())
        return 1 if cut_off else 0
    finally:
        for task in (relay, stopping, *background):
            task.cancel()
        # The relay's cancellation closes any call that slipped in meanwhile,
        # which writes to the database, so the pool goes last.
        await asyncio.gather(relay, stopping, *background, return_exceptions=True)
        await calls.finished()
        await push_sender.aclose()
        await database.dispose()
        HEARTBEAT_FILE.unlink(missing_ok=True)
        logger.info("Voice worker stopped")


def _publisher(bus: Bus, pusher: Pusher) -> Callable[[Event], None]:
    """Where this process's commits are told, so that a change made by voice has the
    consequences it would have had by hand: to the boards, through the app, and
    to the phones, from here, because a push is sent once, by whoever made it news.

    Hook deliveries need no telling. Each is a row, which the app's courier finds
    on its next look, seconds later.
    """

    def publish(event: Event) -> None:
        if isinstance(event, PushQueued):
            pusher.notify(event)
        elif not isinstance(event, HooksQueued):
            bus.publish(event)

    return publish


async def _beat() -> None:
    while True:
        HEARTBEAT_FILE.touch()
        await asyncio.sleep(HEARTBEAT_EVERY_SECONDS)


def _log_relay_end(relay: asyncio.Task[None]) -> None:
    """Say why the relay let go. Its exceptions name a status, never the key."""
    error = None if relay.cancelled() else relay.exception()
    logger.error(
        "The voice relay closed for good",
        extra={"context": {"error": type(error).__name__ if error else None, "said": str(error)}},
    )


async def _main(settings: Settings) -> int:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for wanted in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(wanted, stop.set)
    return await run(settings, stop)


def main() -> int:
    settings = get_settings()
    configure_logging(settings)
    forward_sdk_logs()
    if not settings.voice_enabled:
        logger.error("Voice is off: set all four of its keys to run the voice worker")
        return 1
    with suppress(KeyboardInterrupt):
        return asyncio.run(_main(settings))
    return 0


if __name__ == "__main__":
    sys.exit(main())

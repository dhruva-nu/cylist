"""An agent session's line to the board, whatever is running the agent.

:class:`Bridge` turns what an agent says and does into frames for its card, and
waits for the board to answer a permission. :class:`Link` keeps the socket they
travel on. ``cylist run`` drives them from the Claude Agent SDK and ``cylist
runner`` from the Agent Client Protocol, so neither harness is imported here.

It speaks the agent socket exactly as the presence daemon does
(``backend/app/realtime/protocol.py``), so the server cannot tell them apart.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import threading
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from cylist_cli import endpoints
from cylist_cli.context import Context
from cylist_cli.errors import CylistError
from cylist_cli.presence import narrate, protocol
from cylist_cli.presence.machine import KEEPALIVE_EVERY, backoff
from cylist_cli.presence.transcript import FeedEntry, Narrator

logger = logging.getLogger(__name__)

PERMISSION_WAIT = 580.0
"""Seconds a permission waits on the board before it is denied. Inside the
server's own 590, as the daemon's is, so the prompt is withdrawn here rather
than expired there."""

CONNECT_TIMEOUT = 10.0
FIRST_LINK_WAIT = 20.0
"""Seconds to get onto the card before giving up. The agent does not start
until it is: a question asked before the session has a row would be refused."""

REFUSALS = frozenset({"unauthorized", "forbidden", "not_found"})
"""Error frames that no reconnect will cure."""


# --- What the agent did, as frames -------------------------------------------


@dataclass
class _Asking:
    text: str
    tool: str | None
    answer: asyncio.Future[dict[str, Any]]


class Bridge:
    """The agent's messages in, frames for its card out. No IO.

    Frames go to ``send`` in the order they are decided, and that order is the
    one thing to be careful about. The server reads a ``working`` level as
    "the open permission was answered in the terminal" and takes it down. So
    while a permission waits, the level stays ``waiting`` even if a parallel
    tool call starts, and each decision and its frame are made in one
    synchronous step with no ``await`` between them.
    """

    def __init__(self, task: str, send: Callable[[str], None], *, cwd: str = "") -> None:
        self.task = task
        self._send = send
        self._cwd = cwd
        self._narrator = Narrator()
        self._note: str | None = None
        self._turn_ended = False
        self._asking: OrderedDict[str, _Asking] = OrderedDict()

    def level(self) -> str:
        """Where the session is, as the frame the server keeps."""
        if self._asking:
            latest = next(reversed(self._asking.values()))
            return protocol.hello_frame(self.task, self.task, "waiting", "permission", latest.text)
        if self._turn_ended:
            return protocol.hello_frame(self.task, self.task, "waiting", "turn_ended", None)
        return protocol.hello_frame(self.task, self.task, "working", None, self._note)

    def resync(self) -> None:
        """All the server needs after a (re)connect: the level, then open permissions.

        A permission re-sent keeps its id, so the server treats it as the same
        prompt, and replies with its outcome if it was answered meanwhile.
        """
        self._send(self.level())
        for prompt_id, asking in self._asking.items():
            self._send(protocol.prompt_frame(self.task, prompt_id, asking.text, asking.tool))

    def turn(self, *, ended: bool) -> None:
        """A turn starting (a prompt was sent) or ending (the agent answered)."""
        self._turn_ended = ended
        self._note = None
        self._send(self.level())

    def saw(self, record: dict[str, Any]) -> list[FeedEntry]:
        """One agent message, in transcript shape. Returns its feed lines."""
        entries = self._narrator.read({**record, "cwd": self._cwd})
        calls = [
            block
            for block in (record.get("message") or {}).get("content") or []
            if isinstance(block, dict) and block.get("type") == "tool_use"
        ]
        if calls and record.get("type") == "assistant":
            last = calls[-1]
            self._note = narrate.describe_tool(str(last.get("name") or ""), last.get("input"))
            if not self._asking:
                self._send(self.level())
        if entries:
            for frame in protocol.feed_frames(self.task, [entry.wire() for entry in entries]):
                self._send(frame)
        return entries

    async def ask(self, tool_name: str, tool_input: Any, *, wait: float) -> dict[str, Any] | None:
        """Put a permission on the card and wait for a person to answer it.

        Returns the ``answer`` frame, or ``None`` when nobody answered here:
        it ran out of time or the server closed it without an answer.
        """
        prompt_id = str(uuid.uuid4())
        text = narrate.describe_tool(tool_name, tool_input)
        answer: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._asking[prompt_id] = _Asking(text, tool_name or None, answer)
        self._send(self.level())
        self._send(protocol.prompt_frame(self.task, prompt_id, text, tool_name or None))
        try:
            heard = await asyncio.wait_for(answer, wait)
        except TimeoutError:
            self._send(protocol.withdraw_frame(self.task, prompt_id, "expired"))
            return None
        except asyncio.CancelledError:
            self._send(protocol.withdraw_frame(self.task, prompt_id, "interrupted"))
            raise
        finally:
            del self._asking[prompt_id]
            self._send(self.level())
        return heard if heard.get("status") == "answered" else None

    def heard(self, frame: dict[str, Any]) -> None:
        """The server closed a permission: wake whoever is waiting on it."""
        asking = self._asking.get(str(frame.get("prompt_id")))
        if asking is not None and not asking.answer.done():
            asking.answer.set_result(frame)


# --- The socket ----------------------------------------------------------------


class Link:
    """The agent socket, kept up for as long as the agent runs.

    One connection at a time. Every (re)connect starts with the bridge's
    resync; frames queued while the link was down are dropped, since the
    resync already says where the session is now. Feed lines from that gap
    are lost, which costs a few lines of history and nothing else.
    """

    def __init__(self, ctx: Context, session_id: str, connect: Any = None) -> None:
        self._ctx = ctx
        self._session_id = session_id
        self._connect = connect or connect_socket
        self._outbox: asyncio.Queue[str] = asyncio.Queue()
        self._up = asyncio.Event()
        self._bye: str | None = None
        self._bye_sent = asyncio.Event()
        self.refused: str | None = None

    def send(self, frame: str) -> None:
        self._outbox.put_nowait(frame)

    async def ready(self, task: asyncio.Task[None]) -> None:
        """Wait until the server has acknowledged the session on its card."""
        waiting = asyncio.ensure_future(self._up.wait())
        done, _ = await asyncio.wait(
            {waiting, task}, timeout=FIRST_LINK_WAIT, return_when="FIRST_COMPLETED"
        )
        waiting.cancel()
        if self.refused:
            raise CylistError(f"Cylist refused the session: {self.refused}")
        if task in done:
            task.result()
        if not self._up.is_set():
            raise CylistError("Could not reach Cylist to put the session on its card.")

    async def finish(self, reason: str) -> None:
        """Say goodbye, so the card shows the session ended rather than lost."""
        self._bye = reason
        self.send(protocol.bye_frame(reason))
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._bye_sent.wait(), 5)

    async def run(self, bridge: Bridge) -> None:
        addresses = endpoints.order(self._ctx.config.urls)
        attempt = 0
        while self.refused is None and not self._bye_sent.is_set():
            base_url = addresses[attempt % len(addresses)]
            try:
                socket = await self._connect(
                    base_url, self._ctx.config.require_token(), self._session_id
                )
            except (OSError, TimeoutError, CylistError) as exc:
                logger.info("Connect to %s failed: %s", base_url, exc)
            else:
                endpoints.remember(base_url)
                attempt = 0
                async with socket:
                    while not self._outbox.empty():
                        self._outbox.get_nowait()
                    bridge.resync()
                    if self._bye is not None:
                        self.send(protocol.bye_frame(self._bye))
                    await self._pump(socket, bridge)
                if self.refused is not None or self._bye_sent.is_set():
                    return
            await asyncio.sleep(backoff(attempt))
            attempt += 1

    async def _pump(self, socket: Any, bridge: Bridge) -> None:
        reader = asyncio.ensure_future(self._read(socket, bridge))
        writer = asyncio.ensure_future(self._write(socket))
        try:
            await asyncio.wait({reader, writer}, return_when="FIRST_COMPLETED")
        finally:
            reader.cancel()
            writer.cancel()
        for task in (reader, writer):
            if task.done() and not task.cancelled() and task.exception() is not None:
                logger.info("Link dropped: %s", task.exception())

    async def _write(self, socket: Any) -> None:
        while True:
            try:
                frame = await asyncio.wait_for(self._outbox.get(), KEEPALIVE_EVERY)
            except TimeoutError:
                frame = protocol.heartbeat_frame()
            await socket.send(frame)
            if json.loads(frame).get("type") == "bye":
                self._bye_sent.set()
                return

    async def _read(self, socket: Any, bridge: Bridge) -> None:
        async for raw in socket:
            frame = protocol.parse_server_frame(raw)
            if frame is None:
                continue
            kind = frame.get("type")
            if kind == "ack":
                self._up.set()
            elif kind == "answer":
                bridge.heard(frame)
            elif kind == "error":
                logger.warning("Cylist said: %s", frame.get("message"))
                if frame.get("code") in REFUSALS:
                    self.refused = str(frame.get("message") or frame.get("code"))
                    return


async def connect_socket(base_url: str, token: str, session_id: str) -> Any:
    from websockets.asyncio.client import connect

    return await connect(
        protocol.ws_url(base_url, session_id),
        additional_headers={"Authorization": f"Bearer {token}"},
        user_agent_header="cylist-cli",
        open_timeout=CONNECT_TIMEOUT,
        close_timeout=2,
    )


def in_thread[T](function: Callable[..., T], *args: Any, **kwargs: Any) -> Awaitable[T]:
    """Run a blocking call off the loop, in a daemon thread.

    Not ``asyncio.to_thread``: its threads are joined when the loop closes, so
    Ctrl-C during a 20-second poll, or at the reply prompt, would hang until
    the call came back by itself.
    """
    loop = asyncio.get_running_loop()
    future: asyncio.Future[T] = loop.create_future()

    def settle(outcome: Callable[[], object]) -> None:
        if not future.done():
            outcome()

    def work() -> None:
        outcome: Callable[[], object]
        try:
            outcome = functools.partial(future.set_result, function(*args, **kwargs))
        except BaseException as exc:  # handed to the awaiting task, not swallowed
            outcome = functools.partial(future.set_exception, exc)
        # The loop is gone if the run ended while this call was out.
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(settle, outcome)

    threading.Thread(target=work, daemon=True).start()
    return future

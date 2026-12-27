"""The client's half of the Agent Client Protocol, over a harness's stdio.

One JSON-RPC message per line, both ways: requests we make (``session/prompt``),
requests it makes (``session/request_permission``) and its notifications
(``session/update``). Written here rather than taken from the SDK because this
is all of it a runner needs, and the SDK would bring pydantic into a package
that has no model layer.

Nothing in this module knows which harness is on the other end.
See https://agentclientprotocol.com.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
from collections import deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Self

from cylist_cli import system
from cylist_cli.errors import CylistError

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 1

LINE_LIMIT = 64 * 1024 * 1024
"""The longest message read. A file the agent read arrives as one line."""

METHOD_NOT_FOUND = -32601
INTERNAL_ERROR = -32603

STOP_WAIT = 5.0
"""Seconds a harness gets to exit once asked, before it is killed."""

Json = dict[str, Any]
OnUpdate = Callable[[Json], None]
OnPermission = Callable[[Json], Awaitable[Json]]


# `sys.platform` rather than `system.windows()`: mypy reads it, and Windows has
# neither SIGKILL nor killpg.
if sys.platform == "win32":
    _KILL = signal.SIGTERM
else:
    _KILL = signal.SIGKILL


class Connection:
    """A harness running as a child process, spoken to in ACP."""

    def __init__(
        self,
        process: asyncio.subprocess.Process,
        *,
        on_update: OnUpdate,
        on_permission: OnPermission,
    ) -> None:
        self._process = process
        self._on_update = on_update
        self._on_permission = on_permission
        self._next_id = 0
        self._waiting: dict[int, asyncio.Future[Any]] = {}
        self._answering: set[asyncio.Task[None]] = set()
        self._said: deque[str] = deque(maxlen=20)
        self._reader = asyncio.ensure_future(self._read())
        self._errors = asyncio.ensure_future(self._read_errors())

    @classmethod
    async def start(
        cls,
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        on_update: OnUpdate,
        on_permission: OnPermission,
    ) -> Self:
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                env=dict(env),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=LINE_LIMIT,
                # A group of its own: the adapter is often a shim (`npx`) whose
                # child is the harness, and stopping one must stop both.
                start_new_session=not system.windows(),
            )
        except OSError as exc:
            raise CylistError(f"Could not start {argv[0]}: {exc.strerror or exc}.") from exc
        return cls(process, on_update=on_update, on_permission=on_permission)

    # --- What we ask of it -------------------------------------------------

    async def initialize(self, version: str) -> Json:
        answer = await self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                # No file system and no terminal offered: the agent is on this
                # machine already, and uses its own.
                "clientCapabilities": {},
                "clientInfo": {"name": "cylist", "title": "Cylist", "version": version},
            },
        )
        if answer.get("protocolVersion") != PROTOCOL_VERSION:
            raise CylistError(
                f"The harness speaks ACP version {answer.get('protocolVersion')}, "
                f"and this runner speaks {PROTOCOL_VERSION}."
            )
        return answer

    async def new_session(self, cwd: Path, servers: list[Json], meta: Json | None = None) -> Json:
        params: Json = {"cwd": str(cwd), "mcpServers": servers}
        if meta:
            params["_meta"] = meta
        return await self.request("session/new", params)

    async def prompt(self, session_id: str, text: str) -> str:
        """Run one turn, and say why it stopped."""
        answer = await self.request(
            "session/prompt",
            {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]},
        )
        return str(answer.get("stopReason") or "end_turn")

    async def cancel(self, session_id: str) -> None:
        await self._send({"method": "session/cancel", "params": {"sessionId": session_id}})

    async def request(self, method: str, params: Json) -> Json:
        self._next_id += 1
        number = self._next_id
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._waiting[number] = future
        try:
            if self._reader.done():
                raise self._gone()
            await self._send({"id": number, "method": method, "params": params})
            answer = await future
        finally:
            self._waiting.pop(number, None)
        return answer if isinstance(answer, dict) else {}

    async def close(self) -> None:
        """Stop the harness and everything it started."""
        self._signal(signal.SIGTERM)
        try:
            await asyncio.wait_for(self._process.wait(), STOP_WAIT)
        except TimeoutError:
            self._signal(_KILL)
            await self._process.wait()
        for task in (self._reader, self._errors, *self._answering):
            task.cancel()
        await asyncio.gather(self._reader, self._errors, *self._answering, return_exceptions=True)

    def _signal(self, number: signal.Signals) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            if sys.platform == "win32":
                self._process.terminate()
            else:
                os.killpg(self._process.pid, number)

    # --- The wire ------------------------------------------------------------

    async def _send(self, message: Json) -> None:
        assert self._process.stdin is not None
        try:
            self._process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
            await self._process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise self._gone() from exc

    async def _read(self) -> None:
        assert self._process.stdout is not None
        try:
            while line := await self._process.stdout.readline():
                try:
                    message = json.loads(line)
                except ValueError:
                    logger.info("Not ACP: %s", line[:200])
                    continue
                if isinstance(message, dict):
                    self._heard(message)
        finally:
            # Its stderr is what says why, and may be a moment behind.
            await asyncio.wait({self._errors}, timeout=1)
            for future in self._waiting.values():
                if not future.done():
                    future.set_exception(self._gone())

    async def _read_errors(self) -> None:
        assert self._process.stderr is not None
        while line := await self._process.stderr.readline():
            self._said.append(line.decode(errors="replace").rstrip())

    def _heard(self, message: Json) -> None:
        method = message.get("method")
        if method is None:
            future = self._waiting.get(message.get("id") or 0)
            if future is None or future.done():
                return
            if "error" in message:
                error = message["error"] or {}
                future.set_exception(CylistError(f"The harness refused: {_worded(error)}"))
            else:
                future.set_result(message.get("result"))
        elif "id" in message:
            task = asyncio.ensure_future(self._answer(message))
            self._answering.add(task)
            task.add_done_callback(self._answering.discard)
        elif method == "session/update":
            update = (message.get("params") or {}).get("update")
            if isinstance(update, dict):
                self._on_update(update)

    async def _answer(self, message: Json) -> None:
        reply: Json = {"id": message["id"]}
        if message["method"] == "session/request_permission":
            try:
                reply["result"] = await self._on_permission(message.get("params") or {})
            except Exception as exc:  # it is waiting on an answer, whatever went wrong here
                logger.exception("A permission request failed.")
                reply["error"] = {"code": INTERNAL_ERROR, "message": str(exc)}
        else:
            reply["error"] = {"code": METHOD_NOT_FOUND, "message": "Method not found"}
        with contextlib.suppress(CylistError):
            await self._send(reply)

    def _gone(self) -> CylistError:
        said = " ".join(line for line in list(self._said)[-5:] if line)
        return CylistError(f"The harness stopped. {said}".strip())


def _worded(error: Json) -> str:
    data = error.get("data")
    detail = data.get("details") if isinstance(data, dict) else data
    return f"{error.get('message') or 'unknown error'}{f' ({detail})' if detail else ''}"

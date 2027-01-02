#!/usr/bin/env bash
# Checks a runner image the way the cluster will run it: not root, nothing
# granted, the system read-only. Needs no key and no Cylist.
#
#   deploy/runner/smoke-test.sh cylist-runner:dev
set -euo pipefail

image="${1:?usage: smoke-test.sh IMAGE}"
locked=(--rm --read-only --cap-drop ALL --security-opt no-new-privileges
  --tmpfs /tmp --tmpfs /work/scratch:uid=10001 --tmpfs /work/clone:uid=10001 --memory 4g --cpus 2)

echo "The command, and what an agent works with"
docker run "${locked[@]}" "$image" server-run --help >/dev/null
docker run "${locked[@]}" --entrypoint sh "$image" -ec '
  test "$(id -u)" = 10001
  for tool in cylist-mcp git node npm npx uv python3 rg jq make curl; do command -v "$tool" >/dev/null; done
  ! touch /usr/local/bin/x 2>/dev/null'

echo "Each harness starts, takes a session and offers to ask first"
docker run -i "${locked[@]}" --entrypoint /opt/cylist/cli/.venv/bin/python "$image" - <<'PY'
import asyncio, pathlib, subprocess, sys
from cylist_cli import acp, server_run, team_runner
from cylist_cli.harnesses import HARNESSES

clone = pathlib.Path("/work/clone")
subprocess.run(["git", "init", "-q", str(clone)], check=True)
job = server_run.Job({"agent": {"name": "Smoke"}}, clone, clone, pathlib.Path("/work/scratch"))
keys = {"claude": "sk-ant-api03-not-a-key", "codex": "sk-proj-not-a-key"}


async def refuse(params):
    return {"outcome": {"outcome": "cancelled"}}


async def start(harness):
    connection = await acp.Connection.start(
        harness.command(),
        cwd=clone,
        env=server_run.agent_environment(job, harness, keys[harness.name]),
        on_update=lambda update: None,
        on_permission=refuse,
    )
    try:
        await connection.initialize("smoke")
        session = await connection.new_session(clone, [], harness.session_meta(frozenset()))
        await team_runner._ask_first(connection, session["sessionId"], session, harness)
        print(f"  {harness.name}: in its {harness.asking_mode!r} mode")
    finally:
        await connection.close()


async def main():
    for harness in HARNESSES.values():
        await asyncio.wait_for(start(harness), 90)


asyncio.run(main())
PY
echo "OK"

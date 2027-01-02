"""The voice keys on their way to the cluster: ``deploy/k3s/secrets.sh``, and what
``deploy/k3s/deploy.sh`` does with them when a deploy fails.

Run as they are, with a stand-in for each program that would reach outside. The
cluster is a directory of Secrets.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

K3S = Path(__file__).parents[2] / "deploy" / "k3s"
SECRET = "cylist-slot-1-voice"
KEYS = {
    "CYLIST_VOQALIZE_API_KEY": "sk_new-key",
    "CYLIST_VOQALIZE_AGENT_ID": "agent-of-slot-1",
    "CYLIST_VOQALIZE_CORTEX_URL": "wss://relay.example.test/agent",
    "CYLIST_GEMINI_API_KEY": "gemini-new-key",
}
OLD_KEYS = {name: f"{value}-as-it-was" for name, value in KEYS.items()}

pytestmark = pytest.mark.skipif(shutil.which("jq") is None, reason="deploy.sh needs jq")

KUBECTL = f"""#!{sys.executable}
import base64, json, os, pathlib, sys

args = sys.argv[1:]
if args[:1] == ["-n"]:
    args = args[2:]
cluster = pathlib.Path(os.environ["CLUSTER"])
match args:
    case ["rollout", "restart", *names]:
        keys = cluster / "cylist-slot-1-voice"
        restarted = {{"names": names, "keys": json.loads(keys.read_text())["data"]}}
        (cluster / "restarted").write_text(json.dumps(restarted))
    case ["exec", *_]:
        print("a dump")
    case ["create", "secret", "generic", name, *rest]:
        data = {{}}
        for arg in rest:
            if arg.startswith("--from-env-file="):
                for line in pathlib.Path(arg.split("=", 1)[1]).read_text().splitlines():
                    if line.strip() and not line.startswith("#"):
                        key, _, value = line.partition("=")
                        data[key] = base64.b64encode(value.encode()).decode()
        print(json.dumps({{"kind": "Secret", "metadata": {{"name": name}}, "data": data}}))
    case ["apply", "-f", "-"]:
        applied = json.load(sys.stdin)
        if applied["kind"] == "Secret":
            (cluster / applied["metadata"]["name"]).write_text(json.dumps(applied))
    case ["delete", "secret", name, *_]:
        (cluster / name).unlink(missing_ok=True)
    case ["get", "secret", name, *rest] if (cluster / name).exists():
        secret = json.loads((cluster / name).read_text())
        if "name" in rest:
            print(f"secret/{{name}}")
        elif "json" in rest:
            print(json.dumps(secret))
        else:
            print(secret["data"]["CYLIST_DATABASE_URL"], end="")
"""

HELM = """#!/usr/bin/env bash
[[ "$*" == *"$HELM_FAILS_ON"* ]] && exit 1
exit 0
"""

GIT = """#!/usr/bin/env bash
[[ "$1" == rev-parse ]] && echo 0123456789ab
exit 0
"""


def encoded(keys: dict[str, str]) -> dict[str, str]:
    return {name: base64.b64encode(value.encode()).decode() for name, value in keys.items()}


class Machine:
    """The server a deploy runs on: its env files, and the cluster."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.cluster = home / "cluster"
        self.cluster.mkdir()
        self.bin = home / "bin"
        self.bin.mkdir()
        for name, program in {
            "kubectl": KUBECTL,
            "helm": HELM,
            "git": GIT,
            "docker": "#!/bin/sh\n",
        }.items():
            (self.bin / name).write_text(program)
            (self.bin / name).chmod(0o755)
        for directory in ("cylist-prod", "cylist-staging", "cylist-dev-shared"):
            (home / directory).mkdir()
            (home / directory / "app.env").write_text(
                "CYLIST_DATABASE_URL=postgresql+asyncpg://cylist:pw@db/cylist\n"
            )
            (home / directory / "postgres.env").write_text("POSTGRES_USER=cylist\n")
        self.voice_file = home / "cylist-dev-shared" / "voice-slot-1.env"

    def give(self, keys: dict[str, str]) -> None:
        self.voice_file.write_text("".join(f"{name}={value}\n" for name, value in keys.items()))

    def hold(self, keys: dict[str, str]) -> None:
        """Have the running release's keys be these."""
        secret = {"kind": "Secret", "metadata": {"name": SECRET}, "data": encoded(keys)}
        (self.cluster / SECRET).write_text(json.dumps(secret))

    @property
    def held(self) -> dict[str, str] | None:
        file = self.cluster / SECRET
        if not file.exists():
            return None
        data: dict[str, str] = json.loads(file.read_text())["data"]
        return data

    async def run(
        self, script: str, *args: str, helm_fails_on: str = "never"
    ) -> tuple[int | None, str]:
        process = await asyncio.create_subprocess_exec(
            K3S / script,
            *args,
            env={
                "HOME": str(self.home),
                "PATH": f"{self.bin}:{os.environ['PATH']}",
                "CLUSTER": str(self.cluster),
                "HELM_FAILS_ON": helm_fails_on,
            },
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        async with asyncio.timeout(60):
            said, _ = await process.communicate()
        return process.returncode, said.decode()


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


class TestTheKeysFile:
    async def test_is_made_a_secret_as_it_is(self, machine: Machine) -> None:
        machine.give({**KEYS, "CYLIST_VOICE_MODEL": "gemini-flash"})
        status, said = await machine.run("secrets.sh", "dev", "1")
        assert status == 0, said
        assert machine.held == encoded({**KEYS, "CYLIST_VOICE_MODEL": "gemini-flash"})

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("CYLIST_VOQALIZE_API_KEY", '"sk_new-key"'),
            ("CYLIST_VOQALIZE_API_KEY", "'sk_new-key'"),
            ("CYLIST_VOQALIZE_AGENT_ID", '""'),
            ("CYLIST_GEMINI_API_KEY", "''"),
            ("CYLIST_GEMINI_API_KEY", ""),
            ("CYLIST_VOICE_MODEL", '"gemini-flash"'),
            ("CYLIST_VOICE_MEETING_MODEL", '"gemini-flash"'),
            ("CYLIST_VOQALIZE_CORTEX_URL", "https://relay.example.test/agent"),
            ("CYLIST_VOQALIZE_CORTEX_URL", "relay.example.test/agent"),
            ("CYLIST_VOQALIZE_CORTEX_URL", "wss://"),
        ],
    )
    async def test_is_refused_for_a_value_that_cannot_work(
        self, machine: Machine, name: str, value: str
    ) -> None:
        """Kubernetes takes quotes as part of the value, so a worker given one
        starts, is turned away, and says only that its key is wrong."""
        machine.give({**KEYS, name: value})
        status, said = await machine.run("secrets.sh", "dev", "1")
        assert status == 1
        assert name in said
        assert not any(secret in said for secret in (*KEYS.values(), "relay.example.test"))
        assert list(machine.cluster.iterdir()) == []

    @pytest.mark.parametrize(
        ("environment", "directory"),
        [("prod", "cylist-prod"), ("staging", "cylist-staging"), ("dev", "cylist-dev-shared")],
    )
    @pytest.mark.parametrize("name", KEYS)
    async def test_is_the_only_place_they_are_taken_from(
        self, machine: Machine, environment: str, directory: str, name: str
    ) -> None:
        with (machine.home / directory / "app.env").open("a") as app_env:
            app_env.write(f"{name}={KEYS[name]}\n")
        status, said = await machine.run("secrets.sh", environment)
        assert status == 1
        assert "voice keys" in said
        assert KEYS[name] not in said
        assert list(machine.cluster.iterdir()) == []


@pytest.mark.parametrize("environment", ["prod", "staging"])
class TestProductionAndStaging:
    """Each has its keys in a file and a Secret of its own, not a slot's."""

    def give(self, machine: Machine, environment: str, keys: dict[str, str]) -> Path:
        directory = machine.home / f"cylist-{environment}"
        (directory / "fcm-service-account.json").write_text("{}")
        file = directory / "voice.env"
        file.write_text("".join(f"{name}={value}\n" for name, value in keys.items()))
        return file

    async def test_has_voice_when_it_has_keys(self, machine: Machine, environment: str) -> None:
        self.give(machine, environment, KEYS)
        status, said = await machine.run(
            "deploy.sh", environment, helm_fails_on="voice.enabled=true"
        )
        assert status == 1, said  # so helm was told to switch voice on
        assert "voice: on" in said

    async def test_has_none_without_keys(self, machine: Machine, environment: str) -> None:
        self.give(machine, environment, KEYS).unlink()
        status, said = await machine.run("deploy.sh", environment, helm_fails_on="component=app")
        assert status == 1, said
        assert "voice: on" not in said

    async def test_keys_are_made_a_secret_and_deleted_with_the_file(
        self, machine: Machine, environment: str
    ) -> None:
        file = self.give(machine, environment, KEYS)
        status, said = await machine.run("secrets.sh", environment)
        assert status == 0, said
        secret = machine.cluster / "cylist-voice"
        assert json.loads(secret.read_text())["data"] == encoded(KEYS)
        assert not any(value in said for value in KEYS.values())

        file.unlink()
        status, said = await machine.run("secrets.sh", environment)
        assert status == 0, said
        assert not secret.exists()

    async def test_bad_keys_are_refused(self, machine: Machine, environment: str) -> None:
        self.give(machine, environment, {**KEYS, "CYLIST_GEMINI_API_KEY": ""})
        status, said = await machine.run("secrets.sh", environment)
        assert status == 1
        assert "CYLIST_GEMINI_API_KEY" in said
        assert list(machine.cluster.iterdir()) == []

    async def test_a_failed_deploy_takes_new_keys_away(
        self, machine: Machine, environment: str
    ) -> None:
        self.give(machine, environment, KEYS)
        status, said = await machine.run("deploy.sh", environment, helm_fails_on="component=app")
        assert status == 1, said
        assert not (machine.cluster / "cylist-voice").exists()


class TestADeployThatFails:
    """The previous release is put back, and reads the Secret at its next restart."""

    @pytest.mark.parametrize("step", ["component=data", "component=app"])
    @pytest.mark.parametrize("before", [OLD_KEYS, None])
    @pytest.mark.parametrize("given", [KEYS, None])
    async def test_leaves_the_voice_keys_as_they_were(
        self,
        machine: Machine,
        given: dict[str, str] | None,
        before: dict[str, str] | None,
        step: str,
    ) -> None:
        if before is not None:
            machine.hold(before)
        if given is not None:
            machine.give(given)

        status, said = await machine.run("deploy.sh", "dev", "1", helm_fails_on=step)

        assert status == 1, said
        assert machine.held == (None if before is None else encoded(before))
        for value in {**KEYS, **encoded(KEYS), **encoded(OLD_KEYS)}.values():
            assert value not in said

    @pytest.mark.parametrize(
        ("before", "given", "restarts"),
        [(OLD_KEYS, KEYS, True), (OLD_KEYS, OLD_KEYS, False), (None, KEYS, False)],
    )
    async def test_restarts_what_was_put_back_with_the_wrong_keys(
        self,
        machine: Machine,
        before: dict[str, str] | None,
        given: dict[str, str],
        restarts: bool,
    ) -> None:
        """Helm puts the old release back while the new keys are still there,
        and its pods have read them by the time the old ones return."""
        if before is not None:
            machine.hold(before)
        machine.give(given)

        await machine.run("deploy.sh", "dev", "1", helm_fails_on="component=app")

        restarted = machine.cluster / "restarted"
        assert restarted.exists() is restarts
        if restarts:
            assert json.loads(restarted.read_text()) == {
                "names": ["deploy/cylist-1", "deploy/cylist-1-voice"],
                "keys": encoded(OLD_KEYS),
            }

    async def test_leaves_them_when_the_new_ones_are_refused(self, machine: Machine) -> None:
        machine.hold(OLD_KEYS)
        machine.give({**KEYS, "CYLIST_GEMINI_API_KEY": '""'})
        status, _ = await machine.run("deploy.sh", "dev", "1")
        assert status == 1
        assert machine.held == encoded(OLD_KEYS)

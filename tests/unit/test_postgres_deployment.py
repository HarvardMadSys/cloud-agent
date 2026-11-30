"""The bundled Postgres runs production settings, sized to be safe on a small machine.

The stack cannot be started here, so most of these checks read the Compose file;
one renders it through `docker compose config` when Compose is installed. They hold:

* the settings reach `postgres` as `-c name=value` pairs, each once, with the
  defaults ENVIRONMENT.md documents, and the sizes a machine decides come from
  variables;
* nothing changes durability;
* /dev/shm holds the parallel work those settings allow. Docker's 64 MB does not:
  even a parallel VACUUM at the stock maintenance_work_mem fails on it;
* Postgres has time to write its shutdown checkpoint before Docker kills it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "deploy/control-plane/docker-compose.yml"
ENVIRONMENT = ROOT / "ENVIRONMENT.md"

MIB = 1024 * 1024
#: `${NAME:-default}`, the only way the service takes a deployment's value.
_DEFAULTED = re.compile(r"\$\{(?P<name>[A-Z][A-Z0-9_]*):-(?P<default>[^}]*)\}")

#: What the service sets. The sizes that depend on the machine are variables.
EXPECTED = {
    "shared_buffers": "${AGENT_POSTGRES_SHARED_BUFFERS:-512MB}",
    "work_mem": "16MB",
    "max_wal_size": "${AGENT_POSTGRES_MAX_WAL_SIZE:-4GB}",
    "checkpoint_timeout": "15min",
    "wal_compression": "lz4",
    "random_page_cost": "1.1",
}
#: PostgreSQL 16's defaults, left alone, that size the parallel work in /dev/shm.
STOCK = {
    "maintenance_work_mem": "64MB",
    "hash_mem_multiplier": "2.0",
    "max_parallel_workers_per_gather": "2",
    "max_parallel_workers": "8",
}
#: Docker's /dev/shm for a container that names no shm_size, and its stop timeout.
DOCKER_DEFAULT_SHM = 64 * MIB
DOCKER_DEFAULT_STOP_SECONDS = 10
#: The slowest disk considered for a shutdown checkpoint: a small network volume.
SLOW_DISK_BYTES_PER_SECOND = 20 * MIB


def _postgres() -> dict:
    return yaml.safe_load(COMPOSE.read_text())["services"]["postgres"]


def _resolve(value: object) -> str:
    """The value Compose gives `value` when no variable it names is set."""
    return _DEFAULTED.sub(lambda match: match["default"], str(value))


def _settings(command: list[str]) -> dict[str, str]:
    """`postgres -c name=value ...` as a mapping; anything else fails."""
    assert command[0] == "postgres", command
    flags, assignments = command[1::2], command[2::2]
    assert len(flags) == len(assignments) and set(flags) <= {"-c"}, command
    settings: dict[str, str] = {}
    for assignment in assignments:
        name, equals, value = assignment.partition("=")
        assert equals and name and value, assignment
        assert name not in settings, f"{name} is set twice"
        settings[name] = value
    return settings


def _postgres_bytes(value: str) -> int:
    """A PostgreSQL memory setting (`512MB`) in bytes."""
    match = re.fullmatch(r"(\d+)(kB|MB|GB|TB)", value)
    assert match, value
    return int(match[1]) * {"kB": 1024, "MB": MIB, "GB": 1024 * MIB, "TB": 1024**2 * MIB}[match[2]]


def _compose_bytes(value: str) -> int:
    """A Compose byte value (`1g`, `512mb`, `1073741824`) in bytes."""
    match = re.fullmatch(r"(\d+)([bkmg]?)b?", value.lower())
    assert match, value
    return int(match[1]) * {"": 1, "b": 1, "k": 1024, "m": MIB, "g": 1024 * MIB}[match[2]]


def _seconds(value: str) -> int:
    """A Compose duration (`1m`, `90s`, `1m30s`) in seconds."""
    assert re.fullmatch(r"(\d+[hms])+", value), value
    unit = {"h": 3600, "m": 60, "s": 1}
    return sum(int(amount) * unit[suffix] for amount, suffix in re.findall(r"(\d+)([hms])", value))


def test_postgres_runs_production_settings_by_default():
    assert _settings(_postgres()["command"]) == EXPECTED


def test_nothing_changes_durability():
    """A commit is on disk when it returns, and a torn page can be repaired."""
    settings = _settings(_postgres()["command"])
    assert {"fsync", "synchronous_commit", "full_page_writes"}.isdisjoint(settings)


def test_dev_shm_holds_the_parallel_work_these_settings_allow():
    service = _postgres()
    settings = {**STOCK, **_settings(service["command"])}
    shm = _compose_bytes(_resolve(service["shm_size"]))
    per_gather = int(settings["max_parallel_workers_per_gather"])
    # A parallel hash join builds one shared table, allowed work_mem times
    # hash_mem_multiplier for the leader and for each worker.
    hash_join = (
        _postgres_bytes(_resolve(settings["work_mem"]))
        * float(settings["hash_mem_multiplier"])
        * (per_gather + 1)
    )
    # A parallel VACUUM keeps its dead tuples there, up to maintenance_work_mem
    # plus a header, which is why Docker's 64 MB cannot hold it at all.
    vacuum = _postgres_bytes(settings["maintenance_work_mem"])
    # Every parallel worker of the server in a hash join, beside one VACUUM.
    busiest = vacuum + int(settings["max_parallel_workers"]) // per_gather * hash_join
    assert shm > DOCKER_DEFAULT_SHM
    assert shm >= busiest, (
        f"/dev/shm holds {shm // MIB} MiB, and the parallel work at these settings "
        f"needs up to {busiest // MIB} MiB: raise shm_size with work_mem"
    )


def test_postgres_has_time_to_write_its_shutdown_checkpoint():
    """Killed mid-checkpoint, the next start replays the WAL before it serves."""
    service = _postgres()
    shared_buffers = _postgres_bytes(_resolve(_settings(service["command"])["shared_buffers"]))
    grace = _seconds(service["stop_grace_period"])
    assert grace > DOCKER_DEFAULT_STOP_SECONDS
    # A fast shutdown writes every dirty buffer, at worst all of shared_buffers.
    assert grace >= shared_buffers / SLOW_DISK_BYTES_PER_SECOND


def test_each_size_a_deployment_sets_is_documented_with_its_default():
    service = _postgres()
    found = _DEFAULTED.findall(" ".join(service["command"] + [str(service["shm_size"])]))
    assert {name for name, _ in found} == {
        "AGENT_POSTGRES_SHARED_BUFFERS",
        "AGENT_POSTGRES_MAX_WAL_SIZE",
        "AGENT_POSTGRES_SHM_SIZE",
    }
    rows = ENVIRONMENT.read_text().splitlines()
    for name, default in found:
        row = next((line for line in rows if line.startswith(f"| `{name}` |")), None)
        assert row is not None, f"ENVIRONMENT.md has no row for {name}"
        assert f"default `{default}`" in row, f"ENVIRONMENT.md does not give {name}'s default"


def test_compose_renders_the_defaults_and_a_deployments_sizes(tmp_path: Path):
    docker = shutil.which("docker")
    if (
        docker is None
        or subprocess.run(
            [docker, "compose", "version"], capture_output=True, check=False
        ).returncode
    ):
        pytest.skip("Docker Compose is needed to render the file")
    env_file = tmp_path / ".env"
    env_file.write_text("")
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("AGENT_", "COMPOSE_"))
    }

    command = [docker, "compose", "-p", "postgres-settings-test", "--env-file", str(env_file)]
    command += ["-f", str(COMPOSE), "config", "--format", "json"]

    def render(**sizes: str) -> dict:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            env={**environment, "AGENT_DEPLOYMENT_SHA": "0" * 40, **sizes},
            check=False,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["services"]["postgres"]

    default = render()
    assert default["command"] == ["postgres"] + [
        part for name, value in EXPECTED.items() for part in ("-c", f"{name}={_resolve(value)}")
    ]
    assert int(default["shm_size"]) == 1024 * MIB

    sized = render(
        AGENT_POSTGRES_SHARED_BUFFERS="4GB",
        AGENT_POSTGRES_MAX_WAL_SIZE="16GB",
        AGENT_POSTGRES_SHM_SIZE="2g",
    )
    settings = _settings(sized["command"])
    assert (settings["shared_buffers"], settings["max_wal_size"]) == ("4GB", "16GB")
    assert int(sized["shm_size"]) == 2048 * MIB

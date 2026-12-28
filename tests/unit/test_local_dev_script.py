"""`deploy/local/dev.sh`: the database is checked before it is migrated, and secrets stay private.

The script runs over stand-in `docker` and `docker-compose` commands that
record what they are asked, so the order of its steps and the env file it
writes are read directly. The production deploy's own order is tested with
`deploy/control-plane/deploy.sh`; these are the local stack's.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

from cloud_agent.tokens import ENV_SIGNING_SECRET, sandbox_manager_token
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY

_LOCAL_DEV_SCRIPT = Path(__file__).resolve().parents[2] / "deploy/local/dev.sh"


_RETAINED_LOCAL_ENV = (
    "AGENT_POSTGRES_PASSWORD=retained-password\n"
    "AGENT_DATABASE_URL=postgresql://cloudagent:retained-password@postgres/cloudagent\n"
    "AGENT_CONTROL_TOKEN_SECRET=keep\n"
    "LOCAL_PROJECT_NAME=freeinference-local\n"
    "LOCAL_RELAY_NETWORK=freeinference-local-agent-relays\n"
    "LOCAL_CHAT_NETWORK_POOL=10.240.0.0/16\n"
    "LOCAL_EGRESS_DNS_SERVER=192.168.5.1\n"
    "LOCAL_EDGE_PORT=13002\n"
    "AGENT_WEB_BASE_URL=http://127.0.0.1:13002\n"
)


def _local_up(
    tmp_path: Path, *arguments: str, full_stack: str = "--no-build"
) -> tuple[subprocess.CompletedProcess, list]:
    """`dev.sh` with ``arguments`` over a stand-in Compose, up to `up --detach <full_stack>`."""
    script = tmp_path / "repo/deploy/local/dev.sh"
    script.parent.mkdir(parents=True)
    shutil.copy2(_LOCAL_DEV_SCRIPT, script)
    (script.parent / ".env.local").write_text(_RETAINED_LOCAL_ENV)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    compose_log = tmp_path / "compose.log"
    docker = fake_bin / "docker"
    # Every question goes unanswered, `docker compose version` included, so the
    # script runs the stand-in Compose below.
    docker.write_text("#!/bin/sh\nexit 1\n")
    docker.chmod(0o755)
    compose = fake_bin / "docker-compose"
    compose.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$*" >>"$COMPOSE_LOG"\n'
        'case "$*" in\n'
        "  *' exec -T postgres pg_isready') exit 0 ;;\n"
        # The full stack is where this test stops: nothing after it is asked.
        f"  *' up --detach {full_stack} --remove-orphans') exit 23 ;;\n"
        "  *) exit 0 ;;\n"
        "esac\n"
    )
    compose.chmod(0o755)
    result = subprocess.run(
        ["sh", str(script), *arguments],
        env={
            **os.environ,
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "COMPOSE_LOG": str(compose_log),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result, compose_log.read_text().splitlines()


def test_local_up_probes_the_database_before_migrating_it(tmp_path: Path) -> None:
    """The order the production deploy keeps: probe, migrate, then start."""
    _result, calls = _local_up(tmp_path, "up", "--no-build")

    def first(fragment: str) -> int:
        return next(index for index, call in enumerate(calls) if call.endswith(fragment))

    probe = next(
        index for index, call in enumerate(calls) if " run --rm --no-deps migrate python -c" in call
    )
    migrate = first(" run --rm --no-deps migrate")
    assert probe < migrate
    assert any(
        call.endswith(" up --detach --no-build --remove-orphans") for call in calls[migrate:]
    )


def test_local_dev_without_a_command_builds_and_starts_the_stack(tmp_path: Path) -> None:
    result, calls = _local_up(tmp_path, full_stack="--build")
    assert result.returncode == 23, result.stderr
    assert calls[-1].endswith(" up --detach --build --remove-orphans")


def test_an_env_file_without_the_model_relay_port_gets_the_local_one(tmp_path: Path) -> None:
    """The production default, 8002, may be taken on a developer's machine."""
    script, fake_bin = _local_checkout(tmp_path)
    (script.parent / ".env.local").write_text(_RETAINED_LOCAL_ENV)
    seen = tmp_path / "port"
    (fake_bin / "docker-compose").write_text(
        f'#!/bin/sh\nprintf "%s" "$AGENT_MODEL_RELAY_PORT" >"{seen}"\n'
    )
    assert _local_config(script, fake_bin).returncode == 0
    assert seen.read_text() == "18002"


@pytest.mark.parametrize(
    ("line", "profiles"),
    [("", "edge"), ("COMPOSE_PROFILES=pgadmin\n", "edge,pgadmin")],
    ids=["no-profile", "pgadmin"],
)
def test_the_browser_reaches_the_stack_through_the_production_edge(
    tmp_path: Path, line: str, profiles: str
) -> None:
    """A second edge would have to repeat every rule of the first."""
    script, fake_bin = _local_checkout(tmp_path)
    (script.parent / ".env.local").write_text(_RETAINED_LOCAL_ENV + line)
    seen = tmp_path / "edge"
    (fake_bin / "docker-compose").write_text(
        "#!/bin/sh\n"
        f'printf "%s %s:%s" "$COMPOSE_PROFILES" "$AGENT_EDGE_BIND" "$AGENT_EDGE_PORT" >"{seen}"\n'
    )
    assert _local_config(script, fake_bin).returncode == 0
    assert seen.read_text() == f"{profiles} 127.0.0.1:13002"


def test_the_local_host_is_given_the_credential_the_control_plane_derives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The script stands in for server setup, so it repeats the derivation in shell."""
    script, fake_bin = _local_checkout(tmp_path)
    seen = tmp_path / "credential"
    (fake_bin / "docker-compose").write_text(
        f'#!/bin/sh\nprintf "%s" "$AGENT_SANDBOX_MANAGER_TOKEN" >"{seen}"\n'
    )
    # A value an earlier release wrote to the file, or one in the caller's shell, is not used.
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "from-the-shell")
    assert _local_config(script, fake_bin).returncode == 0

    values = _env_values(script.parent / ".env.local")
    monkeypatch.setenv(ENV_SIGNING_SECRET, values[ENV_SIGNING_SECRET])
    compose = yaml.safe_load((_LOCAL_DEV_SCRIPT.parent / "docker-compose.yml").read_text())
    hosts = {
        service["environment"]["AGENT_RUNNER_HOST"]
        for service in compose["services"].values()
        if "AGENT_RUNNER_HOST" in service.get("environment", {})
    }
    assert [seen.read_text()] == [sandbox_manager_token(host=host) for host in hosts]


def _local_config(script: Path, fake_bin: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["sh", str(script), "config"],
        env={**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )


def _local_checkout(tmp_path: Path) -> tuple[Path, Path]:
    script = tmp_path / "repo/deploy/local/dev.sh"
    script.parent.mkdir(parents=True)
    shutil.copy2(_LOCAL_DEV_SCRIPT, script)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    # `docker volume ls` answers that no Postgres volume exists; nothing else answers.
    (fake_bin / "docker").write_text(
        '#!/bin/sh\ncase "$1 $2" in "volume ls") exit 0 ;; esac\nexit 1\n'
    )
    (fake_bin / "docker-compose").write_text("#!/bin/sh\n")
    for name in ("docker", "docker-compose"):
        (fake_bin / name).chmod(0o755)
    return script, fake_bin


def _env_values(path: Path) -> dict[str, str]:
    return dict(
        line.split("=", 1)
        for line in path.read_text().splitlines()
        if line and not line.startswith("#")
    )


_SECRET_NAMES = (
    "AGENT_POSTGRES_PASSWORD",
    "AGENT_LOCAL_SESSION_SECRET",
    "AGENT_SETTINGS_ENCRYPTION_KEY",
    "AGENT_CONTROL_TOKEN_SECRET",
    "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY",
    "LOCAL_ENROLL_TOKEN",
)


def test_a_fresh_local_env_is_private_with_its_own_account_and_settings_keys(
    tmp_path: Path,
) -> None:
    """Credentials are written once: a later run neither rotates nor adds to them."""
    generated = []
    for name in ("first", "second"):
        script, fake_bin = _local_checkout(tmp_path / name)
        result = _local_config(script, fake_bin)
        assert result.returncode == 0, result.stderr
        dotenv = script.parent / ".env.local"
        # Created under umask 077: readable by its owner alone.
        assert stat.S_IMODE(dotenv.stat().st_mode) == 0o600
        generated.append(_env_values(dotenv))
    for values in generated:
        secrets = [values[name] for name in _SECRET_NAMES]
        assert all(re.fullmatch(r"[0-9a-f]{64}", secret) for secret in secrets), values
        assert len(set(secrets)) == len(secrets), "each secret is drawn on its own"
        assert values["AGENT_MODEL_RELAY_BIND"] == "127.0.0.1"
        assert values["AGENT_MODEL_RELAY_PORT"] == "18002"
        # Below its minimum the host's first enrollment drops it.
        assert HOST_SETTINGS_BY_KEY["chat_idle_timeout_s"].accepts(
            int(values["LOCAL_CHAT_IDLE_TIMEOUT_S"])
        )
        # The account system's key alone: a Gateway session secret is never written.
        assert "AGENT_SESSION_SECRET" not in values
    first, second = generated
    assert all(first[name] != second[name] for name in _SECRET_NAMES)

    written = dotenv.read_text()
    result = _local_config(script, fake_bin)
    assert result.returncode == 0, result.stderr
    assert dotenv.read_text() == written
    assert stat.S_IMODE(dotenv.stat().st_mode) == 0o600

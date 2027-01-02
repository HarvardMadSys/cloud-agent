"""Static checks on the self-hosted runner deployment.

A compose file cannot be unit-tested by running it, but the properties that
matter here are structural: a relay network that is not actually internal, or
a flag the runner does not implement, are silent failures — the first weakens
the sandbox boundary without anyone noticing, the second only shows up when a
runner container crash-loops in production.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType

import pytest
import yaml

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    import tomli as tomllib

from cloud_agent.domain.attachments import (
    MAX_ATTACHMENT_FILE_BYTES,
    MAX_ATTACHMENT_PATH_LENGTH,
    MAX_CONTENT_TYPE_LENGTH,
)
from cloud_agent.profile.user_profile import MAX_PROFILE_REQUEST_BYTES
from cloud_agent.providers.compute.setup_tunnels import _REMOTE_SCRIPT
from cloud_agent.schemas.compute import MAX_DEPLOYMENT_PROFILE_REQUEST_BYTES
from cloud_agent.schemas.workspace import (
    MAX_WORKSPACE_WRITE_REQUEST_BYTES,
    AgentWorkspaceWriteRequest,
)
from cloud_agent_host.local_settings import _runner_local_settings
from cloud_agent_host.runner import build_parser

REPO_ROOT = Path(__file__).resolve().parents[2]
_COMPOSE = REPO_ROOT / "deploy/host/docker-compose.sandbox.yml"
_CONTROL_PLANE_COMPOSE = REPO_ROOT / "deploy/control-plane/docker-compose.yml"
_LOCAL_COMPOSE = REPO_ROOT / "deploy/local/docker-compose.yml"
_LOCAL_DEV_SCRIPT = REPO_ROOT / "deploy/local/dev.sh"
_DOCKERFILE = Path(__file__).resolve().parents[2] / "deploy/sandbox/Dockerfile.agent-sandbox"
_CODEX_REQUIREMENTS = Path(__file__).resolve().parents[2] / "deploy/sandbox/codex-requirements.toml"
#: The hand-provisioning reference for the far machines' sshd tunnel policy.
_SSHD_REFERENCE = REPO_ROOT / "deploy/host/sshd-tunnels.conf.example"


@pytest.fixture(scope="module")
def compose() -> dict:
    """Parse the runner compose overlay."""
    return yaml.safe_load(_COMPOSE.read_text())


@pytest.fixture(scope="module")
def local_compose() -> dict:
    """Parse the Docker-only complete local stack overlay."""
    return yaml.safe_load(_LOCAL_COMPOSE.read_text())


def test_local_dev_script_uses_an_existing_env_without_rotating_it(tmp_path: Path) -> None:
    """A checkout update must not require deleting local credentials first."""
    script = tmp_path / "repo/deploy/local/dev.sh"
    script.parent.mkdir(parents=True)
    shutil.copy2(_LOCAL_DEV_SCRIPT, script)
    dotenv = script.parent / ".env.local"
    written = (
        "AGENT_LOCAL_SESSION_SECRET=keep-this-secret\n"
        "AGENT_CONTROL_TOKEN_SECRET=keep-this-signing-key\n"
        "AGENT_DEPLOYMENT_SHA=unknown\n"
        "LOCAL_EDGE_PORT=23002\n"
        "AGENT_WEB_BASE_URL=http://127.0.0.1:23002\n"
        "AGENT_PUBLIC_API_URL=http://127.0.0.1:23002/api\n"
    )
    dotenv.write_text(written)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    # Force the script's documented standalone fallback even on CI hosts that
    # have a real Compose plugin. Otherwise `docker compose version` escapes
    # this hermetic fixture and the real plugin tries to render files that the
    # deliberately minimal temporary checkout does not contain.
    fake_docker = fake_bin / "docker"
    fake_docker.write_text("#!/bin/sh\nexit 1\n")
    fake_docker.chmod(0o755)
    fake_compose = fake_bin / "docker-compose"
    compose_env = tmp_path / "compose-env"
    fake_compose.write_text(
        "#!/bin/sh\n"
        'printf \'%s\\n\' "$AGENT_WEB_BASE_URL" "$AGENT_PUBLIC_API_URL" '
        '"$AGENT_DEPLOYMENT_SHA" >"$COMPOSE_ENV_LOG"\n'
    )
    fake_compose.chmod(0o755)

    result = subprocess.run(
        ["sh", str(script), "config"],
        env={
            **os.environ,
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "COMPOSE_ENV_LOG": str(compose_env),
            # A second local stack should not inherit the URLs persisted for
            # the first one's port.
            "LOCAL_EDGE_PORT": "24002",
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert dotenv.read_text() == written
    assert compose_env.read_text().splitlines() == [
        "http://127.0.0.1:24002",
        "http://127.0.0.1:24002/api",
        "unknown",
    ]


def _local_dev_with_resolver(tmp_path: Path, resolv_answer: str) -> tuple[Path, dict]:
    script = tmp_path / "repo/deploy/local/dev.sh"
    script.parent.mkdir(parents=True)
    shutil.copy2(_LOCAL_DEV_SCRIPT, script)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    runs = tmp_path / "docker-runs"
    fake_docker = fake_bin / "docker"
    # `compose version` fails so the standalone fallback below is used; no
    # Postgres volume exists, so a new env file is written; a `run` answers as
    # the engine's resolv.conf would, through the real awk.
    fake_docker.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        '  run) echo run >>"$DOCKER_RUNS"; shift $(($# - 2)); '
        'printf "%b" "$RESOLV_ANSWER" | awk "$1" ;;\n'
        "  volume) exit 0 ;;\n"
        "  *) exit 1 ;;\n"
        "esac\n"
    )
    fake_docker.chmod(0o755)
    fake_compose = fake_bin / "docker-compose"
    fake_compose.write_text("#!/bin/sh\nexit 0\n")
    fake_compose.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{fake_bin}:{os.environ['PATH']}",
        "DOCKER_RUNS": str(runs),
        "RESOLV_ANSWER": resolv_answer,
    }
    return script, env


@pytest.mark.parametrize(
    "resolv,expected",
    [
        # Loopback is this engine's, not the sandbox's; IPv6 is refused.
        ("nameserver 127.0.0.53\nnameserver 10.0.0.2\n", "10.0.0.2"),
        ("nameserver fd00::1\n", "1.1.1.1"),
    ],
)
def test_local_dev_records_the_resolver_containers_already_use(
    tmp_path: Path, resolv: str, expected: str
) -> None:
    script, env = _local_dev_with_resolver(tmp_path, resolv)

    first = subprocess.run(
        ["sh", str(script), "config"], env=env, capture_output=True, text=True, check=False
    )
    assert first.returncode == 0, first.stderr
    second = subprocess.run(
        ["sh", str(script), "config"], env=env, capture_output=True, text=True, check=False
    )
    assert second.returncode == 0, second.stderr

    lines = (script.parent / ".env.local").read_text().splitlines()
    assert [line for line in lines if line.startswith("LOCAL_EGRESS_DNS_SERVER=")] == [
        f"LOCAL_EGRESS_DNS_SERVER={expected}"
    ]
    # Written once: an operator's edit is not overwritten by a later start.
    assert (tmp_path / "docker-runs").read_text().splitlines() == ["run"]


def test_local_dev_refuses_to_replace_lost_credentials_for_an_existing_database(
    tmp_path: Path,
) -> None:
    script = tmp_path / "repo/deploy/local/dev.sh"
    script.parent.mkdir(parents=True)
    shutil.copy2(_LOCAL_DEV_SCRIPT, script)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_compose = fake_bin / "docker-compose"
    fake_compose.write_text("#!/bin/sh\nexit 0\n")
    fake_compose.chmod(0o755)
    fake_docker = fake_bin / "docker"
    fake_docker.write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        "  'volume ls --quiet --filter label=com.docker.compose.project=freeinference-local "
        "--filter label=com.docker.compose.volume=agent-postgres')\n"
        "    echo freeinference-local_agent-postgres ;;\n"
        "  *) exit 1 ;;\n"
        "esac\n",
    )
    fake_docker.chmod(0o755)

    result = subprocess.run(
        ["sh", str(script), "config"],
        env={**os.environ, "PATH": f"{fake_bin}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert not (script.parent / ".env.local").exists()
    assert "still owns its Postgres volume" in result.stderr
    assert "will not delete the volume or invent a new password" in result.stderr


@pytest.mark.parametrize("prebuilt", [False, True])
def test_local_up_stops_before_full_stack_when_retained_database_auth_fails(
    tmp_path: Path,
    prebuilt: bool,
) -> None:
    script = tmp_path / "repo/deploy/local/dev.sh"
    script.parent.mkdir(parents=True)
    shutil.copy2(_LOCAL_DEV_SCRIPT, script)
    (script.parent / ".env.local").write_text(
        "AGENT_POSTGRES_PASSWORD=wrong-retained-password\n"
        "AGENT_DATABASE_URL=postgresql://cloudagent:wrong-retained-password@postgres/cloudagent\n"
        "AGENT_CONTROL_TOKEN_SECRET=keep\n"
        "LOCAL_PROJECT_NAME=freeinference-local\n"
        "LOCAL_RELAY_NETWORK=freeinference-local-agent-relays\n"
        "LOCAL_CHAT_NETWORK_POOL=10.240.0.0/16\n"
        "LOCAL_EGRESS_DNS_SERVER=192.168.5.1\n"
        "LOCAL_EDGE_PORT=13002\n"
        "AGENT_WEB_BASE_URL=http://127.0.0.1:13002\n"
    )
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    compose_log = tmp_path / "compose.log"
    docker = fake_bin / "docker"
    docker.write_text("#!/bin/sh\nexit 1\n")
    docker.chmod(0o755)
    compose = fake_bin / "docker-compose"
    compose.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$*" >>"$COMPOSE_LOG"\n'
        'case "$*" in\n'
        "  *' exec -T postgres pg_isready') exit 0 ;;\n"
        "  *' run --rm --no-deps migrate python -c '*) exit 17 ;;\n"
        "  *) exit 0 ;;\n"
        "esac\n"
    )
    compose.chmod(0o755)

    result = subprocess.run(
        ["sh", str(script), "up", *(["--no-build"] if prebuilt else [])],
        env={
            **os.environ,
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "COMPOSE_LOG": str(compose_log),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    calls = compose_log.read_text()

    assert result.returncode != 0
    assert (" build sandbox-image keys" in calls) is not prebuilt
    assert " up --detach postgres" in calls
    assert " run --rm --no-deps migrate python -c" in calls
    assert " up --detach --build" not in calls
    assert "cannot authenticate to the existing Postgres volume" in result.stderr


def test_complete_local_stack_publishes_nothing_of_its_own(local_compose: dict):
    """Its browser entrypoint is the production file's edge, which dev.sh turns on."""
    assert [name for name, service in local_compose["services"].items() if "ports" in service] == []


def test_complete_local_sandbox_network_has_only_narrow_relays(local_compose: dict):
    on_relays = {
        name
        for name, service in local_compose["services"].items()
        if "agent-relays" in (service.get("networks") or {})
    }

    assert local_compose["networks"]["agent-relays"]["internal"] is True
    assert on_relays == {"mcp-relay"}


def test_complete_local_stack_uses_the_one_network(local_compose: dict):
    """The local stack runs the production network, not a closed local variant."""
    for name in ("runner", "sandbox-manager"):
        env = local_compose["services"][name]["environment"]
        assert (
            env["AGENT_RELAY_NETWORK"] == "${LOCAL_RELAY_NETWORK:-freeinference-local-agent-relays}"
        )
        assert env["AGENT_EGRESS_DNS_SERVER"].startswith("${LOCAL_EGRESS_DNS_SERVER:?")
        assert env["AGENT_EGRESS_CHAT_NETWORK_POOL"] == "${LOCAL_CHAT_NETWORK_POOL:-10.240.0.0/16}"
    for service in local_compose["services"].values():
        for key in service.get("environment") or {}:
            assert "TIER" not in key and "PROXY" not in key, key


def test_mcp_only_listener_receives_the_connection_decryption_key() -> None:
    """A healthy relay must be able to resolve the owner's stored connection."""
    control_compose = yaml.safe_load(_CONTROL_PLANE_COMPOSE.read_text())
    relay_env = control_compose["services"]["mcp-relay"]["environment"]

    assert "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY" in relay_env
    assert "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY" in relay_env["AGENT_SOURCE_CONTROL_ENCRYPTION_KEY"]


def test_a_service_holding_many_sockets_raises_its_descriptor_limit() -> None:
    """A container can start with 1,024 descriptors, which a few hundred users exceed."""
    services = yaml.safe_load(_CONTROL_PLANE_COMPOSE.read_text())["services"]

    for service in ("control-plane", "mcp-relay", "github-relay", "model-relay"):
        assert services[service]["ulimits"]["nofile"] == {"soft": 65536, "hard": 65536}, service


def test_complete_local_host_data_is_docker_owned(local_compose: dict):
    """Runner/sandbox manager may control Docker but may not map app data from the host."""
    named = set(local_compose["volumes"])
    control = local_compose["services"]["control-plane"]
    assert control["environment"]["AGENT_GITHUB_APP_PRIVATE_KEY_PATH"] == ""
    assert control["volumes"] == ["local-empty-github-key:/etc/cloud-agent/github-app.pem:ro"]
    for service_name in ("runner", "sandbox-manager", "archive-relay"):
        for mount in local_compose["services"][service_name]["volumes"]:
            source = _split_mount(mount)[0]
            if "docker.sock" in source:
                assert mount.endswith(":ro")
            else:
                assert source in named, f"{service_name} maps host data through {mount}"


def test_the_standalone_edge_is_opt_in_and_loopback():
    """The edge exists only for a deployment that owns its hostname.

    Under a parent site's hostname that site already splits `/agents/*`
    between the two services, so an edge that started unconditionally would
    be a second, unused listener on every deployment — and one that dropped
    its profile by accident would appear on the next deploy of all of them.
    Loopback by default for the same reason every other published port is:
    the tunnel is on the host, and nothing else should reach it.
    """
    # The `compose` fixture is the runner host's stack; the edge lives beside
    # the control plane and the web app, in the other file.
    edge = yaml.safe_load(_CONTROL_PLANE_COMPOSE.read_text())["services"]["edge"]
    assert edge["profiles"] == ["edge"]
    assert edge["ports"] == ["${AGENT_EDGE_BIND:-127.0.0.1}:${AGENT_EDGE_PORT:-3003}:80"]
    assert edge["networks"] == ["control-plane"]


def test_the_standalone_edge_strips_the_api_prefix():
    """`/api/` must reach the control plane as `/`.

    The control plane serves `/v1/...` at its root, exactly as it does behind
    the console (whose rewrite strips `/agents/api`). A `proxy_pass` without
    the trailing slash forwards the prefix, and every API call 404s while the
    HTML still loads — a failure that reads as a client bug.
    """
    text = (REPO_ROOT / "deploy/control-plane/edge.nginx.conf").read_text()
    api = text[text.index("location /api/") : text.index("location / ")]
    assert "proxy_pass http://cloud_agent_api/;" in api
    assert "proxy_buffering off;" in api, "the control plane streams events over SSE"


@pytest.mark.parametrize(
    "file,prefix,upstream",
    [
        ("deploy/control-plane/edge.nginx.conf", "/api", "http://cloud_agent_api"),
    ],
)
def test_edge_allows_the_largest_supported_attachment_json(file, prefix, upstream):
    """A valid base64 upload must fit the proxy limit and retain its API path."""
    config = (REPO_ROOT / file).read_text()
    route = f"{prefix}/v1/uploads"
    match = re.search(r"location = " + re.escape(route) + r"\s*\{([^}]+)\}", config)
    assert match is not None, "uploads need a distinct bounded proxy body limit"
    block = match.group(1)
    limit = re.search(r"client_max_body_size\s+(\d+)([km]?)\s*;", block)
    assert limit is not None
    maximum = int(limit.group(1)) * {"": 1, "k": 1024, "m": 1024 * 1024}[limit.group(2)]
    body = json.dumps(
        {
            # Control characters/non-ASCII metadata can consume six JSON bytes
            # per character; include that envelope rather than just base64.
            "path": "\u0100" * MAX_ATTACHMENT_PATH_LENGTH,
            "content_base64": base64.b64encode(bytes(MAX_ATTACHMENT_FILE_BYTES)).decode(),
            "content_type": "\u0100" * MAX_CONTENT_TYPE_LENGTH,
        }
    ).encode()
    assert len(body) <= maximum <= 8 * 1024 * 1024
    assert f"proxy_pass {upstream}/v1/uploads;" in block
    # The two with a question before the body name theirs again for the question, and once
    # for the location both are handed to.
    assert config.count("client_max_body_size") == 7, "other routes retain the default"


def test_edge_allows_the_largest_profile_request_the_api_reads():
    """Any other route's 1 MiB default would refuse a picture the form and the API accept."""
    config = (REPO_ROOT / "deploy/control-plane/edge.nginx.conf").read_text()
    match = re.search(r"location = /api/v1/profile\s*\{([^}]+)\}", config)
    assert match is not None
    limit = re.search(r"client_max_body_size\s+(\d+)m;", match.group(1))
    assert limit is not None
    assert MAX_PROFILE_REQUEST_BYTES <= int(limit.group(1)) * 1024 * 1024 <= 3 * 1024 * 1024
    assert "proxy_pass http://cloud_agent_api/v1/profile;" in match.group(1)


@pytest.mark.parametrize(
    ("location", "check", "limit"),
    [
        (
            "~ ^/api/v1/tasks/[^/]+/files$",
            "/_file_save_access",
            MAX_WORKSPACE_WRITE_REQUEST_BYTES,
        ),
        (
            "= /api/v1/admin/compute-deployment-profiles",
            "/_server_setup_access",
            MAX_DEPLOYMENT_PROFILE_REQUEST_BYTES,
        ),
    ],
)
def test_a_large_body_has_the_api_s_limit_and_is_taken_only_after_a_check(location, check, limit):
    config = (REPO_ROOT / "deploy/control-plane/edge.nginx.conf").read_text()
    match = re.search(r"location " + re.escape(location) + r" \{\n(.*?)\n        \}", config, re.S)
    assert match is not None
    block = match.group(1)
    assert f"auth_request {check};" in block
    assert f"client_max_body_size {limit >> 20}m;" in block and limit % (1 << 20) == 0
    # The count is where only an admitted request arrives.
    assert "limit_conn" not in block and "try_files /.admitted @large_body;" in block
    assert re.search(r"location @large_body \{\n        limit_conn \w+ \d+;", config)


def test_any_file_at_the_limit_fits_its_request():
    """A character takes at most six bytes in JSON for each byte it takes in the file."""
    field = AgentWorkspaceWriteRequest.model_fields["content"]
    longest = next(rule.max_length for rule in field.metadata if hasattr(rule, "max_length"))
    for text in ("\0" * longest, "й" * (longest // 2), "😀" * (longest // 4)):
        assert len(json.dumps({"content": text})) <= MAX_WORKSPACE_WRITE_REQUEST_BYTES


def test_a_server_setup_with_this_release_s_bundle_fits_twice(tmp_path):
    """The bundle grows with the backend; the limit has to be raised before it is reached."""
    built = subprocess.run(
        [
            *(sys.executable, REPO_ROOT / "deploy/release/build_host_bundle.py"),
            *("--root", REPO_ROOT, "--output", tmp_path, "--source-commit", "a" * 40),
        ],
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    bundle = (tmp_path / "source.tar.gz").stat().st_size
    assert bundle * 4 / 3 * 2 <= MAX_DEPLOYMENT_PROFILE_REQUEST_BYTES


@pytest.mark.parametrize("file", ["deploy/control-plane/edge.nginx.conf"])
def test_shipped_proxies_overwrite_the_forwarded_address(file):
    """The audit trail must not record an address the caller wrote.

    With ``AGENT_TRUST_PROXY_HEADERS`` on, ``get_client_ip`` takes the last
    ``X-Forwarded-For`` entry. ``$proxy_add_x_forwarded_for`` appends to the
    header the caller sent, so the entries before it are the caller's choice.
    Each shipped proxy replaces it with the one peer address nginx knows.
    """
    config = (REPO_ROOT / file).read_text()
    live = [line.split("#", 1)[0] for line in config.splitlines()]
    assert not any("$proxy_add_x_forwarded_for" in line for line in live)
    forwarded = [
        line.strip() for line in live if re.search(r"proxy_set_header\s+X-Forwarded-For", line)
    ]
    assert forwarded, f"{file} forwards no client address at all"
    assert set(forwarded) == {"proxy_set_header X-Forwarded-For $remote_addr;"}, forwarded


def test_control_and_runner_install_locked_production_dependencies():
    """Both images consume uv.lock without an unlocked pip project install."""
    for file in ("deploy/control-plane/Dockerfile", "deploy/host/Dockerfile.agent-runner"):
        recipe = (REPO_ROOT / file).read_text()
        assert "uv.lock" in recipe
        assert "uv sync --frozen --no-dev --no-install-project" in recipe
        assert '"uv==${UV_VERSION}"' in recipe
        assert "pip install --no-cache-dir ." not in recipe
    control = (REPO_ROOT / "deploy/control-plane/Dockerfile").read_text()
    assert "uv sync --frozen --no-dev --no-editable" in control


def test_the_relay_network_is_internal(compose: dict):
    """The relay discovery network needs no route, and holds no sandbox.

    Group lifecycle reads the MCP relay's identity there and attaches it
    to each group's own bridge; the runner refuses to start if it is routable.
    """
    assert compose["networks"]["agent-relays"]["internal"] is True


def test_default_backend_is_vm_isolated(compose: dict):
    """Self-hosted defaults to a kernel boundary per job, not a shared one."""
    env = compose["services"]["runner"]["environment"]
    assert "kata" in env["AGENT_SANDBOX_BACKEND"]


def test_runner_uses_enrollment_not_a_shared_claim_secret(compose: dict):
    env = compose["services"]["runner"]["environment"]
    assert "AGENT_DISPATCHER_TOKEN" not in env
    assert "AGENT_ENROLL_TOKEN" in env
    assert "AGENT_HOST_CREDENTIAL_FILE" in env


def test_compose_only_uses_flags_the_runner_implements(compose: dict):
    """Every flag in the compose command must exist, or the container crash-loops."""
    command = compose["services"]["runner"]["command"]
    flags = {arg for arg in command if isinstance(arg, str) and arg.startswith("--")}
    known = {
        action_option
        for action in build_parser()._actions
        for action_option in action.option_strings
    }
    assert flags <= known, f"compose passes unknown flags: {flags - known}"


def test_sandbox_image_carries_no_credentials():
    """No secret may be baked into the image the agent runs in."""
    text = _DOCKERFILE.read_text()
    for forbidden in ("GITHUB_TOKEN", "ANTHROPIC_API_KEY", "AGENT_DISPATCHER_TOKEN", "hyi-"):
        assert forbidden not in text, f"{forbidden} must never be baked into the sandbox image"


def test_sandbox_image_runs_as_non_root():
    """A kernel escape should have to start from an unprivileged user."""
    text = _DOCKERFILE.read_text()
    assert "USER agent" in text
    assert text.index("USER agent") < text.index("WORKDIR /workspace")


def test_codex_mcp_is_constrained_to_an_empty_requirements_allowlist():
    """User, project, and plugin MCP servers are disabled after config merge.

    Codex 0.145 treats the presence of top-level ``mcp_servers`` requirements
    as the server allowlist. The same empty allowlist is applied a second time
    to plugin-provided MCP servers, so an empty table is stronger than
    ``--ignore-user-config`` alone.
    """
    requirements = tomllib.loads(_CODEX_REQUIREMENTS.read_text())
    assert requirements == {"mcp_servers": {}}
    assert "codex-requirements.toml /etc/codex/requirements.toml" in _DOCKERFILE.read_text()


# ── the chain from compose file to a running sandbox ───────────────────
#
# Each of these encodes a way the self-hosted deployment failed while every
# individual file looked correct in isolation. They are static because the
# alternative is discovering them one at a time on a remote host.


def _split_mount(mount: str) -> list[str]:
    """Split a compose volume on its separators, not on the ones inside ``${}``.

    ``${VAR:-/default}`` contains a colon of its own, so a naive split reports
    a mismatch that is not there.
    """
    parts: list[str] = []
    depth = 0
    current = ""
    for char in mount:
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        if char == ":" and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += char
    parts.append(current)
    return parts


def _expand(value: str) -> str:
    """Resolve ``${VAR:-default}`` to its default, as an unset environment would."""
    return re.sub(r"\$\{[A-Za-z_][A-Za-z0-9_]*:-([^}]*)\}", r"\1", value)


def test_the_relay_network_name_is_pinned(compose: dict):
    """Compose prefixes generated network names with the project name.

    The runner looks the relays up by this exact name, so without an explicit
    one it asks for `agent-relays` while the network that exists is
    `<project>_agent-relays`, and every group fails to find its relays. The
    name is derived from the project, so two stacks on one machine never
    discover each other's relays.
    """
    name = compose["networks"]["agent-relays"]["name"]
    assert "COMPOSE_PROJECT" in name
    for service in ("runner", "sandbox-manager"):
        assert compose["services"][service]["environment"]["AGENT_RELAY_NETWORK"] == name


def test_the_mcp_name_resolves_on_every_network_that_is_given_it(compose: dict):
    """**The name is handed to two services on two different networks.**

    The runner sits on `internal`, and group lifecycle finds the relay by the
    same name on `agent-relays` before attaching it, under that name, to a
    group bridge. Both are handed the same `AGENT_SANDBOX_MCP_URL`. A Docker
    network alias is per-network, so declaring it on one resolves for one of
    them and NXDOMAINs for the other.

    Caught in review: the alias was on the sandbox side only, while the
    comment above it already claimed both. Nothing here compared the name a
    service is *given* against the networks it can resolve it on, so both
    halves looked right in isolation.
    """
    tunnel = compose["services"]["mcp-tunnel"]
    hostname = "${AGENT_MCP_HOSTNAME:-agent-mcp}"

    # Which networks can resolve the name.
    resolves_on = {
        network
        for network, config in (tunnel.get("networks") or {}).items()
        if hostname in ((config or {}).get("aliases") or [])
    }

    # Which networks a service that was handed the name actually sits on.
    needs_it: set[str] = set()
    for svc in compose["services"].values():
        env = svc.get("environment") or {}
        if not any(hostname in str(value) for value in env.values()):
            continue
        networks = svc.get("networks")
        needs_it.update(networks if isinstance(networks, list) else (networks or {}).keys())

    # The sandbox is not a compose service. Lifecycle discovers the relay on
    # the relay network by this alias, so that network counts too.
    needs_it.add("agent-relays")

    unresolvable = sorted(needs_it - resolves_on)
    assert not unresolvable, (
        f"services on {unresolvable} are given {hostname} but cannot resolve it; "
        f"the alias is declared only on {sorted(resolves_on)}"
    )


#: Where a documented authorized_keys line for a tunnel key can appear.
_KEY_LINE_DOCS = (
    REPO_ROOT / "deploy/host/sandbox_host.sh",
    REPO_ROOT / "docs/developer/operations.md",
    _SSHD_REFERENCE,
)
_KEY_OPTIONS = re.compile(r'command=""(?:,[a-z-]+(?:="[^"]*")?)*')


def _key_lines(path: Path) -> list[dict[str, str]]:
    """The options of every authorized_keys line documented in ``path``."""
    found = []
    for match in _KEY_OPTIONS.finditer(path.read_text()):
        options = {}
        for option in match.group(0).split(","):
            name, _, value = option.partition("=")
            options[name] = value.strip('"')
        found.append(options)
    return found


def _tunnel_remote_port(compose: dict, service: str) -> int:
    """The far-side port a tunnel forwards to when nothing overrides it."""
    return int(_expand(compose["services"][service]["environment"]["TUNNEL_REMOTE_PORT"]))


def _sshd_match_blocks(text: str) -> dict[str, dict[str, str]]:
    """Each ``Match User`` block's settings, keyed by account, as sshd -T names them."""
    blocks: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        keyword, _, value = line.partition(" ")
        if keyword.lower() == "match":
            criterion, _, account = value.strip().partition(" ")
            current = blocks.setdefault(account, {}) if criterion.lower() == "user" else None
            continue
        assert current is not None, f"{line!r} is outside any Match User block"
        current[keyword.lower()] = value.strip()
    return blocks


def test_only_the_control_tunnel_key_may_listen_and_only_where_it_must(compose: dict):
    """`port-forwarding` re-enables `-R` too; `permitopen` limits only `-L`.

    So a documented key line without `permitlisten` lets its key open
    listeners on the far machine. The control-plane key needs exactly one, for
    the sandbox manager's way back, and must name it; the relay key needs none and
    is refused remote forwarding by their accounts' Match blocks instead
    (`permitlisten="none"` is not something OpenSSH accepts on a key line).
    """
    control = _tunnel_remote_port(compose, "control-plane-tunnel")
    relays = {
        _tunnel_remote_port(compose, name)
        for name in ("mcp-tunnel", "model-tunnel", "github-tunnel")
    }
    documented_controls = set()
    for path in _KEY_LINE_DOCS:
        rel = path.relative_to(REPO_ROOT)
        for options in _key_lines(path):
            port = int(options["permitopen"].rsplit(":", 1)[1])
            if port in relays:
                assert "permitlisten" not in options, (
                    f"{rel} documents a relay key with a reverse listener: {options}"
                )
                continue
            assert port == control, f"{rel} documents a key for no tunnel: {options}"
            documented_controls.add(path)
            assert "permitlisten" in options, (
                f"{rel} documents the control-plane key without `permitlisten`; "
                "it could then open a listener on any port of the control-plane machine"
            )
            host, _, listen_port = options["permitlisten"].rpartition(":")
            address = ipaddress.ip_address(host)
            assert address.is_private and not address.is_loopback, (
                f"{rel}: the reverse listener must be the Docker bridge gateway, not {host}"
            )
            assert listen_port.isdigit(), f"{rel}: permitlisten needs one exact port"
    assert documented_controls == set(_KEY_LINE_DOCS), (
        "the control-plane key line is no longer documented in "
        f"{sorted(str(p.relative_to(REPO_ROOT)) for p in set(_KEY_LINE_DOCS) - documented_controls)}"
    )


def test_the_reference_sshd_policy_is_what_automatic_setup_writes(compose: dict):
    """A hand-provisioned tunnel account gets exactly the generated policy.

    Automatic setup writes one ``Match User`` block per tunnel account and
    reads it back. The reference an operator copies instead must not drift
    from it: relay accounts (the GitHub relay's, which only an operator makes,
    included) forward locally only and listen nowhere, and the control
    account's single listener is the one its key line also names.
    """
    namespace: dict = {"__name__": "reference_sshd_policy"}
    exec(compile(_REMOTE_SCRIPT, "setup_tunnels", "exec"), namespace)
    blocks = _sshd_match_blocks(_SSHD_REFERENCE.read_text())

    relay_ports, reverse = set(), {}
    for account, settings in blocks.items():
        port = int(settings["permitopen"].rsplit(":", 1)[1])
        listen = settings.get("permitlisten")
        expected, _ = namespace["desired_policy"](
            account, port, None if listen == "none" else listen
        )
        assert settings == expected, (
            f"{_SSHD_REFERENCE.name}: {account} differs from the generated policy"
        )
        if listen == "none":
            # One local forward: no Unix socket, no shell.
            assert settings["allowtcpforwarding"] == "local"
            assert settings["allowstreamlocalforwarding"] == "no"
            assert settings["forcecommand"] == "/usr/sbin/nologin"
            relay_ports.add(port)
        else:
            reverse[port] = listen

    relays = ("mcp-tunnel", "model-tunnel", "github-tunnel")
    assert relay_ports == {_tunnel_remote_port(compose, name) for name in relays}, (
        "each relay account (MCP, model, GitHub) needs its own block refusing remote forwards"
    )
    control = _tunnel_remote_port(compose, "control-plane-tunnel")
    assert list(reverse) == [control], "exactly one account, the control one, may listen"
    key_listens = {
        options["permitlisten"]
        for options in _key_lines(_SSHD_REFERENCE)
        if "permitlisten" in options
    }
    assert key_listens == {reverse[control]}, (
        "the control key line and its account must name the same single listener"
    )
    assert (
        "deploy/host/sshd-tunnels.conf.example"
        in (REPO_ROOT / "docs/developer/operations.md").read_text()
    )
    github = f"127.0.0.1:{_tunnel_remote_port(compose, 'github-tunnel')}"
    keys = _key_lines(REPO_ROOT / "docs/developer/operations.md")
    assert any(key.get("permitopen") == github and "restrict" in key for key in keys), (
        "operations.md must give the GitHub relay's key `restrict` and its one forward"
    )


def test_no_shipped_doc_or_config_offers_gateway_ports_yes():
    """`GatewayPorts yes` moves every remote forward to the wildcard address.

    sshd overrides the requested bind and still reports success, so
    `ExitOnForwardFailure` never fires and each host's sandbox manager is published on
    every interface of the control-plane machine behind one shared token.
    The sandbox manager route needs `clientspecified`, held to one address and port by
    the account's PermitListen and the key's permitlisten.
    """
    offered = re.compile(r"GatewayPorts[\s=`'\"]+yes\b", re.IGNORECASE)
    sources = [
        *sorted((REPO_ROOT / "docs").rglob("*.md")),
        *sorted(REPO_ROOT.glob("*.md")),
        *sorted(p for p in (REPO_ROOT / "deploy").rglob("*") if p.is_file()),
    ]
    offenders = [
        f"{path.relative_to(REPO_ROOT)}:{number}"
        for path in sources
        for number, line in enumerate(
            path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1
        )
        if offered.search(line)
    ]
    assert not offenders, f"`GatewayPorts yes` is offered at {offenders}"

    operations = (REPO_ROOT / "docs/developer/operations.md").read_text()
    assert "`GatewayPorts clientspecified`" in operations
    assert "GatewayPorts clientspecified" in _SSHD_REFERENCE.read_text()
    # The bind address alone does not keep the LAN out (weak host model).
    assert re.search(r"iptables -I INPUT -p tcp --dport \d+ ! -i br-\S+ -j DROP", operations)


def test_sandbox_manager_and_runner_share_no_host_worktree(compose: dict):
    """Files, Terminal, and Git resolve the shared container through Docker."""
    services = compose["services"]
    runner_mounts = {mount for mount in services["runner"]["volumes"] if "agent-jobs" in mount}
    sandbox_manager_mounts = {
        mount for mount in services["sandbox-manager"]["volumes"] if "agent-jobs" in mount
    }

    assert sandbox_manager_mounts == runner_mounts
    assert sandbox_manager_mounts == set()
    assert "tmpfs" not in compose["services"]["sandbox-manager"]
    # The source also asserted the gateway's own `backend` service pointed at
    # the sandbox manager on :8092. Here the gateway is not a service — it is reached
    # through the tunnel — so the caller-side half of that pairing lives in the
    # control plane's configuration, not in this file.


def test_shared_chat_timeout_matches_and_no_legacy_gate_remains(compose: dict):
    services = compose["services"]
    runner_env = services["runner"]["environment"]
    sandbox_manager_env = services["sandbox-manager"]["environment"]

    for name in ("AGENT_RESTARTABLE_SANDBOX", "AGENT_SHARED_LIVE_SANDBOX"):
        assert name not in runner_env
        assert name not in sandbox_manager_env
    assert (
        runner_env["AGENT_CHAT_IDLE_TIMEOUT_S"] == sandbox_manager_env["AGENT_CHAT_IDLE_TIMEOUT_S"]
    )


@pytest.mark.parametrize("stack_fixture", ["compose"])
def test_s3_archive_policy_is_not_configured_through_environment(request, stack_fixture: str):
    """Archive policy comes from Postgres; Compose must not add an env fallback."""
    stack = request.getfixturevalue(stack_fixture)
    archive_settings = {
        "AGENT_SANDBOX_ARCHIVE_S3_URI",
        "AGENT_SANDBOX_ARCHIVE_REGION",
        "AGENT_SANDBOX_ARCHIVE_KMS_KEY_ARN",
        "AGENT_SANDBOX_ARCHIVE_EXPECTED_BUCKET_OWNER",
        "AGENT_SANDBOX_ARCHIVE_MAX_BYTES",
        "AGENT_SANDBOX_ARCHIVE_MULTIPART_THRESHOLD_BYTES",
        "AGENT_SANDBOX_ARCHIVE_MULTIPART_PART_BYTES",
    }

    for service in stack["services"].values():
        assert archive_settings.isdisjoint((service.get("environment") or {}).keys())


def test_runner_receives_rollout_and_storage_markers_read_only(compose: dict) -> None:
    """Runners read deployment metadata without owning its host directory.

    Each marker (shared-live readiness, the storage verdict) is a dedicated
    read-only bind the deployment creates before up: a replaced file stays
    visible, runners cannot write it or read unrelated checkout files, and a
    missing one is handled by its reader rather than Docker silently creating a
    directory in its place.
    """
    runner = compose["services"]["runner"]
    env = runner["environment"]

    assert env["AGENT_DEPLOYMENT_SHA"] == "${AGENT_DEPLOYMENT_SHA:-}"
    assert env["AGENT_SHARED_LIVE_READY_FILE"] == "/run/cloud-agent/shared-live-ready"
    assert env["AGENT_HOST_STORAGE_PROBE"] == "${AGENT_HOST_STORAGE_PROBE:-overlay_root}"
    binds = {mount.get("target"): mount for mount in runner["volumes"] if isinstance(mount, dict)}
    for target, source in (
        (env["AGENT_SHARED_LIVE_READY_FILE"], ".shared-live-ready"),
        ("/run/cloud-agent/storage-probe", ".storage-probe"),
    ):
        mount = binds[target]
        assert mount["type"] == "bind", target
        assert mount["read_only"] is True, target
        assert mount["bind"]["create_host_path"] is False, target
        assert (REPO_ROOT / "deploy/host" / mount["source"]).resolve() == REPO_ROOT / source
    assert any("AGENT_HOST_STATE_ROOT" in str(mount) for mount in runner["volumes"])


def test_sandbox_manager_keeps_execution_off_the_public_gateway(compose: dict):
    """Only the private sandbox manager may spawn an isolated workspace command."""
    services = compose["services"]
    sandbox_manager = services["sandbox-manager"]
    socket_mounts = [mount for mount in sandbox_manager["volumes"] if "docker.sock" in mount]

    assert socket_mounts and all(mount.endswith(":ro") for mount in socket_mounts)
    # The source additionally proved the *gateway* held no socket. There is no
    # gateway service here, so the equivalent guarantee is that the socket
    # holders are exactly the two that need it — asserted as a set in
    # test_deploy_security.py, which fails if a third service acquires one.
    assert sandbox_manager["networks"] == ["internal"]


def test_the_sandbox_uid_matches_what_the_runner_chowns_to():
    """The runner gives each worktree to this exact id before mounting it.

    Drift here does not fail loudly: the agent simply cannot write to its own
    working tree, and git refuses to run at all with "dubious ownership".
    """
    from cloud_agent_host.container.sandbox import SANDBOX_GID, SANDBOX_UID

    text = _DOCKERFILE.read_text()
    assert f"--uid {SANDBOX_UID}" in text
    assert f"--gid {SANDBOX_GID}" in text


def test_agent_runtimes_are_pinned_not_floating():
    """`latest` in the image is a dependency that changes under you between builds.

    It already cost a job: `latest` resolved to Claude Code 2.1.220, whose
    request shape the gateway rejected, and every run died at its first model
    call with an error that pointed at the model rather than the CLI version.
    """
    text = _DOCKERFILE.read_text()
    versions = dict(re.findall(r"^ARG (\w+_VERSION)=(\S+)$", text, re.MULTILINE))
    assert versions, "the image must declare runtime versions"
    for name, value in versions.items():
        assert value != "latest", f"{name} must be pinned, not 'latest'"
        assert re.fullmatch(r"\d+\.\d+\.\d+", value), f"{name}={value} is not an exact version"


def test_runner_and_sandbox_manager_build_group_networks_from_the_same_settings(compose: dict):
    """Either process may create or wake a group, so they must agree exactly.

    A sandbox manager with another pool, resolver or relay network would build the
    group bridge for a Fork that the runner then refuses, or install a host
    table the runner's verification reports as tampered.
    """
    runner = compose["services"]["runner"]["environment"]
    sandbox_manager = compose["services"]["sandbox-manager"]["environment"]
    for name in (
        "AGENT_SANDBOX_NAMESPACE",
        "AGENT_RELAY_NETWORK",
        "AGENT_EGRESS_CHAT_NETWORK_POOL",
        "AGENT_EGRESS_DNS_SERVER",
        "AGENT_EGRESS_PROTECTED_CIDRS",
        "AGENT_SANDBOX_MCP_URL",
    ):
        assert runner[name] == sandbox_manager[name], name
    assert "COMPOSE_PROJECT" in runner["AGENT_SANDBOX_NAMESPACE"]


def test_the_pool_and_resolver_have_no_default(compose: dict):
    """Both are deployment facts. A default would be a guess about this host.

    Two deployments on one machine sharing a defaulted pool are refused by the
    host rules only after the second has drained its predecessor's runners;
    a defaulted resolver may be one this site does not let out at all.
    """
    env = compose["services"]["runner"]["environment"]
    assert env["AGENT_EGRESS_CHAT_NETWORK_POOL"].startswith("${AGENT_EGRESS_CHAT_NETWORK_POOL:?")
    assert env["AGENT_EGRESS_DNS_SERVER"].startswith("${AGENT_EGRESS_DNS_SERVER:?")
    assert env["AGENT_EGRESS_PROTECTED_CIDRS"] == "${AGENT_EGRESS_PROTECTED_CIDRS:-}"


def test_the_runner_image_carries_the_host_rule_helper():
    """The guard runs `nft` from the runner's own image, never from the sandbox's."""
    runner = (REPO_ROOT / "deploy/host/Dockerfile.agent-runner").read_text()
    assert re.search(r"^\s+nftables \\$", runner, re.MULTILINE)
    assert "nftables" not in _DOCKERFILE.read_text()


def test_the_runner_reads_the_bounds_the_overlay_configures(monkeypatch, compose: dict):
    """A configured lease and timeout must actually reach the runner.

    The overlay set both and the runner read neither, so every self-hosted job
    ran on the built-in defaults no matter what the operator wrote — a setting
    that looks applied and is not.
    """
    env = compose["services"]["runner"]["environment"]
    assert "AGENT_LEASE_TTL" in env and "AGENT_TIMEOUT_S" in env

    monkeypatch.setenv("AGENT_LEASE_TTL", "45")
    monkeypatch.setenv("AGENT_TIMEOUT_S", "600")
    values = _runner_local_settings()

    assert values["lease_ttl_s"] == 45
    assert values["agent_timeout_s"] == 600


def test_an_unparsable_bound_falls_back_rather_than_crash_looping(monkeypatch):
    """A typo in an env var must not take the runner down on every restart."""
    monkeypatch.setenv("AGENT_LEASE_TTL", "two minutes")
    assert _runner_local_settings()["lease_ttl_s"] > 0


def test_compose_file_has_no_duplicate_keys():
    """Duplicate mapping keys make docker compose reject the whole file.

    `yaml.safe_load` keeps the last of a repeated key, so every test in this
    module passed while `docker compose` refused to parse the overlay at all
    ("mapping key already defined") — the runner could not have started from
    it on any host. Python's tolerance is what hid it; this loader is as
    strict as the Go parser that actually reads the file.
    """

    class _StrictLoader(yaml.SafeLoader):
        pass

    def _no_duplicates(loader, node, deep=False):
        seen = set()
        for key_node, _value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if key in seen:
                raise AssertionError(
                    f"duplicate key {key!r} in {_COMPOSE.name}: docker compose "
                    "rejects the entire file, so the runner never starts"
                )
            seen.add(key)
        return yaml.SafeLoader.construct_mapping(loader, node, deep)

    _StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicates)
    yaml.load(_COMPOSE.read_text(), Loader=_StrictLoader)


_PI_WRAPPER = Path(__file__).resolve().parents[2] / "deploy/sandbox/pi-freeinference"


def test_pi_wrapper_writes_the_provider_config_and_execs_pi(tmp_path):
    """The wrapper turns its environment into pi's models.json, argv untouched.

    Executed for real rather than read: a stub ``pi`` on PATH records the argv
    it receives, HOME is a temp dir, and the assertions read the exact file the
    real pi would read. pi ignores OPENAI_BASE_URL, so this file is the ONLY
    thing standing between a job and api.openai.com.
    """
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    record = tmp_path / "argv.json"
    stub = stub_dir / "pi"
    stub.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"open({str(record)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
    )
    stub.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    activation = tmp_path / "activation" / "pi"

    prompt = 'prompt; with $(dangerous) `chars` "quoted"'
    result = subprocess.run(
        [sys.executable, str(_PI_WRAPPER), "--provider", "freeinference", "-p", prompt],
        env={
            "PATH": f"{stub_dir}:{os.environ['PATH']}",
            "HOME": str(home),
            "OPENAI_BASE_URL": "http://backend:8080/v1",
            "OPENAI_API_KEY": "ajt.attempt.key",
            "PI_GATEWAY_MODEL": "glm-5.1",
            "PI_CODING_AGENT_DIR": str(activation),
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr

    provider = json.loads((activation / "models.json").read_text())["providers"]["freeinference"]
    assert provider["baseUrl"] == "http://backend:8080/v1"
    assert provider["apiKey"] == "ajt.attempt.key"
    assert provider["api"] == "openai-completions"
    assert provider["models"] == [{"id": "glm-5.1"}]
    assert provider["compat"] == {"supportsDeveloperRole": False}
    assert not (home / ".pi/agent/models.json").exists()
    # argv passed through byte-for-byte: the shell-hostile prompt survived.
    assert json.loads(record.read_text()) == [
        "--provider",
        "freeinference",
        "-p",
        prompt,
    ]


@pytest.mark.parametrize(
    ("given", "declared"),
    [("40000", 40_000), ("39999", None), ("many", None)],
)
def test_pi_wrapper_declares_a_context_window_pi_can_work_in(tmp_path, given, declared):
    """pi takes 128,000 tokens otherwise, and compacts after every run in a small window."""
    install = _pi_install(tmp_path, "@mariozechner/pi-coding-agent", "0.73.1")
    result = subprocess.run(
        [sys.executable, str(_PI_WRAPPER), "--mode", "rpc"],
        env={
            "PATH": f"{install / 'bin'}:{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "OPENAI_BASE_URL": "http://backend:8080/v1",
            "OPENAI_API_KEY": "ajt.attempt.key",
            "PI_GATEWAY_MODEL": "glm-5.1",
            "PI_GATEWAY_CONTEXT_WINDOW": given,
            "PI_CODING_AGENT_DIR": str(tmp_path / "activation"),
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    config = json.loads((tmp_path / "activation/models.json").read_text())
    [provider] = config["providers"].values()
    [model] = provider["models"]
    assert model.get("contextWindow") == declared


def _pi_install(tmp_path, package: str, version: str) -> Path:
    """A stub pi laid out as npm installs one, recording the argv it receives."""
    root = tmp_path / package.replace("/", "_") / version
    home = root / "lib/node_modules" / package
    (home / "dist").mkdir(parents=True)
    (home / "package.json").write_text(f'{{"name": "{package}", "version": "{version}"}}')
    cli = home / "dist/cli.js"
    cli.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"open({str(root / 'argv.json')!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
    )
    cli.chmod(0o755)
    (root / "bin").mkdir()
    (root / "bin/pi").symlink_to(cli)
    return root


@pytest.mark.parametrize(
    ("package", "version", "approved"),
    [
        ("@earendil-works/pi-coding-agent", "0.78.1", False),
        ("@earendil-works/pi-coding-agent", "0.79.0", True),
        ("@earendil-works/pi-coding-agent", "1.3.0-beta.1", False),
        ("some-other-cli", "9.9.9", False),
    ],
)
def test_pi_wrapper_reads_the_repositorys_own_resources_on_every_release(
    tmp_path, package, version, approved
):
    """From 0.79.0 pi needs ``--approve`` to read what 0.73.1 always read.

    The version comes from the manifest of the pi on PATH, through npm's
    ``bin`` link, so a release that would reject the flag never sees it.
    """
    install = _pi_install(tmp_path, package, version)
    result = subprocess.run(
        [sys.executable, str(_PI_WRAPPER), "--mode", "rpc"],
        env={
            "PATH": f"{install / 'bin'}:{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "OPENAI_BASE_URL": "http://backend:8080/v1",
            "OPENAI_API_KEY": "ajt.attempt.key",
            "PI_GATEWAY_MODEL": "glm-5.1",
            "PI_CODING_AGENT_DIR": str(tmp_path / "activation"),
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    argv = json.loads((install / "argv.json").read_text())
    assert argv == (["--approve"] if approved else []) + ["--mode", "rpc"]


def _pi_session_argv(tmp_path, *args: str) -> list[str]:
    """What the wrapper hands pi for ``args``, less the arguments themselves."""
    install = _pi_install(tmp_path, "@mariozechner/pi-coding-agent", "0.73.1")
    result = subprocess.run(
        [sys.executable, str(_PI_WRAPPER), *args],
        env={
            "PATH": f"{install / 'bin'}:{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "OPENAI_BASE_URL": "http://backend:8080/v1",
            "OPENAI_API_KEY": "ajt.attempt.key",
            "PI_GATEWAY_MODEL": "glm-5.1",
            "PI_CODING_AGENT_DIR": str(tmp_path / "activation"),
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    argv = json.loads((install / "argv.json").read_text())
    assert argv[: len(args)] == list(args)
    return argv[len(args) :]


def test_a_new_pi_chat_has_its_session_file_before_pi_starts(tmp_path):
    """pi writes none for a chat of plugin commands alone, which then could not be resumed.

    Both reviewed releases write their header into an empty file, and find it by the id in it.
    """
    state = tmp_path / "agent-state"
    state.mkdir()
    (state / "another-chat.jsonl").write_text("{}\n")

    flag, path = _pi_session_argv(tmp_path, "--mode", "rpc", "--session-dir", str(state))

    assert flag == "--session"
    assert Path(path).parent == state and path.endswith(".jsonl")
    assert Path(path).read_bytes() == b""
    assert (state / "another-chat.jsonl").read_text() == "{}\n"


def test_a_pi_chat_whose_session_file_is_missing_gets_no_new_one(tmp_path):
    """pi then refuses the id it cannot find: the owner learns that the conversation is lost."""
    state = tmp_path / "agent-state"
    state.mkdir()

    added = _pi_session_argv(
        tmp_path, "--mode", "rpc", "--session-dir", str(state), "--session", "gone"
    )

    assert added == []
    assert list(state.iterdir()) == []


_OPENCODE_WRAPPER = Path(__file__).resolve().parents[2] / "deploy/sandbox/opencode-freeinference"


_KILO_WRAPPER = Path(__file__).resolve().parents[2] / "deploy/sandbox/kilo-freeinference"


#: One entry per wrapper that can publish the platform's MCP relay, with the
#: environment variable its CLI reads the merged config from.
#:
#: Both adapters publish the same authenticated relay and exclude project
#: configuration, including Kilo's reviewed legacy-loader patch.
_MCP_WRAPPERS = (
    ("opencode", _OPENCODE_WRAPPER, "OPENCODE", "OPENCODE_GATEWAY_MODEL", "OPENCODE_CONFIG"),
    ("kilo", _KILO_WRAPPER, "KILO", "KILO_GATEWAY_MODEL", "KILO_CONFIG"),
)


def _run_mcp_wrapper(tmp_path, wrapper, prefix: str, model_var: str, argv=("run", "hi"), **extra):
    """Run one wrapper with a stub CLI, returning ``(result, seen)``.

    The stub records the argv and environment the real CLI would have started
    with, so a test can read both the flags and the config file the wrapper
    wrote without a CLI being installed.
    """
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir(exist_ok=True)
    record = tmp_path / f"seen-{prefix}.json"
    stub = stub_dir / prefix.lower()
    stub.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "seen = {'argv': sys.argv[1:], 'env': dict(os.environ)}\n"
        f"open({str(record)!r}, 'w').write(json.dumps(seen))\n"
    )
    stub.chmod(0o755)
    home = tmp_path / f"home-{prefix}"
    home.mkdir(exist_ok=True)
    env = {
        "PATH": f"{stub_dir}:{os.environ['PATH']}",
        "HOME": str(home),
        "OPENAI_BASE_URL": "http://backend:8080/v1",
        "OPENAI_API_KEY": "ajt.attempt.key",
        model_var: "glm-5.1",
        f"{prefix}_FREEINFERENCE_CONFIG_DIR": str(tmp_path / "activation" / prefix),
    }
    env.update(extra)
    result = subprocess.run(
        [sys.executable, str(wrapper), *argv],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    seen = json.loads(record.read_text()) if record.exists() else None
    return result, seen


@pytest.mark.parametrize("name,wrapper,prefix,model_var,config_var", _MCP_WRAPPERS)
def test_the_wrapper_writes_config_sets_offline_flags_and_execs(
    tmp_path, name, wrapper, prefix, model_var, config_var
):
    """The wrapper produces the CLI's config and kills its phone-home paths.

    The offline flags are the load-bearing part: without
    ``*_DISABLE_MODELS_FETCH`` the CLI fetches models.dev on every start, a
    third-party dependency no job should have. Kilo is an OpenCode fork that
    renamed the kill switches to ``KILO_*`` and added its own phone-home paths
    (PostHog telemetry, session ingest and share links to app.kilo.ai).

    With no connections the MCP map is still written, so there is no turn on
    which the key is absent and the CLI free to find its own sources -- exactly
    the hole the project-config switch closes.
    """
    prompt = 'fix; the $(bug) "carefully"'
    argv = ["run", "--format", "json", "--auto", "-m", "freeinference/glm-5.1", prompt]
    result, seen = _run_mcp_wrapper(
        tmp_path, wrapper, prefix, model_var, argv, AGENT_MCP_SERVERS="{}", AGENT_MCP_TOKEN=""
    )
    assert result.returncode == 0, result.stderr

    # argv passed through byte-for-byte: the shell-hostile prompt survived.
    assert seen["argv"] == argv
    env = seen["env"]
    # OpenCode v1.18.9's supported project-config switch keeps both a project
    # opencode.json and a project .opencode/ directory out of the merged config.
    for switch in ("MODELS_FETCH", "DEFAULT_PLUGINS", "AUTOUPDATE", "PROJECT_CONFIG"):
        assert env[f"{prefix}_DISABLE_{switch}"] == "1", switch
    if name == "kilo":
        # The fork's own phone-home paths, each with its supported switch.
        for switch in ("SESSION_INGEST", "SHARE", "PRESENCE", "LSP_DOWNLOAD"):
            assert env[f"KILO_DISABLE_{switch}"] == "1", switch
        assert env["KILO_TELEMETRY_LEVEL"] == "off"
        assert env["DO_NOT_TRACK"] == "1"

    config = json.loads(Path(env[config_var]).read_text())
    provider = config["provider"]["freeinference"]
    assert provider["npm"] == "@ai-sdk/openai-compatible"
    assert provider["options"]["baseURL"] == "http://backend:8080/v1"
    assert provider["options"]["apiKey"] == "ajt.attempt.key"
    assert provider["models"]["glm-5.1"]["name"] == "glm-5.1"
    # Credential-bearing config follows the runtime's activation-only path.
    assert env[config_var].startswith(str(tmp_path / "activation" / prefix))
    assert config["mcp"] == {}
    # Otherwise the turn ends when the owner skips a question.
    assert config["experimental"] == {"continue_loop_on_deny": True}
    if name == "kilo":
        # Otherwise Kilo sends the first prompt to kilo.ai to name the chat.
        assert config["disabled_providers"] == ["kilo"]


@pytest.mark.parametrize("name,wrapper,prefix,model_var,config_var", _MCP_WRAPPERS)
def test_the_wrapper_asks_for_no_longer_an_answer_than_the_model_can_write(
    tmp_path, name, wrapper, prefix, model_var, config_var
):
    """Without a limit the CLI asks for 32,000 tokens, which many models refuse each time."""
    wrong = []
    for given, told, output in [
        (None, None, 16_384),
        ("many", None, 16_384),
        # Less than the CLI's own prompt: a wrong listing, or a model of no use to it.
        ("15999", None, 16_384),
        ("16000", None, 4_000),
        ("32767", None, 8_191),
        ("32768", 32_768, 8_192),
        ("131072", 131_072, 16_384),
        ("200000", 200_000, 32_000),
    ]:
        extra = {} if given is None else {f"{prefix}_GATEWAY_CONTEXT_WINDOW": given}
        result, seen = _run_mcp_wrapper(tmp_path, wrapper, prefix, model_var, **extra)
        assert result.returncode == 0, (given, result.stderr)
        config = json.loads(Path(seen["env"][config_var]).read_text())
        [provider] = config["provider"].values()
        found = (provider["models"]["glm-5.1"]["limit"], config.get("compaction"))
        if name != "kilo" or told is None:
            # Without the size, Kilo loses the message it is answering unless it keeps a tail.
            expected = ({"context": 0, "output": output}, None)
        else:
            # Kilo compacts by `input`, and shortens its answers by what is left of `context`.
            expected = (
                {"context": 2 * told, "input": told, "output": output},
                {"reserved": 0, "tail_turns": 0},
            )
        if found != expected:
            wrong.append((given, found, expected))
    assert not wrong


def _run_opencode_wrapper(tmp_path, **extra):
    """Run OpenCode's wrapper with private XDG roots, returning its config directory and environment."""
    config_home = tmp_path / "state" / "opencode" / "config"
    result, seen = _run_mcp_wrapper(
        tmp_path,
        _OPENCODE_WRAPPER,
        "OPENCODE",
        "OPENCODE_GATEWAY_MODEL",
        ["serve"],
        XDG_CONFIG_HOME=str(config_home),
        **extra,
    )
    assert result.returncode == 0, result.stderr
    return config_home / "opencode", seen["env"]


def test_opencode_installs_its_plugin_package_without_npms_audit(tmp_path):
    """OpenCode's server stopped answering for minutes while npm audited that install (#1910)."""
    config_dir, env = _run_opencode_wrapper(tmp_path)

    assert (config_dir / ".npmrc").read_text() == "audit=false\n"
    assert {path.name for path in config_dir.iterdir()} == {
        ".npmrc",
        "node_modules",
        "package-lock.json",
    }
    # An `npm install` the agent runs still audits, and no other directory is made or changed.
    assert not [name for name in env if name.lower().startswith("npm_config_")]
    assert not list((tmp_path / "home-OPENCODE").iterdir())


_PLUGIN_PACKAGES = {"opencode": "@opencode-ai/plugin", "kilo": "@kilocode/plugin"}


def _start_wrapper(tmp_path, name, wrapper, prefix, model_var) -> Path:
    """Run a wrapper with private XDG roots, returning the CLI's config directory."""
    config_home = tmp_path / "config"
    result, _ = _run_mcp_wrapper(
        tmp_path, wrapper, prefix, model_var, ["serve"], XDG_CONFIG_HOME=str(config_home)
    )
    assert result.returncode == 0, result.stderr
    return config_home / name


def _cli_installs(name: str, directory: Path) -> bool:
    """Whether the pinned CLI installs its plugin package here, as its ``Npm.install`` decides."""
    if not (directory / "node_modules").exists():
        return True

    def named(file: str, *keys: str) -> set[str]:
        try:
            value = json.loads((directory / file).read_text())
        except (OSError, ValueError):
            return set()
        for key in keys:
            value = value.get(key, {})
        return set(value.get("dependencies", {}))

    wanted = named("package.json") | {_PLUGIN_PACKAGES[name]}
    return not wanted <= named("package-lock.json", "packages", "")


@pytest.mark.parametrize("name,wrapper,prefix,model_var,config_var", _MCP_WRAPPERS)
def test_a_new_chat_does_not_wait_for_a_package_that_nothing_imports(
    tmp_path, name, wrapper, prefix, model_var, config_var
):
    """The CLI installed it from npm in each new chat, while it prepared the first request (#3276)."""
    config_dir = _start_wrapper(tmp_path, name, wrapper, prefix, model_var)
    assert not _cli_installs(name, config_dir)

    # The CLI's own file, and a `node_modules` that someone removed, change nothing.
    (config_dir / ".gitignore").write_text("node_modules\n")
    (config_dir / "node_modules").rmdir()
    _start_wrapper(tmp_path, name, wrapper, prefix, model_var)
    assert not _cli_installs(name, config_dir)


@pytest.mark.parametrize("theirs", ["tools/mine.ts", "plugins/mine.ts", "package.json"])
@pytest.mark.parametrize("started_before", [False, True])
@pytest.mark.parametrize("name,wrapper,prefix,model_var,config_var", _MCP_WRAPPERS)
def test_the_cli_installs_its_package_for_what_the_user_adds(
    tmp_path, name, wrapper, prefix, model_var, config_var, started_before, theirs
):
    config_dir = tmp_path / "config" / name
    if started_before:
        _start_wrapper(tmp_path, name, wrapper, prefix, model_var)
    (config_dir / theirs).parent.mkdir(parents=True, exist_ok=True)
    (config_dir / theirs).write_text("{}")

    _start_wrapper(tmp_path, name, wrapper, prefix, model_var)

    assert _cli_installs(name, config_dir)


@pytest.mark.parametrize("name,wrapper,prefix,model_var,config_var", _MCP_WRAPPERS)
def test_the_wrapper_leaves_an_installed_package_alone(
    tmp_path, name, wrapper, prefix, model_var, config_var
):
    config_dir = tmp_path / "config" / name
    package = config_dir / "node_modules" / _PLUGIN_PACKAGES[name] / "package.json"
    package.parent.mkdir(parents=True)
    package.write_text("{}")
    manifest = {"dependencies": {_PLUGIN_PACKAGES[name]: "1.0.0"}}
    (config_dir / "package.json").write_text(json.dumps(manifest))
    lock = config_dir / "package-lock.json"
    lock.write_text(json.dumps({"packages": {"": manifest}}))
    before = lock.read_bytes()

    _start_wrapper(tmp_path, name, wrapper, prefix, model_var)

    assert package.exists()
    assert lock.read_bytes() == before


def test_opencode_skips_the_audit_in_the_users_own_config_directory_too(tmp_path):
    own = tmp_path / "home-OPENCODE" / ".opencode"
    own.mkdir(parents=True)

    _run_opencode_wrapper(tmp_path)

    assert (own / ".npmrc").read_text() == "audit=false\n"


_NPMRC_TOKEN_LINES = b"registry=https://npm.example.com/\n//npm.example.com/:_authToken=npm_secret"


@pytest.mark.parametrize(
    "before,after",
    [
        # Joined to the last line, the setting would become part of the token.
        (_NPMRC_TOKEN_LINES, _NPMRC_TOKEN_LINES + b"\naudit=false\n"),
        # What a launch leaves that created the file and then could not write to it.
        (b"", b"audit=false\n"),
        # None of these sets `audit`, and the last one is not UTF-8.
        (b"; audit=true\naudit-level=high\n", b"; audit=true\naudit-level=high\naudit=false\n"),
        (b"note=caf\xe9\r\n", b"note=caf\xe9\r\naudit=false\n"),
    ],
    ids=["no-final-newline", "empty", "similar-lines", "not-utf8"],
)
def test_opencode_adds_the_audit_setting_to_an_npmrc_without_one(tmp_path, before, after):
    own = tmp_path / "home-OPENCODE" / ".opencode"
    own.mkdir(parents=True)
    (own / ".npmrc").write_bytes(before)

    _run_opencode_wrapper(tmp_path)
    assert (own / ".npmrc").read_bytes() == after

    # A second launch finds the setting and adds nothing.
    config_dir, _ = _run_opencode_wrapper(tmp_path)
    assert (own / ".npmrc").read_bytes() == after
    assert (config_dir / ".npmrc").read_bytes() == b"audit=false\n"


@pytest.mark.parametrize("line", [b"  audit = true", b'"audit"=true\r\n', b"audit\n"])
def test_opencode_leaves_an_npmrc_that_sets_the_audit_alone(tmp_path, line):
    own = tmp_path / "home-OPENCODE" / ".opencode"
    own.mkdir(parents=True)
    (own / ".npmrc").write_bytes(b"fund=false\n" + line)

    _run_opencode_wrapper(tmp_path)

    assert (own / ".npmrc").read_bytes() == b"fund=false\n" + line


@pytest.mark.parametrize("target_exists", [True, False])
def test_opencode_does_not_follow_a_linked_npmrc(tmp_path, target_exists):
    """The link can lead to a file of the repository, which the agent would then commit."""
    own = tmp_path / "home-OPENCODE" / ".opencode"
    own.mkdir(parents=True)
    target = tmp_path / "repository.npmrc"
    if target_exists:
        target.write_text("fund=false\n")
    (own / ".npmrc").symlink_to(target)

    _run_opencode_wrapper(tmp_path)

    assert (own / ".npmrc").is_symlink()
    assert target.exists() == target_exists
    assert not target_exists or target.read_text() == "fund=false\n"


def test_opencode_starts_where_it_cannot_set_the_audit(tmp_path):
    """Neither directory can hold the file: the parent of one, and the other itself, are files."""
    (tmp_path / "state" / "opencode").mkdir(parents=True)
    (tmp_path / "state" / "opencode" / "config").write_text("")
    (tmp_path / "home-OPENCODE").mkdir()
    (tmp_path / "home-OPENCODE" / ".opencode").write_text("")

    config_dir, _ = _run_opencode_wrapper(tmp_path)

    assert not config_dir.exists()


def test_opencode_leaves_an_npmrc_of_another_account_alone(tmp_path, monkeypatch):
    loader = SourceFileLoader("opencode_wrapper", str(_OPENCODE_WRAPPER))
    wrapper = ModuleType(loader.name)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    loader.exec_module(wrapper)
    npmrc = tmp_path / ".npmrc"
    npmrc.write_text("fund=false\n")
    account = os.geteuid()

    monkeypatch.setattr(os, "geteuid", lambda: account + 1)
    wrapper._turn_audit_off(str(npmrc))
    assert npmrc.read_text() == "fund=false\n"

    monkeypatch.setattr(os, "geteuid", lambda: account)
    wrapper._turn_audit_off(str(npmrc))
    assert npmrc.read_text() == "fund=false\naudit=false\n"


def test_opencode_does_not_wait_on_an_npmrc_that_is_no_regular_file(tmp_path):
    own = tmp_path / "home-OPENCODE" / ".opencode"
    own.mkdir(parents=True)
    os.mkfifo(own / ".npmrc")

    _run_opencode_wrapper(tmp_path)

    assert (own / ".npmrc").is_fifo()


@pytest.mark.parametrize("name,wrapper,prefix,model_var,config_var", _MCP_WRAPPERS)
def test_the_wrapper_declares_the_relay_and_references_the_token(
    tmp_path, name, wrapper, prefix, model_var, config_var
):
    """**The relay endpoint and a reference, never the credential itself.**

    The reference syntax is the load-bearing detail and it is not portable: this
    CLI family substitutes ``{env:VAR}`` as a text pass over the raw config file
    before parsing it, where Claude Code expands ``${VAR}``. The wrong one
    produces a literal placeholder as the bearer token -- every call 401s and
    nothing says why -- so the exact string is pinned here, and the json module
    is what quotes a URL or a model id into the file.
    """
    result, seen = _run_mcp_wrapper(
        tmp_path,
        wrapper,
        prefix,
        model_var,
        AGENT_MCP_SERVERS=json.dumps({"session": "http://agent-mcp:8000/v1/agent/mcp"}),
        AGENT_MCP_TOKEN="ajt.mcp.attempt.token",
    )
    assert result.returncode == 0, result.stderr

    config = json.loads(Path(seen["env"][config_var]).read_text())
    assert config["mcp"] == {
        "session": {
            "type": "remote",
            "url": "http://agent-mcp:8000/v1/agent/mcp",
            "enabled": True,
            "headers": {
                "Authorization": "Bearer {env:AGENT_MCP_TOKEN}",
                **({"Connection": "close"} if name == "kilo" else {}),
            },
            # Without this the CLI probes the platform for an authorization
            # server and marks the connection unauthenticated before the first
            # call; the relay speaks MCP with a job token, not OAuth.
            "oauth": False,
            # Ten minutes for approval plus up to fifteen for execution.
            "timeout": 1_560_000,
        }
    }
    # The credential itself must never reach the file the CLI reads.
    assert "ajt.mcp.attempt.token" not in Path(seen["env"][config_var]).read_text()
    # The project config is shut out, so this is the only MCP source.
    assert seen["env"][f"{prefix}_DISABLE_PROJECT_CONFIG"] == "1"


@pytest.mark.parametrize(
    "servers,token,named",
    [
        # A named refusal beats a run whose every tool call is a 401.
        (json.dumps({"session": "http://agent-mcp:8000/v1/agent/mcp"}), "", "AGENT_MCP_TOKEN"),
        # Unreadable input is a refusal, not an empty map: degrading to "no
        # servers" would silently drop the tools the job was created with, and
        # the agent would work around their absence rather than failing.
        ("not json", "ajt.token", "AGENT_MCP_SERVERS"),
    ],
    ids=["unauthenticated", "unreadable"],
)
@pytest.mark.parametrize("name,wrapper,prefix,model_var,config_var", _MCP_WRAPPERS)
def test_the_wrapper_refuses_mcp_input_it_cannot_use(
    tmp_path, name, wrapper, prefix, model_var, config_var, servers, token, named
):
    result, _seen = _run_mcp_wrapper(
        tmp_path, wrapper, prefix, model_var, AGENT_MCP_SERVERS=servers, AGENT_MCP_TOKEN=token
    )
    assert result.returncode == 64
    assert named in result.stderr


@pytest.mark.parametrize(
    "wrapper,argv",
    [
        (_PI_WRAPPER, ["-p", "hi"]),
        (_OPENCODE_WRAPPER, ["run", "hi"]),
        (_KILO_WRAPPER, ["run", "hi"]),
    ],
    ids=["pi", "opencode", "kilo"],
)
def test_the_wrapper_refuses_to_run_half_configured(tmp_path, wrapper, argv):
    """Missing environment is a named refusal, not a job that dials OpenAI."""
    result = subprocess.run(
        [sys.executable, str(wrapper), *argv],
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "OPENAI_BASE_URL": "http://backend:8080/v1",
            # OPENAI_API_KEY and the CLI's gateway model deliberately absent.
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 64
    assert "OPENAI_API_KEY" in result.stderr


def test_the_pi_bridge_is_shipped_where_the_adapter_loads_it_from():
    """A path that drifts between the image and the adapter is a silent no-op.

    pi is given `-e <this path>` on every run. If the image copied the bridge
    somewhere else, pi would start with an extension path that does not exist:
    with `--no-extensions` the MCP tools would simply be absent, and the agent
    would work around them rather than fail. Read from both files so the two
    cannot disagree without a test failing.
    """
    from cloud_agent_host import runtimes as _runtimes

    dockerfile = (
        Path(__file__).resolve().parents[2] / "deploy/sandbox/Dockerfile.agent-sandbox"
    ).read_text()
    source = Path(__file__).resolve().parents[2] / "deploy/sandbox/pi-mcp-bridge.ts"
    assert source.is_file(), "the bridge is not in the build context"

    destination = f"COPY deploy/sandbox/pi-mcp-bridge.ts {_runtimes.PI_MCP_BRIDGE}"
    assert destination in dockerfile, (
        f"the image does not copy the bridge to {_runtimes.PI_MCP_BRIDGE}, which is "
        "where PiRuntime loads it from"
    )
    # Read-only, and outside any writable path: the extension talks to the relay
    # with the job token, so nothing in the sandbox may replace it.
    assert f"chmod 0444 {_runtimes.PI_MCP_BRIDGE}" in dockerfile


def test_the_pi_bridge_only_ever_reads_its_endpoints_from_the_environment():
    """The bridge must not be able to name a server of its own.

    Its whole authority is the environment the control plane writes: the relay
    endpoints and the `mcp`-scoped job token. A hardcoded URL or a fallback
    would be a second source, and one the platform's binding check does not
    cover.
    """
    source = (Path(__file__).resolve().parents[2] / "deploy/sandbox/pi-mcp-bridge.ts").read_text()
    assert 'MCP_SERVERS_ENV = "AGENT_MCP_SERVERS"' in source
    assert 'MCP_TOKEN_ENV = "AGENT_MCP_TOKEN"' in source
    assert "process.env[MCP_SERVERS_ENV]" in source
    assert "process.env[MCP_TOKEN_ENV]" in source
    # No literal endpoint of any kind: every URL the bridge dials comes from
    # the environment the control plane wrote.
    assert "http://" not in source and "https://" not in source


def test_concurrency_is_sized_at_runtime_not_by_replicas(compose: dict):
    """One container supervises an executor pool sized from the admin page.

    A replica count would be a second answer to the same question, fixed at
    deploy time and stale the moment an operator resized the pool; and two
    containers would enroll the same host twice. What the file may still
    carry is the pool's *default*, so a fresh host has a size before anyone
    has set one.
    """
    runner = compose["services"]["runner"]
    assert "replicas" not in (runner.get("deploy") or {}), (
        "the executor count is not a replica count"
    )
    environment = runner["environment"]
    assert "AGENT_RUNNER_REPLICAS" not in environment
    assert "AGENT_HOST_SLOTS" in str(environment["AGENT_HOST_SLOTS"]), (
        "the default pool size is not operator-tunable"
    )


def test_runner_derives_a_distinct_worker_id_per_container(monkeypatch):
    """The derived id groups by configuration and separates by host."""
    from cloud_agent_host.runner import default_worker_id

    monkeypatch.setattr("socket.gethostname", lambda: "abc123")
    monkeypatch.delenv("AGENT_WORKER_ID", raising=False)
    assert default_worker_id() == "runner-abc123"

    monkeypatch.setenv("AGENT_WORKER_ID", "staging")
    assert default_worker_id() == "staging-abc123"


# ── Remote runner host (no gateway on this machine) ────────────────────

_TUNNEL_ENTRYPOINT = Path(__file__).resolve().parents[2] / "deploy/host/agent-ssh-tunnel.sh"


def test_remote_compose_starts_only_the_host_stack(compose: dict):
    """A runner host runs jobs and nothing else."""
    assert set(compose["services"]) == {
        # One tunnel per destination: the MCP relay, the GitHub and model relays
        # (each behind its profile), the control plane for claims.
        "mcp-tunnel",
        "control-plane-tunnel",
        "github-tunnel",
        "model-tunnel",
        "sandbox-manager",
        # The sandbox manager's archive requests, signed for the host's credential.
        "archive-relay",
        "runner",
    }
    for name, service in compose["services"].items():
        assert "backend" not in (service.get("depends_on") or []), name


def test_the_tunnel_credential_is_mounted_read_only(compose: dict):
    volumes = compose["services"]["mcp-tunnel"]["volumes"]
    assert all(volume.endswith(":ro") for volume in volumes), volumes


def test_the_tunnel_refuses_to_skip_host_verification():
    """Encrypting the hop is pointless if anything may answer for the far side.

    The credentials this tunnel exists to protect — the enrolled-host token and
    every job capability — would go straight to an impostor.
    """
    script = _TUNNEL_ENTRYPOINT.read_text()
    assert "StrictHostKeyChecking=yes" in script
    assert "StrictHostKeyChecking=no" not in script
    assert "UserKnownHostsFile" in script
    # And it must refuse to start without one, rather than quietly trusting
    # whatever answers the first time.
    assert re.search(r'\[ -s "\$KNOWN_HOSTS" \] \|\| die', script)


def test_the_tunnel_forwards_one_fixed_destination():
    """A relay, not a proxy: nothing the caller sends chooses where it goes."""
    script = _TUNNEL_ENTRYPOINT.read_text()
    assert "-L " in script
    for proxy_flag in ("-D ", "DynamicForward", "ProxyCommand"):
        assert proxy_flag not in script, proxy_flag

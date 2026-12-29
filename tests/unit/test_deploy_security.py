"""Security properties of the standalone deployment.

These checks complement test_deploy_config.py with CI trust boundaries,
listener destinations, and the complete set of Docker socket holders.

The Kata preflight lives in `test_setup_kata_runtime.py`, which drives the
real script.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml
from scripts.ci_image_matrix import image_matrix

REPO = Path(__file__).resolve().parents[2]
COMPOSE_PATH = REPO / "deploy/host/docker-compose.sandbox.yml"
WORKFLOW_DIR = REPO / ".github/workflows"


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))


def _mounts(service: dict) -> list[str]:
    """Volume entries as strings, whatever syntax the compose file uses."""
    out = []
    for volume in service.get("volumes") or []:
        if isinstance(volume, str):
            out.append(volume)
        else:  # long syntax
            ro = ":ro" if volume.get("read_only") else ""
            out.append(f"{volume.get('source', '')}:{volume.get('target', '')}{ro}")
    return out


def test_ci_runner_routing_isolates_every_fork_pull_request() -> None:
    """A fork's PR selects hosted runners; `changes` alone tells it from a branch's.

    `test_ci_workflow_policy.py` evaluates where each job then runs.
    """
    workflow = yaml.safe_load((WORKFLOW_DIR / "ci.yml").read_text())
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    hosted = ["ubuntu-24.04"]
    # Where a trusted event goes: a fixed pool, or the one `changes` picked.
    special_runners = {
        "artifacts": "matrix.artifact.runner",
        "mcp": "matrix.artifact.runner",
        "kata": ["self-hosted", "Linux", "X64", "chameleon"],
        "changes": hosted,
        "gitleaks": hosted,
        "ci-gate": hosted,
        "test-docker": hosted,
        "test-db": hosted,
        "compose": "needs.changes.outputs.arm64",
    }
    assert special_runners.keys() <= jobs.keys()
    for name, job in jobs.items():
        expected = special_runners.get(name, "needs.changes.outputs.general")
        if isinstance(expected, list):
            assert job["runs-on"] == expected, f"{name} left its pool"
            continue
        routing = job["runs-on"]
        if expected == "needs.changes.outputs.general":
            assert routing == f"${{{{ fromJSON({expected}) }}}}", f"{name} picks its own runner"
            continue
        assert "github.event_name == 'pull_request'" in routing, name
        assert "head.repo" not in routing, f"{name} trusts a pull request by where it came from"
        assert "ubuntu-24.04" in routing, name
        assert expected in routing, f"{name} left its pool"


def test_the_pool_choice_never_runs_for_a_pull_request() -> None:
    """A PR's `changes` job runs PR code and has no secrets: it must not pick pools."""
    workflow = yaml.safe_load((WORKFLOW_DIR / "ci.yml").read_text())
    (step,) = [
        step
        for step in workflow["jobs"]["changes"]["steps"]
        if step.get("uses") == "./.github/actions/runner-pools"
    ]
    assert step["if"] == "github.event_name != 'pull_request'"
    assert step["with"] == {"token": "${{ secrets.RUNNER_POOLS_TOKEN }}"}


def test_publication_never_asks_for_or_names_a_self_hosted_pool() -> None:
    """Its jobs hold publishing credentials; the pools' machines are shared and persist.

    Without the pool choice, how many self-hosted runners are online cannot
    move a publish job, and no label of theirs appears anywhere in the file.
    `test_ci_workflow_policy.py` evaluates where each job and cell then runs.
    """
    workflow = yaml.safe_load((WORKFLOW_DIR / "publish.yml").read_text())
    # Comments, the workflow's and its scripts', may say why; the jobs may not
    # use any of these.
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            if "run" in step:
                lines = str(step["run"]).splitlines()
                step["run"] = [line for line in lines if not line.lstrip().startswith("#")]
    document = json.dumps(workflow)
    for marker in (
        "runner-pools",
        "RUNNER_POOLS_TOKEN",
        "self-hosted",
        "chameleon",
        "image-verify",
    ):
        assert marker not in document, marker


def test_kata_validation_cannot_run_pull_request_code_on_the_deployment_host() -> None:
    workflow = yaml.safe_load((WORKFLOW_DIR / "ci.yml").read_text())
    job = workflow["jobs"]["kata"]
    assert "github.event_name != 'pull_request'" in job["if"]
    assert "github.ref == 'refs/heads/dev'" in job["if"]
    assert "kata" in workflow["jobs"]["ci-gate"]["needs"]
    assert job["concurrency"]["group"] != "cloud-agent-host-deploy"
    commands = "\n".join(step.get("run", "") for step in job["steps"])
    assert "cloud_agent_host.candidate_check" in commands
    assert "compose up" not in commands
    assert "deploy.sh" not in commands


def test_ci_images_build_on_their_deployment_architecture() -> None:
    """Matrix indirection must preserve native builds and each cell's pool.

    One cell per artifact, the console included: until this matrix covered it,
    the console image was not built in CI at all. The sandbox cell needs more
    disk than the persistent pool's smaller machines have, so it builds on a
    hosted VM of its architecture for every event.
    """
    workflow = yaml.safe_load((WORKFLOW_DIR / "ci.yml").read_text())
    matrix = workflow["jobs"]["artifacts"]["strategy"]["matrix"]
    assert set(matrix) == {"artifact"}
    assert matrix["artifact"] == "${{ fromJSON(needs.changes.outputs.artifacts) }}"
    cells = image_matrix("all")
    x64 = ["self-hosted", "Linux", "X64", "chameleon"]
    hosted_x64 = ["ubuntu-24.04"]
    # No self-hosted runner carries `image-verify-arm64`; hosted ARM64 builds natively.
    arm64 = ["ubuntu-24.04-arm"]
    expected = {
        "control": ("deploy/control-plane/Dockerfile", arm64),
        "web-root": ("deploy/control-plane/Dockerfile.web", arm64),
        "runner": ("deploy/host/Dockerfile.agent-runner", x64),
        "sandbox": ("deploy/sandbox/Dockerfile.agent-sandbox", hosted_x64),
        "tunnel": ("deploy/host/Dockerfile.agent-ssh-tunnel", x64),
    }
    assert {cell["name"] for cell in cells} == set(expected)
    for cell in cells:
        dockerfile, pool = expected[cell["name"]]
        assert cell["dockerfile"] == dockerfile, cell["name"]
        assert json.loads(cell["runner"]) == pool, cell["name"]


# ---------------------------------------------------------------------------
# The network boundary
# ---------------------------------------------------------------------------

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::([-?])([^{}]*))?\}")


def _defaults(value: str) -> str:
    """Expand `${VAR:-default}` taking every default — the unconfigured host.

    Innermost-first and repeated, because these nest: a URL's default is built
    from two more defaulted variables. A required `${VAR:?...}` has no value to
    take, so it becomes a marker no assertion here will mistake for an address.
    """
    seen = set()
    while (
        expanded := _VAR.sub(lambda m: m.group(3) or f"<required:{m.group(1)}>", value)
    ) != value:
        assert value not in seen, f"cycle expanding {value}"
        seen.add(value)
        value = expanded
    return value


def _tunnels(compose: dict) -> dict[str, dict]:
    """Every tunnel by the `host:port` a consumer would dial it at.

    Keyed by address rather than by service name because that is the join a
    consumer actually makes: it is handed a URL, and what answers is whichever
    tunnel claimed that alias and that listening port.
    """
    out = {}
    for name, svc in compose["services"].items():
        env = svc.get("environment") or {}
        if "TUNNEL_REMOTE_PORT" not in env:
            continue
        listen = _defaults(str(env["TUNNEL_LISTEN_PORT"]))
        networks = svc.get("networks") or {}
        for network, cfg in networks.items():
            for alias in (cfg or {}).get("aliases") or []:
                out[f"{_defaults(alias)}:{listen}"] = {
                    "service": name,
                    "remote_port": _defaults(str(env["TUNNEL_REMOTE_PORT"])),
                    "network": network,
                }
    return out


@pytest.mark.parametrize(
    ("variable", "remote_port", "why"),
    [
        ("AGENT_CONTROL_PLANE_URL", "8000", "claim, register and heartbeat"),
        ("AGENT_SANDBOX_MCP_URL", "8001", "the MCP relay, and nothing else"),
    ],
)
def test_each_address_reaches_the_listener_it_names(
    compose: dict, variable: str, remote_port: str, why: str
) -> None:
    """An unconfigured host must dial the right far end, not merely a live one.

    This is the assertion the MCP split needed and did not have. Moving the
    relay to the control plane's 8001 listener left `AGENT_CONTROL_PLANE_URL`
    defaulted at the MCP tunnel, so every claim, registration and heartbeat
    arrived at a listener that serves only MCP. Nothing failed to start: jobs
    were simply never taken, and the 404 named a path rather than a port.

    Resolving the *defaults* is the point — a deployment that sets every
    variable by hand would have papered over it.
    """
    env = compose["services"]["runner"]["environment"]
    address = _defaults(env[variable]).removeprefix("http://").removeprefix("https://")
    tunnel = _tunnels(compose).get(address)
    assert tunnel is not None, f"{variable} defaults to {address}, which no tunnel answers"
    assert tunnel["remote_port"] == remote_port, (
        f"{variable} reaches {tunnel['service']} → port {tunnel['remote_port']}, "
        f"but it is for {why} on {remote_port}"
    )


def test_nothing_on_the_relay_network_reaches_the_control_plane(compose: dict) -> None:
    """What splitting the MCP listener onto 8001 actually bought.

    Group lifecycle attaches whatever it finds on the relay network to every
    sandbox group's bridge, and the host rules then admit exactly those relays'
    ports. A tunnel there whose far end is the control plane's 8000 would hand
    back everything the split removed — jobs are created and cancelled there —
    without changing a line of the code that reasons about it.

    Asserted as the whole mapping, far ends included: a relay-network service
    that is not a tunnel has no far end to read, and fails here by name.
    """
    on_relays = {
        name: _defaults(str(svc["environment"]["TUNNEL_REMOTE_PORT"]))
        for name, svc in compose["services"].items()
        if "agent-relays" in (svc.get("networks") or {})
    }
    # 8443 is the GitHub relay's own listener, which holds nothing but its
    # catch-all route (``create_github_relay_app``), and 8002 the model
    # relay's, which holds nothing but its own (``create_model_relay_app``):
    # never 8000.
    assert on_relays == {
        "mcp-tunnel": "8001",
        "github-tunnel": "8443",
        "model-tunnel": "8002",
    }, on_relays


# ---------------------------------------------------------------------------
# The runner's privileges
# ---------------------------------------------------------------------------


def test_every_docker_socket_holder_is_known_and_read_only(compose: dict) -> None:
    """The socket is the host's keys — the holder list is pinned, not open.

    Two services legitimately hold it: the runner starts each sandbox, and the
    sandbox manager execs into a running one to serve terminals. Both mount it
    `:ro`, which is their convention and nothing more: a read-only bind mount
    does not narrow the Docker API, and either holder can start a privileged
    container. The *set* is the control, so a third service acquiring the
    socket fails here rather than being noticed later; the convention is
    asserted per holder rather than only for the runner.
    """
    holders = {
        name: [m for m in _mounts(svc) if "docker.sock" in m]
        for name, svc in compose["services"].items()
        if any("docker.sock" in m for m in _mounts(svc))
    }
    assert set(holders) == {"runner", "sandbox-manager"}, sorted(holders)
    for name, mounts in holders.items():
        assert all(m.endswith(":ro") for m in mounts), f"{name}: {mounts}"


def test_the_host_credential_is_held_by_the_runner_and_read_by_the_archive_relay(
    compose: dict,
) -> None:
    """The credential under the state root is the host's identity to the control plane.

    The runner enrolled for it and keeps it. The archive relay reads it, and
    cannot change it, to have the sandbox manager's archive requests signed:
    it answers only the sandbox manager, on the stack's own network. No other
    service mounts the directory; the sandbox manager gets the archive and
    receipt children, never the parent the credential sits in.
    """
    root = "${AGENT_HOST_STATE_ROOT:-/var/lib/hybridinference/agent-host}"
    holders = {
        name: mounts
        for name, svc in compose["services"].items()
        if (mounts := [m for m in _mounts(svc) if m.startswith(f"{root}:")])
    }
    assert holders == {"runner": [f"{root}:{root}"], "archive-relay": [f"{root}:{root}:ro"]}
    relay = compose["services"]["archive-relay"]
    assert relay["environment"]["AGENT_HOST_CREDENTIAL_FILE"] == f"{root}/credential"
    assert relay["networks"] == ["internal"]
    assert "ports" not in relay


def test_the_sandbox_image_is_required_not_defaulted(compose: dict) -> None:
    """A defaulted image name is how a host silently runs something else."""
    assert ":?" in compose["services"]["runner"]["environment"]["AGENT_SANDBOX_IMAGE"]


def _dockerfile_command() -> list[str]:
    """The control plane's own command, which the relays' in the Compose file replace."""
    dockerfile = (REPO / "deploy/control-plane/Dockerfile").read_text()
    cmd = re.search(r"^CMD (\[.*?\])\s*$", dockerfile, re.MULTILINE | re.DOTALL)
    assert cmd is not None
    return json.loads(cmd.group(1).replace("\\\n", ""))


@pytest.mark.parametrize("service", ["control-plane", "mcp-relay"])
def test_a_listener_that_stops_is_not_killed_during_a_token_refresh(service: str) -> None:
    """Docker's own ten seconds end before the shutdown that waits for one begins.

    uvicorn waits for open requests first, and without a limit of its own an
    event stream would hold it there until the kill.
    """
    from cloud_agent.bootstrap.lifespan import DETACHED_WORK_S
    from cloud_agent.mcp.refresh import REFRESH_LEASE_SECONDS

    path = REPO / "deploy/control-plane/docker-compose.yml"
    declared = yaml.safe_load(path.read_text())["services"][service]
    command = declared.get("command") or _dockerfile_command()
    open_requests = int(command[command.index("--timeout-graceful-shutdown") + 1])
    # Both begin with the signal, so work without a request adds nothing to the sum below.
    assert open_requests == DETACHED_WORK_S
    grace = re.fullmatch(r"(?:(\d+)m)?(?:(\d+)s)?", declared["stop_grace_period"])
    assert grace is not None
    minutes, seconds = (int(value or 0) for value in grace.groups())
    assert open_requests + REFRESH_LEASE_SECONDS < minutes * 60 + seconds


def test_no_control_plane_listener_believes_a_forwarded_address() -> None:
    """Every uvicorn of the control plane runs with `--no-proxy-headers`.

    uvicorn's default believes `X-Forwarded-For` from a loopback peer and
    rewrites the client address before `get_client_ip` sees it, so the
    deployment's own `AGENT_TRUST_PROXY_HEADERS` would no longer decide which
    address the sign-in and mail limits count and the audit trail records.
    """
    control = REPO / "deploy/control-plane"
    services = yaml.safe_load((control / "docker-compose.yml").read_text())["services"]
    commands = [
        service["command"]
        for service in services.values()
        if isinstance(service.get("command"), list) and service["command"][:1] == ["uvicorn"]
    ]
    commands.append(_dockerfile_command())
    assert len(commands) == 4, commands
    for command in commands:
        assert "--no-proxy-headers" in command, command
        assert not any(arg.startswith("--forwarded-allow-ips") for arg in command), command

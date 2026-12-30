"""Releasing a node stops its runner and leaves its inventory readable, on real Docker.

Each test gets a Docker-in-Docker node of its own, where the control plane's
``quiesce`` and ``inventory`` run the command line they would send over SSH:

* a ``runner`` Compose service that creates a self-test sandbox on every start
  and exits, so ``unless-stopped`` restarts it;
* the ``sandbox-manager`` service, which release must leave running.

One test also runs the ``stop`` of a node move there and starts Docker again.

The labels are captured from the code that writes them.

Run by hand with ``pytest -m external tests/external/test_host_release_real_docker.py``.
Needs Docker with ``--privileged`` and the local image ``alpine:3.20``
(``AGENT_HOST_NODE_TEST_IMAGE`` overrides it); the node image is built from
``tests/external/host_node``.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shlex
import shutil
import subprocess
import time
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from cloud_agent.ports.external.compute_provider import (
    NodeObservation,
    ProviderError,
    SshConnection,
)
from cloud_agent.ports.external.host_bootstrap import BootstrapIntent, DeploymentProfile
from cloud_agent.providers.compute.host_bootstrap import SshHostBootstrap
from cloud_agent_host.cli_versions.runtime_downloads import RuntimeDownloads
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
from cloud_agent_host.container.runtime_images import WORK_LABEL
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.member_setup.tree_copy import staged_tree

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.external

BASE = os.environ.get("AGENT_HOST_NODE_TEST_IMAGE", "alpine:3.20")
NODE_IMAGE = "cloud-agent-test-node:local"
NODE_CONTEXT = Path(__file__).parent / "host_node"
ROOT = "/opt/cloud-agent-release"
PROFILE = DeploymentProfile(
    id="release",
    label="Release",
    source_bundle="/dev/null",
    source_sha256="0" * 64,
    deployment_sha="a" * 40,
    environment_ref="deployment:env",
    deploy_root=ROOT,
)
INTENT = BootstrapIntent(
    operation_id="operation-1",
    allocation_id="allocation-1",
    node_id="node-1",
    host="managed-host-1",
)
PROJECT = INTENT.project
NODE = NodeObservation(
    provider_node_id="node-1",
    instance_identity="allocation:machine",
    display_name="node",
    machine_identity="verified",
    connection=SshConnection(
        address="node.invalid",
        username="agent",
        credential_ref="ssh",
        known_hosts_ref="ssh:known_hosts",
    ),
)


def _docker(*args: str, check: bool = True, **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check, **kwargs)


def _labels(command: list[str]) -> list[str]:
    """Every ``--label`` of a ``docker create`` command line, as ``--label`` pairs."""
    pairs: list[str] = []
    for flag, value in pairwise(command):
        if flag == "--label":
            pairs += ["--label", value]
    return pairs


def _probe_labels(namespace: str) -> list[str]:
    """The labels the runner's own self-test gives its sandbox."""
    manager = ChatSandboxManager(ContainerBackend(image=BASE, sandbox_namespace=namespace))
    created: list[list[str]] = []

    def refuse(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        created.append(command)
        return subprocess.CompletedProcess(command, 1, "", "captured")

    manager.exact.run = refuse  # type: ignore[method-assign]
    with pytest.raises(SandboxError):
        manager._probe_guest_observer_once()
    (create,) = [command for command in created if command[1:2] == ["create"]]
    return _labels(create)


def _sandbox_labels(namespace: str) -> list[str]:
    """The labels of an owner's chat sandbox, which release must keep."""
    manager = ChatSandboxManager(ContainerBackend(image=BASE, sandbox_namespace=namespace))
    spec = ChatSandboxSpec(
        thread_id="athr_owner", sandbox_id="asbx_owner", generation=1, runtime_id="claude-code"
    )
    return _labels(manager.build_create_command(spec))


def _download_work(namespace: str) -> tuple[list[str], list[str], list[str]]:
    """What a runtime download gives the work it leaves, from ``RuntimeDownloads`` itself."""
    downloads = RuntimeDownloads(
        docker=shutil.which("true") or "/bin/true", image=BASE, namespace=namespace, image_menu=dict
    )
    commands: list[list[str]] = []

    def record(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        commands.append(args)
        # The kept tree's container and its commit go through; nothing else.
        made = args[0] == "commit" or (args[0] == "create" and "/bin/true" in args)
        return subprocess.CompletedProcess(args, 0 if made else 1, "tree\n", "captured")

    downloads._docker_run = record  # type: ignore[method-assign]
    with pytest.raises(Exception, match="install container"):
        downloads._container(BASE, "none", "true", runtime=None, bounds=downloads._bounds())
    target = SimpleNamespace(runtime="codex", version="0.1.0")
    downloads._keep_tree("install", "/opt/codex/0.1.0", "candidate", target)  # type: ignore[arg-type]
    install, tree = [c for c in commands if c[0] == "create"]
    (commit,) = [c for c in commands if c[0] == "commit"]
    changes = [
        part for flag, value in pairwise(commit) if flag == "--change" for part in (flag, value)
    ]
    return _labels(install), _labels(tree), changes


def _copy_source_labels(namespace: str) -> list[str]:
    """The labels of the stopped container a chat copies a tree out of (``tree_copy``)."""
    manager = ChatSandboxManager(ContainerBackend(image=BASE, sandbox_namespace=namespace))
    created: list[list[str]] = []

    def refuse(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        created.append(command)
        return subprocess.CompletedProcess(command, 1, "", "captured")

    manager.exact.run = refuse  # type: ignore[method-assign]
    manager.exact.require = lambda spec: None  # type: ignore[method-assign,assignment,return-value]
    spec = ChatSandboxSpec(
        thread_id="athr_owner", sandbox_id="asbx_owner", generation=1, runtime_id="claude-code"
    )
    with (
        pytest.raises(SandboxError),
        staged_tree(
            manager.commands,
            spec,
            image=lambda: BASE,
            source="/x",
            stage="/y",
            what="it",
            copy_timeout_s=1,
        ),
    ):
        pass
    (create,) = created
    return _labels(create)


class Node:
    """One disposable node: its own Docker daemon, reached with ``docker exec``."""

    def __init__(self, name: str) -> None:
        self.name = name

    def sh(self, script: str, *, check: bool = True) -> str:
        return _docker("exec", self.name, "sh", "-c", script, check=check).stdout

    def docker(self, *args: str, check: bool = True) -> str:
        return _docker("exec", self.name, "docker", *args, check=check).stdout

    def containers(self, *filters: str) -> list[dict[str, str]]:
        listing = self.docker(
            "ps",
            "-a",
            *filters,
            "--format",
            '{"name":{{json .Names}},"state":{{json .State}},'
            '"service":{{json (.Label "com.docker.compose.service")}}}',
        )
        return [json.loads(line) for line in listing.splitlines()]

    def probes(self, namespace: str = PROJECT) -> list[str]:
        return self.docker(
            "ps",
            "-aq",
            "--filter",
            "label=org.freeinference.chat-probe-created",
            "--filter",
            "label=org.freeinference.sandbox-namespace=" + namespace,
        ).split()

    def work(self, namespace: str = PROJECT) -> dict[str, str]:
        """The runtime download work of ``namespace``, by name, with its state."""
        found = self.containers("--filter", f"label={WORK_LABEL}={namespace}")
        return {c["name"]: c["state"] for c in found}

    def service(self, name: str) -> dict[str, str]:
        (service,) = [c for c in self.containers() if c["service"] == name]
        return service

    def restarts(self, name: str) -> int:
        container = self.docker(
            "ps",
            "-aq",
            "--filter",
            f"label=com.docker.compose.project={PROJECT}",
            "--filter",
            f"label=com.docker.compose.service={name}",
        ).split()[0]
        return int(self.docker("inspect", "--format", "{{.RestartCount}}", container))


class NodeTransport:
    """Runs the command line ``SshHostBootstrap`` would send over SSH, on the node."""

    def __init__(self, node: Node) -> None:
        self.node = node

    async def run(self, connection, script: str, *, stdin: bytes | None = None, timeout=30) -> str:
        process = await asyncio.create_subprocess_exec(
            "docker",
            "exec",
            "-i",
            self.node.name,
            "sh",
            "-c",
            script,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await asyncio.wait_for(process.communicate(stdin or b""), timeout)
        if process.returncode:
            raise ProviderError("ssh_command_failed", "The node command failed")
        return out.decode()


@pytest.fixture(scope="module")
def node_image() -> str:
    if shutil.which("docker") is None or _docker("image", "inspect", BASE, check=False).returncode:
        pytest.skip(f"needs Docker and the local image {BASE}")
    # A cached rebuild in CI; built anyway, so an edited Dockerfile is never run
    # from a stale image. A failure shows Docker's own message.
    build = _docker("build", "-q", "-t", NODE_IMAGE, str(NODE_CONTEXT), check=False)
    if build.returncode:
        pytest.fail(f"docker build of {NODE_IMAGE} failed:\n{build.stderr}", pytrace=False)
    return NODE_IMAGE


def _wait_for_daemon(node: Node) -> None:
    deadline = time.monotonic() + 60
    while _docker("exec", node.name, "docker", "info", check=False).returncode:
        if time.monotonic() > deadline:
            pytest.fail("the node's Docker daemon did not start")
        time.sleep(0.5)


@pytest.fixture
def node(node_image: str) -> Iterator[Node]:
    name = f"ca-release-node-{secrets.token_hex(4)}"
    _docker("run", "-d", "--privileged", "--name", name, "-e", "DOCKER_TLS_CERTDIR=", node_image)
    try:
        node = Node(name)
        _wait_for_daemon(node)
        image = subprocess.run(["docker", "save", BASE], capture_output=True, check=True).stdout
        subprocess.run(
            ["docker", "exec", "-i", name, "docker", "load", "-q"],
            input=image,
            capture_output=True,
            check=True,
        )
        # The deployment the release checks for: its identity marker, as a
        # deploy writes it.
        identity = SshHostBootstrap._params(PROFILE, INTENT)["identity"]
        node.sh(
            f"mkdir -p {ROOT} && printf '%s' '{json.dumps(identity)}' > {ROOT}/.compute-identity.json"
        )
        yield node
    finally:
        _docker("rm", "--force", "--volumes", name, check=False)


def _start_stack(node: Node, *, self_tests: bool = True) -> None:
    """The deployment's Compose project: a restarting runner and its sandbox manager.

    Without ``self_tests`` the runner stays up and creates nothing.
    """
    probe = " ".join(_probe_labels(PROJECT))
    # What a refused runner did on every start: qualify the host with a fresh
    # self-test sandbox, then exit.
    refused = f"docker run -d {probe} {BASE} sleep 1d; sleep 1"
    working = 'trap "exit 0" TERM; while true; do sleep 1; done'
    compose = {
        "services": {
            "runner": {
                "image": BASE,
                "restart": "unless-stopped",
                "volumes": [
                    "/usr/local/bin/docker:/usr/local/bin/docker:ro",
                    "/var/run/docker.sock:/var/run/docker.sock",
                ],
                "command": ["sh", "-c", refused if self_tests else working],
            },
            "sandbox-manager": {
                "image": BASE,
                "restart": "unless-stopped",
                "command": ["sh", "-c", working],
            },
        }
    }
    node.sh(f"printf '%s' '{json.dumps(compose)}' > {ROOT}/compose.yml")
    node.sh(f"docker compose -p {PROJECT} -f {ROOT}/compose.yml up -d")


def _leave_download_work(node: Node, namespace: str = PROJECT, prefix: str = "work") -> None:
    """The work of a runtime download its runner was stopped in, one container per step."""
    install, tree, changes = _download_work(namespace)
    # The fetch, still running once the runner attached to it is gone.
    node.sh(
        shlex.join(
            ["docker", "run", "-d", "--name", f"{prefix}-fetch", *install, BASE, "sleep", "1d"]
        )
    )
    # The install scripts, finished before the runner could remove them.
    node.sh(shlex.join(["docker", "run", "--name", f"{prefix}-scripts", *install, BASE, "true"]))
    # The container the installed tree is kept from, and the check of the
    # candidate image committed from it.
    node.sh(shlex.join(["docker", "create", "--name", f"{prefix}-tree", *tree, BASE, "true"]))
    candidate = f"{prefix}-candidate:check"
    node.sh(shlex.join(["docker", "commit", *changes, f"{prefix}-tree", candidate]))
    node.sh(shlex.join(["docker", "create", "--name", f"{prefix}-check", *install, candidate]))


def _wait(condition, message: str, seconds: float = 60) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(message)
        time.sleep(0.5)


@pytest.mark.asyncio
async def test_release_stops_a_restarting_runner_and_its_inventory_comes_back_clean(node):
    """The staging acceptance of 2026-10-20, which release used to refuse forever."""
    _start_stack(node)
    # The restart loop is real: each start left one more self-test behind.
    _wait(lambda: len(node.probes()) >= 2, "the runner never restarted")
    bootstrap = SshHostBootstrap(transport=NodeTransport(node), resolver=None)

    removed = await bootstrap.quiesce(NODE, PROFILE, INTENT)

    assert removed >= 2
    restarts = node.restarts("runner")
    # Long enough for a missed restart to happen and leave another self-test.
    await asyncio.sleep(5)
    assert node.service("runner")["state"] == "exited"
    assert node.restarts("runner") == restarts
    assert node.probes() == []
    assert node.service("sandbox-manager")["state"] == "running"

    inventory = await bootstrap.inventory(NODE, PROFILE, INTENT)

    assert inventory.complete
    assert inventory.blocked_reasons == ()


@pytest.mark.asyncio
async def test_release_removes_the_runtime_download_work_its_runner_was_stopped_in(node):
    """A runner stopped mid-download left work the inventory refused (2026-10-26)."""
    _start_stack(node, self_tests=False)
    _wait(lambda: node.service("runner")["state"] == "running", "the runner never started")
    _leave_download_work(node)
    assert node.work() == {
        "work-fetch": "running",
        "work-scripts": "exited",
        "work-tree": "created",
        "work-check": "created",
    }
    bootstrap = SshHostBootstrap(transport=NodeTransport(node), resolver=None)

    # The work is not a self-test, and is not counted as one.
    assert await bootstrap.quiesce(NODE, PROFILE, INTENT) == 0

    assert node.service("runner")["state"] == "exited"
    assert node.work() == {}
    assert node.service("sandbox-manager")["state"] == "running"
    inventory = await bootstrap.inventory(NODE, PROFILE, INTENT)
    assert inventory.complete
    assert inventory.blocked_reasons == ()


@pytest.mark.asyncio
async def test_release_keeps_owner_sandboxes_and_other_deployments(node):
    _start_stack(node)
    _wait(lambda: len(node.probes()) >= 1, "the runner never created its self-test")
    owner = " ".join(_sandbox_labels(PROJECT))
    node.sh(f"docker run -d --name owner-sandbox {owner} {BASE} sleep 1d")
    elsewhere = " ".join(_probe_labels("ca-elsewhere"))
    node.sh(f"docker run -d --name other-self-test {elsewhere} {BASE} sleep 1d")
    node.sh(f"docker run -d --name unmanaged {BASE} sleep 1d")
    # Another deployment's download on the same daemon, under its own check.
    _leave_download_work(node, "ca-elsewhere", prefix="other")
    # A chat's copy source.
    source = shlex.join(_copy_source_labels(PROJECT))
    node.sh(f"docker create --name copy-source {source} {BASE} true")
    _leave_download_work(node)
    bootstrap = SshHostBootstrap(transport=NodeTransport(node), resolver=None)

    await bootstrap.quiesce(NODE, PROFILE, INTENT)

    names = {c["name"]: c["state"] for c in node.containers()}
    assert names["owner-sandbox"] == names["other-self-test"] == names["unmanaged"] == "running"
    assert names["other-fetch"] == "running"
    assert names["copy-source"] == "created"
    assert node.probes() == []
    assert node.work() == {}
    assert set(node.work("ca-elsewhere")) == {
        "other-fetch",
        "other-scripts",
        "other-tree",
        "other-check",
    }
    inventory = await bootstrap.inventory(NODE, PROFILE, INTENT)
    # Quiescing excuses only its own self-tests and download work.
    assert inventory.complete
    assert (inventory.retained_containers, inventory.unknown_containers) == (2, 6)
    assert set(inventory.blocked_reasons) == {
        "retained_containers_present",
        "unmanaged_containers_present",
    }


@pytest.mark.asyncio
async def test_starting_docker_after_a_move_stopped_it_starts_no_container(node):
    """The Host runs on the replacement by then; the old node only shows what it still holds."""
    _start_stack(node)
    _wait(lambda: len(node.probes()) >= 1, "the runner never created its self-test")
    owner = " ".join(_sandbox_labels(PROJECT))
    node.sh(f"docker run -d --name owner-sandbox {owner} {BASE} sleep 1d")
    # The node has no systemd. Its daemon ends with the node's container, below.
    node.sh(
        "printf '%s\\n' '#!/bin/sh' 'case $1 in is-active) test ! -e /stopped;; "
        "stop) touch /stopped; sleep 2;; esac' > /usr/local/bin/systemctl && "
        "chmod +x /usr/local/bin/systemctl"
    )
    bootstrap = SshHostBootstrap(transport=NodeTransport(node), resolver=None)

    await bootstrap.stop(NODE, PROFILE, INTENT)

    assert {c["state"] for c in node.containers()} == {"exited"}
    # Not stopped by the move, so Docker does start this one again.
    node.sh(f"docker run -d --name other --restart unless-stopped {BASE} sleep 1d")
    _docker("restart", "-t", "30", node.name)
    _wait_for_daemon(node)

    def running() -> list[str]:
        return [c["name"] for c in node.containers() if c["state"] != "exited"]

    _wait(lambda: running() == ["other"], "Docker did not start its containers again")
    time.sleep(3)
    assert running() == ["other"]
    node.sh("docker rm --force other")
    await bootstrap.quiesce(NODE, PROFILE, INTENT)
    inventory = await bootstrap.inventory(NODE, PROFILE, INTENT)
    assert inventory.complete
    assert inventory.retained_containers == 1
    assert "retained_containers_present" in inventory.blocked_reasons


@pytest.mark.asyncio
async def test_inventory_reads_completely_while_containers_come_and_go(node):
    """A container removed between listing and reading it used to fail the whole read."""
    # Short-lived containers of the deployment's own project, so the only
    # thing the read can report is whether it completed.
    churn = (
        f"while true; do docker run --rm --label com.docker.compose.project={PROJECT} "
        f"{BASE} true >/dev/null 2>&1; done"
    )
    for _ in range(4):
        node.sh(f"nohup sh -c '{churn}' >/dev/null 2>&1 &")
    _wait(lambda: node.docker("ps", "-aq") != "", "no container churn started")
    bootstrap = SshHostBootstrap(transport=NodeTransport(node), resolver=None)

    reads = [await bootstrap.inventory(NODE, PROFILE, INTENT) for _ in range(30)]

    assert [read.blocked_reasons for read in reads if not read.complete] == []

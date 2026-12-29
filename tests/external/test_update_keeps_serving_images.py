"""An update keeps the images its serving host still uses, on real Docker.

The serving sandbox manager starts its network check's helper from its own image,
by id, and stops every running sandbox when that fails. The serving host also starts
each new chat from the sandbox image it read when it started. Docker 29.1.3, the version
of Ubuntu's own package, forgets an image whose name a build takes over
(moby/moby#48907), so the node here is pinned to it.

The shell functions are ``deploy/host/sandbox_host.sh``'s own, run on the node
against a Compose project with the same two services.

Run by hand with ``pytest -m external tests/external/test_update_keeps_serving_images.py``.
Needs Docker with ``--privileged`` and the local image ``alpine:3.20``
(``AGENT_HOST_NODE_TEST_IMAGE`` overrides it).
"""

from __future__ import annotations

import secrets
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.external.test_host_release_real_docker import (
    BASE,
    NODE_CONTEXT,
    Node,
    _docker,
    _wait_for_daemon,
)

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import SandboxImageReplaced
from cloud_agent_host.container.sandbox import ContainerBackend

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.external

SANDBOX_HOST = Path(__file__).resolve().parents[2] / "deploy/host/sandbox_host.sh"
#: What the other tests' node starts from, and what this one does instead.
NODE_BASE = "docker:29-dind"
DOCKER = "docker:29.1.3-dind"
NODE_IMAGE = "cloud-agent-test-node:forgets-images"
PROJECT = "update-test"
SANDBOX_IMAGE = "cloud-agent-job:staging"
#: The steps of ``prepare`` that need a provisioned host.
STUBS = (
    *("require_env", "validate_retained_config", "require_kata_host"),
    *("resolve_host_identity", "kata_smoke_test", "check_candidate"),
)
COMPOSE = """
services:
  runner: &service
    build: .
    command: [sleep, infinity]
    init: true
  sandbox-manager: *service
"""


@pytest.fixture(scope="module")
def node() -> Iterator[Node]:
    if shutil.which("docker") is None or _docker("image", "inspect", BASE, check=False).returncode:
        pytest.skip(f"needs Docker and the local image {BASE}")
    dockerfile = (NODE_CONTEXT / "Dockerfile").read_text()
    assert dockerfile.count(f"FROM {NODE_BASE}\n") == 1
    build = _docker(
        *("build", "-q", "-t", NODE_IMAGE, "-"),
        input=dockerfile.replace(f"FROM {NODE_BASE}\n", f"FROM {DOCKER}\n"),
        check=False,
    )
    if build.returncode:
        pytest.fail(f"docker build of {NODE_IMAGE} failed:\n{build.stderr}", pytrace=False)
    name = f"ca-update-node-{secrets.token_hex(4)}"
    _docker("run", "-d", "--privileged", "--name", name, "-e", "DOCKER_TLS_CERTDIR=", NODE_IMAGE)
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
        yield node
    finally:
        _docker("rm", "-fv", name, check=False)


class Host:
    """The Compose project on the node, updated as ``sandbox_host.sh`` updates it."""

    def __init__(self, node: Node) -> None:
        self.node = node
        script = SANDBOX_HOST.read_text()
        kept = script[
            script.index("keep_serving_images() {") : script.index("# Resolve every process")
        ]
        self._functions = (
            "set -euo pipefail\n"
            f"cd /host\nCOMPOSE_PROJECT={PROJECT}\nSANDBOX_IMAGE={SANDBOX_IMAGE}\n"
            "AGENT_DEPLOY_MODE=source\n"
            + "".join(f"{name}() {{ :; }}\n" for name in STUBS)
            + "log() { :; }\n"
            "warn() { printf '%s\\n' \"$*\" >&2; }\n"
            'die() { warn "$*"; exit 1; }\n'
            'compose() { docker compose -p "$COMPOSE_PROJECT" "$@"; }\n' + kept
        )
        node.sh(
            f"rm -rf /host && mkdir -p /host/deploy/sandbox && cat > /host/compose.yml <<'EOF'\n{COMPOSE}EOF"
        )

    def run(self, step: str) -> str:
        """Run ``step`` with the script's own functions; what it wrote to stderr."""
        done = _docker(
            "exec", self.node.name, "bash", "-c", f"{self._functions}\n{step}", check=False
        )
        assert done.returncode == 0, done.stderr
        return done.stderr

    def build(self, release: str) -> None:
        self.node.sh(f"printf 'FROM {BASE}\\nRUN echo {release} > /release\\n' > /host/Dockerfile")
        self.run("compose build --provenance=false")

    def prepare(self, release: str) -> None:
        """``sandbox_host.sh prepare`` of a release whose sandbox image differs."""
        self.node.sh(
            f"printf 'FROM {BASE}\\nRUN echo {release} > /release\\n' "
            "| tee /host/Dockerfile > /host/deploy/sandbox/Dockerfile.agent-sandbox"
        )
        self.run("cmd_prepare")

    def replace(self) -> None:
        self.run("compose up -d --no-build --remove-orphans")

    def image(self, service: str) -> str:
        container = self.node.docker("compose", "-p", PROJECT, "ps", "-q", service).strip()
        return self.node.docker("container", "inspect", "--format", "{{.Image}}", container).strip()

    def helper_starts(self, image: str) -> bool:
        """Whether a helper starts from ``image``, as the network check starts its own."""
        started = _docker(
            *("exec", self.node.name, "docker", "run", "--rm", "--pull", "never"),
            *(image, "true"),
            check=False,
        )
        if started.returncode:
            assert "No such image" in started.stderr, started.stderr
        return started.returncode == 0

    def kept(self) -> list[str]:
        return self.node.docker("image", "ls", "-q", f"{PROJECT}-serving").split()


def test_an_update_keeps_the_images_of_the_serving_containers(node: Node) -> None:
    host = Host(node)
    host.build("one")
    host.replace()
    first = host.image("sandbox-manager")
    assert host.helper_starts(first)

    # What an update must not do: the image is gone while its container still runs.
    host.build("two")
    assert host.image("sandbox-manager") == first
    if host.helper_starts(first):
        pytest.fail(
            f"{DOCKER} no longer loses the image by itself, so this test proves nothing: "
            "pin a Docker that does, or drop the test and what it guards"
        )
    # Too late to keep it, and the update that repairs this must still go through.
    assert "Docker no longer has" in host.run("keep_serving_images")
    assert host.kept() == []
    host.replace()

    serving = {host.image("runner"), host.image("sandbox-manager")}
    # Twice, as an update that fails before `activate` is run again.
    for release in ("three", "four"):
        host.run("keep_serving_images")
        host.build(release)
        assert {host.image("runner"), host.image("sandbox-manager")} == serving
        assert all(host.helper_starts(image) for image in serving)

    host.replace()
    host.run("release_serving_images")

    assert host.kept() == []
    assert not any(host.helper_starts(image) for image in serving), "an old image was left behind"
    assert host.helper_starts(host.image("runner"))
    assert host.helper_starts(host.image("sandbox-manager"))


class ServingHost:
    """The host's own code for a new chat, one process through every update until it is replaced."""

    def __init__(self, node: Node, docker: Path) -> None:
        docker.write_text(f'#!/bin/sh\nexec docker exec {node.name} docker "$@"\n')
        docker.chmod(0o755)
        self.node = node
        self.backend = ContainerBackend(
            image=SANDBOX_IMAGE, docker_binary=str(docker), sandbox_namespace=PROJECT
        )
        self.manager = ChatSandboxManager(self.backend)
        # The node has no host rules for sandbox networks.
        self.manager._network_lifecycle.require_host_rules = lambda: None  # type: ignore[method-assign]
        self.image = str(self.backend.version_stamp()["sandbox_image_digest"])

    def spec(self, name: str) -> ChatSandboxSpec:
        return ChatSandboxSpec(
            thread_id=f"athr_{name}",
            sandbox_id=f"asbx_{name}",
            generation=1,
            runtime_id="codex",
            sandbox_image_digest=self.image,
            memory_limit="64m",
            cpu_limit="1",
        )

    def new_chat(self, name: str) -> None:
        self.manager.create(self.spec(name))

    def end_chat(self, name: str) -> None:
        self.node.docker("rm", self.spec(name).container_name)


def _sandbox_images(node: Node) -> set[str]:
    """Every sandbox image the node still has, by the tag that names it."""
    names = node.docker("image", "ls", "--format", "{{.Tag}}", SANDBOX_IMAGE.partition(":")[0])
    return set(names.split())


def test_an_update_keeps_the_sandbox_image_of_new_chats(node: Node, tmp_path: Path) -> None:
    host = Host(node)
    host.prepare("one")
    host.replace()
    serving = ServingHost(node, tmp_path / "docker")
    serving.new_chat("before")

    # A failed update, its repetition, and one that builds the same image again.
    for number, release in enumerate(("two", "three", "three")):
        host.prepare(release)
        serving.new_chat(f"during-{number}")
    host.replace()
    host.run("release_serving_images")

    # The images of the failed updates are gone; the one that chats use is not.
    kept = _sandbox_images(node) - {"staging"}
    assert len(kept) == 1
    updated = ServingHost(node, tmp_path / "docker")
    updated.new_chat("after")

    # A rollback builds the first image's content again, and holds what it replaces.
    host.prepare("one")
    updated.new_chat("rollback")
    host.replace()
    for name in ("before", "during-0", "during-1", "during-2", "after", "rollback"):
        (updated if name in ("after", "rollback") else serving).end_chat(name)
    host.run("release_serving_images")

    assert _sandbox_images(node) == {"staging"}
    with pytest.raises(SandboxImageReplaced):
        updated.new_chat("late")

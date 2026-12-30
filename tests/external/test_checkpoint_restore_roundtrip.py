"""A chat moved to another host starts from its checkpoint with its files and tools.

Real Docker throughout; only S3 is a local file.

Run by hand with ``pytest -m external tests/external/test_checkpoint_restore_roundtrip.py``
(``AGENT_RESTORE_TEST_IMAGE`` names the base image, ``python:3.12-slim`` by
default; it must exist locally).
"""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import subprocess
import time

import pytest

from cloud_agent_host.archive.sandbox_archive_s3 import SandboxArchiveReceipt
from cloud_agent_host.archive.sandbox_checkpoints import (
    SandboxCheckpointCapture,
    SandboxCheckpointStore,
)
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_CHECKPOINT_LABEL,
    CHAT_NAMESPACE_LABEL,
    checkpoint_image_reference,
)
from cloud_agent_host.container.sandbox import ContainerBackend

pytestmark = pytest.mark.external
BASE = os.environ.get("AGENT_RESTORE_TEST_IMAGE", "python:3.12-slim")
# Each host is its own deployment (its Compose project), with its own namespace.
LEAVING = "restore-roundtrip-leaving"
ARRIVING = "restore-roundtrip-arriving"
SANDBOX_ID = f"asbx_roundtrip{secrets.token_hex(4)}"


def _docker(*args: str, check: bool = True, **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check, **kwargs)


@pytest.fixture
def docker_ready() -> None:
    if shutil.which("docker") is None or _docker("image", "inspect", BASE, check=False).returncode:
        pytest.skip(f"needs Docker and the local image {BASE}")


@pytest.fixture
def cleanup():
    containers: list[str] = []
    images: list[str] = []
    yield containers, images
    for container in containers:
        _docker("rm", "--force", "--volumes", container, check=False)
    for image in images:
        _docker("image", "rm", "--force", image, check=False)


def _spec(generation: int) -> ChatSandboxSpec:
    return ChatSandboxSpec(
        thread_id="athr_roundtrip",
        sandbox_id=SANDBOX_ID,
        generation=generation,
        runtime_id="claude-code",
        sandbox_image_digest=BASE,
    )


def _host(namespace: str) -> ChatSandboxManager:
    """One host's containers, under its own namespace."""
    return ChatSandboxManager(ContainerBackend(image=BASE, sandbox_namespace=namespace))


def _create(spec: ChatSandboxSpec, image: str, *labels: str) -> None:
    flags = [f"--label={key}={value}" for key, value in spec.docker_labels().items()]
    flags += [f"--label={label}" for label in labels]
    _docker("create", "--name", spec.container_name, *flags, image, "sleep", "600")


def _run(container: str, script: str) -> str:
    return _docker("exec", container, "sh", "-c", script).stdout


def test_a_restored_chat_starts_on_its_new_host_with_its_files(docker_ready, cleanup, tmp_path):
    containers, images = cleanup
    manager = _host(LEAVING)
    capture = SandboxCheckpointCapture(
        docker_binary="docker",
        spool_dir=tmp_path / "spool",
        store=SandboxCheckpointStore(tmp_path / "receipts"),
    )

    # Generation 1 on the leaving host: work in and outside the workspace.
    first = _spec(1)
    containers.append(first.container_name)
    _create(first, BASE)
    _docker("start", first.container_name)
    _run(
        first.container_name,
        "mkdir -p /workspace && printf 'ABC123\\n' > /workspace/hello.txt "
        "&& chown 10001:10001 /workspace/hello.txt && chmod 640 /workspace/hello.txt "
        "&& printf '#!/bin/sh\\necho tool-ok\\n' > /usr/local/bin/roundtrip-tool "
        "&& chmod 755 /usr/local/bin/roundtrip-tool",
    )
    running = manager.inspect(first.container_name)
    assert running is not None and running.running

    _docker("stop", "--time", "1", first.container_name)
    stopped = manager.inspect(first.container_name)
    assert stopped is not None and not stopped.running

    stored = tmp_path / "checkpoint.oci.tar"

    def upload(*, sandbox_id, generation, checkpoint_id, body, size, sha256, deadline):
        with stored.open("wb") as out:
            shutil.copyfileobj(body, out)
        return SandboxArchiveReceipt(
            bucket="bucket",
            key=(
                "cloud-agent/sandbox/v2/"
                f"{hashlib.sha256(sandbox_id.encode()).hexdigest()}"
                f"/g{generation}/{checkpoint_id}.oci.tar"
            ),
            size=size,
            sha256=sha256,
            version_id="v1",
        )

    receipt = capture.capture(
        first,
        stopped,
        (),
        upload=upload,
        max_bytes=2 * 1024**3,
        deadline=time.monotonic() + 600,
    )
    reference = checkpoint_image_reference(SANDBOX_ID, receipt.checkpoint_id)
    images.append(reference)

    # The new host is another deployment and has only the object: neither the
    # container nor its image.
    manager = _host(ARRIVING)
    _docker("rm", "--force", "--volumes", first.container_name)
    _docker("image", "rm", "--force", reference)
    # The download and the checks before ``docker load``, as ``restore`` runs
    # them; its receipt would demand a registry digest this local base lacks.
    loaded = capture._load(
        reference,
        BASE,
        lambda output: output.write(stored.read_bytes()),
        size_bytes=stored.stat().st_size,
        max_bytes=2 * 1024**3,
        deadline=time.monotonic() + 600,
    )
    assert loaded == reference

    # Generation 2, created stopped from the checkpoint.
    second = _spec(2)
    containers.append(second.container_name)
    _create(second, reference, f"{CHAT_CHECKPOINT_LABEL}={receipt.checkpoint_id}")
    created = manager.inspect(second.container_name)
    assert created is not None and not created.running

    _docker("start", second.container_name)
    restarted = manager.inspect(second.container_name)
    assert restarted is not None and restarted.running
    assert _run(second.container_name, "cat /workspace/hello.txt") == "ABC123\n"
    assert (
        _run(second.container_name, "stat -c '%u:%g %a' /workspace/hello.txt")
        == "10001:10001 640\n"
    )
    assert _run(second.container_name, "roundtrip-tool") == "tool-ok\n"


def test_a_start_removes_the_images_that_killed_checkpoints_left(docker_ready, cleanup, tmp_path):
    """Docker finishes a commit whose Sandbox Manager is gone, and nothing else removes it."""
    containers, images = cleanup

    def commit(namespace: str) -> str:
        container = f"checkpoint-source-{secrets.token_hex(4)}"
        containers.append(container)
        _docker("create", "--name", container, f"--label={CHAT_NAMESPACE_LABEL}={namespace}", BASE)
        reference = checkpoint_image_reference(container, secrets.token_hex(16))
        images.append(reference)
        _docker("container", "commit", "--pause=false", container, reference)
        return reference

    left, restored, foreign = commit(LEAVING), commit(LEAVING), commit(ARRIVING)
    running = f"checkpoint-restored-{secrets.token_hex(4)}"
    containers.append(running)
    _docker("create", "--name", running, restored, "sleep", "600")

    SandboxCheckpointCapture(
        docker_binary="docker",
        spool_dir=tmp_path / "spool",
        store=SandboxCheckpointStore(tmp_path / "receipts"),
    ).remove_unused_images(LEAVING)

    def present(reference: str) -> bool:
        return _docker("image", "inspect", reference, check=False).returncode == 0

    assert [present(each) for each in (left, restored, foreign)] == [False, True, True]

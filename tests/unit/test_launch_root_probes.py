"""Root probes before a member's CLI starts are not repeated once settled."""

from __future__ import annotations

import io
import tarfile
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_inspect import container_inspection
from cloud_agent_host.container.sandbox import (
    RUNTIME_VERSION_LABEL_PREFIX,
    ContainerBackend,
    SandboxError,
)
from cloud_agent_host.member_setup import mcp_helpers, runtime_install
from cloud_agent_host.member_setup.install_locks import install_lock
from cloud_agent_host.runtimes.http_bridge.kilo_mcp import KILO_MCP_PATCH_SHA256, KILO_MCP_VERSION
from cloud_agent_host.sandbox_mcp import GATEWAY
from cloud_agent_shared.shared_protocol import FORK_HELPER

REPO_ROOT = Path(__file__).resolve().parents[2]

_MARKER = f"/opt/runtimes/claude-code/2.1.300/{runtime_install.MARKER}"
_KILO_MARKER = f"/opt/runtimes/kilo/{KILO_MCP_VERSION}/mcp-isolation-patch.sha256"


def _spec() -> ChatSandboxSpec:
    return ChatSandboxSpec(
        thread_id="athr_01",
        sandbox_id="asbx_01",
        generation=3,
        runtime_id="claude-code",
        runtime_version="2.1.300",
        sandbox_image_digest="sha256:image-pinned",
    )


def _running(container_id: str) -> Any:
    """A container of an image that holds claude-code 2.1.220."""
    label = f"{RUNTIME_VERSION_LABEL_PREFIX}claude-code.version"
    return container_inspection(
        {
            "Id": container_id,
            "Name": "/chat",
            "State": {"Status": "running", "Running": True},
            "Config": {"Labels": {label: "2.1.220", f"{label}s": "2.1.220"}},
        }
    )


def _manager(monkeypatch, answers: list[int] | None = None):
    """A manager whose execs answer ``answers`` in order, then succeed."""
    manager = ChatSandboxManager(ContainerBackend(image="image", sandbox_namespace="ns"))
    execs: list[tuple[list[str], int | None]] = []
    pending = list(answers or [])

    def exec_capture(_spec, argv, **kwargs):
        execs.append((argv, kwargs.get("user_uid")))
        code = pending.pop(0) if pending else 0
        return SimpleNamespace(returncode=code, stdout=b"", stderr=b"")

    monkeypatch.setattr(manager, "exec_capture", exec_capture)
    return manager, execs


def test_a_downloaded_version_found_in_a_proven_container_is_not_probed_again(monkeypatch):
    """Probed once, as root; another version has a marker of its own."""
    manager, execs = _manager(monkeypatch)
    spec = _spec()
    manager.exact.proven.record(spec, _running("container-one"))

    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300")
    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300")
    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.301")
    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.301")

    (probe, uid), (other, _uid) = execs
    assert uid == 0
    assert probe[-2:] == [_MARKER, "2.1.300"]
    assert other[-1] == "2.1.301"


def test_an_unproven_or_replaced_container_is_probed_again(monkeypatch):
    manager, execs = _manager(monkeypatch)
    spec = _spec()
    monkeypatch.setattr(manager.exact, "require", lambda _spec: _running("container-one"))

    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300")
    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300")
    assert len(execs) == 2, "without a proven container there is nothing to remember it by"

    manager.exact.proven.record(spec, _running("container-one"))
    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300")
    manager.exact.proven.forget(spec)
    manager.exact.proven.record(spec, _running("container-two"))
    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300")
    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300")

    assert len(execs) == 4


def test_a_version_the_image_holds_is_neither_probed_nor_remembered(monkeypatch):
    manager, execs = _manager(monkeypatch)
    spec = _spec()
    proven = manager.exact.proven.record(spec, _running("container-one"))

    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.220")

    assert execs == []
    assert manager.exact.proven._helpers == set()
    assert not manager.exact.proven.holds_helper(proven, "/opt/runtimes/claude-code/2.1.220")


@pytest.mark.parametrize(
    ("proven", "version", "inspects"),
    [
        # A turn's start proves its container first, so this is every follow-up of a chat.
        (True, "2.1.220", 0),
        (True, "2.1.300", 0),
        (False, "2.1.220", 1),
        (False, "2.1.300", 1),
    ],
)
def test_the_container_is_looked_up_at_most_once(monkeypatch, proven, version, inspects):
    manager, _execs = _manager(monkeypatch)
    spec = _spec()
    if proven:
        manager.exact.proven.record(spec, _running("container-one"))
    looked_up: list[ChatSandboxSpec] = []

    def require(asked):
        looked_up.append(asked)
        return _running("container-one")

    monkeypatch.setattr(manager.exact, "require", require)

    manager.ensure_downloaded_runtime(spec, "claude-code", version)

    assert len(looked_up) == inspects


def test_only_a_copy_that_succeeded_is_remembered(monkeypatch):
    """The copy itself is ``test_runtime_downloads``'s; here it fails once, then succeeds."""
    manager, _execs = _manager(monkeypatch)
    spec = _spec()
    manager.exact.proven.record(spec, _running("container-one"))
    copies: list[str] = []

    def copy(_manager, _spec, runtime_id, version, _marker):
        copies.append(version)
        if len(copies) == 1:
            raise SandboxError(f"could not activate {runtime_id} {version} in this chat")

    monkeypatch.setattr(runtime_install, "_install", copy)

    with pytest.raises(SandboxError, match="could not activate"):
        manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300")
    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300")
    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300")

    assert copies == ["2.1.300", "2.1.300"]


def test_a_known_copy_does_not_wait_behind_an_install_into_its_container(monkeypatch):
    """Runtime and MCP installs hold the container's install lock for minutes."""
    manager, execs = _manager(monkeypatch)
    spec = _spec()
    proven = manager.exact.proven.record(spec, _running("container-one"))
    monkeypatch.setattr(manager.exact, "require", lambda _spec: proven)
    manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300")
    manager.ensure_kilo_mcp_runtime(spec, KILO_MCP_VERSION)
    manager.ensure_mcp_helpers(spec, "kilo")
    settled = len(execs)

    with install_lock(spec.container_name):
        launch = threading.Thread(
            target=lambda: (
                manager.ensure_downloaded_runtime(spec, "claude-code", "2.1.300"),
                manager.ensure_kilo_mcp_runtime(spec, KILO_MCP_VERSION),
                manager.ensure_mcp_helpers(spec, "kilo"),
                manager.ensure_mcp_helpers(spec, "claude-code"),
            ),
            daemon=True,
        )
        launch.start()
        launch.join(5)
        assert not launch.is_alive(), "a settled answer waited for the install lock"
    assert len(execs) == settled


def test_kilos_patch_marker_is_probed_once_per_proven_container(monkeypatch):
    manager, execs = _manager(monkeypatch)
    spec = _spec()
    manager.exact.proven.record(spec, _running("container-one"))

    manager.ensure_kilo_mcp_runtime(spec, KILO_MCP_VERSION)
    manager.ensure_kilo_mcp_runtime(spec, KILO_MCP_VERSION)

    ((probe, uid),) = execs
    assert uid == 0
    assert probe[-2:] == [_KILO_MARKER, KILO_MCP_PATCH_SHA256]


def test_an_unreviewed_kilo_version_is_refused_every_time(monkeypatch):
    manager, execs = _manager(monkeypatch)
    spec = _spec()
    manager.exact.proven.record(spec, _running("container-one"))

    for _ in range(2):
        with pytest.raises(SandboxError, match="no reviewed MCP isolation build"):
            manager.ensure_kilo_mcp_runtime(spec, f"{KILO_MCP_VERSION}.1")
    assert execs == []


def test_a_runtime_without_adapters_takes_neither_the_lock_nor_an_inspect(monkeypatch):
    manager, execs = _manager(monkeypatch)
    spec = _spec()
    monkeypatch.setattr(manager.exact, "require", lambda _spec: pytest.fail("nothing to install"))

    with install_lock(spec.container_name):
        manager.ensure_mcp_helpers(spec, "claude-code")
        manager.ensure_mcp_helpers(spec, "codex")

    assert execs == []


def test_an_adapter_is_remembered_with_its_content(monkeypatch):
    """A host that ships other content installs it, and forgets what was there before."""
    manager, execs = _manager(monkeypatch, answers=[0, 1, 0, 1, 0])
    spec = _spec()
    proven = manager.exact.proven.record(spec, _running("container-one"))
    monkeypatch.setattr(manager.exact, "require", lambda _spec: proven)
    copies: list[list[str]] = []
    monkeypatch.setattr(
        manager.exact,
        "run_bytes",
        lambda argv, **_kwargs: copies.append(argv) or SimpleNamespace(returncode=0, stderr=b""),
    )
    shipped = [b"first"]

    def helpers(_runtime):
        return [mcp_helpers._Helper("/usr/local/bin/kilo-freeinference", 0o555, shipped[0])]

    monkeypatch.setattr(mcp_helpers, "_helpers", helpers)

    manager.ensure_mcp_helpers(spec, "kilo")  # found
    shipped[0] = b"second"
    manager.ensure_mcp_helpers(spec, "kilo")  # differs: copied in, moved over
    manager.ensure_mcp_helpers(spec, "kilo")  # known
    shipped[0] = b"first"
    manager.ensure_mcp_helpers(spec, "kilo")  # replaced since: probed, copied back

    assert len(execs) == 5
    assert len(copies) == 2
    (current,) = mcp_helpers._helpers("kilo")
    assert manager.exact.proven.holds_helper(proven, current.key)
    assert [key for _id, key in manager.exact.proven._helpers] == [current.key]


@pytest.mark.parametrize(
    ("ensure", "name"),
    [("ensure_fork_helper", FORK_HELPER), ("ensure_sandbox_mcp", Path(GATEWAY).name)],
)
def test_a_retained_container_gets_this_hosts_program_whatever_its_image_holds(
    monkeypatch, ensure, name
):
    """The container outlives its image's release; a fork uses only its Agent SDK from there."""
    manager, execs = _manager(monkeypatch, answers=[1, 0])
    spec = _spec()
    proven = manager.exact.proven.record(spec, _running("container-one"))
    monkeypatch.setattr(manager.exact, "require", lambda _spec: proven)
    copied: list[tuple[list[str], tarfile.TarInfo, bytes]] = []

    def copy(argv, *, input_bytes, **_kwargs):
        with tarfile.open(fileobj=io.BytesIO(input_bytes)) as archive:
            (entry,) = archive.getmembers()
            copied.append((argv, entry, archive.extractfile(entry).read()))
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(manager.exact, "run_bytes", copy)

    getattr(manager, ensure)(spec)
    getattr(manager, ensure)(spec)

    ((argv, entry, content),) = copied
    assert argv[-1] == "container-one:/usr/local/bin"
    assert content == (REPO_ROOT / "deploy/sandbox" / name).read_bytes()
    assert (entry.uid, entry.gid, entry.mode) == (0, 0, 0o555)
    (probe, _uid), (activate, uid) = execs
    assert probe[-3] == f"/usr/local/bin/{name}"
    assert activate[-3].startswith("/usr/local/bin/.install-")
    assert (activate[-2], uid) == (f"/usr/local/bin/{name}", 0)


def test_the_runner_image_holds_every_helper_it_installs():
    copied = (REPO_ROOT / "deploy/host/Dockerfile.agent-runner").read_text()
    names = {
        FORK_HELPER,
        Path(GATEWAY).name,
        *(name for names in mcp_helpers._HELPERS.values() for name in names),
    }
    assert [name for name in sorted(names) if f"deploy/sandbox/{name}" not in copied] == []


def test_a_failed_adapter_install_is_not_remembered(monkeypatch):
    manager, execs = _manager(monkeypatch, answers=[1, 1, 0])
    spec = _spec()
    proven = manager.exact.proven.record(spec, _running("container-one"))
    monkeypatch.setattr(manager.exact, "require", lambda _spec: proven)
    monkeypatch.setattr(
        manager.exact,
        "run_bytes",
        lambda argv, **_kwargs: SimpleNamespace(returncode=0, stderr=b""),
    )
    monkeypatch.setattr(
        mcp_helpers,
        "_helpers",
        lambda _runtime: [mcp_helpers._Helper("/usr/local/bin/kilo-freeinference", 0o555, b"x")],
    )

    with pytest.raises(SandboxError, match="could not activate the kilo MCP adapter"):
        manager.ensure_mcp_helpers(spec, "kilo")
    manager.ensure_mcp_helpers(spec, "kilo")
    manager.ensure_mcp_helpers(spec, "kilo")

    assert len(execs) == 3, "probe, failed move; then found and remembered"

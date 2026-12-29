"""A chat made before an agent's pin moved goes on with the CLI in its own container.

The container is what ``install-runtimes.sh`` and ``Dockerfile.agent-sandbox`` leave: the version's
folder without a download's marker, and the image's labels. The host has moved to an image that
holds only the new version, and never downloaded the old one.
"""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_inspect import container_inspection
from cloud_agent_host.container.chat_sandbox_models import RuntimeNotDownloaded
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import (
    RUNTIME_VERSION_LABEL_PREFIX,
    ContainerBackend,
    SandboxError,
)
from cloud_agent_host.launch.facet import PrepareContext
from cloud_agent_host.launch.runtime import RuntimeFacet
from cloud_agent_host.runtimes import member_launch
from cloud_agent_host.runtimes.http_bridge import kilo_mcp
from cloud_agent_host.turn.shared_live_attempt import runtime_version_unavailable
from cloud_agent_shared.runtime_catalog import downloadable_runtimes
from cloud_agent_shared.shared_protocol import SHARED_SANDBOX_RUNTIME_PINS

if TYPE_CHECKING:
    from pathlib import Path

_NEW = "99.0.0"
_PINS = dict(SHARED_SANDBOX_RUNTIME_PINS)


def _labels(
    menu: dict[str, str], names: tuple[str, ...] = ("version", "versions")
) -> dict[str, str]:
    """The labels ``Dockerfile.agent-sandbox`` gives an image that holds these versions."""
    return {
        f"{RUNTIME_VERSION_LABEL_PREFIX}{runtime}.{name}": version
        for runtime, version in menu.items()
        for name in names
    }


class _Host:
    """A host whose image has ``runtime`` at :data:`_NEW`, and a chat that has it at its old pin."""

    def __init__(self, tmp_path: Path, monkeypatch, runtime: str) -> None:
        self._monkeypatch = monkeypatch
        self.runtime = runtime
        self.old = _PINS[runtime]
        self.guest = tmp_path / "guest"
        self.prefix = self.guest / f"opt/runtimes/{runtime}/{self.old}"
        self.prefix.mkdir(parents=True)
        if runtime == "kilo":
            self.patch_marker = self.prefix / "mcp-isolation-patch.sha256"
            self.patch_marker.write_text(kilo_mcp.KILO_MCP_BUILDS[self.old] + "\n")
            self.patch_marker.chmod(0o644)
            # What a reviewed bump of Kilo changes.
            builds = {**kilo_mcp.KILO_MCP_BUILDS, _NEW: "f" * 64}
            monkeypatch.setattr(kilo_mcp, "KILO_MCP_BUILDS", builds)
            monkeypatch.setattr(kilo_mcp, "KILO_MCP_VERSION", _NEW)
        self.backend = ContainerBackend(
            image="sandbox:today",
            sandbox_namespace="ns",
            docker_binary=self._docker(tmp_path, {**_PINS, runtime: _NEW}),
        )
        self.manager = ChatSandboxManager(self.backend)
        self.spec = ChatSandboxSpec(
            thread_id="athr_01",
            sandbox_id="asbx_01",
            generation=1,
            runtime_id=runtime,
            runtime_version=self.old,
            sandbox_image_digest="sha256:" + "a" * 64,
        )
        self.has_container_of(_labels(_PINS))
        # The guest's files belong to the test's user, and to root in a chat.
        self.guest_bin = tmp_path / "bin"
        self.guest_bin.mkdir()
        stat = self.guest_bin / "stat"
        stat.write_text('#!/bin/sh\necho "0:$(PATH=/usr/bin:/bin stat -c %a "$3")"\n')
        stat.chmod(0o755)
        monkeypatch.setattr(self.manager, "exec_capture", self._in_the_guest)
        monkeypatch.setattr(self.manager.commands, "exec_capture", self._in_the_guest)
        monkeypatch.setattr(member_launch, "install_mcp_helpers_once", lambda *_args: None)

    @staticmethod
    def _docker(tmp_path: Path, menu: dict[str, str]) -> str:
        image = {
            "Id": "sha256:" + "b" * 64,
            "RepoDigests": [],
            "Config": {"Labels": _labels(menu)},
        }
        (tmp_path / "image.json").write_text(json.dumps(image))
        stub = tmp_path / "docker"
        stub.write_text(
            f'#!/bin/sh\ncase "$1 $2" in "image inspect") cat {tmp_path}/image.json;; esac\n'
        )
        stub.chmod(0o755)
        return str(stub)

    def has_container_of(self, labels: dict[str, str]) -> None:
        container = container_inspection(
            {
                "Id": "c1",
                "Name": "/chat",
                "State": {"Status": "running", "Running": True},
                "Config": {"Labels": labels},
            }
        )
        self.manager.exact.proven.record(self.spec, container)
        self._monkeypatch.setattr(self.manager.exact, "require", lambda _spec: container)

    def _in_the_guest(self, _spec, argv, **_kwargs):
        return subprocess.run(
            [arg.replace("/opt/", f"{self.guest}/opt/") for arg in argv],
            capture_output=True,
            env={"PATH": f"{self.guest_bin}:/usr/bin:/bin"},
            check=False,
        )

    def start_the_cli(self) -> None:
        """What the host checks and installs before the member's CLI starts."""
        job = SimpleNamespace(runtime=self.runtime, runtime_version=self.old)
        assert (
            runtime_version_unavailable(job, RetainedChatBackend(self.manager, self.spec)) is None
        )
        RuntimeFacet(
            runtime_id=self.runtime,
            runtime_version=self.old,
            mcp_server_ids=(),
            mcp_base_url="",
        ).prepare(PrepareContext(commands=self.manager.commands, spec=self.spec, slot_id=0))


@pytest.mark.parametrize("runtime", sorted(_PINS))
def test_an_old_chat_still_starts_its_cli_after_the_pin_moved(tmp_path, monkeypatch, runtime):
    host = _Host(tmp_path, monkeypatch, runtime)
    assert host.backend.image_menu()[runtime] == [_NEW]

    host.start_the_cli()


@pytest.mark.parametrize("runtime", sorted(_PINS))
def test_a_container_with_only_the_default_version_label_starts_its_cli(
    tmp_path, monkeypatch, runtime
):
    host = _Host(tmp_path, monkeypatch, runtime)
    host.has_container_of(_labels(_PINS, names=("version",)))

    host.start_the_cli()


@pytest.mark.parametrize("runtime", sorted(set(_PINS) & set(downloadable_runtimes())))
def test_a_folder_no_label_and_no_marker_vouches_for_is_not_run(tmp_path, monkeypatch, runtime):
    """A copy that was interrupted leaves such a folder."""
    host = _Host(tmp_path, monkeypatch, runtime)
    host.has_container_of(_labels({**_PINS, runtime: "1.0.0"}))

    with pytest.raises(RuntimeNotDownloaded):
        host.start_the_cli()


def test_an_old_kilo_without_its_reviewed_patch_is_not_run(tmp_path, monkeypatch):
    """Today's image holds only the new version, so there is nothing to repair it from."""
    host = _Host(tmp_path, monkeypatch, "kilo")
    host.patch_marker.write_text("0" * 64 + "\n")

    with pytest.raises(SandboxError, match="lacks its reviewed MCP isolation patch"):
        host.start_the_cli()

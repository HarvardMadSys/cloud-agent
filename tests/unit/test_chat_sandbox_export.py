"""What ends the export of a stopped container: its size, the disk, a changed identity."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from tests.unit.test_chat_sandbox import _inspect_payload, _spec

from cloud_agent_host.container import chat_sandbox as chat_sandbox_mod
from cloud_agent_host.container.chat_sandbox import CHAT_NAMESPACE_LABEL, ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError


def test_archive_export_rejects_oversize_and_changed_identity_after_export(monkeypatch, tmp_path):
    spec = _spec()
    manager = ChatSandboxManager(ContainerBackend(image="image", sandbox_namespace="deployment-a"))
    labels = {**spec.docker_labels(), CHAT_NAMESPACE_LABEL: "deployment-a"}
    inspections = 0

    def run(argv, *, timeout):
        nonlocal inspections
        inspections += 1
        payload = json.loads(_inspect_payload(spec, status="exited", labels=labels))
        if inspections > 2:
            payload[0]["Id"] = "replacement"
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")

    class ExportProcess:
        returncode = 0

        def __init__(self, argv, *, stdout, stderr):
            stdout.write(b"export data")

        def poll(self):
            return 0

    monkeypatch.setattr(manager.exact, "run", run)
    monkeypatch.setattr(chat_sandbox_mod.subprocess, "Popen", ExportProcess)
    with (
        (tmp_path / "rootfs.tar").open("wb") as output,
        pytest.raises(SandboxError, match="size limit"),
    ):
        manager.export_stopped_archive(
            spec,
            container_id="sha256:container-one",
            output=output,
            max_bytes=1,
            check=lambda _missing: None,
        )
    inspections = 0
    with (
        (tmp_path / "rootfs.tar").open("wb") as output,
        pytest.raises(SandboxError, match="durable sandbox record"),
    ):
        manager.export_stopped_archive(
            spec,
            container_id="sha256:container-one",
            output=output,
            max_bytes=1024,
            check=lambda _missing: None,
        )


def _sized_export(monkeypatch, sizes):
    """A manager whose Docker answers ``sizes`` for the stopped container, and its exports.

    Without ``sizes`` Docker goes on measuring the container until it is killed.
    """
    spec = _spec()
    manager = ChatSandboxManager(ContainerBackend(image="image", sandbox_namespace="deployment-a"))
    labels = {**spec.docker_labels(), CHAT_NAMESPACE_LABEL: "deployment-a"}
    exports = []

    def run(argv, *, timeout):
        return SimpleNamespace(
            returncode=0, stdout=_inspect_payload(spec, status="exited", labels=labels), stderr=""
        )

    class DockerProcess:
        """An export writes 10 bytes and goes on until it is killed."""

        returncode = None

        def __init__(self, argv, *, stdout, stderr):
            assert argv[-1] == "sha256:container-one"
            if "--size" in argv and sizes is not None:
                stdout.write(sizes.encode())
                self.returncode = 0
                return
            stdout.write(b"0123456789")
            stdout.flush()
            exports.append(self)

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -9

        def wait(self, timeout):
            return self.returncode

    monkeypatch.setattr(manager.exact, "run", run)
    monkeypatch.setattr(chat_sandbox_mod.subprocess, "Popen", DockerProcess)

    def export(output, *, max_bytes, check):
        return manager.export_stopped_archive(
            spec,
            container_id="sha256:container-one",
            output=output,
            max_bytes=max_bytes,
            check=check,
        )

    return export, exports


def test_a_container_over_the_archive_limit_is_not_exported(monkeypatch, tmp_path):
    """Its image's files do not count: the container may have replaced them."""
    export, exports = _sized_export(monkeypatch, "101 5000\n")
    checked = []
    with (
        (tmp_path / "rootfs.tar").open("wb") as output,
        pytest.raises(ArchiveExportTooLarge, match="size limit"),
    ):
        export(output, max_bytes=100, check=checked.append)
    assert (exports, checked) == ([], [])


@pytest.mark.parametrize(
    ("sizes", "missing"), [("20 50\n", [50, 40]), ("<nil> <nil>\n", [0, 0]), ("", [0, 0])]
)
def test_an_export_is_checked_for_what_it_has_yet_to_write_and_can_be_stopped(
    monkeypatch, tmp_path, sizes, missing
):
    export, exports = _sized_export(monkeypatch, sizes)
    checked = []

    def check(size):
        checked.append(size)
        if len(checked) == 2:
            raise SandboxError("no more room")

    with (
        (tmp_path / "rootfs.tar").open("wb") as output,
        pytest.raises(SandboxError, match="no more room"),
    ):
        export(output, max_bytes=100, check=check)
    assert checked == missing
    assert [process.returncode for process in exports] == [-9]


def test_the_measuring_of_a_container_can_be_stopped(monkeypatch, tmp_path):
    """Docker walks all its files, which takes minutes for a large one."""
    export, processes = _sized_export(monkeypatch, None)
    monkeypatch.setattr(chat_sandbox_mod, "_ARCHIVE_SIZE_TIMEOUT_S", 1.0)
    measuring = []

    def check(_missing):
        measuring.append(processes[0].returncode is None)
        raise SandboxError("the manager ends")

    with (
        (tmp_path / "rootfs.tar").open("wb") as output,
        pytest.raises(SandboxError, match="the manager ends"),
    ):
        export(output, max_bytes=100, check=check)
    assert measuring == [True]
    assert [process.returncode for process in processes] == [-9]


def test_an_export_that_takes_too_long_is_refused_for_good(monkeypatch, tmp_path):
    """Another attempt would take as long, so the control plane must not make eight of them."""
    export, exports = _sized_export(monkeypatch, "20 50\n")
    monkeypatch.setattr(chat_sandbox_mod, "_ARCHIVE_EXPORT_TIMEOUT_S", 0.0)
    with (
        (tmp_path / "rootfs.tar").open("wb") as output,
        pytest.raises(ArchiveExportTooLarge, match="too long"),
    ):
        export(output, max_bytes=100, check=lambda _missing: None)
    assert [process.returncode for process in exports] == [-9]

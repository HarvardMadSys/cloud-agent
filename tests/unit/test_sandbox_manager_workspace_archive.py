"""The sandbox manager's whole-workspace download.

``GET /workspaces/{id}/archive`` copies ``/workspace`` out through Docker's
archive boundary, excludes Git metadata, and answers only once the archive is complete,
so a workspace over the host's download limit is refused instead of arriving
truncated. The open workspace operation brackets the copy either way.
"""

from __future__ import annotations

import gzip
import io
import tarfile
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.sandbox_manager_stand_ins import SharedSupervisor, manager_app

from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.workspace_download import write_workspace_download

_HEADERS = {"X-Agent-Workspace-Token": "sandbox-manager-secret"}


def _workspace_tar() -> bytes:
    """What ``docker cp <container>:/workspace -`` would write: the directory, named."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        directory = tarfile.TarInfo("workspace")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)
        git_directory = tarfile.TarInfo("workspace/.git")
        git_directory.type = tarfile.DIRTYPE
        archive.addfile(git_directory)
        files = {
            "workspace/.git/config": b"[core]\n",
            "workspace/.git/objects/example": b"git object",
            "workspace/vendor/submodule/.git": b"gitdir: ../../.git/modules/vendor\n",
            "workspace/hello.py": b"print('hello')\n",
            "workspace/.gitignore": b"node_modules/\n",
            "workspace/.github/workflows/ci.yml": b"name: CI\n",
            "workspace/.gitkeep": b"",
            "workspace/node_modules/dependency.js": b"export default 1;\n",
            "workspace/结果/图表.bin": b"\x00\xff\x80",
        }
        for name, content in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            entry.mode = 0o755 if name.endswith("hello.py") else 0o644
            archive.addfile(entry, io.BytesIO(content))
        for name, kind, target in [
            ("workspace/hello-link.py", tarfile.SYMTYPE, "hello.py"),
            ("workspace/hello-copy.py", tarfile.LNKTYPE, "workspace/hello.py"),
            ("workspace/git-config-copy", tarfile.LNKTYPE, "workspace/.git/config"),
        ]:
            entry = tarfile.TarInfo(name)
            entry.type = kind
            entry.linkname = target
            archive.addfile(entry)
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_the_workspace_is_sent_as_one_gzipped_tar():
    supervisor = SharedSupervisor()
    exported: list[dict[str, Any]] = []

    def export_archive(spec, path, destination, *, max_bytes):
        exported.append({"spec": spec, "path": path, "max_bytes": max_bytes})
        destination.write(_workspace_tar())
        return 0

    supervisor.workspace_backend.manager.export_archive = export_archive
    async with AsyncClient(
        transport=ASGITransport(app=manager_app(supervisor)), base_url="http://sandbox_manager"
    ) as client:
        response = await client.get("/workspaces/athr_source/archive", headers=_HEADERS)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/gzip"
    assert response.headers["content-length"] == str(len(response.content))
    assert response.headers["cache-control"] == "no-store"
    # Compressed at the fastest level: the owner waits for the whole archive,
    # and the limit is on the export. RFC 1952 XFL, byte 8: 4 marks level 1,
    # and 0 every level from 2 to 8.
    assert response.content[8] == 4
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(response.content))) as archive:
        hello = archive.extractfile("workspace/hello.py")
        assert hello is not None
        assert hello.read() == b"print('hello')\n"
        assert archive.getnames() == [
            "workspace",
            "workspace/hello.py",
            "workspace/.gitignore",
            "workspace/.github/workflows/ci.yml",
            "workspace/.gitkeep",
            "workspace/node_modules/dependency.js",
            "workspace/结果/图表.bin",
            "workspace/hello-link.py",
            "workspace/hello-copy.py",
        ]
        assert archive.getmember("workspace/hello.py").mode == 0o755
        binary = archive.extractfile("workspace/结果/图表.bin")
        assert binary is not None
        assert binary.read() == b"\x00\xff\x80"
        link = archive.getmember("workspace/hello-link.py")
        assert link.issym()
        assert link.linkname == "hello.py"
        copy = archive.getmember("workspace/hello-copy.py")
        assert copy.islnk()
        assert copy.linkname == "workspace/hello.py"
    assert exported == [
        {
            "spec": supervisor.workspace_backend.spec,
            "path": "/workspace",
            # The built-in limit, in bytes, before compression.
            "max_bytes": 1024 * 1024 * 1024,
        }
    ]
    assert ("operation_opened", "athr_source") in supervisor.calls
    assert ("operation_closed", "athr_source", "operation-token") in supervisor.calls


def test_the_download_keeps_no_entry_it_has_copied(monkeypatch: pytest.MonkeyPatch):
    """Entries are copied one after another, and none is looked up again."""
    archives: list[Any] = []
    open_archive = tarfile.open

    def recorded(*args: Any, **kwargs: Any) -> tarfile.TarFile:
        archives.append(open_archive(*args, **kwargs))
        return archives[-1]

    source = io.BytesIO(_workspace_tar())
    monkeypatch.setattr(tarfile, "open", recorded)
    write_workspace_download(source, io.BytesIO())

    original, download = archives
    assert original.members == []
    assert len(download.members) <= 1


@pytest.mark.asyncio
async def test_a_workspace_over_the_download_limit_is_refused_whole():
    supervisor = SharedSupervisor()
    limits: list[int] = []

    def export_archive(_spec, _path, destination, *, max_bytes):
        limits.append(max_bytes)
        destination.write(b"partial")
        raise ArchiveExportTooLarge("chat sandbox archive for '/workspace' exceeds its byte limit")

    supervisor.workspace_backend.manager.export_archive = export_archive
    async with AsyncClient(
        transport=ASGITransport(app=manager_app(supervisor)), base_url="http://sandbox_manager"
    ) as client:
        configured = await client.post(
            "/host-settings", headers=_HEADERS, json={"settings": {"workspace_download_max_mib": 3}}
        )
        refused = await client.get("/workspaces/athr_source/archive", headers=_HEADERS)

    assert configured.status_code == 200
    assert refused.status_code == 413
    assert (
        refused.json()["detail"]
        == "The workspace, including its Git data, is larger than this server's 3 MiB download limit."
    )
    assert limits == [3 * 1024 * 1024]
    assert ("operation_closed", "athr_source", "operation-token") in supervisor.calls


@pytest.mark.asyncio
async def test_the_download_needs_the_sandbox_manager_credential():
    supervisor = SharedSupervisor()
    async with AsyncClient(
        transport=ASGITransport(app=manager_app(supervisor)), base_url="http://sandbox_manager"
    ) as client:
        refused = await client.get("/workspaces/athr_source/archive")

    assert refused.status_code in {401, 403}
    assert ("operation_opened", "athr_source") not in supervisor.calls

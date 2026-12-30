"""Archives of new workspaces that an earlier release packed and did not upload are removed."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.sandbox_manager_stand_ins import ArchiveController, SharedSupervisor

from cloud_agent_host import sandbox_manager
from cloud_agent_host.archive import old_initial_uploads
from cloud_agent_host.archive.old_initial_uploads import (
    INITIAL_UPLOAD_DIRNAME,
    remove_old_initial_uploads,
)
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.supervisor.group_archive_policy import ControllerArchivePolicy

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi import FastAPI

_NAMESPACE = "host-pool-east"
_OWN = hashlib.sha256(_NAMESPACE.encode()).hexdigest()


def _packed(state_dir: Path, name: str = _OWN) -> Path:
    entry = state_dir / INITIAL_UPLOAD_DIRNAME / name / ("a" * 64)
    entry.mkdir(parents=True)
    for file in ("bundle.tar.gz", "marker.json", "committed"):
        (entry / file).write_text(file)
    return entry.parent


def _files(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_only_the_packed_initial_archives_go(tmp_path: Path) -> None:
    """A deletion's archive, a checkpoint that is owed, and another deployment's stay."""
    kept = {
        f"{'d' * 64}/prepare.json": b"prepare",
        f"{'d' * 64}/container-rootfs.tar": b"the archive of a deletion",
        "deletion/container-rootfs.tar": b"another",
        "checkpoints/asbx_one.json": b"receipt",
        "checkpoints/asbx_two.owed.json": b"owed",
        "checkpoint-spool/part": b"part",
        f"{INITIAL_UPLOAD_DIRNAME}/{'e' * 64}/{'a' * 64}/bundle.tar.gz": b"another deployment's",
    }
    for name, content in kept.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(content)
    own = _packed(tmp_path)

    remove_old_initial_uploads(tmp_path, namespace=_NAMESPACE)

    assert not own.exists()
    assert _files(tmp_path) == kept


def test_the_last_one_takes_the_directory_along(tmp_path: Path) -> None:
    """Any file left in the state directory keeps a server from being released."""
    _packed(tmp_path)

    remove_old_initial_uploads(tmp_path, namespace=_NAMESPACE)
    assert list(tmp_path.iterdir()) == []

    remove_old_initial_uploads(tmp_path, namespace=_NAMESPACE)
    remove_old_initial_uploads(tmp_path / "absent", namespace=_NAMESPACE)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("link", ["the-directory", "its-parent", "inside"])
def test_no_symbolic_link_is_followed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, link: str
) -> None:
    state, elsewhere = tmp_path / "state", tmp_path / "elsewhere"
    state.mkdir()
    own = _packed(elsewhere)
    if link == "its-parent":
        (state / INITIAL_UPLOAD_DIRNAME).symlink_to(elsewhere / INITIAL_UPLOAD_DIRNAME)
    elif link == "the-directory":
        (state / INITIAL_UPLOAD_DIRNAME).mkdir()
        (state / INITIAL_UPLOAD_DIRNAME / _OWN).symlink_to(own)
    else:
        (_packed(state) / "link").symlink_to(own)
    before = _files(elsewhere)

    remove_old_initial_uploads(state, namespace=_NAMESPACE)

    assert _files(elsewhere) == before
    events = [getattr(record, "event", None) for record in caplog.records]
    assert ("sandbox_initial_archives_not_removed" in events) is (link != "inside")
    assert (state / INITIAL_UPLOAD_DIRNAME).exists() is (link != "inside")


def _app(monkeypatch: pytest.MonkeyPatch) -> tuple[FastAPI, ArchiveController]:
    """A sandbox manager on a container backend, whose Docker is not asked anything."""
    monkeypatch.setattr(sandbox_manager, "preflight", lambda _backend: None)
    archive = ArchiveController([])
    app = sandbox_manager.create_app(
        backend=ContainerBackend(image="img", sandbox_namespace=_NAMESPACE),
        token="secret",
        shared_session_supervisor=SharedSupervisor(  # type: ignore[arg-type]
            archive_policy=ControllerArchivePolicy(archive)  # type: ignore[arg-type]
        ),
        sandbox_archive_controller=archive,  # type: ignore[arg-type]
    )
    return app, archive


@pytest.mark.asyncio
async def test_a_directory_that_cannot_be_removed_does_not_keep_the_manager_from_starting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("AGENT_SANDBOX_ARCHIVE_STATE_DIR", str(tmp_path))
    own = _packed(tmp_path)
    app, archive = _app(monkeypatch)

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("not permitted")

    with monkeypatch.context() as broken:
        broken.setattr(old_initial_uploads.shutil, "rmtree", refuse)
        async with app.router.lifespan_context(app):
            assert "archive.start" in archive.events
    assert own.exists()
    [record] = [
        each
        for each in caplog.records
        if getattr(each, "event", None) == "sandbox_initial_archives_not_removed"
    ]
    assert record.__dict__["error_type"] == "PermissionError"

    # The next start takes it.
    app, _archive = _app(monkeypatch)
    async with app.router.lifespan_context(app):
        assert not own.exists()

"""Real filesystem/process tests for the shared Kata installation fence."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from deploy.host import kata_runtime_epoch as epoch

HELPER = Path(epoch.__file__)


def _directory(root: Path) -> Path:
    descriptor = epoch.open_directory(root, create=True)
    assert descriptor is not None
    os.close(descriptor)
    return root.joinpath(*epoch.STATE_PARTS)


def _command(root: Path, action: str, *command: str) -> list[str]:
    return [sys.executable, str(HELPER), action, "--root", str(root), *command]


def _run(root: Path, action: str, *command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        _command(root, action, *command), check=False, capture_output=True, text=True, timeout=10
    )


def _install(root: Path) -> subprocess.CompletedProcess[str]:
    """Run ``install`` around a stand-in for the shell installer.

    Like the real installer, it marks the update on the inherited flock
    descriptor before its first write, and it leaves ``ran`` behind to show
    that it ran at all.
    """
    body = (
        "import pathlib, subprocess, sys; "
        "subprocess.run([sys.executable, sys.argv[1], 'begin', '--root', sys.argv[2]], "
        "check=True, close_fds=False); "
        "(pathlib.Path(sys.argv[2]) / 'ran').touch()"
    )
    return _run(root, "install", "--", sys.executable, "-c", body, str(HELPER), str(root))


def test_install_publishes_a_ready_generation_only_its_owner_can_change(tmp_path):
    directory = _directory(tmp_path)
    assert _install(tmp_path).returncode == 0
    marker = directory / "epoch.json"
    value = json.loads(marker.read_bytes())
    assert value == {
        "version": 1,
        "state": "ready",
        "generation": str(uuid.UUID(value["generation"])),
    }
    assert marker.stat().st_uid == os.geteuid()
    assert marker.stat().st_mode & 0o022 == 0


@pytest.mark.parametrize("target", ["directory", "ancestor", "marker", "lock"])
def test_epoch_refuses_symlinks_without_touching_the_target(tmp_path, target):
    directory = _directory(tmp_path)
    victim = tmp_path / "victim"
    if target in {"directory", "ancestor"}:
        victim.mkdir()
        redirected = directory if target == "directory" else directory.parent
        if target == "ancestor":
            directory.rmdir()
        redirected.rmdir()
        redirected.symlink_to(victim, target_is_directory=True)
    else:
        victim.write_text("untouched")
        name = "epoch.json" if target == "marker" else epoch.LOCK_NAME
        (directory / name).symlink_to(victim)
    result = _install(tmp_path)
    assert result.returncode != 0
    assert not (tmp_path / "ran").exists()
    if victim.is_file():
        assert victim.read_text() == "untouched"
    else:
        assert list(victim.iterdir()) == []


@pytest.mark.parametrize("target", ["directory", "ancestor", "marker", "lock"])
def test_epoch_refuses_group_writable_state(tmp_path, target):
    directory = _directory(tmp_path)
    assert _install(tmp_path).returncode == 0
    (tmp_path / "ran").unlink()
    paths = {
        "directory": directory,
        "ancestor": directory.parent,
        "marker": directory / "epoch.json",
        "lock": directory / epoch.LOCK_NAME,
    }
    paths[target].chmod(paths[target].stat().st_mode | 0o020)
    before = (directory / "epoch.json").read_bytes()
    result = _install(tmp_path)
    assert result.returncode != 0
    assert not (tmp_path / "ran").exists()
    assert (directory / "epoch.json").read_bytes() == before


@pytest.mark.parametrize("kind", ["malformed", "unknown_version", "oversized", "fifo"])
def test_install_refuses_an_unusable_marker_before_the_installer_runs(tmp_path, kind):
    directory = _directory(tmp_path)
    marker = directory / "epoch.json"
    value = {"version": 2 if kind == "unknown_version" else 1, "state": "ready"}
    value["generation"] = str(uuid.uuid4())
    if kind == "fifo":
        os.mkfifo(marker)
    else:
        content = "{" if kind == "malformed" else json.dumps(value)
        marker.write_text(content + (" " * 4096 if kind == "oversized" else ""))
        before = marker.read_bytes()
    result = _install(tmp_path)
    assert result.returncode != 0
    assert not (tmp_path / "ran").exists()
    if kind == "fifo":
        assert marker.is_fifo()
    else:
        assert marker.read_bytes() == before


def test_state_owned_by_someone_else_is_refused(tmp_path, monkeypatch):
    _directory(tmp_path)
    monkeypatch.setattr(epoch.os, "geteuid", lambda: os.getuid() + 1)
    with pytest.raises(RuntimeError, match="owner-controlled"):
        epoch.open_directory(tmp_path)


def test_an_artifact_recipe_ships_the_helper_with_its_installer():
    """A deploy from a release artifact runs the installer, which runs this helper."""
    from deploy.release.build_recipe import RECIPE_FILES

    assert "deploy/host/setup_kata_runtime.sh" in RECIPE_FILES
    assert "deploy/host/kata_runtime_epoch.py" in RECIPE_FILES

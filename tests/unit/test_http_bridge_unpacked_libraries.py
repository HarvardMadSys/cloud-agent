"""The libraries that OpenCode and Kilo unpack at every start do not pile up."""

from __future__ import annotations

import os
import subprocess
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from tests.unit.test_http_bridge_turn_errors import BRIDGE

if TYPE_CHECKING:
    from pathlib import Path

_NAMES = BRIDGE["Bridge"].start.__globals__
#: As Kilo 7.4.17 and OpenCode 1.18.9 name them.
_LEFT = (".5bf7fff8d9dfe5eb-00000000.so", ".bcfdcffffcefba6f-00000001.so")


def _write(path: Path, *, age_s: float = 3600) -> Path:
    path.write_bytes(b"library")
    os.utime(path, (time.time() - age_s,) * 2)
    return path


def _start(monkeypatch) -> list[list[str]]:
    """Start a bridge's server, which does not run, and return the commands."""
    started: list[list[str]] = []

    def spawn(argv: list[str], **_options: object) -> SimpleNamespace:
        started.append(argv)
        return SimpleNamespace(stdout=[], stderr=[], poll=lambda: 1, returncode=1)

    monkeypatch.setitem(
        _NAMES, "subprocess", SimpleNamespace(**{**vars(subprocess), "Popen": spawn})
    )
    monkeypatch.setenv("KILO_GATEWAY_MODEL", "model-a")
    with pytest.raises(BRIDGE["BridgeError"], match="exited during startup"):
        BRIDGE["Bridge"]("kilo").start()
    return started


def test_a_start_removes_the_libraries_of_earlier_ones(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    for name in _LEFT:
        _write(tmp_path / name)

    assert _start(monkeypatch)
    assert list(tmp_path.iterdir()) == []


def test_nothing_else_is_removed(monkeypatch, tmp_path) -> None:
    folder, elsewhere = tmp_path / "tmp", tmp_path / "elsewhere"
    folder.mkdir()
    target = _write(elsewhere)
    # Another server of this member may be about to load it.
    _write(folder / ".bcfdcffffcefba6f-00000000.so", age_s=5)
    for name in ("notes.so", "bcfdcffffcefba6f-00000000.so", ".bcfdcffffcefba6f-00000000.so.txt"):
        _write(folder / name)
    (folder / ".5bf7fff8d9dfe5eb-00000000.so").mkdir()
    link = folder / ".5bf7fff8d9dfe5eb-00000001.so"
    link.symlink_to(target)
    os.utime(link, (0, 0), follow_symlinks=False)
    before = sorted(folder.iterdir())
    monkeypatch.setenv("TMPDIR", str(folder))

    assert _start(monkeypatch)
    assert sorted(folder.iterdir()) == before
    assert target.read_bytes() == b"library"


def test_a_file_of_another_user_stays(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    left = _write(tmp_path / _LEFT[0])
    uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)

    BRIDGE["_remove_unpacked_libraries"]()
    assert left.exists()


@pytest.mark.parametrize("folder", [None, "missing", "closed"])
def test_a_failure_to_remove_does_not_stop_the_start(monkeypatch, tmp_path, folder) -> None:
    if folder is None:
        monkeypatch.delenv("TMPDIR", raising=False)
    else:
        monkeypatch.setenv("TMPDIR", str(tmp_path / folder))
    if folder == "closed":
        (tmp_path / folder).mkdir()
        _write(tmp_path / folder / _LEFT[0])
        (tmp_path / folder).chmod(0o500)
    try:
        assert _start(monkeypatch)
    finally:
        if folder == "closed":
            (tmp_path / folder).chmod(0o700)

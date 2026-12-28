"""What copying a tree between containers says when Docker's own command fails."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_host.container.exact_container import ExactContainer
from cloud_agent_host.member_setup.tree_copy import CopyTooSlow, DiskFull, copy_tree
from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from pathlib import Path


def _copy(tmp_path: Path, writes: str, *, timeout_s: float = 20.0) -> None:
    """Copy with a Docker whose reader prints a line and whose writer runs ``writes``."""
    docker = tmp_path / "docker"
    docker.write_text(f'#!/bin/sh\nif [ "$3" = - ]; then echo files; else {writes}; fi\n')
    docker.chmod(0o755)
    manager: Any = SimpleNamespace(
        backend=SimpleNamespace(docker_binary=str(docker)),
        exact=SimpleNamespace(run_bytes=ExactContainer.run_bytes),
    )
    copy_tree(
        manager,
        source_id="a",
        source="/workspace",
        target_id="b",
        target="/",
        what="/workspace",
        timeout_s=timeout_s,
    )


@pytest.mark.parametrize("said", ["write /x: no space left on device", "disk quota exceeded"])
def test_a_full_disk_is_told_apart(tmp_path: Path, said: str) -> None:
    with pytest.raises(DiskFull):
        _copy(tmp_path, f"cat >/dev/null; echo '{said}' >&2; exit 1")


def test_a_copy_that_takes_too_long_is_told_apart(tmp_path: Path) -> None:
    with pytest.raises(CopyTooSlow):
        _copy(tmp_path, "exec sleep 20", timeout_s=0.3)


def test_any_other_failure_is_a_plain_one(tmp_path: Path) -> None:
    with pytest.raises(SandboxError) as failed:
        _copy(tmp_path, "cat >/dev/null; echo 'no such container' >&2; exit 1")
    assert type(failed.value) is SandboxError
    _copy(tmp_path, "cat >/dev/null")

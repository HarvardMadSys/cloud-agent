"""The sandboxes whose deletion proved that this host holds no container of them.

Nothing else would refuse to create one later. A runner that was frozen until after the deletion can
still ask for the container, and no record in the control plane would own it.

A record names the generation the deletion was asked for. Every claim that began before the deletion
has that one or an older one. A restore has a newer one, so a sandbox whose deletion failed in the
control plane after all can still come back from its checkpoint.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import TYPE_CHECKING

from cloud_agent_host.atomic_file import atomic_replace_bytes
from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    from pathlib import Path

#: Below the archive state directory, beside the deletion receipts. A server's release accounts for
#: these files by name and content (``providers/compute/release_scripts.py``).
DIRECTORY = "deleted-sandboxes"


class DeletedSandboxes:
    """One small file for each such sandbox. They are kept."""

    def __init__(self, state_dir: Path) -> None:
        self._directory = state_dir / DIRECTORY

    def _path(self, sandbox_id: str) -> Path:
        return self._directory / f"{hashlib.sha256(sandbox_id.encode()).hexdigest()}.json"

    def add(self, sandbox_id: str, generation: int) -> None:
        """Record it durably; the caller answers the deletion only afterwards."""
        if not sandbox_id or generation < 1:
            raise ValueError("a deleted sandbox needs its id and generation")
        self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent = os.open(self._directory.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
        record = {
            "sandbox_id": sandbox_id,
            "generation": max(generation, self._recorded(sandbox_id)),
        }
        atomic_replace_bytes(
            self._path(sandbox_id), json.dumps(record).encode(), directory_sync="strict"
        )

    def refuses(self, sandbox_id: str, generation: int) -> bool:
        """Whether this generation of it may not be created. Raises when that cannot be read."""
        return generation <= self._recorded(sandbox_id)

    def _recorded(self, sandbox_id: str) -> int:
        """The newest generation recorded as deleted, or 0."""
        try:
            return int(json.loads(self._path(sandbox_id).read_bytes())["generation"])
        except FileNotFoundError:
            return 0
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SandboxError("the record of deleted sandboxes cannot be read") from exc

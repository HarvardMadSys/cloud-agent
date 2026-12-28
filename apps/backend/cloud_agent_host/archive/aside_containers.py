"""The files of containers that this host's Docker could not take back after a move of the host.

A move sets them aside below containerd's directory, one directory for each container: ``container``
is Docker's own record of it, ``own`` and ``init`` are its files. No Docker command removes them, so
the deletion of their sandbox does it here, and the inventory names them beside the containers.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_GENERATION_LABEL,
    CHAT_SANDBOX_ID_LABEL,
    CHAT_THREAD_LABEL,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterator

logger = get_logger(__name__)

#: Host Compose mounts containerd's ``cloud-agent-kept`` here.
DEFAULT_ASIDE_DIR = Path("/var/lib/hybridinference/aside-containers")


class AsideContainers:
    """The containers set aside on this host."""

    def __init__(self, directory: Path = DEFAULT_ASIDE_DIR) -> None:
        self._directory = directory

    def _entries(self) -> Iterator[tuple[Path, dict[str, Any]]]:
        if not self._directory.is_dir():
            return
        for place in sorted(self._directory.iterdir()):
            try:
                record = json.loads((place / "container" / "config.v2.json").read_text())
                labels = record["Config"]["Labels"]
                row = {
                    "sandbox_id": str(labels[CHAT_SANDBOX_ID_LABEL]),
                    "origin_thread_id": str(labels[CHAT_THREAD_LABEL]),
                    "generation": int(labels[CHAT_GENERATION_LABEL]),
                    "container_id": place.name,
                    "running": False,
                }
            except (OSError, ValueError, KeyError, TypeError):
                # The scan before a server is released finds it all the same.
                logger.warning("aside_container_unreadable: container_id=%s", place.name)
                continue
            yield place, row

    def rows(self) -> list[dict[str, Any]]:
        """Name each container as the inventory names a stopped one."""
        return [row for _place, row in self._entries()]

    def forget(self, sandbox_id: str, *, generation: int) -> None:
        """Delete the files of a deleted sandbox, up to the deleted ``generation``.

        Raises:
            SandboxError: Some of them are still there.
        """
        for place, row in self._entries():
            if row["sandbox_id"] != sandbox_id or row["generation"] > generation:
                continue
            try:
                # Its record goes last, so that a deletion cut short finds the rest by it.
                for part in place.iterdir():
                    if part.is_dir() and part.name != "container":
                        shutil.rmtree(part)
                shutil.rmtree(place)
            except OSError as exc:
                raise SandboxError(
                    "files of the deleted sandbox that a move set aside could not be removed"
                ) from exc

"""Which attachments a container confirmed, kept on the host outside every sandbox mount."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from contextlib import suppress
from pathlib import Path
from typing import Any

from cloud_agent_host.atomic_file import atomic_replace_bytes
from cloud_agent_host.host_credential import credential_path

ENV_UPLOAD_RECEIPT_DIR = "AGENT_UPLOAD_RECEIPT_DIR"


def read_receipt(path: Path, container_id: str) -> dict[str, Any]:
    """What container ``container_id`` confirmed, or nothing for another container or a broken file."""
    try:
        receipt = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return {}
    if not isinstance(receipt, dict) or receipt.get("container_id") != container_id:
        return {}
    files = receipt.get("files")
    if not isinstance(files, dict) or any(
        not isinstance(path, str) or not isinstance(value, int) for path, value in files.items()
    ):
        return {}
    return receipt


def save_receipt(path: Path, receipt: dict[str, Any]) -> None:
    """Write the receipt so that it survives the host's stop."""
    atomic_replace_bytes(path, json.dumps(receipt).encode(), directory_sync="strict")


def receipt_paths(container_name: str) -> tuple[Path, Path]:
    """The receipt of a container's name, and the lock that guards it."""
    configured = os.environ.get(ENV_UPLOAD_RECEIPT_DIR)
    root = Path(configured) if configured else credential_path().parent / "upload-receipts"
    key = hashlib.sha256(container_name.encode()).hexdigest()
    return root / f"{key}.json", root / f"{key}.lock"


def forget_deleted_container_uploads(container_name: str) -> None:
    """Drop host-private state after the stable container name is retired.

    The caller proves that neither the deleted container nor a replacement exists, so no later
    import can open a second lock inode while an earlier importer still owns this one.
    """
    path, lock_path = receipt_paths(container_name)
    if not path.parent.exists():
        return
    try:
        lock = lock_path.open("a+")
    except FileNotFoundError:
        return
    with lock:
        os.fchmod(lock.fileno(), 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        with suppress(FileNotFoundError):
            path.unlink()
        with suppress(FileNotFoundError):
            lock_path.unlink()
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

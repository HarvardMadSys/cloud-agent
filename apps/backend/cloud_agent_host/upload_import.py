"""Import attachment deltas against host-private, confirmed container receipts."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cloud_agent_host.atomic_file import atomic_replace_bytes
from cloud_agent_host.service.enrollment import credential_path
from cloud_agent_shared.errors import SourceRefused
from cloud_agent_shared.git.source_archive import (
    DEFAULT_MAX_UPLOAD_ARCHIVE_BYTES,
    upload_archive_size,
    write_upload_archive,
)

ENV_UPLOAD_RECEIPT_DIR = "AGENT_UPLOAD_RECEIPT_DIR"

if TYPE_CHECKING:
    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_files import SandboxFiles
    from cloud_agent_host.control_plane_client import ControlPlane


def _read(path: Path, container_id: str) -> dict[str, Any]:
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


def _save(path: Path, receipt: dict[str, Any]) -> None:
    atomic_replace_bytes(path, json.dumps(receipt).encode(), directory_sync="strict")


def _paths(container_name: str) -> tuple[Path, Path]:
    configured = os.environ.get(ENV_UPLOAD_RECEIPT_DIR)
    root = Path(configured) if configured else credential_path().parent / "upload-receipts"
    key = hashlib.sha256(container_name.encode()).hexdigest()
    return root / f"{key}.json", root / f"{key}.lock"


def forget_deleted_container_uploads(container_name: str) -> None:
    """Drop host-private state after the stable container name is retired.

    The caller proves that neither the deleted container nor a replacement exists, so no later
    import can open a second lock inode while an earlier importer still owns this one.
    """
    path, lock_path = _paths(container_name)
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


def import_uploads(
    *,
    job: ClaimedJob,
    control: ControlPlane,
    files: SandboxFiles,
    spec: ChatSandboxSpec,
    fresh_container: bool,
    container_id: str,
) -> int:
    """Reconcile the whole manifest, importing only bodies not confirmed on this container.

    Receipts live outside sandbox mounts, fenced by the container's exact ID. The receipt is
    invalidated before Docker writes, so an interrupted import retries the full manifest.
    """
    if job.thread_attachment_count <= 0:
        return 0
    path, lock_path = _paths(spec.container_name)
    root = path.parent
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with lock_path.open("a+") as lock:
        os.fchmod(lock.fileno(), 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        receipt = {} if fresh_container else _read(path, container_id)
        if (
            receipt.get("thread_id") == job.thread_id
            and receipt.get("count") == job.thread_attachment_count
            and job.turn_attachment_count <= 0
        ):
            return 0
        entries = control.list_attachments()
        if (
            upload_archive_size((str(entry["path"]), int(entry["size_bytes"])) for entry in entries)
            > DEFAULT_MAX_UPLOAD_ARCHIVE_BYTES
        ):
            raise SourceRefused("attached files exceed the upload import size limit")
        wanted = {str(entry["path"]): int(entry["id"]) for entry in entries}
        confirmed = receipt.get("files", {})
        missing = [
            entry for entry in entries if confirmed.get(str(entry["path"])) != int(entry["id"])
        ]
        if missing:
            with tempfile.TemporaryFile() as archive:
                write_upload_archive(
                    (control.read_attachment(int(entry["id"])) for entry in missing), archive
                )
                archive.seek(0)
                _save(path, {"container_id": container_id, "files": {}})
                files.import_archive(spec, "/uploads", archive)
        _save(
            path,
            {
                "container_id": container_id,
                "thread_id": job.thread_id,
                "count": job.thread_attachment_count,
                "files": wanted,
            },
        )
        return len(missing)

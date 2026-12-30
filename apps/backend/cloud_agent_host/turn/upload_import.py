"""Import the attachments that a turn's container has not confirmed yet."""

from __future__ import annotations

import fcntl
import os
import tempfile
from typing import TYPE_CHECKING

from cloud_agent_host.upload_receipts import read_receipt, receipt_paths, save_receipt
from cloud_agent_shared.errors import SourceRefused
from cloud_agent_shared.git.source_archive import (
    DEFAULT_MAX_UPLOAD_ARCHIVE_BYTES,
    upload_archive_size,
    write_upload_archive,
)

if TYPE_CHECKING:
    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_files import SandboxFiles
    from cloud_agent_host.control_plane_client import ControlPlane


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
    path, lock_path = receipt_paths(spec.container_name)
    root = path.parent
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with lock_path.open("a+") as lock:
        os.fchmod(lock.fileno(), 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        if fresh_container:
            # What an earlier turn confirmed here went with the workspace it had prepared.
            save_receipt(path, {"container_id": container_id, "files": {}})
        receipt = {} if fresh_container else read_receipt(path, container_id)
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
                save_receipt(path, {"container_id": container_id, "files": {}})
                files.import_archive(spec, "/uploads", archive)
        save_receipt(
            path,
            {
                "container_id": container_id,
                "thread_id": job.thread_id,
                "count": job.thread_attachment_count,
                "files": wanted,
            },
        )
        return len(missing)

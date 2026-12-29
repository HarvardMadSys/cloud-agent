"""Stopped sandbox backups and durable receipts for verified S3 deletion."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import tarfile
import tempfile
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cloud_agent_host.archive.aside_containers import DEFAULT_ASIDE_DIR, AsideContainers
from cloud_agent_host.archive.deleted_sandboxes import DeletedSandboxes
from cloud_agent_host.archive.deletion_upload import (
    ARCHIVE_PART_BYTES,
    PartChecksums,
    archive_checksums,
    check_part_requests,
    send_parts,
    upload_deadline,
)
from cloud_agent_host.archive.sandbox_archives import SCRATCH_DISK_RESERVE_BYTES, ArchiveNoSpace
from cloud_agent_host.archive.sandbox_deletion_diagnostics import log_discard_refusal
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost
from cloud_agent_host.upload_import import forget_deleted_container_uploads
from cloud_agent_shared.sandbox_archive_settings import GIB, MAX_DELETION_ARCHIVE_BYTES

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    import httpx

    from cloud_agent_host.archive.sandbox_archive_presigned import SignedArchiveRequest
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

# Deletion receipts and exports, checkpoint receipts and their spool. Host Compose mounts a host
# directory here.
DEFAULT_ARCHIVE_STATE_DIR = "/var/lib/hybridinference/sandbox-archives"
_HASH_CHUNK_BYTES = 1024 * 1024
# Archives prepared and not yet deleted or aborted, with the exports still running: they bound the
# disk the host's archives take.
MAX_PENDING_ARCHIVES = 4
# Exports and uploads running at once, so a burst of deletions does not take all of a host's disk
# and network bandwidth from its running sandboxes.
MAX_CONCURRENT_TRANSFERS = 2
# The most a deletion's archive leaves free: enough for the builds of the other archives, which
# take up to this much scratch space at once (``DEFAULT_ARCHIVE_SPOOL_BUDGET_BYTES``).
_LARGEST_RESERVE_BYTES = 20 * GIB
# An archive up to this size is gone from the disk soon. It leaves what the other archives leave, so
# that a nearly full host can still free itself of small sandboxes.
_SMALL_ARCHIVE_BYTES = 5 * GIB
# How long the export's hash waits for more of the export once it has caught up.
_FOLLOW_POLL_S = 0.05
# How long a stopped export waits for its hash to end.
_ABANDONED_WAIT_S = 0.5
# The archive is a tar of ``manifest.json`` and the root filesystem export. A prepared request keeps
# the export and the tar's bytes before it, not a second copy of the export: the upload sends those
# bytes, the export, and the tar's end in turn.
_ROOTFS_MEMBER = "container-rootfs.tar"
_ARCHIVE_HEAD = "archive.head"
_ARCHIVE_FILES = ("rootfs.partial", _ROOTFS_MEMBER, _ARCHIVE_HEAD)
# The receipts after which a request's archive is gone.
_GIVEN_UP = ("abort.json", "discard.json")


@dataclass(frozen=True)
class ArchiveIdentity:
    """Control-plane fence and immutable destination of one deletion request."""

    thread_id: str
    request_id: str
    generation: int
    expected_container_id: str
    archive_key: str


class SandboxDeletionBackupService:
    """Prepare, upload, and remove a stopped group through explicit receipts.

    Each phase appends its own immutable JSON record. The commit record is fsynced before Docker
    removal, so a lost response or a restart finishes the exact operation safely. S3 verification is
    the control plane's, before it requests commit.

    A request's phases run one at a time, under its own lock; the supervisor's archive barrier
    refuses a sandbox's second request. Other sandboxes' requests go ahead meanwhile. Locks are
    always taken in one order (a transfer, the request's lock, the archive slots), so a request's
    abort, commit or discard never waits behind another sandbox's transfer.
    """

    def __init__(
        self,
        supervisor: SharedChatSessionSupervisor,
        *,
        state_dir: Path | None = None,
        aside_dir: Path = DEFAULT_ASIDE_DIR,
        s3_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._supervisor = supervisor
        self._state_dir = state_dir or Path(
            os.environ.get("AGENT_SANDBOX_ARCHIVE_STATE_DIR") or DEFAULT_ARCHIVE_STATE_DIR
        )
        #: What a move of this host could not give back to Docker. A deletion removes it as well.
        self.aside = AsideContainers(aside_dir)
        self._deleted = DeletedSandboxes(self._state_dir)
        supervisor.refuse_deleted(self._deleted.refuses)
        self._s3_transport = s3_transport
        # A larger sandbox stays retained instead of getting a partial backup.
        self._max_bytes = MAX_DELETION_ARCHIVE_BYTES
        self._part_bytes = ARCHIVE_PART_BYTES
        self._requests = _RequestLocks()
        self._slots = threading.Lock()
        # The bytes each running export has yet to write, by request.
        self._exporting: dict[str, int] = {}
        # Requests whose abort or discard waits for a running export or upload to stop.
        self._aborting: set[str] = set()
        self._ending = threading.Event()
        self._transfers = threading.BoundedSemaphore(MAX_CONCURRENT_TRANSFERS)

    def _directory(self, identity: ArchiveIdentity) -> Path:
        request_hash = hashlib.sha256(identity.request_id.encode()).hexdigest()
        return self._state_dir / request_hash

    @staticmethod
    def _read(path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        try:
            value = json.loads(path.read_text())
            if not isinstance(value, dict):
                raise ValueError("invalid receipt")
            return value
        except (OSError, ValueError) as exc:
            raise SandboxError("sandbox archive receipt is unreadable") from exc

    @staticmethod
    def _append(path: Path, value: dict[str, Any], *, replace: bool = False) -> None:
        """Atomically append a phase; refuse to change an existing receipt unless ``replace``."""
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        fd, temporary = tempfile.mkstemp(prefix=".receipt-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            if replace:
                os.replace(temporary, path)
            else:
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    if path.read_bytes() != encoded:
                        raise SessionLeaseLost("sandbox archive receipt changed") from None
            _sync_directory(path.parent)
        finally:
            Path(temporary).unlink(missing_ok=True)

    @staticmethod
    def _identity_dict(identity: ArchiveIdentity) -> dict[str, Any]:
        return {
            "thread_id": identity.thread_id,
            "request_id": identity.request_id,
            "generation": identity.generation,
            "container_id": identity.expected_container_id,
            "archive_key": identity.archive_key,
        }

    def _prepared(self, identity: ArchiveIdentity) -> tuple[Path, dict[str, Any]]:
        directory = self._directory(identity)
        record = self._read(directory / "prepare.json")
        if record is None:
            raise SessionLeaseLost("sandbox archive must be prepared before this phase")
        if record.get("identity") != self._identity_dict(identity):
            raise SessionLeaseLost("sandbox archive request identity changed")
        self._refuse_given_up(directory)
        return directory, record

    @staticmethod
    def _refuse_given_up(directory: Path) -> None:
        """Refuse a phase of an archive that was aborted, or given up for a discard."""
        if any((directory / name).exists() for name in _GIVEN_UP):
            raise SessionLeaseLost("sandbox archive request was aborted")

    @contextlib.contextmanager
    def _stopping(self, request_id: str) -> Iterator[None]:
        """Have the request's running export or upload stop, for its abort or discard to follow."""
        self._aborting.add(request_id)
        try:
            yield
        finally:
            self._aborting.discard(request_id)

    def end_transfers(self) -> None:
        """Stop the exports and uploads that run, and begin no other: this manager ends.

        No request is aborted. An archive that was packed stays with its receipts, and the next
        manager goes on with its request.
        """
        self._ending.set()

    def _go_on(self, request_id: str) -> None:
        """Refuse to go on with an export or upload that is to stop."""
        if self._ending.is_set():
            raise SandboxError("sandbox manager is shutting down")
        if request_id in self._aborting:
            raise SessionLeaseLost("sandbox archive request was aborted")

    def _go_on_exporting(self, request_id: str, missing_bytes: int, written_bytes: int) -> None:
        """Refuse to write ``missing_bytes`` more of an export that has no room or is to stop.

        What the other exports have yet to write counts as taken. An export whose size Docker does
        not say is judged by ``written_bytes``.
        """
        self._go_on(request_id)
        with self._slots:
            others = sum(self._exporting.values()) - self._exporting.get(request_id, 0)
            disk = shutil.disk_usage(self._state_dir)
            archive_bytes = written_bytes + missing_bytes
            free = disk.free - _disk_reserve_bytes(disk.total, archive_bytes) - others
            if free < missing_bytes:
                raise ArchiveNoSpace(max(0, free), free_bytes=max(0, free))
            self._exporting[request_id] = missing_bytes

    @staticmethod
    def _digest(
        path: Path, written: threading.Event, abandoned: threading.Event
    ) -> tuple[str, int]:
        """Return the SHA-256 and length of the export at ``path``, read as it is written.

        Following the export from the page cache spares reading it back whole. ``written`` says it
        is complete; ``abandoned`` stops the hash of one that failed.
        """
        digest = hashlib.sha256()
        size = 0
        with path.open("rb", buffering=0) as stream:
            while True:
                # Before the reads below: everything written before ``written`` was set is then
                # read.
                finished = written.is_set()
                while not abandoned.is_set() and (chunk := stream.read(_HASH_CHUNK_BYTES)):
                    digest.update(chunk)
                    size += len(chunk)
                if abandoned.is_set():
                    raise SandboxError("sandbox archive export was abandoned")
                if finished:
                    # Here and not in the export's thread, which can stop waiting for it.
                    os.fsync(stream.fileno())
                    return digest.hexdigest(), size
                written.wait(_FOLLOW_POLL_S)

    def _export(
        self, identity: ArchiveIdentity, spec: ChatSandboxSpec, rootfs: Path
    ) -> tuple[dict[str, Any], str]:
        """Export the stopped container to ``rootfs``; return its metadata and SHA-256."""
        written = threading.Event()
        abandoned = threading.Event()
        outcome: list[tuple[str, int] | BaseException] = []

        def follow() -> None:
            try:
                outcome.append(self._digest(rootfs, written, abandoned))
            except BaseException as exc:
                outcome.append(exc)

        with rootfs.open("wb") as output:

            def go_on(missing_bytes: int) -> None:
                written_bytes = os.fstat(output.fileno()).st_size
                self._go_on_exporting(identity.request_id, missing_bytes, written_bytes)

            os.chmod(rootfs, 0o600)
            follower = threading.Thread(target=follow, name="sandbox-archive-digest", daemon=True)
            follower.start()
            try:
                docker_metadata = self._supervisor.backend(
                    identity.thread_id
                ).manager.export_stopped_archive(
                    spec,
                    container_id=identity.expected_container_id,
                    output=output,
                    max_bytes=max(0, self._max_bytes - _HASH_CHUNK_BYTES),
                    check=go_on,
                )
                # A hash that failed while the export was written is only seen here.
                if outcome and isinstance(outcome[0], BaseException):
                    raise outcome[0]
                output.flush()
                written.set()
                while follower.is_alive():
                    go_on(0)
                    follower.join(_FOLLOW_POLL_S)
            except BaseException:
                abandoned.set()
                # It ends at once, unless the disk still writes the export: that may take minutes,
                # and nobody needs the file.
                follower.join(_ABANDONED_WAIT_S)
                raise
        [hashed] = outcome
        if isinstance(hashed, BaseException):
            raise hashed
        sha256, size_bytes = hashed
        if size_bytes != rootfs.stat().st_size:
            raise SandboxError("sandbox archive export changed while it was hashed")
        return docker_metadata, sha256

    def _seal(
        self, request_id: str, directory: Path, rootfs: Path, manifest: bytes
    ) -> tuple[str, int, PartChecksums]:
        """Durably keep what the archive is sent from; return its SHA-256, size and parts."""
        head = _archive_head(manifest, rootfs)
        rootfs_bytes = rootfs.stat().st_size
        tail = _archive_tail(len(head), rootfs_bytes)
        size_bytes = len(head) + rootfs_bytes + len(tail)
        if size_bytes > self._max_bytes:
            raise ArchiveExportTooLarge("sandbox archive exceeds the size limit")

        def chunks() -> Iterator[bytes]:
            for chunk in _archive_chunks(head, rootfs, tail):
                self._go_on_exporting(request_id, 0, rootfs_bytes)
                yield chunk

        sha256, parts = archive_checksums(chunks(), self._part_bytes)
        with (directory / _ARCHIVE_HEAD).open("wb") as output:
            os.chmod(directory / _ARCHIVE_HEAD, 0o600)
            output.write(head)
            output.flush()
            os.fsync(output.fileno())
        os.replace(rootfs, directory / _ROOTFS_MEMBER)
        # Both are durable, under these names, before a receipt names their archive.
        _sync_directory(directory)
        return sha256, size_bytes, parts

    @staticmethod
    def _stored_archive(directory: Path) -> tuple[tuple[bytes | Path, ...], int | None]:
        """Return the pieces a prepared archive is sent from, and its size if they agree."""
        head = (directory / _ARCHIVE_HEAD).read_bytes()
        rootfs = directory / _ROOTFS_MEMBER
        rootfs_bytes = rootfs.stat().st_size
        if _declared_rootfs_bytes(head) != rootfs_bytes:
            return (), None
        tail = _archive_tail(len(head), rootfs_bytes)
        return (head, rootfs, tail), len(head) + rootfs_bytes + len(tail)

    @staticmethod
    def _remove_archive(directory: Path) -> None:
        for name in _ARCHIVE_FILES:
            (directory / name).unlink(missing_ok=True)

    @staticmethod
    def _match_receipt(record: dict[str, Any], sha256: str, size_bytes: int) -> None:
        receipt = record["receipt"]
        if receipt["sha256"] != sha256 or receipt["size_bytes"] != size_bytes:
            raise SessionLeaseLost("sandbox archive checksum or size changed")

    @contextlib.contextmanager
    def _archive_slot(self, request_id: str) -> Iterator[Callable[[Path, dict[str, Any]], None]]:
        """Hold one of the host's archive slots while a new archive is exported.

        A prepared archive keeps its slot, counted from its receipts, until its request is deleted
        or aborted. The function this yields writes the receipt and frees the export's slot in one
        step, so a finishing request is never counted twice, nor not at all.
        """
        with self._slots:
            pending = len(self._exporting) + sum(
                1
                for candidate in self._state_dir.iterdir()
                if candidate.is_dir()
                and (candidate / "prepare.json").exists()
                and not any((candidate / name).exists() for name in ("deleted.json", *_GIVEN_UP))
            )
            if pending >= MAX_PENDING_ARCHIVES:
                # Not :class:`SessionBusy`, which would end the request: a slot comes free.
                raise SandboxError(
                    f"host already has {MAX_PENDING_ARCHIVES} pending sandbox archives"
                )
            self._exporting[request_id] = 0

        def record(path: Path, value: dict[str, Any]) -> None:
            with self._slots:
                self._append(path, value)
                self._exporting.pop(request_id, None)

        try:
            yield record
        finally:
            with self._slots:
                self._exporting.pop(request_id, None)

    def _prepared_receipt(self, identity: ArchiveIdentity) -> dict[str, Any] | None:
        """A prepared request's receipt, its barrier held again; ``None`` before prepare.

        The caller holds the request's lock.
        """
        directory = self._directory(identity)
        self._refuse_given_up(directory)
        if not (directory / "prepare.json").exists():
            return None
        _directory, record = self._prepared(identity)
        if self._left_behind(directory):
            return None
        if not (directory / "deleted.json").exists():
            self._supervisor.begin_archive(
                identity.thread_id,
                request_id=identity.request_id,
                generation=identity.generation,
                container_id=identity.expected_container_id,
            )
        return self._prepare_answer(record, list(self._uploads(directory)))

    @staticmethod
    def _left_behind(directory: Path) -> bool:
        """Whether a move of the Host brought the receipts of a sent archive without the archive.

        A commit needs only the receipts. A request that is prepared again needs a new archive.
        """
        return not any(
            (directory / name).exists() for name in ("commit.json", "deleted.json", _ROOTFS_MEMBER)
        )

    @staticmethod
    def _prepare_answer(record: dict[str, Any], uploads: list[str]) -> dict[str, Any]:
        """The archive's receipt, with the parts the control plane signs requests for.

        ``uploads`` are the uploads parts were sent to, which the control plane aborts.
        """
        return {**record["receipt"], **record["parts"], "upload_ids": uploads}

    def prepare(self, identity: ArchiveIdentity) -> dict[str, Any]:
        """Export a complete filesystem and native-state bundle while stopped.

        The wait for a transfer holds no request lock, so the request is read again after it: an
        abort or a retry may have finished first. The wait is not cut short with
        :class:`SessionBusy`: the control plane aborts a refused prepare for an administrator, but
        waits up to two hours for this call.
        """
        with self._requests.hold(identity.request_id):
            receipt = self._prepared_receipt(identity)
        if receipt is not None:
            return receipt
        with self._transfers, self._requests.hold(identity.request_id):
            self._go_on(identity.request_id)
            receipt = self._prepared_receipt(identity)
            if receipt is not None:
                return receipt
            # Those of an archive left behind by a move. ``sent.json`` stays: its uploads are
            # still to be dropped.
            for name in ("upload.json", "prepare.json"):
                (self._directory(identity) / name).unlink(missing_ok=True)
            self._state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            with self._archive_slot(identity.request_id) as record:
                return self._prepare_new(identity, self._directory(identity), record)

    def _prepare_new(
        self,
        identity: ArchiveIdentity,
        directory: Path,
        record: Callable[[Path, dict[str, Any]], None],
    ) -> dict[str, Any]:
        """Export, seal and record a request's archive.

        The caller holds a transfer and the request's archive slot, whose ``record`` writes the
        receipt.
        """
        directory.mkdir(mode=0o700, exist_ok=True)
        spec, manifest = self._supervisor.begin_archive(
            identity.thread_id,
            request_id=identity.request_id,
            generation=identity.generation,
            container_id=identity.expected_container_id,
        )
        rootfs = directory / "rootfs.partial"
        try:
            # The full spec stays in the private host receipt; the S3 manifest omits arbitrary
            # labels, mounts and network or host-path metadata.
            receipt_spec = manifest["spec"]
            manifest["spec"] = {**receipt_spec, "labels": {}}
            manifest.pop("inspection", None)
            docker_metadata, rootfs_sha256 = self._export(identity, spec, rootfs)
            manifest.update(
                {
                    "format": "cloud-agent-sandbox-archive-v1",
                    "request_id": identity.request_id,
                    "docker_inspect": docker_metadata,
                    "rootfs_sha256": rootfs_sha256,
                    "rootfs_size_bytes": rootfs.stat().st_size,
                    "credentials_tmpfs_excluded": True,
                }
            )
            payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
            sha256, size_bytes, parts = self._seal(identity.request_id, directory, rootfs, payload)
            receipt = {
                "request_id": identity.request_id,
                "container_id": identity.expected_container_id,
                "archive_key": identity.archive_key,
                "sha256": sha256,
                "size_bytes": size_bytes,
            }
            prepared = {
                "identity": self._identity_dict(identity),
                "spec": receipt_spec,
                "receipt": receipt,
                "parts": asdict(parts),
            }
            record(directory / "prepare.json", prepared)
            return self._prepare_answer(prepared, list(self._uploads(directory)))
        except BaseException:
            self._remove_archive(directory)
            self._supervisor.abort_archive(
                spec,
                request_id=identity.request_id,
                container_id=identity.expected_container_id,
            )
            raise
        finally:
            rootfs.unlink(missing_ok=True)

    def upload(
        self,
        identity: ArchiveIdentity,
        *,
        sha256: str,
        size_bytes: int,
        upload_id: str,
        parts: Mapping[int, SignedArchiveRequest],
    ) -> dict[str, Any]:
        """Send some of the archive's parts with requests the control plane signed.

        Returns the ETag of each part S3 accepted. The control plane signs the others again, and
        completes the upload once it has them all.
        """
        # From the arrival of the requests: this may wait for a transfer.
        deadline = upload_deadline(parts)
        with self._transfers, self._requests.hold(identity.request_id):
            self._go_on(identity.request_id)
            directory, record = self._prepared(identity)
            self._match_receipt(record, sha256, size_bytes)
            self._supervisor.begin_archive(
                identity.thread_id,
                request_id=identity.request_id,
                generation=identity.generation,
                container_id=identity.expected_container_id,
            )
            checksums = PartChecksums(**record["parts"])
            check_part_requests(parts, checksums, size_bytes)
            pieces, stored_bytes = self._stored_archive(directory)
            # Not hashed again: S3 refuses a part unlike the SHA-256 its signed request carries.
            if stored_bytes != size_bytes:
                raise SessionLeaseLost("prepared sandbox archive changed on disk")
            if upload_id not in self._uploads(directory):
                # Before S3 gets a part: a killed manager leaves its upload named too.
                self._note_sent(directory, record, upload_id, set())
            etags = send_parts(
                pieces,
                parts,
                checksums,
                size_bytes,
                deadline=deadline,
                stopped=lambda: self._ending.is_set() or identity.request_id in self._aborting,
                transport=self._s3_transport,
            )
            self._note_sent(directory, record, upload_id, set(etags))
            return {
                **record["receipt"],
                "parts": [{"number": number, "etag": etag} for number, etag in etags.items()],
            }

    def _uploads(self, directory: Path) -> dict[str, list[int]]:
        """The parts S3 accepted of each upload parts were sent to, by its id."""
        return self._read(directory / "sent.json") or {}

    def _note_sent(
        self, directory: Path, record: dict[str, Any], upload_id: str, accepted: set[int]
    ) -> None:
        """Keep which parts S3 accepted; with the last of one upload's, record the archive as sent.

        Written before the control plane hears of the parts, so an upload it can complete is one
        that :meth:`commit` finds recorded. Two uploads can run in turn, when a control plane that
        lost the request does not know it yet, and either may be the one completed.
        """
        sent = self._uploads(directory)
        accepted = accepted | set(sent.get(upload_id, ()))
        self._append(directory / "sent.json", {**sent, upload_id: sorted(accepted)}, replace=True)
        if len(accepted) == len(record["parts"]["part_sha256s"]):
            self._append(directory / "upload.json", {"receipt": record["receipt"]})

    def commit(self, identity: ArchiveIdentity, *, sha256: str, size_bytes: int) -> dict[str, Any]:
        """Persist verified authorization, then remove only the stopped original."""
        with self._requests.hold(identity.request_id):
            directory, record = self._prepared(identity)
            self._match_receipt(record, sha256, size_bytes)
            sandbox_id = record["spec"]["sandbox_id"]
            if (directory / "deleted.json").exists():
                self.aside.forget(sandbox_id, generation=identity.generation)
                return {**record["receipt"], "deleted": True}
            if not (directory / "upload.json").exists():
                raise SessionLeaseLost("sandbox archive has not been uploaded")
            self._append(directory / "commit.json", {"receipt": record["receipt"]})
            self._supervisor.commit_archive(
                ChatSandboxSpec(**record["spec"]),
                request_id=identity.request_id,
                container_id=identity.expected_container_id,
            )
            self.aside.forget(sandbox_id, generation=identity.generation)
            self._append(directory / "deleted.json", {"receipt": record["receipt"]})
            self._remove_archive(directory)
            return {**record["receipt"], "deleted": True}

    def _abort_receipt(self, identity: ArchiveIdentity) -> dict[str, Any]:
        return {
            "request_id": identity.request_id,
            "container_id": identity.expected_container_id,
            "archive_key": identity.archive_key,
            "aborted": True,
            "upload_ids": list(self._uploads(self._directory(identity))),
        }

    def abort(self, identity: ArchiveIdentity) -> dict[str, Any]:
        """Release a failed preverification request while retaining its receipt.

        A running export or upload holds the request's lock, and is told to stop first.
        """
        with self._stopping(identity.request_id), self._requests.hold(identity.request_id):
            directory = self._directory(identity)
            if any((directory / name).exists() for name in ("commit.json", "discard.json")):
                raise SessionLeaseLost("sandbox deletion cannot be aborted any more")
            record = self._read(directory / "prepare.json")
            if record is None:
                # The abort may arrive before a delayed prepare, or after a crash while exporting:
                # its record stops a later prepare from installing a barrier.
                self._state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                directory.mkdir(mode=0o700, exist_ok=True)
                self._append(directory / "abort.json", {"identity": self._identity_dict(identity)})
                self._remove_archive(directory)
                return self._abort_receipt(identity)
            if record.get("identity") != self._identity_dict(identity):
                raise SessionLeaseLost("sandbox archive request identity changed")
            self._supervisor.abort_archive(
                ChatSandboxSpec(**record["spec"]),
                request_id=identity.request_id,
                container_id=identity.expected_container_id,
            )
            self._append(directory / "abort.json", {"receipt": record["receipt"]})
            self._remove_archive(directory)
            return self._abort_receipt(identity)

    def discard(self, identity: ArchiveIdentity, *, sandbox_id: str) -> dict[str, Any]:
        """Remove the exact stopped container without exporting or uploading it.

        The request may have begun as one for an archive, which is then dropped. A refusal, or a
        receipt write the filesystem failed, is logged with the group state the fences read, and
        raised unchanged.
        """
        with self._stopping(identity.request_id), self._requests.hold(identity.request_id):
            try:
                return self._discard(identity, sandbox_id=sandbox_id)
            except (SandboxError, ValueError, OSError) as exc:
                log_discard_refusal(
                    self._supervisor,
                    identity,
                    sandbox_id=sandbox_id,
                    directory=self._directory(identity),
                    exc=exc,
                )
                raise

    def _authorize_discard_locked(
        self, identity: ArchiveIdentity, directory: Path, *, sandbox_id: str
    ) -> dict[str, Any]:
        """Fence the stopped target and fsync the discard authorization record.

        The caller holds the request's lock. A target the supervisor proves absent is recorded by
        its sandbox id instead of its spec.
        """
        self._state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.mkdir(mode=0o700, exist_ok=True)
        record: dict[str, Any]
        try:
            spec, _manifest = self._supervisor.begin_archive(
                identity.thread_id,
                request_id=identity.request_id,
                generation=identity.generation,
                container_id=identity.expected_container_id,
            )
        except SessionBusy:
            # Busy proves nothing about absence, and the probe must not race the commit of the
            # request that holds the group.
            raise
        except SandboxError:
            if not self._supervisor.admin_deletion_target_absent(
                identity.thread_id,
                sandbox_id=sandbox_id,
                container_id=identity.expected_container_id,
            ):
                raise
            record = {
                "identity": self._identity_dict(identity),
                "sandbox_id": sandbox_id,
                "target_absent": True,
            }
        else:
            record = {"identity": self._identity_dict(identity), "spec": asdict(spec)}
        self._append(directory / "discard.json", record)
        return record

    def _discard(self, identity: ArchiveIdentity, *, sandbox_id: str) -> dict[str, Any]:
        """Remove the exact stopped container; :meth:`discard` reports a refusal.

        A retry finishes from the authorization record. An absent target completes only after the
        supervisor proves both its exact id and stable name absent.
        """
        if identity.archive_key:
            raise ValueError("sandbox discard does not upload an archive")
        with self._requests.hold(identity.request_id):
            directory = self._directory(identity)
            finished = self._read(directory / "discarded.json")
            if finished is not None:
                if finished.get("identity") != self._identity_dict(identity):
                    raise SessionLeaseLost("sandbox discard request identity changed")
                # Only a target-absent discard records the sandbox id.
                recorded_sandbox_id = finished.get("sandbox_id")
                if recorded_sandbox_id is not None and recorded_sandbox_id != sandbox_id:
                    raise SessionLeaseLost("sandbox discard request identity changed")
                self.aside.forget(sandbox_id, generation=identity.generation)
                return self._discard_receipt(identity)
            if any((directory / name).exists() for name in ("commit.json", "deleted.json")):
                raise SessionLeaseLost("sandbox archive request cannot be discarded")
            record = self._read(directory / "discard.json")
            if record is None:
                record = self._authorize_discard_locked(identity, directory, sandbox_id=sandbox_id)
            elif record.get("identity") != self._identity_dict(identity):
                raise SessionLeaseLost("sandbox discard request identity changed")
            self._remove_archive(directory)
            discarded: dict[str, Any] = {"identity": self._identity_dict(identity)}
            if record.get("target_absent") is True:
                if not sandbox_id or record.get("sandbox_id") != sandbox_id:
                    raise SessionLeaseLost("sandbox discard request identity changed")
                if not self._supervisor.admin_deletion_target_absent(
                    identity.thread_id,
                    sandbox_id=sandbox_id,
                    container_id=identity.expected_container_id,
                    on_absent=forget_deleted_container_uploads,
                ):
                    raise SessionLeaseLost("sandbox discard target is no longer absent")
                discarded["sandbox_id"] = sandbox_id
            else:
                self._supervisor.commit_archive(
                    ChatSandboxSpec(**record["spec"]),
                    request_id=identity.request_id,
                    container_id=identity.expected_container_id,
                )
            self.aside.forget(sandbox_id, generation=identity.generation)
            self._append(directory / "discarded.json", discarded)
            return self._discard_receipt(identity)

    def discard_absent(
        self, request_id: str, *, thread_id: str, sandbox_id: str, generation: int
    ) -> dict[str, Any]:
        """Prove that this host holds no container of a sandbox, and refuse to create one later.

        For the deletion of a sandbox that never recorded a container. Nothing is removed: if there
        is one after all, or it is being created, this refuses and it stays. Asking again is safe.

        Only this records the sandbox as deleted. :meth:`discard` also removes what a moved sandbox
        left behind, and that one may come back.
        """

        def forget(container_name: str) -> None:
            self._deleted.add(sandbox_id, generation)
            forget_deleted_container_uploads(container_name)

        if not self._supervisor.admin_deletion_target_absent(
            thread_id, sandbox_id=sandbox_id, container_id=None, on_absent=forget
        ):
            raise SessionLeaseLost("the host holds a container of this sandbox")
        self.aside.forget(sandbox_id, generation=generation)
        return {
            "request_id": request_id,
            "sandbox_id": sandbox_id,
            "generation": generation,
            "absent": True,
        }

    def discard_unused(
        self, thread_id: str, *, sandbox_id: str, generation: int, activation_generation: int
    ) -> None:
        """Remove a new chat's sandbox that the control plane has forgotten; never make it again.

        Asking again is safe.
        """
        self._supervisor.remove_forgotten(
            thread_id,
            sandbox_id,
            activation_generation=activation_generation,
            refuse_from_now_on=lambda: self._deleted.add(sandbox_id, generation),
        )

    def _discard_receipt(self, identity: ArchiveIdentity) -> dict[str, Any]:
        uploads = list(self._uploads(self._directory(identity)))
        return {
            "request_id": identity.request_id,
            "container_id": identity.expected_container_id,
            "deleted": True,
        } | ({"upload_ids": uploads} if uploads else {})


class _RequestLocks:
    """A reentrant lock for each deletion request, kept while it is held or awaited."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._held: dict[str, tuple[threading.RLock, int]] = {}

    @contextlib.contextmanager
    def hold(self, request_id: str) -> Iterator[None]:
        with self._guard:
            lock, users = self._held.get(request_id, (threading.RLock(), 0))
            self._held[request_id] = (lock, users + 1)
        try:
            with lock:
                yield
        finally:
            with self._guard:
                users = self._held[request_id][1] - 1
                if users:
                    self._held[request_id] = (lock, users)
                else:
                    del self._held[request_id]


def _disk_reserve_bytes(total_bytes: int, archive_bytes: int) -> int:
    """What a deletion's archive of ``archive_bytes`` leaves free on a disk of ``total_bytes``.

    A large one leaves more than the other archives do: it may stay for hours, and the sandboxes
    that run on the disk, and their own archives, need room meanwhile.
    """
    if archive_bytes <= _SMALL_ARCHIVE_BYTES:
        return SCRATCH_DISK_RESERVE_BYTES
    return max(SCRATCH_DISK_RESERVE_BYTES, min(total_bytes // 20, _LARGEST_RESERVE_BYTES))


def _sync_directory(directory: Path) -> None:
    """Make the entries just made in ``directory`` durable."""
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _archive_head(manifest: bytes, rootfs: Path) -> bytes:
    """Return the archive's bytes before the export's content.

    With the export and :func:`_archive_tail` they are byte for byte the tar ``tarfile`` writes
    whole.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as bundle:
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest)
        info.mode = 0o600
        bundle.addfile(info, io.BytesIO(manifest))
        member = bundle.gettarinfo(rootfs, arcname=_ROOTFS_MEMBER)
        # The header ``bundle.add`` would write; the tar's end that closing adds is left out.
        return buffer.getvalue() + member.tobuf(bundle.format, bundle.encoding, bundle.errors)


def _declared_rootfs_bytes(head: bytes) -> int | None:
    """Return the export's size as ``head`` declares it.

    Its last block does not hold the size of an export over 8 GiB, whose size is in an extended
    header before it.
    """
    try:
        with tarfile.open(fileobj=io.BytesIO(head), mode="r:") as bundle:
            bundle.next()
            member = bundle.next()
    except tarfile.TarError:
        return None
    return None if member is None else member.size


def _archive_tail(head_bytes: int, rootfs_bytes: int) -> bytes:
    """Return the archive's bytes after the export: its padding and the tar's end."""
    padding = -rootfs_bytes % tarfile.BLOCKSIZE
    end = head_bytes + rootfs_bytes + padding + 2 * tarfile.BLOCKSIZE
    return bytes(padding + 2 * tarfile.BLOCKSIZE + -end % tarfile.RECORDSIZE)


def _archive_chunks(*pieces: bytes | Path) -> Iterator[bytes]:
    """Yield the archive's pieces in order, a file's a bounded chunk at a time."""
    for piece in pieces:
        if isinstance(piece, bytes):
            if piece:
                yield piece
            continue
        with piece.open("rb") as stream:
            while chunk := stream.read(_HASH_CHUNK_BYTES):
                yield chunk

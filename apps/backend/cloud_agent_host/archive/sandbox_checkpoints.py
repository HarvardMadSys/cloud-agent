"""Restorable checkpoints: a stopped sandbox's changes over its image, kept in S3.

A checkpoint is ``docker commit`` of a cleanly stopped chat container, exported as an OCI image
archive that omits every layer the sandbox image already provides. A host holding the same base
image can load it and recreate the container. The archive codec is in
:mod:`cloud_agent_host.archive.sandbox_checkpoint_oci`.

Docker has no command that saves a single layer. When containerd's content store is mounted
read-only into the broker, the new layers are read straight from it. Otherwise the whole committed
image is streamed through ``docker image save`` and the base image's blobs are dropped on the way.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import secrets
import subprocess
import tarfile
import tempfile
import threading
import time
from datetime import UTC, datetime
from functools import partial
from typing import IO, TYPE_CHECKING, Any, BinaryIO, Final, TypeVar, cast

from cloud_agent_host.archive.sandbox_archive_bundle import BoundedDigestWriter
from cloud_agent_host.archive.sandbox_archive_s3 import (
    SandboxArchiveDownloadCut,
    SandboxArchiveDownloadError,
)
from cloud_agent_host.archive.sandbox_archives import (
    RAW_BYTES_PER_ARCHIVE_BYTE,
    ArchiveNoSpace,
    free_scratch_bytes,
)
from cloud_agent_host.archive.sandbox_checkpoint_oci import (
    _DIGEST_RE,
    _MAX_METADATA_BYTES,
    CheckpointArchive,
    CheckpointContentUnavailable,
    _descriptor_of,
    _manifest_layers,
    _walk_manifests,
    export_checkpoint_archive,
    export_from_content_store,
    prepare_restore_archive,
    read_base_layers,
)
from cloud_agent_host.archive.sandbox_checkpoint_store import (
    CheckpointArchiveInvalid,
    CheckpointHasNoRoom,
    CheckpointNotLoaded,
    CheckpointTooLarge,
    SandboxCheckpointError,
    SandboxCheckpointStore,
    checkpoint_members,
)
from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_NAMESPACE_LABEL,
    CHECKPOINT_IMAGE_REPOSITORY,
    checkpoint_image_reference,
)
from cloud_agent_shared.environment_snapshots import (
    SNAPSHOT_IMAGE_REPOSITORY,
    snapshot_image_reference,
    valid_snapshot_id,
)
from cloud_agent_shared.sandbox_restore import (
    CheckpointRestore,
    SandboxCheckpointReceipt,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_host.archive.sandbox_archive_s3 import SandboxArchiveReceipt
    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxSpec
    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef
    from cloud_agent_shared.sandbox_restore import SandboxCheckpointMember

logger = logging.getLogger("cloud_agent_host.sandbox_checkpoints")

_T = TypeVar("_T")

#: Where host Compose mounts containerd's content store, read-only.
DEFAULT_CONTAINERD_CONTENT_DIR: Final = "/var/lib/hybridinference/containerd-content"
_COMMIT_TIMEOUT_S: Final = 600.0
_COMMIT_WATCH_INTERVAL_S: Final = 0.25
#: How often a count or an export's reader looks whether its retry was told to stop.
_GIVE_WAY_POLL_S: Final = 0.25
#: How long an image is looked for whose commit was given up. The daemon may finish it that late.
_LATE_IMAGE_S: Final = 3_600.0
_SIZE_TIMEOUT_S: Final = 300.0
_IMAGE_REMOVE_TIMEOUT_S: Final = 120.0
_IMAGE_LIST_TIMEOUT_S: Final = 30.0
_PULL_TIMEOUT_S: Final = 1800.0
_LOAD_TIMEOUT_S: Final = 1800.0
#: What Docker says of a load that found its disk or its quota full.
_DISK_FULL: Final = ("no space left on device", "disk quota exceeded")


class ContainerdContentStore:
    """A read-only view of containerd's content store, whose blobs are digest-named.

    Every read is verified again, so a wrong mount or a damaged file is refused.
    """

    def __init__(self, root: Path) -> None:
        self._blobs = root / "blobs" / "sha256"

    def available(self) -> bool:
        """Whether the mount looks like a content store at all."""
        try:
            return self._blobs.is_dir()
        except OSError:
            return False

    def _path(self, digest: str) -> Path:
        if _DIGEST_RE.fullmatch(digest) is None:
            raise SandboxCheckpointError("content store digest is invalid")
        return self._blobs / digest

    def size(self, digest: str) -> int | None:
        """Return a blob's size, or ``None`` when the store does not hold it."""
        try:
            return self._path(digest).stat().st_size
        except FileNotFoundError:
            return None

    def read(self, digest: str) -> bytes | None:
        """Return a small, verified blob such as a manifest, index or config."""
        size = self.size(digest)
        if size is None:
            return None
        if size > _MAX_METADATA_BYTES:
            raise SandboxCheckpointError("content store metadata blob is too large")
        body = self._path(digest).read_bytes()
        if hashlib.sha256(body).hexdigest() != digest:
            raise SandboxCheckpointError("content store blob does not match its digest")
        return body

    def open(self, digest: str) -> BinaryIO:
        """Open a blob for streaming; the caller verifies what it copies."""
        return self._path(digest).open("rb")


class _Watchdog:
    """Kill a child process if the deadline passes while its output is read.

    Reading ``docker image save`` blocks, and killing the process ends the read with EOF. A
    ``retry`` that is told to stop has it killed as well.
    """

    def __init__(
        self, process: subprocess.Popen[bytes], seconds: float, retry: RunningRetry | None
    ) -> None:
        self.fired = threading.Event()
        self._process = process
        self._seconds = seconds
        self._retry = retry
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)

    def _watch(self) -> None:
        until = time.monotonic() + self._seconds
        while (left := until - time.monotonic()) > 0:
            if self._retry is not None and self._retry.abandoned:
                break
            if self._done.wait(left if self._retry is None else min(left, _GIVE_WAY_POLL_S)):
                return
        self.fired.set()
        with contextlib.suppress(OSError):
            self._process.kill()

    def __enter__(self) -> _Watchdog:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._done.set()


def _go_on() -> None:
    """What a stop's own checkpoint asks between two steps: nothing makes it give way."""


def _require_room(needed: int = 1, *, directory: Path | None = None) -> None:
    """Refuse to take more of a disk than archives may: ``directory``'s, or else Docker's."""
    free = free_scratch_bytes(directory)
    if free < needed:
        raise ArchiveNoSpace(free, free_bytes=free)


class SandboxCheckpointCapture:
    """Commit, export and upload one stopped group through the Docker CLI."""

    def __init__(
        self,
        *,
        docker_binary: str,
        spool_dir: Path,
        store: SandboxCheckpointStore,
        run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        content_dir: Path | None = None,
    ) -> None:
        self._docker = docker_binary
        self._spool_dir = spool_dir
        self.store = store
        self._content = None if content_dir is None else ContainerdContentStore(content_dir)
        self._content_missed = False
        self._run = run
        self._popen = popen
        self._clock = clock
        self._now = now
        self._base_layers: dict[str, frozenset[str]] = {}
        self._base_lock = threading.Lock()
        #: The images of the commits that were given up, and until when each is looked for.
        self._late_images: dict[str, float] = {}

    def spool_dir(self) -> Path:
        """The directory that archives are built in and downloaded to, made if it is missing."""
        self._spool_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        return self._spool_dir

    def receipt_start_seq(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> int | None:
        """The start fence of this host's last checkpoint of exactly this container."""
        receipt = self.store.latest(spec.sandbox_id)
        if (
            receipt is None
            or receipt.generation != spec.generation
            or receipt.container_id != inspection.container_id
        ):
            return None
        return receipt.start_seq

    def capture(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: Iterable[SharedMemberManifest | SandboxCheckpointMember],
        *,
        upload: Callable[..., SandboxArchiveReceipt],
        max_bytes: int,
        deadline: float,
        start_seq: int | None = None,
        retry: RunningRetry | None = None,
    ) -> SandboxCheckpointReceipt:
        """Checkpoint one exact stopped container and remember its receipt.

        ``start_seq`` is the start fence of the run the stop ended. The container may start while a
        ``retry`` runs, which is then told to stop: a commit that had not ended by then is discarded.
        """
        if inspection.running:
            raise SandboxCheckpointError("refusing to checkpoint a running sandbox")
        base_image = spec.sandbox_image_digest or inspection.image
        if not base_image:
            raise SandboxCheckpointError("sandbox checkpoint needs its base image identity")
        checkpoint_id = secrets.token_hex(16)
        reference = checkpoint_image_reference(spec.sandbox_id, checkpoint_id)
        durations: dict[str, int] = {}
        uploaded, archive = self._commit_and_upload(
            inspection.container_id,
            reference,
            base_image,
            lambda body, size, sha256: upload(
                sandbox_id=spec.sandbox_id,
                generation=spec.generation,
                checkpoint_id=checkpoint_id,
                body=body,
                size=size,
                sha256=sha256,
                deadline=deadline,
            ),
            max_bytes=max_bytes,
            deadline=deadline,
            durations=durations,
            keep_image=False,
            retry=retry,
        )
        if uploaded.version_id is None:
            # A restore is signed a read of exactly the committed version.
            raise SandboxCheckpointError("sandbox checkpoint upload returned no object version")
        receipt = SandboxCheckpointReceipt(
            checkpoint_id=checkpoint_id,
            sandbox_id=spec.sandbox_id,
            generation=spec.generation,
            container_id=inspection.container_id,
            base_image=base_image,
            runtime_id=spec.runtime_id,
            runtime_version=spec.runtime_version,
            object_key=uploaded.key,
            version_id=uploaded.version_id,
            sha256=uploaded.sha256,
            size_bytes=uploaded.size,
            new_layer_bytes=archive.new_layer_bytes,
            layer_count=len(archive.base_layers) + len(archive.new_layers),
            created_at=self._now(),
            members=list(checkpoint_members(members)),
            durations_ms=durations,
            start_seq=start_seq,
        )
        self.store.save(receipt)
        return receipt

    def capture_environment(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        *,
        owner: str,
        snapshot_id: str,
        upload: Callable[..., SandboxArchiveReceipt],
        max_bytes: int,
        deadline: float,
    ) -> dict[str, Any]:
        """Save one stopped environment run's container as an installation snapshot.

        The committed image is kept: this host is the likeliest to start the next workspace from it.
        """
        if inspection.running:
            raise SandboxCheckpointError("refusing to snapshot a running sandbox")
        base_image = spec.sandbox_image_digest or inspection.image
        if not base_image:
            raise SandboxCheckpointError("environment snapshot needs its base image identity")
        reference = snapshot_image_reference(owner, snapshot_id)
        durations: dict[str, int] = {}
        uploaded, archive = self._commit_and_upload(
            inspection.container_id,
            reference,
            base_image,
            lambda body, size, sha256: upload(
                owner=owner,
                snapshot_id=snapshot_id,
                body=body,
                size=size,
                sha256=sha256,
                deadline=deadline,
            ),
            max_bytes=max_bytes,
            deadline=deadline,
            durations=durations,
            keep_image=True,
        )
        return {
            "snapshot_id": snapshot_id,
            "object_key": uploaded.key,
            "version_id": uploaded.version_id,
            "sha256": uploaded.sha256,
            "size_bytes": uploaded.size,
            "new_layer_bytes": archive.new_layer_bytes,
            "base_image": base_image,
            "durations_ms": durations,
        }

    def _commit_and_upload(
        self,
        container_id: str,
        reference: str,
        base_image: str,
        upload: Callable[[BinaryIO, int, str], SandboxArchiveReceipt],
        *,
        max_bytes: int,
        deadline: float,
        durations: dict[str, int],
        keep_image: bool,
        retry: RunningRetry | None = None,
    ) -> tuple[SandboxArchiveReceipt, CheckpointArchive]:
        """Commit a stopped container as ``reference`` and upload its new layers.

        The committed image is removed once uploaded unless ``keep_image``, and whenever the export
        or upload fails.
        """
        going_on = _go_on if retry is None else retry.require
        self._remove_late_images()
        started = self._clock()
        largest = RAW_BYTES_PER_ARCHIVE_BYTE * max_bytes
        # The commit writes out every file at its full length, which is what overlay2 counts. Its
        # daemon also finishes a commit whose client is gone, so the files must fit beforehand.
        container = ["container", "inspect", "--size", "--format", "{{.SizeRw}}", container_id]
        _require_room(self._own_bytes(container, largest, deadline, going_on))
        committed: bool | None = None
        try:
            committed = self._commit(container_id, reference, deadline, going_on)
            # The container may have started before the commit ended.
            going_on()
            if committed:
                # containerd's store counted only the blocks in use until the files were written.
                layers = ["image", "history", "--human=false", "--format", "{{.Size}}", reference]
                self._own_bytes(layers, largest, deadline, going_on)
        except BaseException:
            # A timeout kills only the client: the daemon may still finish the commit and tag the
            # image, which nothing else would remove.
            if not self._remove_image(reference) and committed is None:
                self._late_images[reference] = self._clock() + _LATE_IMAGE_S
            raise
        if not committed:
            raise SandboxCheckpointError("sandbox checkpoint commit failed")
        durations["commit"] = self._elapsed_ms(started)
        try:
            self.spool_dir()
            with tempfile.TemporaryFile(dir=self._spool_dir, prefix="checkpoint-") as spool:
                sink = BoundedDigestWriter(
                    spool,
                    limits=(),
                    what="a checkpoint",
                    source="export",
                    check=partial(self._room_to_go_on, going_on),
                )
                archive = self._export_from_content(
                    reference, base_image, sink, max_bytes, deadline, durations
                )
                if archive is None:
                    base_layers = self._base_image_layers(base_image, deadline, durations, retry)
                    started = self._clock()
                    archive = self._export(reference, sink, base_layers, max_bytes, deadline, retry)
                    durations["export"] = self._elapsed_ms(started)
                size = spool.tell()
                spool.seek(0)
                started = self._clock()
                uploaded = upload(spool, size, sink.sha256)
                durations["upload"] = self._elapsed_ms(started)
        except BaseException:
            self._remove_image(reference)
            raise
        if not keep_image:
            self._remove_image(reference)
        return uploaded, archive

    def _own_bytes(
        self, command: list[str], limit: int, deadline: float, going_on: Callable[[], None]
    ) -> int:
        """What a sandbox holds besides its image, refused above ``limit``.

        It is the first line that the Docker ``command`` prints. Docker may count for minutes.
        """
        until = self._clock() + min(_SIZE_TIMEOUT_S, self._remaining(deadline))
        process = self._popen(
            [self._docker, *command], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        try:
            while True:
                try:
                    printed, _ = process.communicate(timeout=_GIVE_WAY_POLL_S)
                    break
                except subprocess.TimeoutExpired:
                    going_on()
                    if self._clock() >= until:
                        raise
        finally:
            self._reap(process)
        size = printed.decode("ascii", "replace").partition("\n")[0]
        if not size.isdecimal():
            raise SandboxCheckpointError("Docker did not say how large the sandbox is")
        if int(size) > limit:
            raise CheckpointTooLarge
        return int(size)

    def _commit(
        self, container_id: str, reference: str, deadline: float, going_on: Callable[[], None]
    ) -> bool:
        """Commit a stopped container while the disk has room; return whether Docker did it."""
        until = self._clock() + min(_COMMIT_TIMEOUT_S, self._remaining(deadline))
        process = self._popen(
            [self._docker, "container", "commit", "--pause=false", container_id, reference],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            while True:
                try:
                    return process.wait(timeout=_COMMIT_WATCH_INTERVAL_S) == 0
                except subprocess.TimeoutExpired:
                    going_on()
                    _require_room()
                    if self._clock() >= until:
                        raise
        finally:
            self._reap(process)

    def _content_store(self) -> ContainerdContentStore | None:
        """Containerd's content store, or ``None`` when its mount holds none, which is logged once.

        Docker mounts an empty directory for a host path that does not exist, so a host whose
        images are elsewhere starts without an error.
        """
        if self._content is None or self._content.available():
            return self._content
        if not self._content_missed:
            self._content_missed = True
            logger.warning(
                "sandbox checkpoints use image save, as the mounted content store is missing",
                extra={
                    "event": "sandbox_checkpoint_content_unavailable",
                    "detail": "the mounted directory is missing or empty",
                },
            )
        return None

    def _export_from_content(
        self,
        reference: str,
        base_image: str,
        spool: BoundedDigestWriter,
        max_bytes: int,
        deadline: float,
        durations: dict[str, int],
    ) -> CheckpointArchive | None:
        """Export through the content store, or return ``None`` to use image save."""
        content = self._content_store()
        if content is None:
            return None
        started = self._clock()
        try:
            archive = export_from_content_store(
                content,
                cast("BinaryIO", spool),
                image=self._image_descriptor(reference, deadline),
                base=self._image_descriptor(base_image, deadline),
                reference=reference,
                max_bytes=max_bytes,
            )
        except CheckpointContentUnavailable as exc:
            logger.warning(
                "sandbox checkpoint falls back to image save",
                extra={"event": "sandbox_checkpoint_content_unavailable", "detail": str(exc)},
            )
            spool.restart()
            return None
        durations["export"] = self._elapsed_ms(started)
        return archive

    def restore(
        self,
        sandbox_id: str,
        restore: CheckpointRestore,
        *,
        download: Callable[..., None],
        max_bytes: int,
        deadline: float,
    ) -> str:
        """Make ``restore``'s checkpoint a local image and return its name.

        An image this host already holds under the checkpoint's name came from this same path, or is
        the original commit, and is reused.
        """
        return self._load(
            self._checkpoint_reference(sandbox_id, restore),
            restore.base_image,
            lambda output: download(
                sandbox_id=sandbox_id,
                key=restore.object_key,
                version_id=restore.version_id,
                size=restore.size_bytes,
                sha256=restore.sha256,
                output=output,
                deadline=deadline,
            ),
            size_bytes=restore.size_bytes,
            max_bytes=max_bytes,
            deadline=deadline,
        )

    def local_checkpoint(
        self, sandbox_id: str, restore: CheckpointRestore, *, deadline: float
    ) -> str | None:
        """The name of the image :meth:`restore` would reuse, or ``None`` if it has to load one."""
        reference = self._checkpoint_reference(sandbox_id, restore)
        return reference if self._image_present(reference, deadline) else None

    @staticmethod
    def _checkpoint_reference(sandbox_id: str, restore: CheckpointRestore) -> str:
        """The image name of a checkpoint, refused if this host release cannot restore it."""
        try:
            restore.require_supported()
        except ValueError as exc:
            raise SandboxCheckpointError(str(exc)) from exc
        return checkpoint_image_reference(sandbox_id, restore.checkpoint_id)

    def local_environment(self, snapshot: EnvironmentSnapshotRef, *, deadline: float) -> str | None:
        """The name of the image :meth:`load_environment` would reuse, or ``None``."""
        reference = snapshot_image_reference(snapshot.owner, snapshot.snapshot_id)
        return reference if self._image_present(reference, deadline) else None

    def load_environment(
        self,
        snapshot: EnvironmentSnapshotRef,
        *,
        download: Callable[..., None],
        max_bytes: int,
        deadline: float,
    ) -> str:
        """Make an installation snapshot a local image and return its name.

        It is loaded under the one name the snapshot may have, so its archive cannot retag another
        image.
        """
        return self._load(
            snapshot_image_reference(snapshot.owner, snapshot.snapshot_id),
            snapshot.base_image,
            lambda output: download(
                owner=snapshot.owner,
                snapshot_id=snapshot.snapshot_id,
                key=snapshot.object_key,
                version_id=snapshot.version_id,
                size=snapshot.size_bytes,
                sha256=snapshot.sha256,
                output=output,
                deadline=deadline,
            ),
            size_bytes=snapshot.size_bytes,
            max_bytes=max_bytes,
            deadline=deadline,
        )

    def remove_environment_image(self, owner: str, snapshot_id: str) -> None:
        """Drop a deleted snapshot's local image, if this host has it."""
        self._remove_image(snapshot_image_reference(owner, snapshot_id))

    def environment_images(self) -> list[str]:
        """The snapshot ids of the installation snapshot images this host holds."""
        try:
            listed = self._run(
                [
                    self._docker,
                    "image",
                    "ls",
                    "--format",
                    "{{.Tag}}",
                    "--filter",
                    f"reference={SNAPSHOT_IMAGE_REPOSITORY}/*:*",
                ],
                capture_output=True,
                text=True,
                timeout=_IMAGE_REMOVE_TIMEOUT_S,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SandboxCheckpointError("snapshot images could not be listed") from exc
        if listed.returncode != 0:
            raise SandboxCheckpointError("snapshot images could not be listed")
        return sorted({tag for tag in listed.stdout.split() if valid_snapshot_id(tag)})

    def _load(
        self,
        reference: str,
        base_image: str,
        download_into: Callable[[IO[bytes]], None],
        *,
        size_bytes: int,
        max_bytes: int,
        deadline: float,
    ) -> str:
        if self._image_present(reference, deadline):
            return reference
        if not self._image_present(base_image, deadline):
            pulled = self._run(
                [self._docker, "image", "pull", "--quiet", base_image],
                capture_output=True,
                text=True,
                timeout=min(_PULL_TIMEOUT_S, self._remaining(deadline)),
                check=False,
            )
            if pulled.returncode != 0:
                raise SandboxCheckpointError("sandbox image could not be pulled for restore")
        base_layers = self.base_layers(base_image, deadline)
        if not base_layers:
            # Read from this host's Docker, so it says nothing of the archive.
            raise SandboxCheckpointError("restore needs the sandbox image's layers")
        self.spool_dir()
        # For the object as downloaded and as checked. A refusal says nothing of the archive.
        _require_room(2 * size_bytes, directory=self._spool_dir)
        # Unnamed: the spool directory is durable, and a process killed mid-restore runs no cleanup.
        with (
            tempfile.TemporaryFile(dir=self._spool_dir, prefix="restore-") as downloaded,
            tempfile.TemporaryFile(dir=self._spool_dir, prefix="restore-") as prepared,
        ):
            try:
                download_into(downloaded)
            except SandboxArchiveDownloadCut as exc:
                raise SandboxCheckpointError(str(exc)) from exc
            except SandboxArchiveDownloadError as exc:
                raise CheckpointArchiveInvalid(str(exc)) from exc
            downloaded.flush()
            downloaded.seek(0)
            try:
                prepare_restore_archive(
                    downloaded,
                    prepared,
                    reference=reference,
                    base_layers=base_layers,
                    max_bytes=max_bytes,
                )
            except (SandboxCheckpointError, tarfile.TarError) as exc:
                raise CheckpointArchiveInvalid(str(exc)) from exc
            prepared.flush()
            prepared.seek(0)
            self._load_checked(prepared, reference, deadline)
        return reference

    def _load_checked(self, prepared: IO[bytes], reference: str, deadline: float) -> None:
        """Load an archive whose content was checked, so that a failure is this host's."""
        try:
            loaded = self._run(
                [self._docker, "image", "load", "--quiet"],
                stdin=prepared,
                capture_output=True,
                text=True,
                timeout=min(_LOAD_TIMEOUT_S, self._remaining(deadline)),
                check=False,
            )
            present = loaded.returncode == 0 and self._image_present(reference, deadline)
        except (subprocess.TimeoutExpired, SandboxCheckpointError) as exc:
            raise CheckpointNotLoaded("sandbox checkpoint was not loaded in time") from exc
        if not present:
            if any(reason in loaded.stderr.lower() for reason in _DISK_FULL):
                raise CheckpointHasNoRoom("Docker has no room for the sandbox checkpoint")
            raise CheckpointNotLoaded("sandbox checkpoint could not be loaded")

    def _image_present(self, image: str, deadline: float) -> bool:
        inspected = self._run(
            [self._docker, "image", "inspect", "--format", "{{.Id}}", image],
            capture_output=True,
            text=True,
            timeout=min(_IMAGE_REMOVE_TIMEOUT_S, self._remaining(deadline)),
            check=False,
        )
        return inspected.returncode == 0

    def _image_descriptor(self, image: str, deadline: float) -> dict[str, Any]:
        """Ask Docker which manifest or index an image is, as containerd stores it."""
        inspected = self._run(
            [self._docker, "image", "inspect", "--format", "{{json .Descriptor}}", image],
            capture_output=True,
            text=True,
            timeout=min(_IMAGE_REMOVE_TIMEOUT_S, self._remaining(deadline)),
            check=False,
        )
        if inspected.returncode != 0:
            raise CheckpointContentUnavailable("image descriptor is unavailable")
        try:
            descriptor = json.loads(inspected.stdout)
        except ValueError as exc:
            raise CheckpointContentUnavailable("image descriptor is not JSON") from exc
        return _descriptor_of(descriptor, "image")

    def base_layers(self, base_image: str, deadline: float) -> frozenset[str]:
        """Every layer digest ``base_image`` has on this host, remembered per image."""
        with self._base_lock:
            cached = self._base_layers.get(base_image)
        if cached is not None:
            return cached
        content = self._content_store()
        if content is not None:
            try:
                found = _walk_manifests(
                    [self._image_descriptor(base_image, deadline)], content.read
                )
            except CheckpointContentUnavailable:
                found = []
            layers = frozenset(
                layer for _digest, manifest in found for layer in _manifest_layers(manifest)
            )
            if layers:
                with self._base_lock:
                    self._base_layers[base_image] = layers
                return layers
        return self._base_image_layers(base_image, deadline, {})

    def _base_image_layers(
        self,
        base_image: str,
        deadline: float,
        durations: dict[str, int],
        retry: RunningRetry | None = None,
    ) -> frozenset[str]:
        with self._base_lock:
            cached = self._base_layers.get(base_image)
            if cached is not None:
                return cached
            started = self._clock()
            process = self._popen(
                [self._docker, "image", "save", base_image],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            try:
                assert process.stdout is not None
                stdout = process.stdout
                layers = self._read_before_deadline(
                    process,
                    deadline,
                    lambda: read_base_layers(stdout),
                    "sandbox image scan failed",
                    retry,
                )
            finally:
                self._reap(process)
            if not layers:
                raise SandboxCheckpointError("sandbox image has no layers")
            self._base_layers[base_image] = layers
            durations["base_scan"] = self._elapsed_ms(started)
            return layers

    def _export(
        self,
        reference: str,
        spool: BoundedDigestWriter,
        base_layers: frozenset[str],
        max_bytes: int,
        deadline: float,
        retry: RunningRetry | None,
    ) -> CheckpointArchive:
        process = self._popen(
            [self._docker, "image", "save", reference],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        try:
            assert process.stdout is not None
            stdout = process.stdout
            return self._read_before_deadline(
                process,
                deadline,
                lambda: export_checkpoint_archive(
                    stdout,
                    cast("BinaryIO", spool),
                    base_layers=base_layers,
                    max_bytes=max_bytes,
                ),
                "sandbox checkpoint export failed",
                retry,
            )
        finally:
            self._reap(process)

    def _read_before_deadline(
        self,
        process: subprocess.Popen[bytes],
        deadline: float,
        read: Callable[[], _T],
        message: str,
        retry: RunningRetry | None,
    ) -> _T:
        """Consume a child's output and exit status, or kill it at the deadline.

        It is killed too when ``retry`` is told to stop, which then fails with some error.
        """
        with _Watchdog(process, self._remaining(deadline), retry) as watchdog:
            try:
                result = read()
                self._wait(process, deadline, message)
            except (tarfile.TarError, EOFError, OSError, SandboxCheckpointError) as exc:
                if watchdog.fired.is_set():
                    raise SandboxCheckpointError("sandbox checkpoint deadline expired") from exc
                if isinstance(exc, SandboxCheckpointError):
                    raise
                raise SandboxCheckpointError(message) from exc
        if watchdog.fired.is_set():
            raise SandboxCheckpointError("sandbox checkpoint deadline expired")
        return result

    def _wait(self, process: subprocess.Popen[bytes], deadline: float, message: str) -> None:
        try:
            returncode = process.wait(timeout=self._remaining(deadline))
        except subprocess.TimeoutExpired as exc:
            raise SandboxCheckpointError("sandbox checkpoint deadline expired") from exc
        if returncode != 0:
            raise SandboxCheckpointError(message)

    @staticmethod
    def _reap(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is None:
            process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=10)
        if process.stdout is not None:
            process.stdout.close()

    def remove_unused_images(self, namespace: str) -> None:
        """Remove the checkpoint images of ``namespace`` that no container uses.

        For a manager's start, before it captures or restores anything: one killed during either
        left its image behind. A committed image keeps its container's labels.
        """
        try:
            images = self._listed(
                "image",
                "ls",
                "--filter",
                f"reference={CHECKPOINT_IMAGE_REPOSITORY}/*:*",
                "--filter",
                f"label={CHAT_NAMESPACE_LABEL}={namespace}",
                "--format",
                "{{.Repository}}:{{.Tag}}",
            )
            if not images:
                return
            used = self._listed("container", "ls", "--all", "--no-trunc", "--format", "{{.Image}}")
        except (OSError, subprocess.SubprocessError, SandboxCheckpointError) as exc:
            logger.warning(
                "leftover sandbox checkpoint images could not be listed",
                extra={
                    "event": "sandbox_checkpoint_image_list_failed",
                    "error_type": type(exc).__name__,
                },
            )
            return
        for reference in sorted(images - used):
            logger.info(
                "removing a sandbox checkpoint image left by an earlier sandbox manager",
                extra={"event": "sandbox_checkpoint_image_left", "image": reference},
            )
            self._remove_image(reference)

    def _listed(self, *command: str) -> set[str]:
        """The lines a Docker listing prints."""
        listed = self._run(
            [self._docker, *command],
            capture_output=True,
            text=True,
            timeout=_IMAGE_LIST_TIMEOUT_S,
            check=False,
        )
        if listed.returncode != 0:
            raise SandboxCheckpointError("Docker listing failed")
        return set(listed.stdout.split())

    def _room_to_go_on(self, going_on: Callable[[], None]) -> None:
        """Whether an export may spool more: its disk has room, and nothing told it to stop."""
        going_on()
        # The host's state can be on another disk than Docker's data.
        _require_room(directory=self._spool_dir)

    def _remove_late_images(self) -> None:
        """Remove the images that Docker finished after their commit had been given up."""
        for reference, until in list(self._late_images.items()):
            try:
                there = self._image_present(reference, self._clock() + _IMAGE_REMOVE_TIMEOUT_S)
            except (OSError, subprocess.SubprocessError):
                continue
            if self._remove_image(reference) if there else self._clock() >= until:
                self._late_images.pop(reference, None)

    def _remove_image(self, reference: str) -> bool:
        try:
            removed = self._run(
                [self._docker, "image", "rm", reference],
                capture_output=True,
                text=True,
                timeout=_IMAGE_REMOVE_TIMEOUT_S,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            removed = None
        if removed is None or removed.returncode != 0:
            logger.warning(
                "sandbox checkpoint image could not be removed",
                extra={"event": "sandbox_checkpoint_image_remove_failed"},
            )
            return False
        return True

    def _remaining(self, deadline: float) -> float:
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise SandboxCheckpointError("sandbox checkpoint deadline expired")
        return remaining

    def _elapsed_ms(self, started: float) -> int:
        return max(0, round((self._clock() - started) * 1000))

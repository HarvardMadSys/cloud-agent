"""Build a bounded, deterministic archive of one chat-sandbox lifecycle point.

The inputs are Docker archive streams, which stay nested tar payloads: this module neither extracts
them nor treats their member names as host paths, so an inner symlink or traversal name stays inert.
Any future restore path must validate an inner archive before extracting it.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
import tempfile
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, BinaryIO, Literal, Protocol, cast

from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

ArchivePhase = Literal["initial", "final"]

_FORMAT_NAME = "cloud-agent-stopped-sandbox"
_FORMAT_VERSION = 1


@dataclass(frozen=True)
class _PathArchive:
    container_path: str
    archive_path: str
    optional: bool = False


@dataclass(frozen=True)
class _SpooledArchive:
    spec: _PathArchive
    stream: BinaryIO
    size_bytes: int
    sha256: str


class ArchiveFetcher(Protocol):
    """Callback that streams one container path into a caller-owned sink."""

    def __call__(
        self,
        path: str,
        destination: BinaryIO,
        *,
        max_bytes: int,
    ) -> int:
        """Write one bounded Docker archive stream and return bytes written."""
        ...


# Fixed names are part of the security boundary: a caller cannot turn a container path into an
# outer-tar traversal name.
_PATH_ARCHIVES = (
    _PathArchive("/workspace", "paths/workspace.tar"),
    _PathArchive("/agent-state", "paths/agent-state.tar"),
    _PathArchive(
        "/home/agent/.freeinference-platform",
        "paths/freeinference-platform.tar",
        optional=True,
    ),
)


def _no_check() -> None:
    return None


class BoundedDigestWriter:
    """A write-only sink that hashes every byte and refuses a write past its limits.

    ``limits`` pairs a byte ceiling with the message a write past it is refused with. ``check`` runs
    around every call, so an elapsed deadline stops a long copy between writes. ``source`` names
    what writes to the sink and ``what`` what it spools, for error messages.
    """

    def __init__(
        self,
        stream: BinaryIO,
        *,
        limits: Sequence[tuple[int, str]],
        what: str,
        source: str,
        check: Callable[[], None] = _no_check,
    ) -> None:
        self._stream = stream
        self._limits = tuple(limits)
        self._what = what
        self._source = source
        self._check = check
        self._digest = hashlib.sha256()
        self.size = 0

    def write(self, chunk: bytes | bytearray | memoryview) -> int:
        """Write and hash ``chunk``, unless it would take the total past a limit."""
        self._check()
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise SandboxError(f"{self._source} wrote non-bytes data")
        projected = self.size + len(chunk)
        for maximum, message in self._limits:
            if projected > maximum:
                raise ArchiveExportTooLarge(message)
        written = self._stream.write(chunk)
        self._check()
        if written != len(chunk):
            raise OSError(f"short write while spooling {self._what}")
        self._digest.update(chunk)
        self.size = projected
        return written

    def flush(self) -> None:
        """Flush the underlying stream."""
        self._check()
        self._stream.flush()
        self._check()

    def tell(self) -> int:
        """Return the underlying stream's position."""
        self._check()
        return self._stream.tell()

    def restart(self) -> None:
        """Empty the stream, and start the size and digest over, for a write begun again."""
        self._check()
        self._stream.seek(0)
        self._stream.truncate()
        self._digest = hashlib.sha256()
        self.size = 0

    @property
    def sha256(self) -> str:
        """Return the digest of every byte written so far."""
        return self._digest.hexdigest()


def _fetch_archive(
    fetch_archive: ArchiveFetcher,
    spec: _PathArchive,
    stream: BinaryIO,
    *,
    prior_total: int,
    max_member_bytes: int,
    max_total_bytes: int,
) -> tuple[int, str] | None:
    writer = BoundedDigestWriter(
        stream,
        limits=(
            (
                max_member_bytes,
                f"sandbox path archive {spec.container_path!r} exceeds the "
                f"{max_member_bytes}-byte member limit",
            ),
            (
                max_total_bytes - prior_total,
                f"sandbox path archives exceed the {max_total_bytes}-byte total limit",
            ),
        ),
        what="a sandbox path archive",
        source="sandbox archive fetch callback",
    )
    try:
        reported_size = fetch_archive(
            spec.container_path,
            cast("BinaryIO", writer),
            max_bytes=max_member_bytes,
        )
    except FileNotFoundError as exc:
        if spec.optional and writer.size == 0:
            return None
        if spec.optional:
            raise SandboxError(
                f"optional sandbox path archive {spec.container_path!r} disappeared after "
                "streaming bytes"
            ) from exc
        raise SandboxError(
            f"required sandbox path archive {spec.container_path!r} is missing"
        ) from exc
    except SandboxError:
        raise
    except Exception as exc:
        raise SandboxError(
            f"sandbox path archive {spec.container_path!r} could not be fetched: {exc}"
        ) from exc
    if isinstance(reported_size, bool) or not isinstance(reported_size, int):
        raise SandboxError(
            f"sandbox path archive {spec.container_path!r} reported a non-integer size"
        )
    if reported_size != writer.size:
        raise SandboxError(
            f"sandbox path archive {spec.container_path!r} reported {reported_size} bytes "
            f"after writing {writer.size}"
        )
    if writer.size == 0:
        raise SandboxError(f"sandbox path archive {spec.container_path!r} is empty")
    stream.seek(0)
    return writer.size, writer.sha256


def _tar_info(name: str, size: int, *, mode: int) -> tarfile.TarInfo:
    member = tarfile.TarInfo(name)
    member.size = size
    member.mode = mode
    member.mtime = 0
    member.uid = 0
    member.gid = 0
    member.uname = ""
    member.gname = ""
    return member


def _manifest(
    phase: ArchivePhase,
    archives: list[_SpooledArchive],
    metadata: Mapping[str, object],
) -> dict[str, object]:
    payloads = [
        {
            "archive_path": item.spec.archive_path,
            "container_path": item.spec.container_path,
            "content_type": "application/x-tar",
            "disposition": "opaque",
            "sha256": item.sha256,
            "size_bytes": item.size_bytes,
        }
        for item in archives
    ]
    return {
        "format": _FORMAT_NAME,
        "format_version": _FORMAT_VERSION,
        "metadata": metadata,
        "phase": phase,
        "payload_count": len(payloads),
        "payload_size_bytes": sum(item.size_bytes for item in archives),
        "payloads": payloads,
    }


class SpooledSandboxArchive:
    """One lifecycle point's fetched path archives, ready to be written.

    Every write at the same level produces the same bytes.
    """

    def __init__(
        self,
        phase: ArchivePhase,
        archives: list[_SpooledArchive],
        metadata: Mapping[str, object],
    ) -> None:
        self._phase = phase
        self._archives = archives
        self._metadata = metadata

    def write(self, out: BinaryIO, *, compression_level: int) -> None:
        """Write the deterministic ``tar.gz`` bundle to ``out``.

        A failure can leave a partial bundle, which the caller must discard. The spool can be
        written again.
        """
        manifest = _manifest(self._phase, self._archives, self._metadata)
        manifest_bytes = (
            json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
                "ascii"
            )
            + b"\n"
        )
        try:
            # tarfile's ``w:gz`` shorthand would stamp the bundle with wall-clock time.
            with (
                gzip.GzipFile(
                    filename="",
                    mode="wb",
                    compresslevel=compression_level,
                    fileobj=out,
                    mtime=0,
                ) as compressed,
                tarfile.open(
                    fileobj=compressed,
                    mode="w|",
                    format=tarfile.PAX_FORMAT,
                ) as bundle,
            ):
                bundle.addfile(
                    _tar_info("manifest.json", len(manifest_bytes), mode=0o444),
                    io.BytesIO(manifest_bytes),
                )
                for item in self._archives:
                    item.stream.seek(0)
                    bundle.addfile(
                        _tar_info(item.spec.archive_path, item.size_bytes, mode=0o400),
                        item.stream,
                    )
        except (OSError, tarfile.TarError) as exc:
            raise SandboxError(f"sandbox archive bundle could not be written: {exc}") from exc


@contextmanager
def spool_sandbox_archive(
    *,
    phase: ArchivePhase,
    fetch_archive: ArchiveFetcher,
    metadata: Mapping[str, object],
    max_member_bytes: int,
    max_total_bytes: int,
) -> Iterator[SpooledSandboxArchive]:
    """Fetch, bound, hash and spool the path archives of one lifecycle point.

    An ``initial`` point is ``/workspace`` alone. The platform path of a ``final`` one may be
    missing; every other path is required.
    """
    with ExitStack() as stack:
        archives: list[_SpooledArchive] = []
        total = 0
        selected = _PATH_ARCHIVES[:1] if phase == "initial" else _PATH_ARCHIVES
        for spec in selected:
            stream = cast(
                "BinaryIO",
                stack.enter_context(tempfile.TemporaryFile(prefix="sandbox-archive-")),
            )
            fetched = _fetch_archive(
                fetch_archive,
                spec,
                stream,
                prior_total=total,
                max_member_bytes=max_member_bytes,
                max_total_bytes=max_total_bytes,
            )
            if fetched is None:
                continue
            size, sha256 = fetched
            total += size
            archives.append(
                _SpooledArchive(
                    spec=spec,
                    stream=stream,
                    size_bytes=size,
                    sha256=sha256,
                )
            )
        yield SpooledSandboxArchive(phase, archives, metadata)

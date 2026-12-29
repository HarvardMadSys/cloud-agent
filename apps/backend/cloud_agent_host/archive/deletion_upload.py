"""Send a sandbox deletion's archive to S3 in parts.

The control plane begins the multipart upload, signs a request for each part, and completes the
upload. This host only sends the parts it is given requests for, so it needs no S3 credential and
cannot make the object appear.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import time
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit

from cloud_agent_host.archive.sandbox_archive_presigned import (
    FRESH_MARGIN_S,
    PresignedS3ArchiveClient,
    S3ArchiveError,
    S3ArchiveUnreachable,
    SignedArchiveRequest,
)
from cloud_agent_host.session_lifecycle import SessionLeaseLost
from cloud_agent_shared.log_context import carry
from cloud_agent_shared.sandbox_archive_settings import MIB

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from pathlib import Path

    import httpx

logger = logging.getLogger(__name__)

#: The largest archive takes 6,400 of these, and S3 allows 10,000 parts.
ARCHIVE_PART_BYTES: Final = 16 * MIB
#: Parts in flight at once. Each stays in memory until S3 answers it.
_PART_WORKERS: Final = 8


@dataclass(frozen=True)
class PartChecksums:
    """The size an archive is split at, and each part's SHA-256 as S3 writes it, in base64."""

    part_bytes: int
    part_sha256s: list[str]

    def range_of(self, number: int, size_bytes: int) -> tuple[int, int]:
        """The offset and length of part ``number``, counted from 1, of ``size_bytes``."""
        start = (number - 1) * self.part_bytes
        return start, min(self.part_bytes, size_bytes - start)


def archive_checksums(chunks: Iterable[bytes], part_bytes: int) -> tuple[str, PartChecksums]:
    """Return an archive's SHA-256 and its parts', reading it once."""
    whole = hashlib.sha256()
    part, room = hashlib.sha256(), part_bytes
    parts: list[str] = []
    for chunk in chunks:
        whole.update(chunk)
        rest = memoryview(chunk)
        while rest:
            taken, rest = rest[:room], rest[room:]
            part.update(taken)
            room -= len(taken)
            if not room:
                parts.append(b64encode(part.digest()).decode())
                part, room = hashlib.sha256(), part_bytes
    if room < part_bytes:
        parts.append(b64encode(part.digest()).decode())
    return whole.hexdigest(), PartChecksums(part_bytes, parts)


def _part_sha256(part: bytes) -> str:
    return b64encode(hashlib.sha256(part).digest()).decode()


def _read_range(pieces: Sequence[bytes | Path], start: int, length: int) -> bytes:
    """Return ``length`` bytes at ``start`` of the archive its ``pieces`` make up."""
    read: list[bytes] = []
    for piece in pieces:
        size = len(piece) if isinstance(piece, bytes) else piece.stat().st_size
        if start < size and length:
            if isinstance(piece, bytes):
                taken = piece[start : start + length]
            else:
                with piece.open("rb") as stream:
                    stream.seek(start)
                    taken = stream.read(min(length, size - start))
            read.append(taken)
            length -= len(taken)
        start = max(0, start - size)
    return b"".join(read)


class _GivenRequests:
    """Answers the archive client's signing calls with the requests the control plane sent."""

    def __init__(self, requests: Mapping[int, SignedArchiveRequest]) -> None:
        self._requests = requests

    def sign(
        self, bucket: str, operations: Sequence[Mapping[str, Any]]
    ) -> list[SignedArchiveRequest]:
        """Return the request given for each operation's part."""
        return [self._requests[operation["part_number"]] for operation in operations]

    def close(self) -> None:
        """Hold nothing to release."""


def check_part_requests(
    requests: Mapping[int, SignedArchiveRequest], checksums: PartChecksums, size_bytes: int
) -> None:
    """Refuse a request not bound to exactly the length and SHA-256 of one of the archive's parts."""
    for number, request in requests.items():
        parsed = urlsplit(request.url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("sandbox archive upload requires HTTPS presigned URLs")
        if not 1 <= number <= len(checksums.part_sha256s):
            raise ValueError("sandbox archive upload names a part the archive does not have")
        if {name.lower(): value for name, value in request.headers.items()} != {
            "content-length": str(checksums.range_of(number, size_bytes)[1]),
            "x-amz-checksum-sha256": checksums.part_sha256s[number - 1],
        }:
            raise ValueError("sandbox archive upload headers must bind checksum and size")


def send_parts(
    pieces: Sequence[bytes | Path],
    requests: Mapping[int, SignedArchiveRequest],
    checksums: PartChecksums,
    size_bytes: int,
    *,
    deadline: float,
    stopped: Callable[[], bool],
    transport: httpx.BaseTransport | None = None,
) -> dict[int, str]:
    """Send the parts ``requests`` were signed for; return the ETag of each one S3 accepted.

    A part S3 refused or never got is left out, and so is one not begun by ``deadline``, when its
    request is about to expire: the control plane signs those again. S3 checks each body against the
    SHA-256 its request is signed with. ``stopped`` ends the parts being sent too.

    Raises:
        SessionLeaseLost: The archive on disk is not what was hashed, so no attempt can send it.

    """

    def send(number: int) -> tuple[int, str] | None:
        if stopped() or time.monotonic() >= deadline:
            return None
        body = _read_range(pieces, *checksums.range_of(number, size_bytes))
        try:
            answer = client.upload_part(
                # The signed URL names the object; the client only asks that these are given.
                Bucket="",
                Key="",
                PartNumber=number,
                Body=body,
                ContentLength=len(body),
                ChecksumSHA256=checksums.part_sha256s[number - 1],
            )
        except (S3ArchiveError, S3ArchiveUnreachable) as exc:
            logger.warning("Sandbox archive part %d was not stored: %s", number, exc)
            if _part_sha256(body) != checksums.part_sha256s[number - 1]:
                raise SessionLeaseLost("prepared sandbox archive changed on disk") from None
            return None
        return (number, str(answer["ETag"])) if answer.get("ETag") else None

    with (
        contextlib.closing(
            PresignedS3ArchiveClient(_GivenRequests(requests), transport=transport, stopped=stopped)
        ) as client,
        ThreadPoolExecutor(_PART_WORKERS, thread_name_prefix="sandbox-archive-part") as workers,
    ):
        return dict(sent for sent in workers.map(carry(send), sorted(requests)) if sent is not None)


def upload_deadline(requests: Mapping[int, SignedArchiveRequest]) -> float:
    """When requests received now are too close to their expiry to begin another part."""
    return (
        time.monotonic() + min(request.expires_in for request in requests.values()) - FRESH_MARGIN_S
    )

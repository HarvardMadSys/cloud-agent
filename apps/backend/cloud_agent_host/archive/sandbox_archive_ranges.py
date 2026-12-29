"""Download one object version as parallel byte ranges, each into its place in a file.

One S3 stream reads roughly 50 to 100 MB/s, 20 to 40 s for a GiB that a restore waits for. A range
whose stream breaks is fetched again, and the digest covers every byte before anything reads the
file.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, BinaryIO, Final

from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.log_context import carry

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: Smaller objects are read in one stream.
RANGED_DOWNLOAD_MIN_BYTES: Final = 64 * 1024 * 1024
RANGE_BYTES: Final = 16 * 1024 * 1024
RANGE_WORKERS: Final = 8
#: The S3 client retries a request that fails, but not a stream that breaks after its headers.
RANGE_ATTEMPTS: Final = 3
_CHUNK_BYTES: Final = 1024 * 1024
_CONTENT_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+)")


class RangeMismatch(SandboxError):
    """The object is not the one the receipt names: fetching again cannot help."""


class RangeTruncated(SandboxError):
    """A range's stream ended early; it is fetched again until its attempts run out."""


class _Stopped(SandboxError):
    """Another range failed first, and its failure is the one reported."""


def download_ranges(
    get_range: Callable[..., Mapping[str, Any]],
    *,
    fd: int,
    size: int,
    sha256: str,
    pinned: bool,
    check_deadline: Callable[[], None],
    what: str,
) -> None:
    """Write the object's ``size`` bytes into ``fd`` from offset 0, then check ``sha256``.

    ``get_range(Range=...)`` reads one range, of the exact version when ``pinned``. Without a
    version, the ranges after the first are read only while the object keeps the first one's ETag,
    so a replaced object is never mixed in. Raises ``RangeMismatch`` for an object that is not the
    receipt's, and a range's last error once it has failed ``RANGE_ATTEMPTS`` times.
    """
    starts = list(range(0, size, RANGE_BYTES))
    condition: dict[str, str] = {}
    if not pinned:
        etag = _fetch(get_range, fd, 0, size, condition, check_deadline, what)
        condition = {"IfMatch": etag} if etag else {}
    failed = threading.Event()
    #: What stopped the download, recorded before ``failed`` is set.
    causes: list[BaseException] = []

    def check() -> None:
        if failed.is_set():
            raise _Stopped(f"{what} download stopped")
        check_deadline()

    def fetch(start: int) -> None:
        try:
            _fetch(get_range, fd, start, size, condition, check, what)
        except _Stopped:
            raise
        except BaseException as exc:
            causes.append(exc)
            failed.set()
            raise

    hasher = hashlib.sha256()
    with ThreadPoolExecutor(max_workers=RANGE_WORKERS, thread_name_prefix="s3-range") as pool:
        pending = [
            (start, pool.submit(carry(fetch), start)) for start in starts[0 if pinned else 1 :]
        ]
        try:
            if not pinned:
                _hash(fd, hasher, 0, size, check_deadline)
            for start, future in pending:
                future.result()
                _hash(fd, hasher, start, size, check_deadline)
        except BaseException as exc:
            failed.set()
            for _start, future in pending:
                future.cancel()
            # The range waited on may only have been stopped by a later one's failure.
            if isinstance(exc, _Stopped) and causes:
                raise causes[0] from None
            raise
    check_deadline()
    if hasher.hexdigest() != sha256:
        raise RangeMismatch(f"{what} object does not match its digest")


def planned_ranges(size: int) -> list[str]:
    """The ``Range`` of each request a pinned download of ``size`` bytes makes, retries aside."""
    return [_range_header(start, size) for start in range(0, size, RANGE_BYTES)]


def _range_header(start: int, size: int) -> str:
    return f"bytes={start}-{min(start + RANGE_BYTES, size) - 1}"


def _fetch(
    get_range: Callable[..., Mapping[str, Any]],
    fd: int,
    start: int,
    size: int,
    condition: dict[str, str],
    check: Callable[[], None],
    what: str,
) -> str:
    """Write the range at ``start`` in its place, again after a broken stream; its ETag."""
    attempt = 1
    while True:
        check()
        try:
            return _write_range(get_range, fd, start, size, condition, check, what)
        except (RangeMismatch, _Stopped):
            raise
        except Exception as exc:
            if _precondition_failed(exc):
                raise RangeMismatch(f"{what} object changed while it downloaded") from None
            if attempt == RANGE_ATTEMPTS:
                raise
            attempt += 1


def _write_range(
    get_range: Callable[..., Mapping[str, Any]],
    fd: int,
    start: int,
    size: int,
    condition: dict[str, str],
    check: Callable[[], None],
    what: str,
) -> str:
    end = min(start + RANGE_BYTES, size) - 1
    response = get_range(Range=_range_header(start, size), **condition)
    body = response["Body"]
    offset = start
    try:
        matched = _CONTENT_RANGE.fullmatch(str(response.get("ContentRange") or ""))
        if matched is None or tuple(map(int, matched.groups())) != (start, end, size):
            raise RangeMismatch(f"{what} object is not the size its receipt names")
        if response.get("ContentLength") not in (None, end - start + 1):
            raise RangeMismatch(f"{what} object returned a range of the wrong size")
        while offset <= end:
            check()
            chunk = memoryview(body.read(min(_CHUNK_BYTES, end - offset + 1)))
            if not chunk:
                raise RangeTruncated(f"{what} range ended early")
            while chunk:
                written = os.pwrite(fd, chunk, offset)
                offset += written
                chunk = chunk[written:]
        if body.read(1):
            raise RangeMismatch(f"{what} object returned more than the range asked for")
    finally:
        body.close()
    return str(response.get("ETag") or "")


def _precondition_failed(exc: Exception) -> bool:
    """Whether S3 refused a range's ``If-Match``."""
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return False
    status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    return (response.get("Error") or {}).get("Code") == "PreconditionFailed" or status == 412


def _hash(fd: int, hasher: Any, start: int, size: int, check: Callable[[], None]) -> None:
    """Fold the range at ``start``, as written, into ``hasher``."""
    end = min(start + RANGE_BYTES, size)
    while start < end:
        check()
        chunk = os.pread(fd, min(_CHUNK_BYTES, end - start), start)
        if not chunk:
            raise RangeTruncated("downloaded range is shorter than was written")
        hasher.update(chunk)
        start += len(chunk)


def empty_file(output: BinaryIO) -> int | None:
    """The descriptor of ``output`` when it is an empty regular file open to read and write.

    Ranges are written at their offsets and read back to be hashed, which a file open to append or
    only to write does not allow.
    """
    try:
        fd = output.fileno()
    except (AttributeError, OSError, ValueError):
        return None
    observed = os.fstat(fd)
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    if (
        not stat.S_ISREG(observed.st_mode)
        or observed.st_size
        or output.tell()
        or flags & os.O_ACCMODE != os.O_RDWR
        or flags & os.O_APPEND
    ):
        return None
    return fd

"""The sink a checkpoint is spooled to: it counts and hashes its bytes, and holds them to limits."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, BinaryIO

from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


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

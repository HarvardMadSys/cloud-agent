"""How much of a turn's log goes in one request from its host."""

from __future__ import annotations

from typing import Final

#: The most records of one upload. A turn's last one can tell of thousands of processes.
MAX_UPLOAD_RECORDS: Final = 1_000
#: The most bytes of records that a host puts together. A larger record goes alone.
MAX_UPLOAD_BYTES: Final = 256 * 1024

"""A conversation's ``/uploads``: what it holds, and the archive that fills it.

The claim path decides it with the same query under the conversation's lock;
a test asserts on the outcome with this read.
"""

from __future__ import annotations

import io
from typing import Any

from cloud_agent.attachments.models import current_uploads
from cloud_agent.storage._sql.attachments import THREAD_UPLOADS_SQL
from cloud_agent_shared.git.source_archive import (
    DEFAULT_MAX_UPLOAD_ARCHIVE_BYTES,
    write_upload_archive,
)


async def thread_uploads(pool: Any, *, thread_id: str) -> list[dict[str, Any]]:
    """The newest upload at each path of the conversation."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(THREAD_UPLOADS_SQL, thread_id)
    return current_uploads([dict(row) for row in rows])


def build_upload_archive(
    files: list[tuple[str, bytes]],
    *,
    max_bytes: int = DEFAULT_MAX_UPLOAD_ARCHIVE_BYTES,
) -> bytes:
    """The archive ``write_upload_archive`` streams, in memory."""
    buffer = io.BytesIO()
    write_upload_archive(files, buffer, max_bytes=max_bytes)
    return buffer.getvalue()

"""A checkpoint receipt as a host reports it, for the checkpoint receipt tests.

:func:`checkpoint` is a receipt for one sandbox, captured at :data:`CAPTURED`.
"""

from datetime import UTC, datetime
from typing import Any

CAPTURED = datetime(2026, 10, 13, 12, tzinfo=UTC)


def checkpoint(sandbox: str, **changes: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "checkpoint_id": "c" * 32,
        "sandbox_id": sandbox,
        "generation": 1,
        "container_id": f"container-{sandbox}",
        "base_image": "sha256:" + "b" * 64,
        "runtime_id": "claude-code",
        "runtime_version": "2.1.220",
        "object_key": "cloud-agent/sandbox/v2/" + "d" * 64 + "/g1/" + "c" * 32 + ".oci.tar",
        "version_id": "version-1",
        "sha256": "e" * 64,
        "size_bytes": 4096,
        "new_layer_bytes": 2048,
        "layer_count": 3,
        "created_at": CAPTURED.isoformat(),
        "members": [{"thread_id": "athr", "last_settled_job_id": "ajob"}],
        "durations_ms": {"commit": 10, "export": 20, "upload": 30},
        "format_version": 1,
    }
    values.update(changes)
    return values

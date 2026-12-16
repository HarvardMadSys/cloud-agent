"""A checkpoint receipt as a host reports it, for the checkpoint receipt tests.

:func:`checkpoint` is a receipt for one sandbox, captured at :data:`CAPTURED`,
at the key its sandbox, generation and id name unless a change names another.
"""

from datetime import UTC, datetime
from typing import Any

from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key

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
    values.setdefault(
        "object_key",
        checkpoint_object_key(
            sandbox_id=values["sandbox_id"],
            generation=values["generation"],
            checkpoint_id=values["checkpoint_id"],
        ),
    )
    return values

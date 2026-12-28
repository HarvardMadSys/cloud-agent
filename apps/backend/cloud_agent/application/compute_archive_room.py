"""Whether the replacement has room for the archives that a move copies last."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.external.compute_provider import ProviderError

if TYPE_CHECKING:
    from cloud_agent.application.compute_rotation import ComputeRotation

logger = get_logger(__name__)

#: Kept free on the replacement's system disk for the system itself.
_SPARE_BYTES = 2 * 1024**3
_GIB = 1024**3


async def archives_fit(
    rotation: ComputeRotation,
    operation: dict[str, Any],
    allocation: dict[str, Any],
    slot: dict[str, Any],
    candidate: dict[str, Any],
) -> bool:
    """Block the move while the old Host still serves, if its archives do not fit.

    They go to the replacement's system disk. Without this check the last copy fails after the
    Host was stopped, and fails again on every later try.
    """
    if operation["result"].get("source_stopping"):
        return True
    source, _, _ = rotation._source(operation, allocation, slot)
    target, _, _ = rotation._target(operation, candidate)
    try:
        room = await rotation.bootstrap.archive_room(source, target, host=slot["host"])
    except ProviderError as exc:
        # The next step uses the same connections, and says what is wrong with them.
        logger.warning(
            "compute_rotation_archive_room_unknown",
            extra={"operation_id": operation["id"], "reason": exc.code},
        )
        return True
    if not room.needed_bytes or room.needed_bytes + _SPARE_BYTES <= room.free_bytes:
        return True
    await rotation._block(
        operation,
        slot,
        "replacement_disk_full",
        f"The old server holds {room.needed_bytes / _GIB:.1f} GiB of archives that have to move "
        f"along, and the replacement has {room.free_bytes / _GIB:.1f} GiB free on its system "
        "disk. The Host keeps running on the old server. Retry once the archives are uploaded, "
        "or cancel the move and choose a node type with a larger system disk.",
    )
    return False

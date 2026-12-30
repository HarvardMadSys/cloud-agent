"""Whether the replacement has room for the archives that a move copies last."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute.compute_clock import moment, now
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.ports.external.host_bootstrap import ArchiveRoom, LeftArchives, TransferResult
from cloud_agent.providers.compute.keep_scripts import KEPT

if TYPE_CHECKING:
    from datetime import datetime

    from cloud_agent.application.compute.compute_rotation import ComputeRotation
    from cloud_agent.application.compute.compute_steps import OperationSteps

logger = get_logger("cloud_agent.application.compute_archive_room")

#: Kept free on the replacement's system disk for the system itself, beside large archives.
_SPARE_BYTES = 2 * 1024**3
_GIB = 1024**3
_LOOK_AGAIN_SECONDS = 60
#: So many sandboxes are named in one alert.
_NAMED = 5


async def resume_claims(
    steps: OperationSteps, operation: dict[str, Any], slot: dict[str, Any]
) -> None:
    """Let the old Host take new work again.

    A run cut short between two writes must never leave ``hold_set`` with claims open. So the
    pause is stored before that mark and lifted after it, and lifted here whatever the mark says.
    """
    await steps.checkpoint(operation, operation["step"], {"hold_set": False})
    await steps.repository.set_rotation_hold(
        host=slot["host"],
        allocation_id=operation["allocation_id"],
        source_id=operation["id"],
        scope=None,
        **steps.fence(operation),
    )


async def archives_fit(
    rotation: ComputeRotation,
    operation: dict[str, Any],
    allocation: dict[str, Any],
    slot: dict[str, Any],
    candidate: dict[str, Any],
) -> bool:
    """Whether the move can stop the old Host; if its archives do not fit, wait or block first.

    They go to the replacement's system disk. Without this check the last copy fails after the
    Host was stopped, and fails again on every later try. Most of them leave the old server within
    minutes, once they are stored, so the move looks again until its lease leaves no more time. Then
    it goes on, and the last copy takes what fits (``archive_budget``).
    """
    result = operation["result"]
    if result.get("source_stopping"):
        return True
    room = await _room(rotation, operation, allocation, slot, candidate)
    if room is None or not _missing(room.needed_bytes, room):
        if result.get("archive_room") or result.get("archive_budget") is not None:
            await rotation.steps.checkpoint(
                operation, operation["step"], {"archive_room": None, "archive_budget": None}
            )
        return True
    expires = moment(allocation.get("expires_at"))
    until = rotation.switch_deadline(expires) if expires is not None else None
    if _missing(room.lasting_bytes, room):
        await _give_up(rotation, operation, slot, room)
        return False
    if until is not None and now() >= until:
        # The old server and everything on it would end with the lease.
        budget = max(0, room.free_bytes - _SPARE_BYTES - room.lasting_bytes)
        await rotation.steps.checkpoint(operation, operation["step"], {"archive_budget": budget})
        return True
    await _wait(rotation, operation, slot, candidate, room, expires, until)
    return False


async def _room(
    rotation: ComputeRotation,
    operation: dict[str, Any],
    allocation: dict[str, Any],
    slot: dict[str, Any],
    candidate: dict[str, Any],
) -> ArchiveRoom | None:
    """What the servers say; without an answer, what they said last about this replacement."""
    source, _, _ = rotation._source(operation, allocation, slot)
    target, _, _ = rotation._target(operation, candidate)
    try:
        return await rotation.bootstrap.archive_room(source, target, host=slot["host"])
    except ProviderError as exc:
        logger.warning(
            "compute_rotation_archive_room_unknown",
            extra={"operation_id": operation["id"], "reason": exc.code},
        )
    last = operation["result"].get("archive_room") or {}
    if last.get("candidate") != candidate["id"]:
        # No shortfall is known. The next step uses the same connections, and says what is wrong.
        return None
    return ArchiveRoom.model_validate(last["room"])


def _missing(size: int, room: ArchiveRoom) -> int:
    """How many bytes the replacement lacks to take archives of this size."""
    return max(0, size + min(size, _SPARE_BYTES) - room.free_bytes)


def _figures(room: ArchiveRoom) -> str:
    return (
        f"The old server holds {room.needed_bytes / _GIB:.1f} GiB of archives that have to move "
        f"along, and the replacement has {room.free_bytes / _GIB:.1f} GiB free on its system disk"
    )


async def _wait(
    rotation: ComputeRotation,
    operation: dict[str, Any],
    slot: dict[str, Any],
    candidate: dict[str, Any],
    room: ArchiveRoom,
    expires: datetime | None,
    until: datetime | None,
) -> None:
    """Look again later. The old Host works on, until a new turn could outlast its lease."""
    late = expires is not None and now() >= await rotation._drain_deadline(slot["host"], expires)
    if not late:
        await resume_claims(rotation.steps, operation, slot)
    missing = f"{_missing(room.needed_bytes, room) / _GIB:.1f} GiB"
    since = (operation["result"].get("archive_room") or {}).get("since") or now().isoformat()
    days = (now() - (moment(since) or now())).days
    limit = f" by {until:%Y-%m-%d %H:%M} UTC" if until is not None else ""
    await rotation.steps.alert(
        operation,
        "compute_rotation_waits_for_disk",
        host=slot["host"],
        reason=f"{missing} missing on the replacement's system disk, needed{limit or ' to go on'}",
        # Every day, since the replacement costs money; when the lease is about to end; and for the
        # end of an extended lease.
        mark=f"compute_rotation_waits_for_disk:{until if late else days}",
    )
    leaves = " Then the move leaves behind what does not fit." if until is not None else ""
    paused = " New work is paused." if late else " The Host keeps working on the old server."
    await rotation.steps.wait(
        operation,
        "waiting_for_disk",
        f"{_figures(room)}, {missing} too little. Waiting for archives to be stored{limit}."
        + leaves
        + paused,
        result={
            "archive_room": {
                "candidate": candidate["id"],
                "room": room.model_dump(mode="json"),
                "since": since,
            }
        },
        retry=_LOOK_AGAIN_SECONDS,
    )


async def _give_up(
    rotation: ComputeRotation,
    operation: dict[str, Any],
    slot: dict[str, Any],
    room: ArchiveRoom,
) -> None:
    """Block while the old Host still serves: files that never leave it do not fit."""
    missing = f"{_missing(room.lasting_bytes, room) / _GIB:.1f} GiB"
    await rotation._block(
        operation,
        slot,
        "replacement_disk_full",
        f"{_figures(room)}. The {room.lasting_bytes / _GIB:.1f} GiB of them that stay for good "
        f"need {missing} more. The Host keeps running on the old server. Cancel the move and "
        "choose a node type with a larger system disk.",
    )


async def _tell_about_copy(
    steps: OperationSteps, operation: dict[str, Any], slot: dict[str, Any], copied: TransferResult
) -> str:
    """Alert about what the last copy could not take over; what the operation says of it."""
    said = []
    for event, text in (
        ("compute_rotation_archives_left", _archives_left(copied.left)),
        ("compute_rotation_containers_missing", _containers_missing(copied)),
    ):
        if text:
            said.append(text)
            mark = f"{event}:{operation['result']['candidate']['id']}"
            await steps.alert(operation, event, host=slot["host"], reason=text, mark=mark)
    return " ".join(said)


def _named(ids: tuple[str, ...]) -> str:
    more = len(ids) - _NAMED
    return ", ".join(ids[:_NAMED]) + (f" and {more} more" if more > 0 else "")


def _containers_missing(copied: TransferResult) -> str:
    said = ""
    if copied.put_back:
        said = (
            "The old server had lost sandbox containers. Their chats go on with the files of an "
            f"earlier copy, without later changes: {_named(tuple(i[:12] for i in copied.put_back))}."
        )
    if copied.aside:
        said += (
            " The old server had lost sandbox containers that Docker on the new server could not "
            f"take back. Their files are there, below /var/lib/containerd/{KEPT}: "
            f"{_named(tuple(i[:12] for i in copied.aside))}. Deleting such a chat deletes them, and an "
            "archive made at its deletion does not contain them."
        )
    if copied.gone:
        said += (
            " The old server had lost sandbox containers that the new server does not have either: "
            f"{_named(tuple(i[:12] for i in copied.gone))}."
        )
        if copied.classic_store:
            said += (
                " Docker there uses the overlay2 storage driver, with which a move cannot keep "
                "them from an earlier copy."
            )
    return said.strip()


def _archives_left(left: LeftArchives) -> str:
    parts = []
    if left.first:
        named = f" ({_named(left.sandbox_ids)})" if left.sandbox_ids else ""
        parts.append(
            f"{left.first} first archives{named}, {left.first_bytes / _GIB:.1f} GiB, which are "
            "lost with it"
        )
    if left.packed:
        parts.append(f"{left.packed} archives of deleted chats, which are packed again")
    if not parts:
        return ""
    return f"Left on the old server for lack of disk space: {'; '.join(parts)}."


async def last_copy(
    rotation: ComputeRotation,
    operation: dict[str, Any],
    allocation: dict[str, Any],
    slot: dict[str, Any],
    candidate: dict[str, Any],
) -> dict[str, Any]:
    """Copy the stopped Host's last changes; answer what the operation keeps of it.

    The old Host deleted sandboxes until it was stopped, after the containers to keep were listed.
    What was deleted by now is not kept, nor what lies aside of a deleted sandbox. A deletion
    requested from now on is carried out by the Host once it runs on the new server, which has the
    container then.
    """
    result = operation["result"]
    recorded = await rotation.repository.recorded_containers(host=slot["host"])
    source, _, _ = rotation._source(operation, allocation, slot)
    target, profile, intent = rotation._target(operation, candidate)
    aside = await rotation.bootstrap.containers_aside(target)
    alive = await rotation.repository.undeleted_sandboxes(set(aside.values())) if aside else set()
    copied = await rotation.bootstrap.transfer(
        source,
        target,
        profile,
        intent,
        final=True,
        room=result.get("archive_budget"),
        keep=tuple(sorted(recorded & set(result.get("keep_containers") or ()))),
        deleted=tuple(name for name, sandbox in aside.items() if sandbox not in alive),
    )
    return {
        "final_copied": True,
        "final_copy_seconds": copied.seconds,
        "final_copy_bytes": copied.bytes_transferred,
        "copy_notes": await _tell_about_copy(rotation.steps, operation, slot, copied),
    }

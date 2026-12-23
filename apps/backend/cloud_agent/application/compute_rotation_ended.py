"""End or hold a node move whose old server has ended.

The old server's machine is gone, so nothing more can be copied from it and the Host
cannot go back to it. The replacement may then hold the last copy of the Host's files,
and it is never released without an administrator having been told so.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute_clock import moment, now
from cloud_agent.domain.compute import (
    SOURCE_ENDED_COPY_KEPT,
    SOURCE_SILENT_COPY_KEPT,
    LastCopyReason,
)
from cloud_agent.schemas.capacity_protocol import FRESH_AFTER_SECONDS

if TYPE_CHECKING:
    from cloud_agent.application.compute_rotation import ComputeRotation

ENDED = {"terminated", "absent"}


def has_left(server: dict[str, Any]) -> bool:
    """Whether a server ended or its release is committed.

    Nothing is done on it any more: its files go with it, and its address may soon be another
    machine's.
    """
    return server.get("observed_state") in ENDED or bool(server.get("release_committed_at"))


def _copy_started(acquire: dict[str, Any] | None) -> bool:
    """Whether a replacement may hold files of the Host, even an incomplete copy."""
    return bool(((acquire or {}).get("result") or {}).get("copy_started"))


def _last_copy(current: dict[str, Any], reason: LastCopyReason) -> dict[str, str]:
    """The move's record of the replacement that may hold the last copy (``last_copy_reason``)."""
    return {"candidate": current["id"], "reason": reason}


class EndedSource:
    """What a move does once its old server has ended, or may have."""

    def __init__(self, rotation: ComputeRotation) -> None:
        self.rotation = rotation
        self.steps = rotation.steps

    async def settle(self, operation: dict[str, Any]) -> None:
        """Settle a move whose old server ended before the replacement was verified.

        Nothing more can be copied from it and the Host cannot go back to it. No other node
        type is tried. A replacement without a copy is released. One that may hold the last
        copy of the Host's files is kept, with an alert, until an administrator decides.
        """
        result = operation["result"]
        slot = result.get("slot")
        current = result.get("candidate") or await self.rotation._unrecorded_candidate(operation)
        if current:
            current = await self.rotation._with_queued_release(operation, current)
        if current and not current.get("discard_id"):
            candidate = await self.steps.allocation(current["id"])
            acquire = await self.rotation.repository.get_operation(current["operation_id"])
            if candidate.get("observed_state") not in ENDED:
                if result.get("final_copied"):
                    await self._stay_on_replacement(operation, slot, candidate)
                    return
                if _copy_started(acquire):
                    await self.rotation._block(
                        operation,
                        slot,
                        SOURCE_ENDED_COPY_KEPT,
                        "The old server ended before its last changes were copied. The "
                        "replacement may hold the last copy of the Host's files and is kept. "
                        "Unless renewal is on, its lease ends and the copy ends with it. "
                        "Cancelling the move releases it and deletes that copy.",
                        critical=True,
                        last_copy=_last_copy(current, SOURCE_ENDED_COPY_KEPT),
                    )
                    return
            if acquire is not None and acquire["state"] == "unknown":
                await self.rotation._block_unknown_candidate(operation, slot)
                return
            if not result.get("rebound"):
                discard = await self.rotation._abandon(operation, current)
                if discard is None:
                    await self.steps.wait(
                        operation,
                        "releasing_candidate",
                        "The old server ended. Waiting to release its replacement node.",
                    )
                    return
                await self.steps.checkpoint(
                    operation,
                    "releasing_candidate",
                    {"candidate": {**current, "discard_id": discard["id"]}},
                )
        if slot is not None:
            await self.rotation.repository.set_rotation_hold(
                host=slot["host"],
                allocation_id=operation["allocation_id"],
                source_id=operation["id"],
                scope=None,
                **self.steps.fence(operation),
            )
        await self.rotation._alert(
            operation,
            "compute_rotation_failed",
            host=slot["host"] if slot else operation["allocation_id"],
            reason="source_ended",
        )
        message = "The old server ended before its Host could move."
        await self.steps.finish(
            operation,
            "failed",
            "source_ended",
            message,
            result={"blocked_reasons": [{"code": "source_ended", "message": message}]},
        )

    async def keeps_last_copy(
        self, operation: dict[str, Any], slot: dict[str, Any], current: dict[str, Any]
    ) -> bool:
        """Stop the move instead of releasing a copy the old node may no longer hold itself."""
        source = await self.steps.allocation(operation["allocation_id"])
        if source.get("observed_state") in ENDED:
            await self.settle(operation)
            return True
        # The provider reports the end of a server minutes after its machine stops answering.
        if not await self._only_copy_left(slot, current):
            return False
        await self.rotation._block(
            operation,
            slot,
            SOURCE_SILENT_COPY_KEPT,
            "The replacement failed, but the old node's Host does not answer and the "
            "replacement may hold the last copy of its files. Retry once the Host answers. "
            "Unless renewal is on, the replacement's lease ends and the copy ends with it. "
            "Cancelling the move releases the replacement and deletes that copy.",
            last_copy=_last_copy(current, SOURCE_SILENT_COPY_KEPT),
        )
        return True

    async def _only_copy_left(self, slot: dict[str, Any], current: dict[str, Any]) -> bool:
        """Whether a replacement holds files of a Host that does not answer on its old server."""
        acquire = await self.rotation.repository.get_operation(current["operation_id"])
        if not _copy_started(acquire) or has_left(await self.steps.allocation(current["id"])):
            return False
        return not await self._host_answers(slot)

    async def _host_answers(self, slot: dict[str, Any]) -> bool:
        row = await self.rotation.host_pool.get_host(host=slot["host"]) or {}
        heartbeat = moment(row.get("last_heartbeat_at"))
        return heartbeat is not None and (now() - heartbeat).total_seconds() <= FRESH_AFTER_SECONDS

    async def unsaid_last_copy(self, operation: dict[str, Any]) -> dict[str, str] | None:
        """The last copy at stake in a move that stops for another reason, if it is not saved yet.

        None once the old Host was stopped: such a move cannot be cancelled.
        """
        result = operation.get("result") or {}
        slot, current = result.get("slot"), result.get("candidate")
        settled = ("last_copy", "source_stopping", "source_stopped", "rebound")
        if not slot or not current or any(result.get(key) for key in settled):
            return None
        if await self.rotation._queued_release(current) or not await self._only_copy_left(
            slot, current
        ):
            return None
        return _last_copy(current, SOURCE_SILENT_COPY_KEPT)

    async def forget_last_copy(self, operation: dict[str, Any], slot: dict[str, Any]) -> None:
        """Forget the last copy once the old server's Host answers: it holds everything itself."""
        if operation["result"].get("last_copy") and await self._host_answers(slot):
            await self.steps.checkpoint(operation, operation["step"], {"last_copy": None})

    async def keep_old_copy(
        self, operation: dict[str, Any], slot: dict[str, Any], candidate: dict[str, Any]
    ) -> None:
        """End a move whose replacement ended by itself before the old copy was deleted.

        The old server then holds the last copy of the Host's files, as the move copied them, or
        what is left of it when its deletion had begun. It is neither wiped nor released.
        """
        await self.rotation._alert(
            operation, "compute_rotation_failed", host=slot["host"], reason="replacement_ended"
        )
        left = (
            "The deletion of the Host's files there had begun, so they may be gone."
            if operation["result"].get("wipe_started")
            else "It holds the Host's files as they were at the move."
        )
        message = (
            f"The Host moved to {candidate['name']}, which ended before the old server was "
            f"cleaned up. The old server is kept. {left} Take what you need from it. To release it "
            "afterwards, start Docker on it if it is stopped, and remove the sandboxes and the "
            "Host's files there first."
        )
        await self.steps.finish(
            operation,
            "failed",
            "replacement_ended",
            message,
            result={"blocked_reasons": [{"code": "replacement_ended", "message": message}]},
        )

    async def _stay_on_replacement(
        self, operation: dict[str, Any], slot: dict[str, Any], candidate: dict[str, Any]
    ) -> None:
        """Stop a move that can only go forward: the replacement holds the final copy.

        The Host is bound to it at once. On the ended server its chats would be marked lost.
        """
        result = operation["result"]
        rollback = result.get("rollback") or {}
        await self.rotation.repository.rebind_slot_host(
            host=slot["host"],
            from_node_id=slot["node_id"],
            to_node_id=candidate["nodes"][0]["id"],
            **self.steps.fence(operation),
        )
        await self.steps.checkpoint(
            operation,
            "starting_target",
            {
                "rebound": True,
                "rollback": None,
                "target_started": False,
                # The name was handed back meanwhile: the credential there is revoked.
                "reenroll_target": bool(rollback.get("reenroll") or result.get("reenroll_target")),
            },
        )
        await self.rotation._block(
            operation,
            slot,
            SOURCE_ENDED_COPY_KEPT,
            "The Host did not start on the replacement, and the old server has ended. The "
            "replacement holds the only copy of the Host's files. Retry the move to start "
            "the Host there; claims stay paused until then.",
            critical=True,
        )

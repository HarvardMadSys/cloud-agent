"""End or hold a node move whose old server has ended.

The old server's machine is gone, so nothing more can be copied from it and the Host
cannot go back to it. The replacement may then hold the last copy of the Host's files,
and it is never released without an administrator having been told so.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute.compute_clock import moment, now
from cloud_agent.application.compute.compute_source_files import (
    missing_containers,
    source_holds_files,
)
from cloud_agent.domain.compute import (
    ENDING_A_COPY,
    SOURCE_ENDED_COPY_KEPT,
    SOURCE_SILENT_COPY_KEPT,
    LastCopyReason,
)
from cloud_agent.schemas.capacity_protocol import FRESH_AFTER_SECONDS

if TYPE_CHECKING:
    from datetime import datetime

    from cloud_agent.application.compute.compute_rotation import ComputeRotation
    from cloud_agent.domain.compute_scheduling import ComputeSchedulingSnapshot

ENDED = {"terminated", "absent"}
#: Said of a blocked move that still holds its Host, or keeps the last copy of an ended server.
DELETIONS_WAIT = (
    "Until the move goes on or ends, deletions of chats on this Host and erasures of their "
    "accounts wait."
)
# A chat that is being deleted or started again is recorded a moment before or after Docker has it,
# and one connection may fail. So the old server is asked this often before an administrator is.
_ASKS = 5
_ASK_AGAIN_SECONDS = 60
#: How long a move that goes on waits before it asks a server again that did not show its files.
_ASK_HOST_AFTER = timedelta(minutes=5)
#: How often an administrator hears again of a replacement that is kept, and may cost money.
_REMIND_AFTER = timedelta(days=1)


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


def _failing(
    current: dict[str, Any], failure: tuple[str, str], heartbeat: datetime | None
) -> dict[str, Any]:
    """The move's record of a replacement that failed and is not given up yet."""
    return {
        "candidate": current["id"],
        "failure": list(failure),
        "heartbeat": heartbeat.isoformat() if heartbeat else None,
    }


def _what_is_missing(missing: set[str] | None) -> str:
    if missing is None:
        return "the old server does not list its containers over SSH"
    names = sorted(name[:12] for name in missing)
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    listed = ", ".join(names[:5]) + more
    return f"the old server no longer has these containers of its chats: {listed}"


def _is_later(heartbeat: datetime | None, failing: dict[str, Any]) -> bool:
    """Whether a heartbeat arrived after the one known when the replacement failed."""
    seen = moment(failing["heartbeat"])
    return heartbeat is not None and (seen is None or heartbeat > seen)


def _reminder(move: dict[str, Any], servers: dict[str, dict[str, Any]]) -> tuple[str, str]:
    """The alert that brings a blocked move up again, and what it says."""
    ended = has_left(servers[move["allocation_id"]])
    waits = f" {DELETIONS_WAIT}" if move["holds_host"] or ended else ""
    if move["keeps_copy"]:
        return "compute_rotation_copy_kept", (
            "The replacement may hold the last copy of the Host's files and is kept, which may "
            f"cost money. Retry or cancel the move.{waits}"
        )
    replacement = servers.get((move["result"].get("candidate") or {}).get("id") or "")
    if ended and (replacement is None or has_left(replacement)):
        return "compute_rotation_blocked", (
            "The old server and its replacement have ended, and the Host's files with them. Retry "
            "the move to end it."
        )
    return "compute_rotation_blocked", (
        f"The Host is stopped until the move goes on. Retry the move.{waits}"
    )


def _copy_reminder(copy: dict[str, Any]) -> tuple[str, str]:
    """The alert that brings up a server which an ended move left with a copy."""
    return "compute_rotation_copy_kept", (
        f"A move left this server with files of the Host {copy['host']}, and it may cost money. "
        "Deletions of the Host's chats and erasures of their accounts wait until it has ended. "
        f"{ENDING_A_COPY}"
    )


class EndedSource:
    """What a move does once its old server has ended, or may have."""

    def __init__(self, rotation: ComputeRotation) -> None:
        self.rotation = rotation
        self.steps = rotation.steps
        # In memory: after a restart a reminder may come once too early.
        self._reminded: dict[str, datetime] = {}
        self._asked: dict[str, datetime] = {}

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
        await self.steps.alert(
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

    async def credential_revoked(self, slot: dict[str, Any]) -> bool:
        """Whether a forced removal during the move ended the credential on the Host's node.

        The move enrolls the Host again, on its way out, and the removal is finished after it.
        """
        row = await self.rotation.store.host_pool.get_host(host=slot["host"])
        return row is not None and not row.get("enrolled")

    async def host_removed(self, operation: dict[str, Any], allocation: dict[str, Any]) -> bool:
        """End a move whose Host was removed before it was stopped: nothing is left to move.

        The old server keeps its files, so the replacement and its copy are released, once that
        server has shown that it still has them. Until then the copy may be the last one: the move
        blocks, and a retry asks again. A removed Host sends no heartbeat that could show it.
        """
        result, hosts = operation["result"], allocation.get("hosts") or []
        if (
            len(hosts) != 1
            or any(result.get(key) for key in ("source_stopping", "source_stopped"))
            or not await self.credential_revoked(hosts[0])
        ):
            return False
        current = result.get("candidate") or await self.rotation._unrecorded_candidate(operation)
        if current:
            current = await self.rotation._with_queued_release(operation, current)
        if current and not current.get("discard_id"):
            acquire = await self.rotation.repository.get_operation(current["operation_id"])
            if acquire is not None and acquire["state"] == "unknown":
                await self.rotation._block_unknown_candidate(operation, result.get("slot"))
                return True
            if (
                _copy_started(acquire)
                and not has_left(await self.steps.allocation(current["id"]))
                and not await source_holds_files(
                    self.rotation.store, self.rotation.bootstrap, operation, allocation
                )
            ):
                await self.rotation._block(
                    operation,
                    result["slot"],
                    SOURCE_SILENT_COPY_KEPT,
                    "The Host was removed, and its old server does not answer or no longer lists "
                    "every sandbox. The replacement may hold the last copy of the files and is "
                    "kept. Retry once the old server answers. If the move stops here again, take "
                    "what you need from the replacement and cancel the move: that releases the "
                    "replacement and deletes that copy. Unless renewal is on, the replacement's "
                    "lease ends and the copy ends with it.",
                    last_copy=_last_copy(current, SOURCE_SILENT_COPY_KEPT),
                )
                return True
            discard = await self.rotation._abandon(operation, current)
            if discard is None:
                await self.steps.wait(
                    operation,
                    "releasing_candidate",
                    "The Host was removed. Waiting to release its replacement node.",
                )
                return True
            current = {**current, "discard_id": discard["id"]}
            await self.steps.checkpoint(operation, "releasing_candidate", {"candidate": current})
        await self.rotation.repository.set_rotation_hold(
            host=hosts[0]["host"],
            allocation_id=operation["allocation_id"],
            source_id=operation["id"],
            scope=None,
            **self.steps.fence(operation),
        )
        await self.steps.finish(
            operation,
            "cancelled",
            "host_removed",
            "The Host was removed, so its server is not replaced.",
            result={"hold_set": False, "blocked_reasons": []},
        )
        return True

    async def keeps_last_copy(
        self,
        operation: dict[str, Any],
        slot: dict[str, Any],
        current: dict[str, Any],
        failure: tuple[str, str],
        *,
        restarted: bool,
    ) -> bool:
        """Stop or put off the release of a copy the old node may no longer hold itself.

        The old server's end can be what made the replacement fail, and its last heartbeat is then
        still recent. So the release waits for a heartbeat that arrives after the failure, unless
        the old Host has just been ``restarted`` and serves. A Host that answers may have lost a
        container all the same, so its server also has to list each of them.
        """
        source = await self.steps.allocation(operation["allocation_id"])
        if source.get("observed_state") in ENDED:
            await self.settle(operation)
            return True
        if not await self._holds_copy(current):
            return False
        # The provider reports the end of a server minutes after its machine stops answering.
        if await self._host_answers(slot):
            if restarted or await self._answered_since(operation, slot, current, failure):
                return await self._keeps_what_is_missing(operation, source, slot, current, failure)
            await self.steps.wait(
                operation,
                "releasing_candidate",
                "The replacement failed. Waiting for a sign that the old server still runs "
                "before its copy is deleted. Cancelling the move now deletes that copy.",
            )
            return True
        # A retry goes on with this replacement once the old Host answers.
        await self.steps.checkpoint(operation, operation["step"], {"failing": None})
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

    async def _answered_since(
        self,
        operation: dict[str, Any],
        slot: dict[str, Any],
        current: dict[str, Any],
        failure: tuple[str, str],
    ) -> bool:
        """Whether the old Host answered after the replacement failed.

        The first look saves the failure and the heartbeat known then: only a later one counts.
        Until it arrives, a cancel has to acknowledge that this may be the last copy.
        """
        heartbeat = await self._heartbeat(slot)
        failing = operation["result"].get("failing") or {}
        if failing.get("candidate") != current["id"]:
            failing = _failing(current, failure, heartbeat)
            await self.steps.checkpoint(
                operation,
                "releasing_candidate",
                {"failing": failing, "last_copy": _last_copy(current, SOURCE_SILENT_COPY_KEPT)},
            )
        return _is_later(heartbeat, failing)

    async def _keeps_what_is_missing(
        self,
        operation: dict[str, Any],
        source: dict[str, Any],
        slot: dict[str, Any],
        current: dict[str, Any],
        failure: tuple[str, str],
    ) -> bool:
        """Keep a failed replacement while the old server lacks a container it may hold.

        The failure stays saved, so a retry asks the old server again, and never goes on to a last
        copy that would delete on the replacement what the old server lacks.
        """
        missing = await missing_containers(
            self.rotation.store, self.rotation.bootstrap, operation, source
        )
        if missing == set():
            return False
        failing = operation["result"].get("failing") or {}
        if failing.get("candidate") != current["id"]:
            failing = _failing(current, failure, await self._heartbeat(slot))
        asked = int(failing.get("asked") or 0) + 1
        stops = asked >= _ASKS
        await self.steps.checkpoint(
            operation,
            "releasing_candidate",
            {
                "failing": {**failing, "asked": 0 if stops else asked},
                "last_copy": _last_copy(current, SOURCE_SILENT_COPY_KEPT),
                "last_copy_asked": True,
            },
        )
        what = _what_is_missing(missing)
        if not stops:
            await self.steps.wait(
                operation,
                "releasing_candidate",
                f"The replacement failed, and {what}. Asking again before its copy is deleted.",
                retry=_ASK_AGAIN_SECONDS,
            )
            return True
        # Sent here, with what is missing; the block then does not send it again.
        await self.steps.alert(
            operation,
            "compute_rotation_blocked",
            host=slot["host"],
            reason=f"{SOURCE_SILENT_COPY_KEPT}: {what}",
        )
        await self.rotation._block(
            operation,
            slot,
            SOURCE_SILENT_COPY_KEPT,
            f"The replacement failed, and {what}. The replacement may hold the last copy and is "
            "kept, which may cost money. Retry to ask the old server again. If the move stops here "
            "again, take what you need from the replacement and cancel the move: that releases the "
            "replacement and deletes that copy. Unless renewal is on, the replacement's lease ends "
            "and the copy ends with it.",
            last_copy=_last_copy(current, SOURCE_SILENT_COPY_KEPT),
        )
        return True

    async def remind_of_kept(self, snapshot: ComputeSchedulingSnapshot, at: datetime) -> None:
        """Alert once a day about what a move keeps.

        That is a replacement or the Host while the move is blocked, and afterwards each server it
        left with a copy.
        """
        rows = {row["id"]: row for row in snapshot.allocations}
        due = [
            (move["id"], move["updated_at"], move["allocation_id"], _reminder(move, rows))
            for move in snapshot.kept_moves
        ] + [
            (copy["id"], copy["since"], copy["id"], _copy_reminder(copy))
            for copy in snapshot.kept_copies
        ]
        ids = {key for key, *_ in due}
        self._reminded = {key: sent for key, sent in self._reminded.items() if key in ids}
        for key, told, server, (event, reason) in due:
            # It was told of when the move blocked or ended.
            last = self._reminded.get(key) or moment(told) or at
            if at - last < _REMIND_AFTER:
                continue
            self._reminded[key] = at
            await self.steps.notify(event, rows[server], reason)

    async def _holds_copy(self, current: dict[str, Any]) -> bool:
        """Whether a replacement that is still there may hold files of the Host."""
        acquire = await self.rotation.repository.get_operation(current["operation_id"])
        return _copy_started(acquire) and not has_left(await self.steps.allocation(current["id"]))

    async def _only_copy_left(self, slot: dict[str, Any], current: dict[str, Any]) -> bool:
        """Whether a replacement holds files of a Host that does not answer on its old server."""
        return await self._holds_copy(current) and not await self._host_answers(slot)

    async def _heartbeat(self, slot: dict[str, Any]) -> datetime | None:
        row = await self.rotation.store.host_pool.get_host(host=slot["host"]) or {}
        return moment(row.get("last_heartbeat_at"))

    async def _host_answers(self, slot: dict[str, Any]) -> bool:
        heartbeat = await self._heartbeat(slot)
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

    async def _shows_files_again(self, operation: dict[str, Any]) -> bool:
        """Ask the old server, now and then only: one that hangs holds up the other moves."""
        asked = self._asked.get(operation["id"])
        if asked is not None and now() - asked < _ASK_HOST_AFTER:
            return False
        self._asked[operation["id"]] = now()
        if not await source_holds_files(
            self.rotation.store,
            self.rotation.bootstrap,
            operation,
            await self.steps.allocation(operation["allocation_id"]),
        ):
            return False
        del self._asked[operation["id"]]
        return True

    async def forget_last_copy(self, operation: dict[str, Any], slot: dict[str, Any]) -> None:
        """Forget the last copy once the old server's Host answers: it holds everything itself.

        After a failure of the replacement, only a heartbeat that arrived since is an answer. When a
        cancel asked that server for the files and did not see them, it has to show them.
        """
        result = operation["result"]
        if not result.get("last_copy") or not await self._host_answers(slot):
            return
        failing = result.get("failing") or {}
        if failing.get("candidate") == result["last_copy"]["candidate"] and not _is_later(
            await self._heartbeat(slot), failing
        ):
            return
        if result.get("last_copy_asked") and not await self._shows_files_again(operation):
            return
        await self.steps.checkpoint(
            operation, operation["step"], {"last_copy": None, "last_copy_asked": None}
        )

    async def keep_old_copy(
        self, operation: dict[str, Any], slot: dict[str, Any], candidate: dict[str, Any]
    ) -> None:
        """End a move whose replacement ended by itself before the old copy was deleted.

        The old server then holds the last copy of the Host's files, as the move copied them, or
        what is left of it when its deletion had begun. It is neither wiped nor released.
        """
        await self.steps.alert(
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
            "Host's files there first. Deletions of the Host's chats and erasures of their accounts "
            "wait until it is released."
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

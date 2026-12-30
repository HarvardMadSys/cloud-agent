"""The fenced step writes and the alerts every compute workflow makes on its operation.

The reconciler and each workflow it runs (acquisition, release, retirement,
rotation) share one ``OperationSteps``, so none of them reaches into another's
internals to save a step, finish, wait or alert.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute.compute_creation_progress import (
    BOOT_TIMEOUT,
    progress_result,
    provider_name,
)
from cloud_agent.application.compute.compute_passing_errors import PASSING_ERRORS
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.providers.alert_webhook import deliver_event, webhook_saved

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


logger = get_logger("cloud_agent.application.compute_steps")

# The states an administrator's retry starts from.
_RETRIED_BY_HAND = frozenset({"blocked", "failed", "unknown"})
_FAILING = "compute_operation_failing"


def _failing_mark(cause: str) -> str:
    return f"{_FAILING}:{cause}"


def server_name(row: dict[str, Any]) -> str:
    """A server's name in an alert: its Host when it has one."""
    hosts = row.get("hosts") or []
    return str(hosts[0]["host"] if hosts else row["name"])


def name_at_provider(row: dict[str, Any]) -> str:
    """How to find a server at its provider, for a message that sends someone to look there."""
    name = (row.get("configuration") or {}).get("name") or row["name"]
    return f"{name} ({row.get('external_id')}) at {provider_name(row.get('provider_id'))}"


def _releases(operation: dict[str, Any], row: dict[str, Any] | None) -> bool:
    """Whether the server takes no work any more and only its provider still has to delete it."""
    return bool(
        row
        and operation.get("kind") == "retire"
        and row.get("release_committed_at")
        and row.get("external_id")
    )


async def _deliver(event: str, *, host: str, reason: str, effect: str = "") -> bool:
    """Log the event and send it to the webhook; whether a receiver took it."""
    details = {"host": host, "reason": reason, **({"effect": effect} if effect else {})}
    logger.warning(event, extra=details)
    try:
        await deliver_event(event, details)
    except Exception as exc:
        logger.warning(
            "compute_alert_delivery_failed",
            extra={"event": event, "error_type": type(exc).__name__},
        )
        return False
    return webhook_saved()


class OperationSteps:
    """Checkpoint, finish, wait and alert under the operation's fence, and read its allocation."""

    def __init__(self, store: Storage) -> None:
        self.repository = store.compute_resources

    @staticmethod
    def fence(operation: dict[str, Any]) -> dict[str, Any]:
        """The arguments that make a write count only for the operation's current lease."""
        return {
            "operation_id": operation["id"],
            "generation": operation["generation"],
            "worker_id": operation["worker_id"],
        }

    async def allocation(self, allocation_id: str) -> dict[str, Any]:
        """The operation's allocation; a missing one is a storage conflict."""
        row = await self.repository.get_allocation(allocation_id)
        if row is None:
            raise StorageConflict(ConflictCode.ALLOCATION_NOT_FOUND)
        return row

    async def checkpoint(
        self,
        operation: dict[str, Any],
        step: str,
        result: dict[str, Any] | None = None,
        *,
        drop: tuple[str, ...] = (),
    ) -> None:
        """Save a step and merge ``result``, first removing the ``drop`` keys."""
        if not await self.repository.checkpoint_operation(
            **self.fence(operation), step=step, result=result, drop=drop
        ):
            raise StorageConflict(ConflictCode.OPERATION_LEASE_LOST)
        operation["step"] = step
        kept = {k: v for k, v in operation.get("result", {}).items() if k not in drop}
        operation["result"] = {**kept, **(result or {})}

    async def finish(
        self,
        operation: dict[str, Any],
        state: str,
        step: str,
        message: str,
        *,
        result: dict[str, Any] | None = None,
        retry: float | None = None,
    ) -> None:
        """End this run of the operation in ``state``, to be retried in ``retry`` seconds if set."""
        if state in {"blocked", "unknown"}:
            await self._report_unattended_stop(operation, state, step, result or {})
        if (operation.get("result") or {}).get(PASSING_ERRORS):
            # Counted only while run after run ends in one.
            result = {PASSING_ERRORS: None, **(result or {})}
        if state in _RETRIED_BY_HAND and (operation.get("result") or {}).get("alerts"):
            # A retry may alert again. Cleared only with this write: if it fails, the next one
            # must not send the same alert twice.
            result = {**(result or {}), "alerts": []}
        await self.repository.finish_operation(
            **self.fence(operation),
            state=state,
            step=step,
            message=message,
            result=progress_result(operation, result),
            retry_after_seconds=retry,
        )

    async def wait(
        self,
        operation: dict[str, Any],
        step: str,
        message: str,
        *,
        result: dict[str, Any] | None = None,
        retry: float = 30,
    ) -> None:
        """Release the operation and look at it again in ``retry`` seconds."""
        await self.finish(operation, "waiting", step, message, result=result, retry=retry)

    async def alert(
        self,
        operation: dict[str, Any],
        event: str,
        *,
        host: str,
        reason: str,
        effect: str = "",
        mark: str | None = None,
    ) -> None:
        """Alert unless the operation has ``mark`` (the event by default), then mark it.

        Call it before the write that ends the run: a run cut short while it sends is claimed
        again and sends then. A delivery failure never stops the work.
        """
        mark = mark or event
        sent = list((operation.get("result") or {}).get("alerts") or [])
        if mark in sent:
            return
        await _deliver(event, host=host, reason=reason, effect=effect)
        await self.checkpoint(operation, operation["step"], {"alerts": [*sent, mark]})

    async def report_failing(self, operation: dict[str, Any], cause: str, outcome: str) -> None:
        """Alert, once for each ``cause``, that an operation does not finish without help."""
        row = await self._allocation_if_readable(operation)
        await self.alert(
            operation,
            _FAILING,
            host=server_name(row or {"name": operation["allocation_id"]}),
            reason=f"{operation['kind']} {outcome}",
            mark=_failing_mark(cause),
        )

    @staticmethod
    def untold(operation: dict[str, Any], cause: str) -> dict[str, Any]:
        """The result with which ``report_failing`` alerts about ``cause`` again."""
        mark = _failing_mark(cause)
        sent = (operation.get("result") or {}).get("alerts") or []
        return {"alerts": [other for other in sent if other != mark]} if mark in sent else {}

    async def _allocation_if_readable(self, operation: dict[str, Any]) -> dict[str, Any] | None:
        try:
            return await self.repository.get_allocation(operation["allocation_id"])
        except Exception:
            return None

    async def _report_unattended_stop(
        self, operation: dict[str, Any], state: str, step: str, result: dict[str, Any]
    ) -> None:
        """Alert that work nobody watches stopped for an administrator.

        The auto-scaling pool adds no server until its stopped acquisition or release is settled,
        unless that server only waits for its provider to delete it. A Host whose update stopped
        takes no new chats, and a server whose committed release stopped may cost money, whoever
        added it.
        """
        kind = operation.get("kind")
        if kind not in {"acquire", "retire", "upgrade"}:
            return
        row = None
        if kind != "upgrade":
            row = await self._allocation_if_readable(operation)
            if not (row or {}).get("autoscaling_owned") and not _releases(operation, row):
                return
        reasons = result.get("blocked_reasons") or []
        code = str(reasons[0].get("code")) if reasons else step
        sent = (operation.get("result") or {}).get("alerts") or []
        if code == BOOT_TIMEOUT or (
            state == "unknown" and any(mark.startswith(_FAILING) for mark in sent)
        ):
            # Reported where it was found.
            return
        outcome = "stopped as unknown" if state == "unknown" else f"stopped: {code}"
        if row is not None and _releases(operation, row):
            outcome += (
                f". Look for {name_at_provider(row)}, and delete it if it is still there: it may "
                "cost money until then"
            )
        await self.report_failing(operation, code, outcome)

    @staticmethod
    async def notify(event: str, row: dict[str, Any], reason: str) -> bool:
        """Alert about a server, with no operation to mark; whether a receiver took it."""
        return await _deliver(event, host=server_name(row), reason=reason)

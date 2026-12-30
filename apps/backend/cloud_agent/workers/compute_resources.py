"""Control-plane compute workers; browser lifetime never controls renewal."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from cloud_agent.domain.loop_passes import pass_recorder
from cloud_agent.logging_utils import get_logger
from cloud_agent.providers.compute.compute_config import poll_seconds

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.application.compute.compute_autoscale import CloudLabAutoscaler
    from cloud_agent.application.compute.compute_reconcile import ComputeReconciler

logger = get_logger(__name__)

CONCURRENCY = 4
#: Reads and renewals take seconds, while a deployment can wait an hour for running turns to end.
#: One more worker runs only these, so long operations never hold up every server's reads.
SHORT_KINDS = ("inspect", "extend")
#: One of the ``CONCURRENCY`` workers runs only these. A release updates every server at once, and
#: each update may wait for turns, while a move or a release of a server has a lease that ends.
KINDS_BESIDE_UPDATES = (*SHORT_KINDS, "acquire", "import", "retire", "rotate", "discard")


class ComputeResourceWorker:
    """Bounded workers with durable per-allocation exclusion in Postgres."""

    def __init__(
        self,
        reconciler: ComputeReconciler,
        *,
        autoscaler: CloudLabAutoscaler,
    ) -> None:
        self.reconciler = reconciler
        self.repository = reconciler.repository
        self.autoscaler = autoscaler
        self.identity = str(uuid4())

    async def run(self) -> None:
        """Run scheduling independently of long SSH deployment operations."""
        succeeded = pass_recorder()
        async with asyncio.TaskGroup() as group:
            group.create_task(self._schedule(succeeded))
            for slot in range(CONCURRENCY):
                kinds = KINDS_BESIDE_UPDATES if slot == 0 else None
                group.create_task(self._consume(f"{self.identity}:{slot}", kinds))
            group.create_task(self._consume(f"{self.identity}:short", SHORT_KINDS))

    async def _schedule(self, succeeded: Callable[[], None]) -> None:
        while True:
            failed = False
            try:
                await self.reconciler.schedule()
            except Exception as exc:
                failed = True
                logger.error("compute_scheduler_failed", extra={"error_type": type(exc).__name__})
            try:
                await self.autoscaler.reconcile()
            except Exception as exc:
                failed = True
                logger.error("compute_autoscaler_failed", extra={"error_type": type(exc).__name__})
            if not failed:
                succeeded()
            await asyncio.sleep(poll_seconds())

    async def _consume(self, worker_id: str, kinds: tuple[str, ...] | None = None) -> None:
        while True:
            try:
                operation = await self.repository.claim_operation(worker_id=worker_id, kinds=kinds)
                if operation is not None:
                    await self.execute_claimed(operation)
                    continue
            except Exception as exc:
                logger.error("compute_worker_failed", extra={"error_type": type(exc).__name__})
            await asyncio.sleep(5)

    async def execute_claimed(self, operation: dict[str, Any]) -> None:
        """Cancel local work after lease loss; checkpoints make recovery explicit."""
        execution = asyncio.create_task(self.reconciler.execute(operation))
        heartbeat = asyncio.create_task(self._heartbeat(operation, execution))
        try:
            await execution
        except asyncio.CancelledError:
            # Shutdown must propagate; a lost lease only ends this operation.
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
        except Exception as exc:
            logger.error(
                "compute_operation_failed",
                extra={"operation_id": operation["id"], "error_type": type(exc).__name__},
            )
            await self.reconciler.interrupted(operation, exc)
        finally:
            execution.cancel()
            heartbeat.cancel()
            await asyncio.gather(heartbeat, execution, return_exceptions=True)

    async def _heartbeat(self, operation: dict[str, Any], execution: asyncio.Task[None]) -> None:
        try:
            while not execution.done():
                await asyncio.sleep(20)
                valid = await self.repository.renew_operation_lease(
                    operation_id=operation["id"],
                    generation=operation["generation"],
                    worker_id=operation["worker_id"],
                )
                if not valid:
                    execution.cancel()
                    return
        except Exception:
            # Without a proven lease this process must stop starting side effects.
            execution.cancel()

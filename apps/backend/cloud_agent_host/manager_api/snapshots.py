"""Installation snapshots: capturing an environment run's container, and retiring them."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import ENVIRONMENT_TEST_LABEL
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.environment.environment_run import as_created, environment_run_spec
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.manager_api.routing import serves
from cloud_agent_host.refused_call import Refused
from cloud_agent_shared.contract.call import CONFLICT, NOT_FOUND, UNAVAILABLE
from cloud_agent_shared.contract.manager_snapshots import (
    CAPTURE_SNAPSHOT,
    DELETE_SNAPSHOTS,
    SNAPSHOT_IMAGES,
    EnvironmentSnapshotCaptureRequest,
    EnvironmentSnapshotDeleteRequest,
    EnvironmentSnapshotImages,
    EnvironmentSnapshotReceipt,
    EnvironmentSnapshotsDeleted,
)

if TYPE_CHECKING:
    from cloud_agent_host.manager_api.context import ManagerContext

logger = get_logger("cloud_agent_host.sandbox_manager")


class SnapshotRoutes:
    """What the runner asks of this host's installation snapshots."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context

    @serves(CAPTURE_SNAPSHOT)
    async def capture_installation_snapshot(
        self, body: EnvironmentSnapshotCaptureRequest
    ) -> EnvironmentSnapshotReceipt:
        """Commit and upload a stopped environment run's container, and nothing else.

        Only a container labelled as that exact run qualifies, so a runner
        cannot have a chat's workspace uploaded as someone's snapshot.
        """
        archive_controller = self._context.archive_controller
        retained_manager = self._context.retained_manager
        if archive_controller is None or retained_manager is None:
            raise Refused(CONFLICT, "snapshots are not configured here")
        spec = environment_run_spec(body.run_id, body.lease_generation, body.sandbox_image_digest)
        try:
            inspection = await self._context.endpoint_calls.run_on(
                self._context.container_pool, retained_manager.inspect, spec.container_name
            )
            if (
                inspection is None
                or inspection.container_id != body.container_id
                or inspection.labels.get(ENVIRONMENT_TEST_LABEL) != body.run_id
            ):
                raise Refused(NOT_FOUND, "environment run container not found")
            receipt = await self._context.endpoint_calls.run_on(
                self._context.archive_pool,
                archive_controller.capture_environment_snapshot,
                as_created(spec, inspection),
                inspection,
                owner=body.owner,
                snapshot_id=body.snapshot_id,
            )
        except (SandboxError, ValueError) as exc:
            raise Refused(CONFLICT, str(exc)[:300]) from exc
        return EnvironmentSnapshotReceipt.model_construct(**receipt)

    @serves(SNAPSHOT_IMAGES)
    async def environment_snapshot_images(self) -> EnvironmentSnapshotImages:
        """Name the snapshot images on this host, so the runner can ask which are retired."""
        archive_controller = self._context.archive_controller
        if archive_controller is None:
            return EnvironmentSnapshotImages.model_construct(snapshot_ids=[])
        try:
            found = await self._context.endpoint_calls.run_on(
                self._context.container_pool, archive_controller.environment_snapshot_images
            )
        except SandboxError as exc:
            raise Refused(UNAVAILABLE, str(exc)[:300]) from exc
        return EnvironmentSnapshotImages.model_construct(snapshot_ids=found)

    @serves(DELETE_SNAPSHOTS)
    async def delete_environment_snapshots(
        self, body: EnvironmentSnapshotDeleteRequest
    ) -> EnvironmentSnapshotsDeleted:
        """Drop retired snapshots' local images, and delete the stored objects named."""
        archive_controller = self._context.archive_controller
        if archive_controller is None:
            return EnvironmentSnapshotsDeleted.model_construct(deleted=[])
        deleted: list[str] = []

        def run() -> None:
            for item in body.snapshots:
                with contextlib.suppress(Exception):
                    archive_controller.remove_environment_snapshot_image(
                        item.owner, item.snapshot_id
                    )
                if item.object_key is None:
                    continue
                try:
                    archive_controller.delete_environment_snapshot(
                        owner=item.owner,
                        snapshot_id=item.snapshot_id,
                        key=item.object_key,
                        version_id=item.version_id,
                    )
                except Exception as exc:
                    # The bucket's lifecycle rule removes the object later.
                    logger.warning(
                        "environment snapshot object was not deleted",
                        extra={
                            "event": "environment_snapshot_delete_failed",
                            "snapshot_id": item.snapshot_id,
                            "error_type": type(exc).__name__,
                        },
                    )
                    continue
                deleted.append(item.snapshot_id)

        await self._context.endpoint_calls.run_on(self._context.archive_pool, run)
        return EnvironmentSnapshotsDeleted.model_construct(deleted=deleted)

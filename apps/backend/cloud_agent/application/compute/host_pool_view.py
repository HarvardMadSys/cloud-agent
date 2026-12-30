"""The runner pool as an administrator reads it, built from one repository read."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.execution_profiles import KATA_RUNTIME
from cloud_agent.domain.host_pool import HOST_ONLINE
from cloud_agent.schemas.admin_hosts import (
    AgentRunnerHost,
    ListAgentRunnerHostsResponse,
    host_setting_definitions,
)
from cloud_agent.schemas.capacity_protocol import admin_capacity_view
from cloud_agent.settings import default_execution_profile
from cloud_agent_shared.host_settings import admin_values, reported_values

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


def untrusted_without_disk_quota(row: dict[str, Any]) -> bool:
    """Whether a host that can take untrusted work reports applying no disk quota.

    Only Kata hosts take it; one that has not reported the setting is not guessed about.
    """
    if row.get("sandbox_runtime") != KATA_RUNTIME:
        return False
    applied = reported_values(row.get("settings_applied")) or {}
    return applied.get("sandbox_disk_mib") == 0


def host_item(row: dict[str, Any], *, now: datetime | None = None) -> AgentRunnerHost:
    """One pool row as the admin page shows it, its ages measured from ``now``."""
    last_seen: datetime = row["last_seen_at"]
    read_at = datetime.now(UTC) if now is None else now
    epoch = row.get("capacity_epoch")
    moving_out = row.get("removal_requested_at") is not None and bool(row.get("removal_moves_out"))
    return AgentRunnerHost(
        host=row["host"],
        active=bool(row["is_active"]),
        first_seen_at=row["first_seen_at"],
        last_seen_at=last_seen,
        seconds_since_seen=max(0.0, (read_at - last_seen).total_seconds()),
        status=row.get("status") or HOST_ONLINE,
        enrolled=bool(row.get("enrolled")),
        labels=row.get("labels") or {},
        capabilities=row.get("capabilities") or [],
        slots_total=row.get("slots_total"),
        slots_used=row.get("slots_used") or 0,
        slots_desired=row.get("slots_desired"),
        launch_error=row.get("launch_error"),
        new_sandbox_error=row.get("new_sandbox_error") or None,
        runner_version=row.get("runner_version"),
        sandbox_manager_url=row.get("sandbox_manager_url"),
        last_heartbeat_at=row.get("last_heartbeat_at"),
        drain_fence_token=row.get("drain_fence_token"),
        drain_fence_status_before=row.get("drain_fence_status_before"),
        drain_fence_active=bool(row.get("drain_fence_active")),
        drain_fence_epoch=row["drain_fence_epoch"],
        removal_pending=row.get("removal_requested_at") is not None,
        removal_moves_out=moving_out,
        sandboxes_left=int(row.get("sandboxes_left") or 0) if moving_out else None,
        sandboxes_unmovable=int(row.get("sandboxes_unmovable") or 0) if moving_out else None,
        removal_leaves_unmoved=moving_out and bool(row.get("removal_leaves_unmoved")),
        sandbox_runtime=row.get("sandbox_runtime"),
        sandbox_image_digest=row.get("sandbox_image_digest"),
        runtime_versions=row.get("runtime_versions"),
        runtime_versions_available=row.get("runtime_versions_available"),
        capacity_epoch=None if epoch is None else str(epoch),
        # Re-validated: one corrupt document costs that host its capacity numbers,
        # not the whole page.
        capacity=admin_capacity_view(
            snapshot=row.get("capacity_snapshot"),
            received_at=row.get("capacity_received_at"),
            sampled_at=row.get("capacity_sampled_at"),
            now=read_at,
        ),
        # The filter the heartbeat answer uses: only what the host would be sent.
        settings_desired=admin_values(row.get("settings_desired")),
        settings_revision=row["settings_revision"],
        settings_applied=reported_values(row.get("settings_applied")),
        settings_local=reported_values(row.get("settings_local")),
        sandbox_archive_settings_applied_revision=row.get(
            "sandbox_archive_settings_applied_revision"
        ),
        untrusted_without_disk_quota=untrusted_without_disk_quota(row),
    )


async def pool_snapshot(store: Storage) -> ListAgentRunnerHostsResponse:
    """The pool as it stands, read in one transaction.

    ``active_host`` is the policy's own value, which the claim gate enforces, and
    every age is measured from that transaction's instant.
    """
    # Before the pool, whose active host it counts too: a value may be newer than the
    # revision, never older.
    settings_revision, global_settings = await store.host_pool.host_settings()
    rows, active, selected_versions, observed_at = await store.host_pool.runner_pool()
    return ListAgentRunnerHostsResponse(
        execution_profile=default_execution_profile().value,
        hosts=[host_item(row, now=observed_at) for row in rows],
        active_host=active,
        runtime_versions=selected_versions,
        host_settings=admin_values(global_settings),
        host_settings_revision=settings_revision,
        host_setting_definitions=host_setting_definitions(),
        observed_at=observed_at,
    )

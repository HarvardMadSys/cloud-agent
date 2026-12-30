"""Host administration shared by HTTP handlers and resource orchestration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.host_pool import hash_secret, new_enroll_token
from cloud_agent.ports.errors import ConflictCode
from cloud_agent.sandbox_manager.sandbox_manager_routing import retire_sandbox_manager_hosts
from cloud_agent_shared.runtime_catalog import downloadable_runtimes

if TYPE_CHECKING:
    from collections.abc import Mapping
    from uuid import UUID

    from cloud_agent.domain.host_pool import ForceReason
    from cloud_agent.storage.assembly import Storage


class HostCommandError(Exception):
    """A public administrative refusal with the existing response semantics."""

    def __init__(self, status: int, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


#: A refused ``force``: its public code, and what is said of the host.
_FORCE_REFUSALS: dict[str, tuple[str, str]] = {
    "still_reporting": (
        ConflictCode.HOST_STILL_REPORTING,
        "reported in the last 10 minutes, so its machine is not gone. Remove it without force: "
        "it is removed once its work has ended.",
    ),
    "not_removing": (
        "removal_not_pending",
        "is not being removed any more. Remove it without force, or keep it.",
    ),
    "not_held": (
        "deployment_drain_ended",
        "is not held by a deployment any more. Remove it without force.",
    ),
}


class SandboxPlacement:
    """One global destination for new sandbox groups; existing owners stay fixed."""

    def __init__(self, store: Storage) -> None:
        self._store = store

    async def set_active(self, host: str | None, *, actor_id: str, admin_ip: str) -> None:
        """Validate and change placement atomically through the pool contract."""
        if not await self._store.host_pool.set_active_runner_host(
            host=host, actor_id=actor_id, admin_ip=admin_ip
        ):
            current = await self._store.host_pool.get_host(host=host) if host else None
            if current is not None:
                raise HostCommandError(
                    409,
                    f"{host!r} cannot accept new sandboxes while its compute resource is unavailable, expiring, or retiring.",
                )
            raise HostCommandError(
                404,
                f"No runner on {host!r} has ever polled. Start one there "
                "(deploy/host/sandbox_host.sh up) and it will appear here.",
            )


class HostCommands:
    """Run existing Host use cases independently of an HTTP request."""

    def __init__(self, store: Storage) -> None:
        self._store = store

    async def enroll_token(
        self, *, host: str, ttl_seconds: float, actor: str | None
    ) -> tuple[str, dict[str, Any]]:
        """Issue a Host-bound token; only the caller receives its plaintext."""
        token = new_enroll_token()
        issued = await self._store.host_pool.issue_enroll_token(
            token_hash=hash_secret(token), host=host, ttl_seconds=ttl_seconds, issued_by=actor
        )
        return token, issued

    async def runtime_version(
        self, *, runtime: str, version: str | None, actor_id: str, admin_ip: str
    ) -> None:
        """Select only an installed runtime."""
        if not await self._store.host_pool.set_runtime_version(
            runtime=runtime, version=version, actor_id=actor_id, admin_ip=admin_ip
        ):
            if runtime in downloadable_runtimes():
                how = (
                    "Update to it from Admin → Agents: every host downloads "
                    "and checks it, then new chats switch to it."
                )
            else:
                how = (
                    "This agent runs only the version pinned in the sandbox image: "
                    "change that pin in a reviewed change to the Dockerfile and "
                    "SHARED_SANDBOX_RUNTIME_PINS together, then redeploy."
                )
            raise HostCommandError(404, f"No host in the pool offers {runtime} {version!r}. {how}")

    async def forget(self, host: str) -> None:
        """Forget administrative history only when no retained dependencies remain."""
        outcome = await self._store.host_pool.forget_runner_host(host=host)
        if outcome == "active":
            raise HostCommandError(
                409,
                f"{host!r} is the active host. Switch to another host (or unpin) before removing it.",
                code=ConflictCode.PLACEMENT_PINNED,
            )
        if outcome == "fenced":
            raise HostCommandError(
                409,
                f"{host!r} is held by an automated deployment drain and cannot be forgotten.",
                code=ConflictCode.DEPLOYMENT_DRAIN_ACTIVE,
            )
        if outcome == "unknown":
            raise HostCommandError(404, f"Unknown runner host: {host}")
        if outcome != "deleted":
            raise HostCommandError(
                409,
                f"{host!r} still has {outcome.replace('_', ' ')}; clear those dependencies before forgetting it.",
                code=outcome,
            )
        retire_sandbox_manager_hosts([host])

    async def set_status(self, *, host: str, status: str, force: bool = False) -> None:
        """Apply the existing drain/undrain transition table."""
        outcome = await self._store.host_pool.set_host_status(host=host, status=status, force=force)
        if outcome == "unknown":
            raise HostCommandError(404, f"Unknown runner host: {host}")
        if outcome == "fenced":
            raise HostCommandError(
                409,
                f"{host!r} is held by an automated deployment drain; use its fenced release or repeat with force=true.",
            )
        if outcome == "invalid":
            current = await self._store.host_pool.get_host(host=host)
            raise HostCommandError(
                409,
                f"{host!r} is {current['status'] if current else 'unknown'!r} and cannot become {status!r}.",
            )

    async def acquire_drain_fence(
        self,
        *,
        host: str,
        expected_fence_token: UUID | None,
        expected_fence_epoch: UUID,
        fence_token: UUID,
    ) -> tuple[str, UUID]:
        """Acquire or idempotently confirm one deployment-owned drain."""
        (
            outcome,
            status_before,
            drain_fence_epoch,
        ) = await self._store.host_pool.acquire_host_drain_fence(
            host=host,
            expected_fence_token=expected_fence_token,
            expected_fence_epoch=expected_fence_epoch,
            fence_token=fence_token,
        )
        if outcome == "unknown":
            raise HostCommandError(404, f"Unknown runner host: {host}")
        if outcome == "manual":
            raise HostCommandError(
                409,
                f"{host!r} is draining without an automated owner and cannot be acquired.",
            )
        if outcome in ("stale", "released"):
            raise HostCommandError(409, f"The deployment drain ownership for {host!r} changed.")
        if outcome == "invalid":
            current = await self._store.host_pool.get_host(host=host)
            raise HostCommandError(
                409,
                f"{host!r} is {current['status'] if current else 'unknown'!r} and cannot be fenced.",
            )
        if status_before not in ("online", "draining"):
            raise HostCommandError(409, f"The deployment drain receipt for {host!r} is invalid.")
        if drain_fence_epoch is None:
            raise HostCommandError(409, f"The deployment drain epoch for {host!r} is invalid.")
        return status_before, drain_fence_epoch

    async def release_drain_fence(self, *, host: str, fence_token: UUID) -> UUID:
        """Release or idempotently confirm the exact deployment-owned drain."""
        outcome, drain_fence_epoch = await self._store.host_pool.release_host_drain_fence(
            host=host, fence_token=fence_token
        )
        if outcome == "unknown":
            raise HostCommandError(404, f"Unknown runner host: {host}")
        if outcome == "stale":
            raise HostCommandError(409, f"The deployment drain ownership for {host!r} changed.")
        if outcome == "invalid":
            current = await self._store.host_pool.get_host(host=host)
            raise HostCommandError(
                409,
                f"{host!r} is {current['status'] if current else 'unknown'!r} and cannot be released.",
            )
        if drain_fence_epoch is None:
            raise HostCommandError(409, f"The deployment drain epoch for {host!r} is invalid.")
        return drain_fence_epoch

    async def remove(
        self,
        *,
        host: str,
        force: bool = False,
        reason: ForceReason | None = None,
        allow_unmoved: bool = False,
    ) -> bool:
        """Revoke Host access without releasing any underlying machine.

        Returns whether the removal was deferred, until its sandboxes have moved and
        its running turns and environment runs end.
        """
        outcome = await self._store.host_pool.remove_host(
            host=host, force=force, reason=reason, allow_unmoved=allow_unmoved
        )
        if outcome == "unknown":
            raise HostCommandError(404, f"Unknown runner host: {host}")
        if outcome == "no_move_target":
            raise HostCommandError(
                409,
                f"No other server can take the sandboxes on {host!r} now, or the ones that wait "
                "since an earlier removal. Add another server first, then remove this one: chats "
                "whose sandbox has a checkpoint go on there. If it is removed now, they wait until "
                "another server joins, also when this one is enrolled again, and the other chats "
                "wait until it returns. Repeat with allow_unmoved=true to remove it anyway.",
                code="no_move_target",
            )
        if outcome == "checkpoints_off":
            raise HostCommandError(
                409,
                f"Checkpoints are off, so the sandboxes on {host!r} cannot move to another server. "
                "Turn them on first, then remove it. If it is removed now, some of their chats wait "
                "until this server returns, the others until checkpoints are on and another server "
                "is there. Repeat with allow_unmoved=true to remove it anyway.",
                code="checkpoints_off",
            )
        if outcome == "settings_not_applied":
            raise HostCommandError(
                409,
                f"{host!r} has not applied the latest checkpoint settings yet, so its sandboxes "
                "cannot move. Try again in a minute. Removing it now leaves them on it, and their "
                "chats cannot continue until it returns. Repeat with allow_unmoved=true to remove "
                "it anyway.",
                code="settings_not_applied",
            )
        if outcome == "cannot_move":
            raise HostCommandError(
                409,
                f"Some sandboxes on {host!r} have no checkpoint another server can restore, "
                "for example because a checkpoint failed or the server fell silent while they ran, "
                "so they cannot move. Removing it "
                "leaves them on it, and their chats cannot continue until it returns. Repeat "
                "with allow_unmoved=true to remove it anyway; the other sandboxes still move "
                "first.",
                code="cannot_move",
            )
        if outcome == "busy":
            raise HostCommandError(
                409,
                f"{host!r} is still running attempts and cannot stop taking work. Repeat with "
                "force=true&reason=gone to expire their leases now under the retained-context fail-closed policy.",
            )
        if outcome == "fenced":
            raise HostCommandError(
                409,
                f"{host!r} is held by an automated deployment drain; release it first or repeat with force=true&reason=deployment.",
                code=ConflictCode.DEPLOYMENT_DRAIN_ACTIVE,
            )
        if refusal := _FORCE_REFUSALS.get(outcome):
            code, message = refusal
            raise HostCommandError(409, f"{host!r} {message}", code=code)
        deferred = outcome in {"draining", "moving_out"}
        if not deferred:
            retire_sandbox_manager_hosts([host])
        return deferred

    async def settings(
        self, *, host: str, changes: Mapping[str, int | None], actor_id: str, admin_ip: str
    ) -> None:
        """Change one server's runtime settings."""
        if not await self._store.host_pool.set_runner_host_settings(
            host=host, changes=changes, actor_id=actor_id, admin_ip=admin_ip
        ):
            raise HostCommandError(404, f"Unknown runner host: {host}")

    async def slots(self, *, host: str, slots: int | None, actor_id: str, admin_ip: str) -> None:
        """Save the number of turns one server is asked to run at once."""
        outcome = await self._store.host_pool.set_host_slots_desired(
            host=host, slots=slots, actor_id=actor_id, admin_ip=admin_ip
        )
        if outcome == "unknown":
            raise HostCommandError(404, f"Unknown runner host: {host}")
        if outcome == "autoscaling_managed":
            raise HostCommandError(
                409,
                f"{host!r} is managed by autoscaling; its slot target is derived "
                "from fresh capacity telemetry and cannot be edited directly.",
            )

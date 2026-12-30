"""Compute deployment profiles and provider defaults."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

from cloud_agent.domain.audited_changes import audited_changes
from cloud_agent.domain.compute_values import PROVIDER_DEFAULTS
from cloud_agent.ports.compute_resources import ComputeResourceRepository
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.storage._sql.admin_audit import insert_audit_row
from cloud_agent.storage._sql.compute_admission import lock_compute_entry
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.runner_policy import lock_runner_policy
from cloud_agent.storage.repositories.compute._common import (
    ComputeRepositoryBase,
    _json,
    _optional_row,
    _row,
)

if TYPE_CHECKING:
    from collections.abc import Callable


class ProfilesMixin(ComputeRepositoryBase, ComputeResourceRepository):
    """Deployment profiles, their host releases, and provider defaults."""

    @override
    async def list_deployment_profiles(self) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT id,label,configuration,source_sha256,revision,created_at,updated_at
                FROM agent_compute_deployment_profiles ORDER BY created_at,id"""
            )
        return [_row(row) for row in rows]

    @override
    async def get_deployment_profile(self, profile_id: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            return _optional_row(
                await conn.fetchrow(
                    "SELECT * FROM agent_compute_deployment_profiles WHERE id=$1", profile_id
                )
            )

    @override
    async def save_deployment_profile(
        self,
        *,
        profile_id: str,
        label: str,
        configuration: dict[str, Any],
        source_bundle: bytes,
        source_sha256: str,
        secret_ciphertext: str,
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """INSERT INTO agent_compute_deployment_profiles
                (id,label,configuration,source_bundle,source_sha256,secret_ciphertext)
                VALUES ($1,$2,$3::jsonb,$4,$5,$6)
                ON CONFLICT DO NOTHING RETURNING *""",
                profile_id,
                label,
                _json(configuration),
                source_bundle,
                source_sha256,
                secret_ciphertext,
            )
        if row is None:
            raise StorageConflict(ConflictCode.DEPLOYMENT_PROFILE_EXISTS)
        return _row(row)

    @override
    async def remove_deployment_profile(
        self, *, profile_id: str, expected_revision: int
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_compute_entry(conn, exclusive=True)
            row = await conn.fetchrow(
                """SELECT id,label,configuration,source_sha256,revision,created_at,updated_at
                   FROM agent_compute_deployment_profiles WHERE id=$1 FOR UPDATE""",
                profile_id,
            )
            if row is None:
                raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
            if row["revision"] != expected_revision:
                raise StorageConflict(ConflictCode.REVISION_CONFLICT)
            profile = _row(row)
            refusal = await _removal_refusal(conn, profile)
            if refusal is not None:
                raise StorageConflict(refusal)
            await conn.execute(
                "DELETE FROM agent_compute_deployment_profiles WHERE id=$1", profile_id
            )
        return profile

    @override
    async def advance_host_release(
        self,
        *,
        allocation_id: str,
        previous_sha: str,
        previous_digest: str,
        deployment_sha: str,
        source_sha256: str,
        source_bundle: bytes,
        release_bundle_path: str,
        operation_id: str,
        generation: int,
        worker_id: str,
    ) -> None:
        if previous_sha == deployment_sha and previous_digest == source_sha256:
            return
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_compute_entry(conn, exclusive=True)
            await self._fence(conn, operation_id, generation, worker_id, allocation_id)
            await conn.execute(
                """UPDATE agent_compute_deployment_profiles AS profile
                SET source_bundle=$3,
                    source_sha256=$4,
                    configuration=jsonb_set(
                        configuration, '{deployment_sha}', to_jsonb($5::text), true
                    ),
                    revision=revision+1,
                    updated_at=NOW()
                WHERE configuration->>'deployment_sha'=$1
                  AND source_sha256=$2
                  AND NOT EXISTS (
                    SELECT 1 FROM agent_compute_allocations AS allocation
                    JOIN agent_compute_operations AS operation
                      ON operation.allocation_id=allocation.id
                    WHERE allocation.deployment_profile->>'id'=profile.id
                      AND operation.id<>$6
                      AND operation.kind IN ('acquire','upgrade','rotate')
                      AND operation.state IN ('pending','running','waiting','unknown')
                  )""",
                previous_sha,
                previous_digest,
                source_bundle,
                source_sha256,
                deployment_sha,
                operation_id,
            )
            # A reserved route's next member deploys from this snapshot, which names the bundle.
            await conn.execute(
                """UPDATE agent_cloudlab_autoscaling_profile_reservations AS reservation
                SET profile_snapshot=reservation.profile_snapshot
                      || jsonb_build_object('deployment_sha',$3::text,'source_sha256',$4::text),
                    updated_at=NOW()
                FROM agent_compute_deployment_profiles AS profile
                WHERE profile.id=reservation.deployment_profile
                  AND reservation.profile_snapshot->>'source_bundle'
                      ='stored-profile:'||profile.id||':bundle'
                  AND reservation.profile_snapshot->>'deployment_sha'=$1
                  AND reservation.profile_snapshot->>'source_sha256'=$2
                  AND profile.configuration->>'deployment_sha'=$3
                  AND profile.source_sha256=$4""",
                previous_sha,
                previous_digest,
                deployment_sha,
                source_sha256,
            )
            await conn.execute(
                """UPDATE agent_compute_allocations AS allocation
                SET deployment_profile=allocation.deployment_profile
                      || jsonb_build_object(
                           'deployment_sha',$3::text,'source_sha256',$4::text
                         )
                      || CASE
                           WHEN allocation.deployment_profile->>'source_bundle'
                                LIKE 'stored-profile:%'
                           THEN '{}'::jsonb
                           ELSE jsonb_build_object('source_bundle',$5::text)
                         END,
                    revision=revision+1,
                    updated_at=NOW()
                WHERE allocation.deployment_profile->>'deployment_sha'=$1
                  AND allocation.deployment_profile->>'source_sha256'=$2
                  AND allocation.release_committed_at IS NULL
                  AND COALESCE(allocation.observed_state,'') NOT IN ('terminated','absent')
                  AND NOT EXISTS (
                    SELECT 1 FROM agent_compute_operations AS operation
                    WHERE operation.allocation_id=allocation.id
                      AND operation.id<>$6
                      AND operation.kind IN ('acquire','upgrade','rotate')
                      AND operation.state IN ('pending','running','waiting','unknown')
                  )""",
                previous_sha,
                previous_digest,
                deployment_sha,
                source_sha256,
                release_bundle_path,
                operation_id,
            )
            recorded = await conn.fetchval(
                """SELECT deployment_profile->>'deployment_sha'=$2
                      AND deployment_profile->>'source_sha256'=$3
                FROM agent_compute_allocations WHERE id=$1""",
                allocation_id,
                deployment_sha,
                source_sha256,
            )
            if recorded is not True:
                raise StorageConflict(ConflictCode.HOST_RELEASE_NOT_RECORDED)

    @override
    async def activate_automatic_profiles(
        self,
        *,
        profile_ids: list[str],
        request_id: str,
        request_fingerprint: str,
    ) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_runner_policy(conn, exclusive=True)
            rows = await conn.fetch(
                "SELECT id,configuration FROM agent_compute_deployment_profiles WHERE id=ANY($1::text[]) FOR UPDATE",
                profile_ids,
            )
            if len(rows) != len(profile_ids):
                raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
            for row in rows:
                configuration = load_json(row["configuration"]) or {}
                metadata = configuration.get("automatic_setup", {})
                if (
                    metadata.get("request_id") != request_id
                    or metadata.get("fingerprint") != request_fingerprint
                ):
                    raise StorageConflict(ConflictCode.IDEMPOTENCY_CONFLICT)
            await conn.execute(
                """UPDATE agent_compute_deployment_profiles
                SET configuration=jsonb_set(configuration,'{automatic_setup,ready}','true'::jsonb),
                    revision=revision+1,updated_at=NOW()
                WHERE id=ANY($1::text[]) AND configuration #>> '{automatic_setup,ready}' = 'false'""",
                profile_ids,
            )
            await conn.execute(
                """UPDATE agent_runner_policy
                SET compute_defaults=jsonb_set(
                        compute_defaults,'{automatic_setup,completed}','true'::jsonb),
                    updated_at=NOW()
                WHERE id AND compute_defaults #>> '{automatic_setup,request,request_id}'=$1""",
                request_id,
            )

    @override
    async def compute_defaults_revision(self) -> int:
        async with self._pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT compute_defaults_revision FROM agent_runner_policy WHERE id"
            )

    @override
    async def provider_defaults(self, provider_id: str) -> dict[str, Any]:
        async with self._pool.acquire() as conn:
            stored = await conn.fetchval(
                "SELECT compute_defaults FROM agent_runner_policy WHERE id"
            )
        defaults = load_json(stored) or {}
        value = defaults.get(provider_id)
        return dict(value) if isinstance(value, dict) else {}

    @override
    async def sign_in_key(self) -> str | None:
        async with self._pool.acquire() as conn:
            named = await conn.fetchval(
                "SELECT compute_defaults ->> 'ssh_connection_id' FROM agent_runner_policy WHERE id"
            )
        return named or None

    @override
    async def set_sign_in_key(self, connection_id: str, *, actor_id: str, admin_ip: str) -> int:
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_runner_policy(conn, exclusive=True)
            status = await conn.fetchval(
                """SELECT status FROM agent_compute_connections
                   WHERE id=$1 AND provider_id='existing_ssh' FOR SHARE""",
                connection_id,
            )
            if status is None:
                raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
            if status != "verified" and await conn.fetchval(
                "SELECT enabled FROM agent_cloudlab_autoscaling_policy WHERE id"
            ):
                raise StorageConflict(ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED)
            return await _save_default(
                conn,
                "ssh_connection_id",
                connection_id,
                changes=lambda previous: audited_changes(
                    {"ssh_connection_id": previous}, {"ssh_connection_id": connection_id}
                ),
                action="agent.compute.ssh_key.set",
                actor_id=actor_id,
                admin_ip=admin_ip,
            )

    @override
    async def set_provider_defaults(
        self, provider_id: str, defaults: dict[str, Any], *, actor_id: str, admin_ip: str
    ) -> int:
        form = PROVIDER_DEFAULTS.get(provider_id)
        unset = form().model_dump(mode="json") if form else None
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_runner_policy(conn, exclusive=True)
            return await _save_default(
                conn,
                provider_id,
                defaults,
                changes=lambda previous: audited_changes(previous or {}, defaults, unset=unset),
                action=f"agent.compute.{provider_id}_defaults.set",
                actor_id=actor_id,
                admin_ip=admin_ip,
            )

    @override
    async def save_setup_request(
        self, saved: dict[str, Any], *, actor_id: str, admin_ip: str
    ) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_runner_policy(conn, exclusive=True)
            named = _named_ssh_key(saved)
            if named is not None and not await conn.fetchval(
                """SELECT 1 FROM agent_compute_connections
                   WHERE id=$1 AND provider_id='existing_ssh'""",
                named,
            ):
                raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
            await _save_default(
                conn,
                "automatic_setup",
                saved,
                changes=lambda previous: audited_changes(
                    _setup_values(previous or {}), _setup_values(saved)
                ),
                action="agent.compute.server_setup.set",
                actor_id=actor_id,
                admin_ip=admin_ip,
            )


async def _save_default(
    conn: Any,
    name: str,
    value: Any,
    *,
    changes: Callable[[Any], dict[str, Any]],
    action: str,
    actor_id: str,
    admin_ip: str,
) -> int:
    """Save one entry of the compute defaults; return their revision.

    The caller holds the runner policy lock exclusively. ``changes`` says what an administrator
    sees change from the entry replaced. Only that raises the revision and is recorded.
    """
    policy = await conn.fetchrow(
        """SELECT compute_defaults,compute_defaults_revision
           FROM agent_runner_policy WHERE id FOR UPDATE"""
    )
    current = load_json(policy["compute_defaults"]) or {}
    previous = current.get(name)
    if previous == value:
        return policy["compute_defaults_revision"]
    changed = changes(previous)
    revision = await conn.fetchval(
        """UPDATE agent_runner_policy
        SET compute_defaults=$1::jsonb,compute_defaults_revision=compute_defaults_revision+$2,
            updated_at=NOW()
        WHERE id RETURNING compute_defaults_revision""",
        _json({**current, name: value}),
        int(bool(changed)),
    )
    if changed:
        await insert_audit_row(
            conn,
            action=action,
            actor_id=actor_id,
            admin_ip=admin_ip,
            details={"revision": revision, "changes": changed},
        )
    return revision


def _setup_values(saved: dict[str, Any]) -> dict[str, Any]:
    """The inputs in Server setup's saved request; its id names the run and is no input."""
    return {key: value for key, value in saved.get("request", {}).items() if key != "request_id"}


def _named_ssh_key(saved: dict[str, Any]) -> str | None:
    """The SSH key Server setup's saved request names, at ``request.control.connection_id``."""
    request = saved.get("request")
    control = request.get("control") if isinstance(request, dict) else None
    named = control.get("connection_id") if isinstance(control, dict) else None
    return named if isinstance(named, str) else None


async def _removal_refusal(conn: Any, profile: dict[str, Any]) -> ConflictCode | None:
    """Why this setup must stay, if it must; read under the compute fence."""
    if await conn.fetchval(
        """SELECT 1 FROM agent_cloudlab_autoscaling_profile_reservations
           WHERE deployment_profile=$1
           UNION ALL
           SELECT 1 FROM agent_cloudlab_autoscaling_policy
           WHERE $1=ANY(deployment_profiles)
           LIMIT 1""",
        profile["id"],
    ):
        return ConflictCode.DEPLOYMENT_PROFILE_RESERVED
    if await conn.fetchval(
        """SELECT 1 FROM agent_compute_allocations AS allocation
           WHERE allocation.deployment_profile->>'id'=$1
             AND (allocation.observed_state NOT IN ('terminated','absent')
                  OR EXISTS (
                    SELECT 1 FROM agent_compute_operations AS operation
                    WHERE operation.allocation_id=allocation.id
                      AND operation.kind IN ('acquire','upgrade','rotate')
                      AND operation.state IN ('pending','running','waiting','unknown')))
           LIMIT 1""",
        profile["id"],
    ):
        return ConflictCode.DEPLOYMENT_PROFILE_HAS_SERVER
    automatic = profile["configuration"].get("automatic_setup")
    if automatic is None or automatic.get("ready", True):
        return None
    # The run saves the request before its setups, so this is its own.
    defaults = load_json(
        await conn.fetchval("SELECT compute_defaults FROM agent_runner_policy WHERE id")
    )
    saved = (defaults or {}).get("automatic_setup")
    request = saved.get("request") if isinstance(saved, dict) else None
    if isinstance(request, dict) and request.get("request_id") == automatic.get("request_id"):
        return ConflictCode.DEPLOYMENT_PROFILE_PENDING
    return None

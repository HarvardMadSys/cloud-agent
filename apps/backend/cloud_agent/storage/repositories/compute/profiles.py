"""Compute deployment profiles and provider defaults."""

from __future__ import annotations

from typing import Any, override

from cloud_agent.domain.compute_forms import SERVER_SETUP, SSH_KEY, flattened
from cloud_agent.domain.configuration import ConfigurationChanged, Edit, SettingsRefused
from cloud_agent.ports.compute_resources import ComputeResourceRepository
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.storage._sql.compute_admission import lock_compute_entry
from cloud_agent.storage._sql.compute_document import ComputeDocument, setup_values
from cloud_agent.storage._sql.configuration import compare, save_documents
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.runner_policy import lock_runner_policy
from cloud_agent.storage.repositories.compute._common import (
    ComputeRepositoryBase,
    _json,
    _optional_row,
    _row,
)

_CONFLICTS: dict[str, ConflictCode] = {
    "unknown_key": ConflictCode.RECORD_NOT_FOUND,
    "unverified_key": ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED,
}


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
        return await self._save_defaults(
            {SSH_KEY: connection_id}, actor_id=actor_id, admin_ip=admin_ip
        )

    @override
    async def set_provider_defaults(
        self,
        provider_id: str,
        defaults: dict[str, Any],
        *,
        actor_id: str,
        admin_ip: str,
        expected_revision: int | None = None,
    ) -> int:
        values = flattened(defaults, f"{provider_id}.")
        try:
            return await self._save_defaults(
                values, reviewed_revision=expected_revision, actor_id=actor_id, admin_ip=admin_ip
            )
        except ConfigurationChanged:
            raise StorageConflict(ConflictCode.REVISION_CONFLICT) from None

    async def _save_defaults(
        self,
        changes: dict[str, Any],
        *,
        actor_id: str,
        admin_ip: str,
        reviewed_revision: int | None = None,
    ) -> int:
        async with self._pool.acquire() as conn, conn.transaction():
            edit = Edit("compute", changes, reviewed_revision=reviewed_revision)
            return await _save(conn, edit, actor_id=actor_id, admin_ip=admin_ip)

    @override
    async def compare_setup_request(self, saved: dict[str, Any], *, reviewed_revision: int) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await compare(conn, ComputeDocument(_edit_of(saved, reviewed_revision)))

    @override
    async def save_setup_request(
        self,
        saved: dict[str, Any],
        *,
        reviewed_revision: int | None = None,
        actor_id: str,
        admin_ip: str,
    ) -> None:
        edit = _edit_of(saved, reviewed_revision)
        async with self._pool.acquire() as conn, conn.transaction():
            if edit.changes:
                await _save(conn, edit, actor_id=actor_id, admin_ip=admin_ip)
            else:
                await lock_runner_policy(conn, exclusive=True)
            named = _named_ssh_key(saved)
            if named is not None and not await conn.fetchval(
                """SELECT 1 FROM agent_compute_connections
                   WHERE id=$1 AND provider_id='existing_ssh'""",
                named,
            ):
                raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
            # The run these values are for. Its id and the commit it installs are no values.
            await conn.execute(
                """UPDATE agent_runner_policy
                SET compute_defaults=jsonb_set(compute_defaults,'{automatic_setup}',$1::jsonb),
                    updated_at=NOW()
                WHERE id""",
                _json(saved),
            )


def _edit_of(saved: dict[str, Any], reviewed_revision: int | None) -> Edit:
    """The settings that Server setup's request saves."""
    values = flattened(setup_values(saved), f"{SERVER_SETUP.name}.")
    return Edit("compute", values, reviewed_revision=reviewed_revision)


async def _save(conn: Any, edit: Edit, *, actor_id: str, admin_ip: str) -> int:
    """Save compute defaults; return their revision."""
    try:
        [saved] = await save_documents(
            conn, [ComputeDocument(edit)], actor_id=actor_id, admin_ip=admin_ip
        )
    except SettingsRefused as exc:
        code = _CONFLICTS.get(exc.refusals[0].reason)
        if code is None:
            raise
        raise StorageConflict(code) from exc
    return saved.revision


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

"""Postgres persistence for owners' model connections."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, override

import asyncpg

from cloud_agent.domain.model_connections import (
    ModelConnectionAccessEnded,
    ModelConnectionConflict,
    ModelConnectionModelTaken,
    taken_model,
)
from cloud_agent.domain.model_sign_in import ModelAccountClaim
from cloud_agent.ports.model_connections import ModelConnectionRepository
from cloud_agent.storage._sql.accounts import local_access_ended
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage.repositories.operator_models import (
    bind_operator_residency,
    read_operator_connection,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

_COLUMNS = (
    "id, user_id, name, base_url, models, api_key_ciphertext, "
    "credential_revision, config_revision, enabled, model_checks, created_at, updated_at, "
    "deleted_at"
)
#: What :meth:`PostgresModelConnectionRepository.commit_verified_update` may change.
_UPDATABLE = frozenset({"name", "base_url", "models", "api_key_ciphertext", "enabled"})
#: Changes after which a process holding the old state must not serve a turn,
#: and no model's verification describes the endpoint any more.
_ENDPOINT_COLUMNS = ("base_url", "api_key_ciphertext")
_ARRAY_COLUMNS = frozenset({"models"})


def _connection(row: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(row)
    result["models"] = list(result.get("models") or [])
    checks = load_json(result.get("model_checks"))
    result["model_checks"] = checks if isinstance(checks, dict) else {}
    return result


#: What an edit may change without a verification: removing models never adds
#: one the connection has no facts for, and neither a rename nor enabling or
#: disabling touches the endpoint.
_UNVERIFIED = frozenset({"name", "models", "enabled"})


async def _lock_admitted_local_owner(conn: asyncpg.Connection, user_id: str) -> None:
    """Fence a save against local account edits, within the caller's transaction.

    The account alone is locked before its joined admission is read: a locking JOIN can return
    the old statement snapshot after waiting on a revocation.
    """
    local = await conn.fetchval(
        "SELECT 1 FROM agent_local_accounts WHERE id = $1 FOR SHARE", user_id
    )
    if not local:
        raise ModelConnectionAccessEnded
    admitted = await conn.fetchval(
        "SELECT coalesce((SELECT has_use FROM agent_local_account_access WHERE account_id = $1), "
        "FALSE)",
        user_id,
    )
    if not admitted:
        raise ModelConnectionAccessEnded


async def _refuse_taken_models(
    conn: asyncpg.Connection, user_id: str, connection_id: str, models: list[str]
) -> None:
    """Refuse the row just written when another live connection lists one of ``models``.

    A save looks for that before it verifies as well, but verifying takes minutes, and another
    save may have ended since. The owner's saves take turns here: whichever comes second reads
    what the first committed. The lock ends with the caller's transaction, which spans no
    provider call.
    """
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
        f"agent-model-connection-models:{user_id}",
    )
    rows = await conn.fetch(
        "SELECT id, name, models FROM agent_model_connections "
        "WHERE user_id = $1 AND deleted_at IS NULL AND models && $2::text[] "
        "ORDER BY created_at, id",
        user_id,
        models,
    )
    taken = taken_model(models, [dict(row) for row in rows], other_than=connection_id)
    if taken is not None:
        raise ModelConnectionModelTaken(*taken)


def _update_sql(changes: dict[str, Any], args: list[Any]) -> tuple[list[str], list[str]]:
    """The ``SET`` list and extra ``WHERE`` terms for an edit that needs no verification.

    Judged against the row it updates, so a value sent unchanged changes nothing. Disabling
    raises the credential revision. A model list may only shrink or reorder here, and a model
    no longer listed takes its verification along.
    """
    placeholders: dict[str, str] = {}
    assignments: list[str] = []
    for column, value in changes.items():
        args.append(value)
        placeholders[column] = f"${len(args)}" + ("::text[]" if column in _ARRAY_COLUMNS else "")
        assignments.append(f"{column} = {placeholders[column]}")
    where: list[str] = []
    if "enabled" in changes:
        assignments.append(
            "credential_revision = credential_revision + "
            f"CASE WHEN enabled AND NOT {placeholders['enabled']} THEN 1 ELSE 0 END"
        )
    if "models" in changes:
        assignments.append(
            "model_checks = (SELECT COALESCE(jsonb_object_agg(key, value), '{}'::jsonb) "
            f"FROM jsonb_each(model_checks) WHERE key = ANY({placeholders['models']}))"
        )
        where.append(f"{placeholders['models']} <@ models")
    return assignments, where


class PostgresModelConnectionRepository(ModelConnectionRepository):
    """Owners' model connections, each read and written only for its owner."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    async def create_model_connection(
        self, *, user_id: str, values: dict[str, Any]
    ) -> dict[str, Any]:
        checks = {
            model: {**result, "revision": 1} for model, result in values["model_checks"].items()
        }
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock_admitted_local_owner(conn, user_id)
            try:
                row = await conn.fetchrow(
                    f"""
                    INSERT INTO agent_model_connections
                        (id, user_id, name, base_url, models, api_key_ciphertext, model_checks)
                    VALUES ($1, $2, $3, $4, $5::text[], $6, $7::jsonb)
                    RETURNING {_COLUMNS}
                    """,
                    values["id"],
                    user_id,
                    values["name"],
                    values["base_url"],
                    values["models"],
                    values["api_key_ciphertext"],
                    json.dumps(checks),
                )
            except asyncpg.UniqueViolationError as exc:
                raise ModelConnectionConflict(values["name"]) from exc
            assert row is not None
            await _refuse_taken_models(conn, user_id, row["id"], list(values["models"]))
        return _connection(row)

    @override
    async def list_model_connections(self, *, user_id: str) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT {_COLUMNS} FROM agent_model_connections
                WHERE user_id = $1 AND deleted_at IS NULL
                ORDER BY created_at, id
                """,
                user_id,
            )
        return [_connection(row) for row in rows]

    @override
    async def get_model_connection(
        self, *, user_id: str, connection_id: str
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {_COLUMNS} FROM agent_model_connections WHERE id = $1 AND user_id = $2",
                connection_id,
                user_id,
            )
        return None if row is None else _connection(row)

    @override
    async def update_model_connection(
        self, *, user_id: str, connection_id: str, changes: dict[str, Any]
    ) -> dict[str, Any] | None:
        unknown = set(changes) - _UNVERIFIED
        if unknown:
            raise ValueError(f"model connection cannot change {sorted(unknown)} unverified")
        if not changes:
            return await self.get_model_connection(user_id=user_id, connection_id=connection_id)
        args: list[Any] = [connection_id, user_id]
        assignments, where = _update_sql(changes, args)
        guard = "".join(f" AND {term}" for term in where)
        async with self._pool.acquire() as conn:
            try:
                row = await conn.fetchrow(
                    f"""
                    UPDATE agent_model_connections
                    SET {", ".join(assignments)}, updated_at = NOW()
                    WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL{guard}
                    RETURNING {_COLUMNS}
                    """,
                    *args,
                )
            except asyncpg.UniqueViolationError as exc:
                raise ModelConnectionConflict(str(changes.get("name"))) from exc
        return None if row is None else _connection(row)

    @override
    async def delete_model_connection(
        self, *, user_id: str, connection_id: str
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                UPDATE agent_model_connections
                SET deleted_at = NOW(), enabled = FALSE, api_key_ciphertext = NULL,
                    credential_revision = credential_revision + 1,
                    config_revision = config_revision + 1, model_checks = '{{}}'::jsonb,
                    updated_at = NOW()
                WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL
                RETURNING {_COLUMNS}
                """,
                connection_id,
                user_id,
            )
        return None if row is None else _connection(row)

    @override
    async def reserve_model_connection_checks(
        self, *, user_id: str, count: int, limit: int, seconds: int
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                f"agent-model-connection-check:{user_id}",
            )
            # Only the window is ever counted, so the rows before it go.
            await conn.execute(
                "DELETE FROM agent_model_connection_checks "
                "WHERE user_id = $1 AND created_at <= NOW() - make_interval(secs => $2)",
                user_id,
                seconds,
            )
            used = await conn.fetchval(
                """
                SELECT count(*) FROM agent_model_connection_checks
                WHERE user_id = $1 AND created_at > NOW() - make_interval(secs => $2)
                """,
                user_id,
                seconds,
            )
            if int(used or 0) + count > limit:
                return False
            await conn.execute(
                "INSERT INTO agent_model_connection_checks (user_id) "
                "SELECT $1 FROM generate_series(1, $2)",
                user_id,
                count,
            )
        return True

    @override
    async def claim_model_account(
        self, *, user_id: str, handle: str, seconds: int
    ) -> ModelAccountClaim | None:
        # One statement: the first claim inserts the owner's row with ``handle``,
        # and a later one takes the stored row only when no claim on it is still
        # running, so two setups at once cannot both hold it. The claim carries
        # the stored handle and its own end, which a later claim, taken only
        # after it, cannot share.
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO agent_model_account_handles AS held (user_id, handle, claimed_until)
                VALUES ($1, $2, NOW() + make_interval(secs => $3))
                ON CONFLICT (user_id) DO UPDATE
                    SET claimed_until = EXCLUDED.claimed_until
                    WHERE held.claimed_until IS NULL OR held.claimed_until <= NOW()
                RETURNING held.handle, held.claimed_until, held.identity_key,
                    held.connection_id, (xmax = 0) AS first
                """,
                user_id,
                handle,
                seconds,
            )
        if row is None:
            return None
        return ModelAccountClaim(
            handle=row["handle"],
            until=row["claimed_until"],
            identity_key=row["identity_key"],
            connection_id=row["connection_id"],
            first=row["first"],
        )

    @override
    async def record_model_account(
        self, *, user_id: str, until: datetime, identity_key: str | None, connection_id: str | None
    ) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE agent_model_account_handles SET identity_key = $3, connection_id = $4
                WHERE user_id = $1 AND claimed_until = $2
                """,
                user_id,
                until,
                identity_key,
                connection_id,
            )

    @override
    async def model_account_identity(self, *, user_id: str) -> str | None:
        async with self._pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT identity_key FROM agent_model_account_handles WHERE user_id = $1", user_id
            )

    @override
    async def replace_model_account_key(
        self, *, user_id: str, connection_id: str, base_url: str, api_key_ciphertext: str
    ) -> bool:
        async with self._pool.acquire() as conn:
            replaced = await conn.fetchval(
                """
                UPDATE agent_model_connections SET api_key_ciphertext = $4, updated_at = NOW()
                WHERE id = $1 AND user_id = $2 AND base_url = $3 AND deleted_at IS NULL
                RETURNING TRUE
                """,
                connection_id,
                user_id,
                base_url,
                api_key_ciphertext,
            )
        return bool(replaced)

    @override
    async def release_model_account(self, *, user_id: str, until: datetime) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE agent_model_account_handles SET claimed_until = NULL
                WHERE user_id = $1 AND claimed_until = $2
                """,
                user_id,
                until,
            )

    @override
    async def commit_verified_update(
        self,
        *,
        user_id: str,
        connection_id: str,
        expected: Mapping[str, Any],
        changes: dict[str, Any],
        model_checks: dict[str, dict[str, Any]],
    ) -> dict[str, Any] | None:
        unknown = set(changes) - _UPDATABLE
        if unknown:
            raise ValueError(f"model connection cannot change {sorted(unknown)}")
        endpoint = any(column in changes for column in _ENDPOINT_COLUMNS)
        revision = int(expected["config_revision"]) + (1 if endpoint else 0)
        checks = {model: {**result, "revision": revision} for model, result in model_checks.items()}
        args: list[Any] = [
            connection_id,
            user_id,
            int(expected["credential_revision"]),
            int(expected["config_revision"]),
            list(expected["models"]),
            json.dumps(checks),
            json.dumps(expected["model_checks"]),
        ]
        assignments = ["model_checks = $6::jsonb"]
        for column, value in changes.items():
            args.append(value)
            cast = "::text[]" if column in _ARRAY_COLUMNS else ""
            assignments.append(f"{column} = ${len(args)}{cast}")
        if endpoint or changes.get("enabled") is False:
            assignments.append("credential_revision = credential_revision + 1")
        if endpoint:
            assignments.append("config_revision = config_revision + 1")
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock_admitted_local_owner(conn, user_id)
            try:
                row = await conn.fetchrow(
                    f"""
                    UPDATE agent_model_connections
                    SET {", ".join(assignments)}, updated_at = NOW()
                    WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL
                      AND credential_revision = $3 AND config_revision = $4
                      AND models = $5::text[] AND model_checks = $7::jsonb
                    RETURNING {_COLUMNS}
                    """,
                    *args,
                )
            except asyncpg.UniqueViolationError as exc:
                raise ModelConnectionConflict(str(changes.get("name"))) from exc
            added = [m for m in changes.get("models", ()) if m not in expected["models"]]
            if row is not None and added:
                await _refuse_taken_models(conn, user_id, connection_id, added)
        return None if row is None else _connection(row)

    @override
    async def bind_residency(
        self,
        *,
        user_id: str,
        connection_id: str,
        revision: int,
        thread_id: str,
        generation: int,
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            current = await conn.fetchval(
                """
                SELECT credential_revision FROM agent_model_connections
                WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL AND enabled
                FOR SHARE
                """,
                connection_id,
                user_id,
            )
            if current is None or int(current) != revision:
                return False
            resident = await conn.fetchval(
                f"""
                SELECT 1 FROM agent_thread_sandbox_memberships m
                JOIN agent_threads t ON t.id = m.thread_id
                WHERE m.thread_id = $1 AND m.residency_generation = $2
                  AND m.residency_status = 'hot'
                  AND m.residency_lease_expires_at > clock_timestamp()
                  AND t.user_id = $3
                  AND NOT {local_access_ended("t.user_id")}
                FOR UPDATE OF m
                """,
                thread_id,
                generation,
                user_id,
            )
            if resident is None:
                return False
            await conn.execute(
                """
                INSERT INTO agent_model_connection_residencies
                    (thread_id, residency_generation, connection_id, credential_revision)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (thread_id) DO UPDATE
                SET residency_generation = EXCLUDED.residency_generation,
                    connection_id = EXCLUDED.connection_id,
                    credential_revision = EXCLUDED.credential_revision
                """,
                thread_id,
                generation,
                connection_id,
                revision,
            )
        return True

    @override
    async def operator_connection(self, *, connection_id: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            return await read_operator_connection(conn, connection_id)

    @override
    async def operator_context_length(self, *, connection_id: str, model: str) -> int | None:
        async with self._pool.acquire() as conn:
            length = await conn.fetchval(
                "SELECT context_length FROM agent_operator_model_limits "
                "WHERE operator_connection_id = $1 AND model = $2",
                connection_id,
                model,
            )
        return None if length is None else int(length)

    @override
    async def bind_operator_residency(
        self,
        *,
        user_id: str,
        connection_id: str,
        revision: int,
        thread_id: str,
        generation: int,
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            return await bind_operator_residency(
                conn,
                user_id=user_id,
                connection_id=connection_id,
                revision=revision,
                thread_id=thread_id,
                generation=generation,
            )

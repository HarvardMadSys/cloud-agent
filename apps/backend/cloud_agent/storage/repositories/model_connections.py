"""An owner's own model connections, and the residencies started on them."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.domain.model_connections import (
    ModelConnectionAccessEnded,
    ModelConnectionConflict,
    ModelConnectionModelTaken,
    taken_model,
)
from cloud_agent.domain.model_sign_in import ModelAccountClaim
from cloud_agent.storage._sql.accounts import local_access_ended
from cloud_agent.storage._sql.model_connections import DELETE_CONNECTION_SQL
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


class PostgresModelConnectionRepository:
    """Persist model connections per owner.

    Rows are plain dictionaries carrying ``api_key_ciphertext``; encrypting and
    decrypting is the caller's job, and a row is never answered to an owner
    as-is. Every read and write is scoped to ``user_id``: another owner's
    connection reads as missing.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def create_model_connection(
        self, *, user_id: str, values: dict[str, Any]
    ) -> dict[str, Any]:
        """Insert a verified connection; raise ``ModelConnectionConflict`` on a taken name.

        ``ModelConnectionModelTaken`` refuses a model that another of the owner's live
        connections has come to list since the save began, here and in
        :meth:`commit_verified_update`. The owner's saves take turns for that.

        ``values["model_checks"]`` maps every model to the verification the
        saving request made; nothing else creates a connection. Each is stamped
        with revision 1, the new row's. Local account admission is checked
        under its row lock through commit, so a successful verification cannot
        outlive a completed revocation: ``ModelConnectionAccessEnded`` refuses a
        revoked or suspended owner.
        """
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

    async def list_model_connections(self, *, user_id: str) -> list[dict[str, Any]]:
        """Every connection the owner has not deleted, oldest first."""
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

    async def get_model_connection(
        self, *, user_id: str, connection_id: str
    ) -> dict[str, Any] | None:
        """One of the owner's connections, deleted ones included; ``None`` otherwise.

        A tombstone is answered so a turn naming it is refused as deleted rather
        than as never having existed.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {_COLUMNS} FROM agent_model_connections WHERE id = $1 AND user_id = $2",
                connection_id,
                user_id,
            )
        return None if row is None else _connection(row)

    async def update_model_connection(
        self, *, user_id: str, connection_id: str, changes: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Rename, remove models from, enable or disable a live connection; ``None`` otherwise.

        Only a value that actually differs counts; disabling raises the
        credential revision, and a removed model's verification goes with it.
        A Base URL, a key or an added model is refused (``ValueError`` for the
        field, ``None`` for a model list that is not a subset): those need
        :meth:`commit_verified_update`.
        """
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

    async def delete_model_connection(
        self, *, user_id: str, connection_id: str
    ) -> dict[str, Any] | None:
        """Tombstone a connection and erase its key; ``None`` when there was none.

        The row stays as a tombstone for the turns that name it.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"{DELETE_CONNECTION_SQL} RETURNING {_COLUMNS}",
                connection_id,
                user_id,
            )
        return None if row is None else _connection(row)

    async def reserve_model_connection_checks(
        self, *, user_id: str, count: int, limit: int, seconds: int
    ) -> bool:
        """Atomically count ``count`` provider calls against the owner's hourly limit, or none.

        Taken before anything dials out, in one transaction under a per-owner
        advisory lock, so two replicas, or two requests on one, cannot both
        take the last slots; a request that is cancelled after this still
        counts. Owner-level: a connection is verified before it exists.
        """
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

    async def claim_model_account(
        self, *, user_id: str, handle: str, seconds: int
    ) -> ModelAccountClaim | None:
        """Take the owner's account setup for ``seconds``, or ``None`` while it is taken.

        The claim carries the owner's handle, which stands for them at a
        provider that makes accounts: the first claim stores ``handle``, and
        every later one answers the stored one. A claim already held and not
        yet expired answers ``None``.
        """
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
                    held.connection_id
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
        )

    async def record_model_account(
        self, *, user_id: str, until: datetime, identity_key: str | None, connection_id: str | None
    ) -> None:
        """Keep the provider account and the connection of the claim that ends at ``until``."""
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

    async def model_account_identity(self, *, user_id: str) -> str | None:
        """The provider account the owner's handle stands for, where that is known."""
        async with self._pool.acquire() as conn:
            return await conn.fetchval(
                "SELECT identity_key FROM agent_model_account_handles WHERE user_id = $1", user_id
            )

    async def replace_model_account_key(
        self, *, user_id: str, connection_id: str, base_url: str, api_key_ciphertext: str
    ) -> bool:
        """Give a live connection to ``base_url`` another key of the same provider.

        For a key the provider just issued itself, so nothing is verified and no revision
        rises: a turn that is running goes on, its next request with the new key.
        """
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

    async def release_model_account(self, *, user_id: str, until: datetime) -> None:
        """Give back the owner's claim that ends at ``until``, so that the next setup may start.

        A claim with another end is a later setup's, taken after this one
        expired, and stays.
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE agent_model_account_handles SET claimed_until = NULL
                WHERE user_id = $1 AND claimed_until = $2
                """,
                user_id,
                until,
            )

    async def commit_verified_update(
        self,
        *,
        user_id: str,
        connection_id: str,
        expected: Mapping[str, Any],
        changes: dict[str, Any],
        model_checks: dict[str, dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Apply an edit whose new models or endpoint were verified, if nothing moved meanwhile.

        ``expected`` is the row the verification started from. The update
        lands only while the connection is live and still at that row's
        ``credential_revision``, ``config_revision``, model list and stored
        facts: a rotation, Base URL change, disable, delete or model edit made
        during the verification wins, and ``None`` is answered with nothing
        written. The facts are compared too because a model edit raises no
        revision: removing a model and adding it back, freshly verified,
        restores the list but not the facts, and a late save must not put the
        old ones back.
        A concurrent rename does not conflict, since only ``changes`` are
        written. ``model_checks`` is the whole verified map for the new state;
        a new endpoint raises both revisions and stamps it with the new
        ``config_revision``.
        The local owner's account lock and a fresh admission check also fence
        the commit: ``ModelConnectionAccessEnded`` refuses a local owner whose
        admission was revoked or suspended during verification.
        """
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

    async def bind_residency(
        self,
        *,
        user_id: str,
        connection_id: str,
        revision: int,
        thread_id: str,
        generation: int,
    ) -> bool:
        """Record that a residency's process runs on this connection revision.

        Only for a hot, unexpired generation, and only while the connection is
        still the owner's, enabled, and at ``revision``, read under a lock a
        change to the connection waits for: either the change commits first and
        this refuses, or this commits first and the change's
        :meth:`~cloud_agent.storage.repositories.residency.PostgresResidencyRepository.end_stale_residencies`
        finds it.

        A local owner whose access has ended gets no binding, and so no key:
        the statement is the fence, as for establishing the residency itself,
        so a revocation that commits between the two hands the key to nobody.
        """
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

    async def operator_connection(self, *, connection_id: str) -> dict[str, Any] | None:
        """A connection the deployment provides, deleted ones included; ``None`` otherwise.

        Not scoped to an owner: it is every admitted owner's.
        """
        async with self._pool.acquire() as conn:
            return await read_operator_connection(conn, connection_id)

    async def operator_context_length(self, *, connection_id: str, model: str) -> int | None:
        """The context size in tokens that a provided model's provider lists, if any."""
        async with self._pool.acquire() as conn:
            length = await conn.fetchval(
                "SELECT context_length FROM agent_operator_model_limits "
                "WHERE operator_connection_id = $1 AND model = $2",
                connection_id,
                model,
            )
        return None if length is None else int(length)

    async def bind_operator_residency(
        self,
        *,
        user_id: str,
        connection_id: str,
        revision: int,
        thread_id: str,
        generation: int,
    ) -> bool:
        """Record that a residency's process runs on this provided connection revision.

        Fenced as :meth:`bind_residency` is. Nothing is kept for scanning: no
        key of the connection ever enters the sandbox.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            return await bind_operator_residency(
                conn,
                user_id=user_id,
                connection_id=connection_id,
                revision=revision,
                thread_id=thread_id,
                generation=generation,
            )

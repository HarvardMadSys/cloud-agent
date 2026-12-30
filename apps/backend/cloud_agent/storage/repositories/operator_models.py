"""Postgres persistence for the models a deployment provides, and the relay's record of their use."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.domain.model_connections import (
    ModelConnectionConflict,
    ModelConnectionModelTaken,
    taken_model,
)
from cloud_agent.domain.operator_models import ChargeOutcomeUnknown, model_prices
from cloud_agent.storage._sql.accounts import local_access_ended
from cloud_agent.storage._sql.fences import RESIDENCY_CALLER_FROM, live_residency_caller_sql
from cloud_agent.storage._sql.rows import load_json
from cloud_agent_shared.model_connections import MODEL_RELAY_CAPABILITY, is_operator_connection_id

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import date

    from cloud_agent.domain.operator_models import ModelPrices

_COLUMNS = (
    "id, name, base_url, models, enabled, api_key_ciphertext, model_checks, model_notes, "
    "config_revision, credential_revision, key_refused_at, created_at, updated_at, deleted_at"
)
#: A model's prices, as its provider's listing gave them.
_PRICES = "input_price, output_price, cache_read_price, cache_write_price"
#: What an edit may change without a verification: none of these makes the connection reach a new
#: endpoint or list a model it has no facts for.
_UNVERIFIED = frozenset({"name", "models", "enabled"})
#: What a verified edit may change.
_VERIFIED = _UNVERIFIED | {"base_url", "api_key_ciphertext"}
_ARRAY_COLUMNS = frozenset({"models"})
#: Today, as the usage table counts it.
_TODAY = "(clock_timestamp() AT TIME ZONE 'UTC')::date"


def _listed_notes(notes: str, models: str) -> str:
    """The assignment that sets ``model_notes`` to ``notes``' entries for ``models`` alone."""
    return (
        "model_notes = (SELECT COALESCE(jsonb_object_agg(key, value), '{}'::jsonb) "
        f"FROM jsonb_each({notes}) WHERE key = ANY({models}))"
    )


def _connection(row: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(row)
    result["models"] = list(result.get("models") or [])
    checks = load_json(result.get("model_checks"))
    result["model_checks"] = checks if isinstance(checks, dict) else {}
    notes = load_json(result.get("model_notes"))
    result["model_notes"] = notes if isinstance(notes, dict) else {}
    return result


def _placeholder(column: str, index: int) -> str:
    return f"${index}" + ("::text[]" if column in _ARRAY_COLUMNS else "")


async def _refuse_taken_models(
    conn: asyncpg.Connection, connection_id: str, models: list[str]
) -> None:
    """Refuse the row just written when another provided connection lists one of ``models``.

    As for an owner's connections (``repositories/model_connections.py``): saves take turns, and
    the lock ends with the caller's transaction, which spans no provider call.
    """
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended('agent-operator-model-connections', 0))"
    )
    rows = await conn.fetch(
        "SELECT id, name, models FROM agent_operator_model_connections "
        "WHERE deleted_at IS NULL AND models && $1::text[] ORDER BY created_at, id",
        models,
    )
    taken = taken_model(models, [dict(row) for row in rows], other_than=connection_id)
    if taken is not None:
        raise ModelConnectionModelTaken(*taken)


async def read_operator_connection(conn: Any, connection_id: str) -> dict[str, Any] | None:
    """One provided connection, tombstones included, or ``None``."""
    row = await conn.fetchrow(
        f"SELECT {_COLUMNS} FROM agent_operator_model_connections WHERE id = $1", connection_id
    )
    return None if row is None else _connection(row)


async def _read_owner_connection(
    conn: Any, connection_id: str, user_id: str
) -> dict[str, Any] | None:
    """An owner's own connection as the model relay reads it, tombstones included.

    Scoped to ``user_id``, the owner of the turn asking: anybody else's reads as missing.
    """
    row = await conn.fetchrow(
        """
        SELECT id, user_id, name, base_url, models, enabled, api_key_ciphertext,
               model_checks, config_revision, credential_revision, deleted_at
        FROM agent_model_connections WHERE id = $1 AND user_id = $2
        """,
        connection_id,
        user_id,
    )
    return None if row is None else _connection(row)


async def _listed_prices(conn: Any, connection_id: str) -> dict[str, ModelPrices]:
    """Each of a provided connection's models that has prices, mapped to them."""
    rows = await conn.fetch(
        f"SELECT model, {_PRICES} FROM agent_operator_model_limits "
        "WHERE operator_connection_id = $1",
        connection_id,
    )
    return {str(row["model"]): prices for row in rows if (prices := model_prices(row)) is not None}


async def bind_operator_residency(
    conn: Any,
    *,
    user_id: str,
    connection_id: str,
    revision: int,
    thread_id: str,
    generation: int,
) -> bool:
    """Stamp a residency with the provided connection revision its process starts on.

    In the caller's transaction, under the connection's row lock: a change that commits first
    refuses this, and one that commits after finds and closes the residency.
    """
    current = await conn.fetchval(
        """
        SELECT credential_revision FROM agent_operator_model_connections
        WHERE id = $1 AND deleted_at IS NULL AND enabled
        FOR SHARE
        """,
        connection_id,
    )
    if current is None or int(current) != revision:
        return False
    held = await conn.fetchval(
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
    if held is None:
        return False
    await conn.execute(
        """
        INSERT INTO agent_operator_connection_residencies
            (thread_id, residency_generation, operator_connection_id, credential_revision)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (thread_id) DO UPDATE
        SET residency_generation = EXCLUDED.residency_generation,
            operator_connection_id = EXCLUDED.operator_connection_id,
            credential_revision = EXCLUDED.credential_revision
        """,
        thread_id,
        generation,
        connection_id,
        revision,
    )
    return True


class PostgresOperatorModelRepository:
    """Provided connections, their models' prices, and what the model relay reads and records.

    Rows are plain dictionaries with the fields an owner's connection row has,
    ``api_key_ciphertext`` included; encrypting and decrypting is the caller's
    job, and a row is never answered to anyone as-is.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def list_operator_connections(self) -> list[dict[str, Any]]:
        """Every live provided connection, oldest first."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT {_COLUMNS} FROM agent_operator_model_connections
                WHERE deleted_at IS NULL ORDER BY created_at, id
                """
            )
        return [_connection(row) for row in rows]

    async def get_operator_connection(self, *, connection_id: str) -> dict[str, Any] | None:
        """One provided connection, deleted ones included; ``None`` otherwise."""
        async with self._pool.acquire() as conn:
            return await read_operator_connection(conn, connection_id)

    async def create_operator_connection(self, *, values: dict[str, Any]) -> dict[str, Any]:
        """Insert a verified, disabled connection at its first revisions.

        Raises ``ModelConnectionConflict`` on a taken name. ``ModelConnectionModelTaken`` refuses
        a model that another provided connection has come to list since the save began, here and
        in :meth:`commit_verified_operator_update`. The saves take turns for that.
        """
        checks = {
            model: {**result, "revision": 1} for model, result in values["model_checks"].items()
        }
        async with self._pool.acquire() as conn, conn.transaction():
            try:
                row = await conn.fetchrow(
                    f"""
                    INSERT INTO agent_operator_model_connections
                        (id, name, base_url, models, api_key_ciphertext, model_checks)
                    VALUES ($1, $2, $3, $4::text[], $5, $6::jsonb)
                    RETURNING {_COLUMNS}
                    """,
                    values["id"],
                    values["name"],
                    values["base_url"],
                    values["models"],
                    values["api_key_ciphertext"],
                    json.dumps(checks),
                )
            except asyncpg.UniqueViolationError as exc:
                raise ModelConnectionConflict(values["name"]) from exc
            assert row is not None
            await _refuse_taken_models(conn, row["id"], list(values["models"]))
        return _connection(row)

    async def update_operator_connection(
        self, *, connection_id: str, changes: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Apply an edit that needs no verification; ``None`` when nothing live matched.

        Renames, a model list that only shrinks, and enabling or disabling.
        Disabling raises the credential revision, so the caller's release finds
        every process started before it. A removed model takes its
        verification, its note and its prices along. Raises ``ValueError`` for
        a field that needs :meth:`commit_verified_operator_update`.
        """
        unknown = set(changes) - _UNVERIFIED
        if unknown:
            raise ValueError(f"a provided connection cannot change {sorted(unknown)} unverified")
        async with self._pool.acquire() as conn, conn.transaction():
            current = await conn.fetchrow(
                "SELECT models FROM agent_operator_model_connections "
                "WHERE id = $1 AND deleted_at IS NULL FOR UPDATE",
                connection_id,
            )
            if current is None:
                return None
            if not changes:
                return await read_operator_connection(conn, connection_id)
            models = list(changes.get("models", current["models"]))
            if not set(models) <= set(current["models"]):
                return None
            args: list[Any] = [connection_id]
            assignments = _unverified_assignments(changes, args)
            try:
                row = await conn.fetchrow(
                    f"""
                    UPDATE agent_operator_model_connections
                    SET {", ".join(assignments)}, updated_at = NOW()
                    WHERE id = $1 AND deleted_at IS NULL
                    RETURNING {_COLUMNS}
                    """,
                    *args,
                )
            except asyncpg.UniqueViolationError as exc:
                raise ModelConnectionConflict(str(changes.get("name"))) from exc
            if "models" in changes:
                await _forget_removed_models(conn, connection_id, models)
        return None if row is None else _connection(row)

    async def commit_verified_operator_update(
        self,
        *,
        connection_id: str,
        expected: Mapping[str, Any],
        changes: dict[str, Any],
        model_checks: dict[str, dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Apply a verified edit only while the row is still ``expected``; ``None`` otherwise.

        Lands only while the connection is live and still at ``expected``'s
        revisions, model list and stored facts, as an owner connection's edit
        does. A new key or Base URL replaces every model's facts and raises the
        config revision. Only a new Base URL or disabling raises the credential
        revision: a member's process holds a placeholder and the address it was
        launched at, never the key, so a rotated key serves the very next
        request and closes nothing.
        """
        unknown = set(changes) - _VERIFIED
        if unknown:
            raise ValueError(f"a provided connection cannot change {sorted(unknown)}")
        endpoint = "base_url" in changes or "api_key_ciphertext" in changes
        revision = int(expected["config_revision"]) + (1 if endpoint else 0)
        checks = {model: {**result, "revision": revision} for model, result in model_checks.items()}
        args: list[Any] = [
            connection_id,
            int(expected["credential_revision"]),
            int(expected["config_revision"]),
            list(expected["models"]),
            json.dumps(checks),
            json.dumps(expected["model_checks"]),
        ]
        assignments = ["model_checks = $5::jsonb"]
        placeholders: dict[str, str] = {}
        for column, value in changes.items():
            args.append(value)
            placeholders[column] = _placeholder(column, len(args))
            assignments.append(f"{column} = {placeholders[column]}")
        if endpoint:
            assignments.append("config_revision = config_revision + 1")
        if "api_key_ciphertext" in changes:
            assignments.append("key_refused_at = NULL")
        if "base_url" in changes:
            assignments.append("credential_revision = credential_revision + 1")
        elif "enabled" in changes:
            assignments.append(_revision_after(placeholders["enabled"]))
        if "models" in changes:
            assignments.append(_listed_notes("model_notes", placeholders["models"]))
        async with self._pool.acquire() as conn, conn.transaction():
            try:
                row = await conn.fetchrow(
                    f"""
                    UPDATE agent_operator_model_connections
                    SET {", ".join(assignments)}, updated_at = NOW()
                    WHERE id = $1 AND deleted_at IS NULL
                      AND credential_revision = $2 AND config_revision = $3
                      AND models = $4::text[] AND model_checks = $6::jsonb
                    RETURNING {_COLUMNS}
                    """,
                    *args,
                )
            except asyncpg.UniqueViolationError as exc:
                raise ModelConnectionConflict(str(changes.get("name"))) from exc
            if row is not None and "models" in changes:
                await _forget_removed_models(conn, connection_id, list(changes["models"]))
                added = [m for m in changes["models"] if m not in expected["models"]]
                if added:
                    await _refuse_taken_models(conn, connection_id, added)
        return None if row is None else _connection(row)

    async def delete_operator_connection(self, *, connection_id: str) -> dict[str, Any] | None:
        """Tombstone a connection and erase its key; ``None`` when there was none.

        The row stays as a tombstone for the turns that name it.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                UPDATE agent_operator_model_connections
                SET deleted_at = NOW(), enabled = FALSE,
                    api_key_ciphertext = NULL, key_refused_at = NULL,
                    credential_revision = credential_revision + 1,
                    config_revision = config_revision + 1, model_checks = '{{}}'::jsonb,
                    model_notes = '{{}}'::jsonb, updated_at = NOW()
                WHERE id = $1 AND deleted_at IS NULL
                RETURNING {_COLUMNS}
                """,
                connection_id,
            )
        return None if row is None else _connection(row)

    async def set_operator_model_notes(
        self, *, connection_id: str, notes: Mapping[str, Mapping[str, Any]]
    ) -> dict[str, Any] | None:
        """Replace every model's note, keeping those on listed models; ``None`` when none matched.

        Nothing else changes: no revision moves, and no process is closed.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                UPDATE agent_operator_model_connections
                SET {_listed_notes("$2::jsonb", "models")}, updated_at = NOW()
                WHERE id = $1 AND deleted_at IS NULL
                RETURNING {_COLUMNS}
                """,
                connection_id,
                json.dumps(notes),
            )
        return None if row is None else _connection(row)

    async def mark_operator_key_refused(
        self, *, connection_id: str, config_revision: int, refused: bool
    ) -> None:
        """Record that the provider refuses the stored key, or accepts it again.

        Only while the connection is still at ``config_revision``, which the request was sent at:
        an answer about a key that was replaced meanwhile says nothing of the new one.
        """
        value = "COALESCE(key_refused_at, NOW())" if refused else "NULL"
        async with self._pool.acquire() as conn:
            await conn.execute(
                f"UPDATE agent_operator_model_connections SET key_refused_at = {value} "
                "WHERE id = $1 AND config_revision = $2 AND deleted_at IS NULL",
                connection_id,
                config_revision,
            )

    async def model_relay_host_count(self) -> int:
        """How many enrolled, enabled hosts advertise that their sandboxes reach the model relay."""
        async with self._pool.acquire() as conn:
            count = await conn.fetchval(
                """
                SELECT count(*) FROM agent_runner_hosts
                WHERE credential_hash IS NOT NULL AND status <> 'disabled'
                  AND capabilities @> $1::jsonb
                """,
                json.dumps([MODEL_RELAY_CAPABILITY]),
            )
        return int(count or 0)

    async def operator_prices(
        self, *, connection_ids: list[str]
    ) -> dict[str, dict[str, ModelPrices]]:
        """Each connection's models that have prices: ``{connection: {model: prices}}``."""
        result: dict[str, dict[str, ModelPrices]] = {cid: {} for cid in connection_ids}
        if not connection_ids:
            return result
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT operator_connection_id, model, {_PRICES}
                FROM agent_operator_model_limits
                WHERE operator_connection_id = ANY($1::text[])
                """,
                connection_ids,
            )
        for row in rows:
            prices = model_prices(row)
            if prices is not None:
                result[str(row["operator_connection_id"])][str(row["model"])] = prices
        return result

    async def operator_context_lengths(
        self, *, connection_ids: list[str]
    ) -> dict[str, dict[str, int]]:
        """Each connection's models with a listed context size: ``{connection: {model: tokens}}``."""
        result: dict[str, dict[str, int]] = {cid: {} for cid in connection_ids}
        if not connection_ids:
            return result
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT operator_connection_id, model, context_length
                FROM agent_operator_model_limits
                WHERE operator_connection_id = ANY($1::text[]) AND context_length IS NOT NULL
                """,
                connection_ids,
            )
        for row in rows:
            result[str(row["operator_connection_id"])][str(row["model"])] = int(
                row["context_length"]
            )
        return result

    async def set_operator_prices(
        self,
        *,
        connection_id: str,
        prices: Mapping[str, ModelPrices | None],
        context_lengths: Mapping[str, int | None] | None = None,
    ) -> None:
        """Store the listed prices and context size of each model in ``prices``.

        ``None`` removes a model's prices, and its use is then recorded by
        tokens alone. A model ``context_lengths`` does not give a size for has
        its size removed: one listing's answer replaces the last one's whole. A
        model left with neither has no row, and a model the connection does not
        list is skipped.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            for model, price in prices.items():
                context_length = (context_lengths or {}).get(model)
                if price is None and context_length is None:
                    await conn.execute(
                        "DELETE FROM agent_operator_model_limits "
                        "WHERE operator_connection_id = $1 AND model = $2",
                        connection_id,
                        model,
                    )
                    continue
                await conn.execute(
                    f"""
                    INSERT INTO agent_operator_model_limits
                        (operator_connection_id, model, {_PRICES}, context_length)
                    SELECT c.id, $2, $3, $4, $5, $6, $7
                    FROM agent_operator_model_connections c
                    WHERE c.id = $1 AND c.deleted_at IS NULL AND $2 = ANY(c.models)
                    ON CONFLICT (operator_connection_id, model) DO UPDATE
                    SET input_price = EXCLUDED.input_price,
                        output_price = EXCLUDED.output_price,
                        cache_read_price = EXCLUDED.cache_read_price,
                        cache_write_price = EXCLUDED.cache_write_price,
                        context_length = EXCLUDED.context_length
                    """,
                    connection_id,
                    model,
                    None if price is None else price.input,
                    None if price is None else price.output,
                    None if price is None else price.cache_read,
                    None if price is None else price.cache_write,
                    context_length,
                )

    async def operator_usage(
        self, *, connection_id: str, start: date, end: date, limit: int
    ) -> list[dict[str, Any]]:
        """Requests, their tokens and their cost per day, account and model in ``[start, end]``.

        Newest day first, and within a day the dearest first.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT day, user_id, model, requests, cost_microusd, input_tokens,
                       cache_read_tokens, cache_write_tokens, output_tokens, estimated_requests
                FROM agent_operator_model_usage
                WHERE operator_connection_id = $1 AND day BETWEEN $2 AND $3 AND requests > 0
                ORDER BY day DESC, cost_microusd DESC, requests DESC, user_id, model
                LIMIT $4
                """,
                connection_id,
                start,
                end,
                limit,
            )
        return [dict(row) for row in rows]

    async def enabled_operator_connections(self) -> list[dict[str, Any]]:
        """Every enabled provided connection, oldest first: what owners are offered."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT {_COLUMNS} FROM agent_operator_model_connections
                WHERE deleted_at IS NULL AND enabled ORDER BY created_at, id
                """
            )
        return [_connection(row) for row in rows]

    async def resolve_model_relay_caller(
        self, *, thread_id: str, residency_generation: int
    ) -> dict[str, Any] | None:
        """Name the running turn a model relay placeholder speaks for; ``None`` when it buys nothing.

        Fenced like every relay's caller: the residency is the chat's hot,
        unexpired one and is serving the job's current, running, leased
        attempt on its own enrolled host, and the job has not been asked to
        stop. Answers the job, its owner, its ``connection`` row with each
        model's verification (``None`` when the turn names none, or one that is
        gone), the revision this residency's process was bound to
        (``bound_revision``, ``None`` when it was bound to none), and
        ``prices``: each model of the connection that has prices, mapped to
        them. The relay asks before it reads a request's body, which names the
        model, so this is all it reads about the turn. The connection is a
        provided one, or the owner's own read scoped to that owner, with
        ``owned`` true and no prices: the owner's provider bills the owner.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT j.id AS job_id, a.id AS attempt_id, j.thread_id, j.user_id,
                       j.model_connection_id,
                       COALESCE(b.credential_revision, o.credential_revision) AS bound_revision
                FROM {RESIDENCY_CALLER_FROM}
                LEFT JOIN agent_operator_connection_residencies b
                       ON b.thread_id = m.thread_id
                      AND b.residency_generation = m.residency_generation
                      AND b.operator_connection_id = j.model_connection_id
                LEFT JOIN agent_model_connection_residencies o
                       ON o.thread_id = m.thread_id
                      AND o.residency_generation = m.residency_generation
                      AND o.connection_id = j.model_connection_id
                WHERE {live_residency_caller_sql("$1", "$2")}
                """,
                thread_id,
                residency_generation,
            )
            if row is None:
                return None
            caller = dict(row)
            connection_id = caller.get("model_connection_id")
            caller["owned"] = bool(connection_id) and not is_operator_connection_id(connection_id)
            caller["prices"] = {}
            if not connection_id:
                caller["connection"] = None
            elif caller["owned"]:
                caller["connection"] = await _read_owner_connection(
                    conn, str(connection_id), str(caller["user_id"])
                )
            else:
                caller["connection"] = await read_operator_connection(conn, str(connection_id))
            if caller["connection"] is not None and not caller["owned"]:
                caller["prices"] = await _listed_prices(conn, str(connection_id))
        return caller

    async def record_operator_request(
        self,
        *,
        connection_id: str,
        user_id: str,
        model: str,
        cost_microusd: int,
        input_tokens: int,
        cache_read_tokens: int,
        cache_write_tokens: int,
        output_tokens: int,
        estimated: bool,
        day: date | None = None,
    ) -> None:
        """Add one served request, its tokens and what they cost to the owner's use on ``day``.

        ``day`` is the UTC day its answer ended on, today when ``None``.
        ``input_tokens`` is every input token, the cached ones included.
        ``estimated`` says the answer named no usage, or was cut short, and
        the tokens are the relay's estimate. One statement, so requests of one
        owner on one model that end together queue on their own row and none
        is lost. Raises :class:`ChargeOutcomeUnknown`
        when the statement was sent and its outcome is not known; any other
        failure wrote nothing.
        """
        async with self._pool.acquire() as conn:
            try:
                await conn.execute(
                    f"""
                    INSERT INTO agent_operator_model_usage AS u
                        (operator_connection_id, user_id, model, day, requests, cost_microusd,
                         input_tokens, cache_read_tokens, cache_write_tokens, output_tokens,
                         estimated_requests)
                    VALUES ($1, $2, $3, COALESCE($10::date, {_TODAY}), 1,
                            $4, $5, $6, $7, $8, $9)
                    ON CONFLICT (operator_connection_id, user_id, model, day) DO UPDATE
                    SET requests = u.requests + 1,
                        cost_microusd = u.cost_microusd + EXCLUDED.cost_microusd,
                        input_tokens = u.input_tokens + EXCLUDED.input_tokens,
                        cache_read_tokens = u.cache_read_tokens + EXCLUDED.cache_read_tokens,
                        cache_write_tokens = u.cache_write_tokens + EXCLUDED.cache_write_tokens,
                        output_tokens = u.output_tokens + EXCLUDED.output_tokens,
                        estimated_requests = u.estimated_requests + EXCLUDED.estimated_requests
                    """,
                    connection_id,
                    user_id,
                    model,
                    cost_microusd,
                    input_tokens,
                    cache_read_tokens,
                    cache_write_tokens,
                    output_tokens,
                    1 if estimated else 0,
                    day,
                )
            except (asyncpg.PostgresConnectionError, asyncpg.OperatorInterventionError) as exc:
                # The connection broke with the statement sent: it may have been counted.
                raise ChargeOutcomeUnknown(str(exc)) from exc
            except asyncpg.PostgresError:
                # The server refused the statement: nothing was written.
                raise
            except Exception as exc:
                raise ChargeOutcomeUnknown(str(exc)) from exc


def _revision_after(enabled: str) -> str:
    """The assignment that raises ``credential_revision`` when ``enabled`` turns a connection off."""
    return (
        "credential_revision = credential_revision + "
        f"CASE WHEN enabled AND NOT {enabled} THEN 1 ELSE 0 END"
    )


def _unverified_assignments(changes: dict[str, Any], args: list[Any]) -> list[str]:
    """The ``SET`` list of an edit that needs no verification, judged against the stored row."""
    placeholders: dict[str, str] = {}
    assignments: list[str] = []
    for column, value in changes.items():
        args.append(value)
        placeholders[column] = _placeholder(column, len(args))
        assignments.append(f"{column} = {placeholders[column]}")
    if "enabled" in changes:
        assignments.append(_revision_after(placeholders["enabled"]))
    if "models" in changes:
        assignments.append(
            "model_checks = (SELECT COALESCE(jsonb_object_agg(key, value), '{}'::jsonb) "
            f"FROM jsonb_each(model_checks) WHERE key = ANY({placeholders['models']}))"
        )
        assignments.append(_listed_notes("model_notes", placeholders["models"]))
    return assignments


async def _forget_removed_models(conn: Any, connection_id: str, models: list[str]) -> None:
    """Drop the prices and context sizes of models a connection no longer lists.

    A model listed again later has them read again from the listing.
    """
    await conn.execute(
        "DELETE FROM agent_operator_model_limits "
        "WHERE operator_connection_id = $1 AND NOT (model = ANY($2::text[]))",
        connection_id,
        models,
    )

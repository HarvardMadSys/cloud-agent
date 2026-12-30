"""The runner-host pool and its enrollment, one mixin per concern."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from cloud_agent.domain.audited_changes import audited_changes
from cloud_agent.domain.host_pool import (
    HOST_ENROLLING,
    HOST_OFFLINE,
    HOST_ONLINE,
    normalize_capabilities,
)
from cloud_agent.schemas.capacity_protocol import (
    CAPACITY_HISTORY_MAX_AGE_S,
    history_point_write_from_block,
)
from cloud_agent.storage._sql.admin_audit import insert_audit_row
from cloud_agent.storage._sql.hosts import HOST_COLUMNS
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.runner_policy import (
    HEARTBEAT_POLICY_COLUMNS,
    heartbeat_policy,
    lock_runner_policy,
)
from cloud_agent.storage.host_settings_import import SETTINGS_IMPORT_ACTOR, plan_settings_import
from cloud_agent.storage.repositories.host_capacity import insert_capacity_history_point
from cloud_agent.storage.repositories.host_pool._common import logger
from cloud_agent.storage.repositories.host_pool.archive_access import ArchiveAccessMixin
from cloud_agent.storage.repositories.host_pool.autoscaling import AutoscalingMixin
from cloud_agent.storage.repositories.host_pool.enrollment import EnrollmentMixin
from cloud_agent.storage.repositories.host_pool.hosts import HostAdminMixin
from cloud_agent.storage.repositories.host_pool.runner_pool import RunnerPoolMixin
from cloud_agent.storage.repositories.host_pool.runtimes import RuntimesMixin
from cloud_agent.storage.repositories.host_pool.settings import SettingsMixin
from cloud_agent.storage.repositories.host_pool.turn_waits import TurnWaitsMixin
from cloud_agent_shared.host_settings import reported_values

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Any

    import asyncpg


class PostgresHostPoolRepository(
    EnrollmentMixin,
    HostAdminMixin,
    RunnerPoolMixin,
    AutoscalingMixin,
    RuntimesMixin,
    SettingsMixin,
    ArchiveAccessMixin,
    TurnWaitsMixin,
):
    """Enrollment, heartbeats, status transitions, and the pool the scheduler places work on."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def record_host_heartbeat(
        self,
        *,
        host: str,
        credential_hash: str | None = None,
        capacity: Mapping[str, Any] | None = None,
        capacity_sample_age_ms: int | None = None,
        physical_host: str | None = None,
        slots_total: int | None = None,
        launch_error: str | None = None,
        new_sandbox_error: str | None = None,
        runner_version: str | None = None,
        sandbox_manager_url: str | None = None,
        capabilities: list[str] | None = None,
        sandbox_runtime: str | None = None,
        sandbox_image_digest: str | None = None,
        runtime_versions: dict[str, str] | None = None,
        runtime_versions_available: dict[str, list[str]] | None = None,
        settings_applied: Mapping[str, int | float] | None = None,
        settings_local: Mapping[str, int | float] | None = None,
        sandbox_archive_settings_applied_revision: int | None = None,
        runtime_downloads: Sequence[Mapping[str, Any]] | None = None,
        config_reports: Mapping[str, str] | None = None,
        host_loops: Mapping[str, int | None] | None = None,
    ) -> dict[str, Any] | None:
        """Record a heartbeat, promoting the host to ``online`` when it may.

        ``enrolling → online`` and ``offline → online`` both happen here: a
        machine that comes back after a network partition needs no operator to
        put it back to work. ``draining`` and ``disabled`` deliberately do
        **not** — a heartbeat is the host saying "I am here", not "I should be
        taking work", and letting it re-promote itself would make drain a
        suggestion.

        Returns ``None`` for an unknown host, and for one whose credential is
        no longer the one this request authenticated with. Every field is
        optional and only overwrites when supplied, so a heartbeat that
        carries nothing but liveness does not blank out what enrollment
        declared.

        **The capacity block is written by a second statement, deliberately.**
        Its acceptance conditions are not the heartbeat's: the credential must
        still be the one this request authenticated with, the sample must not
        be one already stored, and an older observation must not overwrite a
        younger one. They are enforced in SQL rather than here because the
        sequence they guard against is a race — credential A authenticates, an
        operator re-enrolls the name under credential B, and A's delayed
        request arrives afterwards. Checking "is this still the right
        credential" outside the write would let exactly that request through.
        That second statement runs in its own savepoint, so a block the
        database refuses costs the host nothing but the block: the liveness
        half of the same call still commits. A third, in a savepoint of its
        own again, keeps an accepted observation in the history the chart
        reads — this request is the only place that sample is known to exist,
        because the row it was just written into holds one observation and the
        next heartbeat replaces it.

        Args:
            host: The authenticated host name.
            credential_hash: Digest the request authenticated with. The
                whole beat — liveness, archive revision, capacity write and
                settings import — is refused unless the row still holds it.
            capacity: The validated, normalized capacity block to store.
            capacity_sample_age_ms: How old the observation was when sent.
            physical_host: Admin grouping label; never an identity.
            slots_total: The concurrency limit this host currently applies.
            launch_error: Why it is not claiming, or ``""`` when nothing is
                wrong. ``None`` is a host that does not report this at all and
                leaves whatever is stored in place, the same way an unreported
                runtime does.
            new_sandbox_error: Why it takes only turns of sandboxes it holds.
                Every beat replaces it: ``None`` and ``""`` both say that it
                takes new sandboxes too.
            runner_version: Runner build the host is running.
            sandbox_manager_url: Address the control plane reaches this host's sandbox manager.
            capabilities: What this host can run.
            sandbox_runtime: Attested container runtime.
            sandbox_image_digest: Digest of the sandbox image it launches.
            runtime_versions: Default CLI version per runtime.
            runtime_versions_available: Every CLI version its image holds.
            settings_applied: The runtime settings the host is applying now.
            settings_local: The host's own values (its environment or the
                defaults), imported once as per-host overrides. Either ``None``
                leaves the report in place.
            sandbox_archive_settings_applied_revision: The archive-policy
                revision the host's sandbox manager confirmed, ``None`` for none.
            runtime_downloads: This host's progress on each agent version it
                was asked to hold, already validated. ``None`` leaves it.
            config_reports: Non-numeric configuration the host says it uses
                now, such as its npm registry. ``None`` leaves the report.
            host_loops: Whole seconds since the last success of each loop of the
                host, ``None`` for a loop without one since its process started.
                Stored as this clock's time less the age. A loop left out keeps
                its time, and so does one with ``None``; without a time, that one
                gets the time of this heartbeat.

        Returns:
            The updated host row, or ``None`` when the host no longer exists
            or no longer holds ``credential_hash``. The row also carries
            ``runner_policy``, what the heartbeat answer needs of the policy
            it read under the shared policy lock (``heartbeat_policy``): the global
            ``host_settings``, the ``sandbox_archive_settings``, the
            ``runtime_download_targets`` and ``runtime_upgrade_waiting``, each
            ``None`` when its stored value does not decode.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            # Policy before host, as the admin writer locks them.
            await lock_runner_policy(conn)
            policy = await conn.fetchrow(
                f"SELECT {HEARTBEAT_POLICY_COLUMNS} FROM agent_runner_policy WHERE id"
            )
            global_settings = (load_json(policy["host_settings"]) or {}) if policy else {}
            global_exclusions = set(policy["host_settings_import_excluded"]) if policy else set()
            row = await conn.fetchrow(
                f"""
                UPDATE agent_runner_hosts
                SET last_heartbeat_at = NOW(),
                    last_seen_at = NOW(),
                    status = CASE
                        WHEN status IN ('{HOST_ENROLLING}', '{HOST_OFFLINE}') THEN '{HOST_ONLINE}'
                        ELSE status
                    END,
                    slots_total = COALESCE($2, slots_total),
                    runner_version = COALESCE($3, runner_version),
                    broker_url = COALESCE($4, broker_url),
                    capabilities = COALESCE($5::jsonb, capabilities),
                    sandbox_runtime = COALESCE($6, sandbox_runtime),
                    sandbox_image_digest = COALESCE($7, sandbox_image_digest),
                    runtime_versions = COALESCE($8::jsonb, runtime_versions),
                    runtime_versions_available =
                        COALESCE($9::jsonb, runtime_versions_available),
                    labels = COALESCE(labels, '{{}}'::jsonb) || $10::jsonb,
                    -- "" clears a stale reason: the host says nothing is wrong.
                    launch_error = COALESCE($11, launch_error),
                    -- Every beat states it: a host that says nothing takes new sandboxes.
                    new_sandbox_error = $18,
                    settings_applied = COALESCE($12::jsonb, settings_applied),
                    settings_local = COALESCE($13::jsonb, settings_local),
                    sandbox_archive_settings_applied_revision = $14,
                    runtime_downloads = COALESCE($16::jsonb, runtime_downloads),
                    config_reports = COALESCE($17::jsonb, config_reports),
                    -- By this clock, which the metrics' readers share. A loop that is not
                    -- reported keeps its time. So does one without a success since its process
                    -- started, as a restart is none; without a time it gets this one.
                    host_loops = agent_runner_hosts.host_loops || COALESCE((
                        SELECT jsonb_object_agg(loop.name, COALESCE(
                            to_jsonb(EXTRACT(EPOCH FROM NOW())::bigint - loop.age::bigint),
                            agent_runner_hosts.host_loops -> loop.name,
                            to_jsonb(EXTRACT(EPOCH FROM NOW())::bigint)
                        ))
                        FROM jsonb_each_text($19::jsonb) AS loop(name, age)
                    ), '{{}}'::jsonb)
                -- The credential the request authenticated with must still be
                -- the row's: a beat delayed past a re-enrollment or a removal
                -- must not mark the new machine online, or a removed one alive.
                WHERE host = $1 AND ($15::text IS NULL OR credential_hash = $15)
                RETURNING {HOST_COLUMNS}, settings_imported, settings_import_excluded
                """,
                host,
                slots_total,
                runner_version,
                sandbox_manager_url,
                None if capabilities is None else json.dumps(normalize_capabilities(capabilities)),
                # "" is the host attesting shared-kernel runc, not declining to answer.
                sandbox_runtime,
                sandbox_image_digest,
                None if runtime_versions is None else json.dumps(runtime_versions),
                (
                    None
                    if runtime_versions_available is None
                    else json.dumps(runtime_versions_available)
                ),
                json.dumps({"physical_host": physical_host} if physical_host is not None else {}),
                launch_error,
                None if settings_applied is None else json.dumps(dict(settings_applied)),
                None if settings_local is None else json.dumps(dict(settings_local)),
                sandbox_archive_settings_applied_revision,
                credential_hash,
                None
                if runtime_downloads is None
                else json.dumps([dict(report) for report in runtime_downloads]),
                None if config_reports is None else json.dumps(dict(config_reports)),
                new_sandbox_error,
                None if host_loops is None else json.dumps(dict(host_loops)),
            )
            if row is None:
                return None
            plan = plan_settings_import(
                dict(row),
                reported_values(dict(settings_local)) if settings_local is not None else None,
                global_settings=global_settings,
                global_exclusions=global_exclusions,
            )
            if plan is not None:
                desired, complete = plan
                imported = audited_changes(load_json(row["settings_desired"]) or {}, desired)
                row = await conn.fetchrow(
                    f"""
                    UPDATE agent_runner_hosts
                    SET settings_desired = $2::jsonb, settings_imported = $3,
                        settings_revision = settings_revision + $4
                    WHERE host = $1
                    RETURNING {HOST_COLUMNS}, settings_imported, settings_import_excluded
                    """,
                    host,
                    json.dumps(desired),
                    complete,
                    int(bool(imported)),
                )
                if imported:
                    await insert_audit_row(
                        conn,
                        action="agent.runner_host.set_settings",
                        actor_id=SETTINGS_IMPORT_ACTOR,
                        admin_ip="internal",
                        details={
                            "host": host,
                            "revision": row["settings_revision"],
                            "changes": imported,
                        },
                    )
            if (
                capacity is not None
                and capacity_sample_age_ms is not None
                and credential_hash is not None
            ):
                await self._record_host_capacity_isolated(
                    conn,
                    host=host,
                    credential_hash=credential_hash,
                    capacity=capacity,
                    sample_age_ms=capacity_sample_age_ms,
                )
        return {**self._host_row_to_dict(row), "runner_policy": heartbeat_policy(policy)}

    @staticmethod
    async def _record_host_capacity_isolated(
        conn: Any,
        *,
        host: str,
        credential_hash: str,
        capacity: Mapping[str, Any],
        sample_age_ms: int,
    ) -> None:
        """Store a capacity observation without ever risking the heartbeat.

        In a savepoint: a failed write (a JSONB refusal, a constraint) must not roll back the
        heartbeat it came with. An accepted one is then added to the history from this same
        request, the only moment every sample is sure to be seen.
        """
        try:
            async with conn.transaction():
                accepted = await PostgresHostPoolRepository._record_host_capacity(
                    conn,
                    host=host,
                    credential_hash=credential_hash,
                    capacity=capacity,
                    sample_age_ms=sample_age_ms,
                )
        except Exception:
            logger.warning(
                "agent_host_capacity_write_failed",
                exc_info=True,
                extra={"event": "agent_host_capacity_write_failed", "host": host},
            )
            return
        if accepted is None:
            # A replay, an older observation, or a credential since replaced.
            return
        await PostgresHostPoolRepository._keep_capacity_history_isolated(
            conn,
            host=host,
            capacity=capacity,
            sample_age_ms=sample_age_ms,
            accepted=accepted,
        )

    @staticmethod
    async def _keep_capacity_history_isolated(
        conn: Any,
        *,
        host: str,
        capacity: Mapping[str, Any],
        sample_age_ms: int,
        accepted: Mapping[str, Any],
    ) -> None:
        """Add an ``accepted`` observation to the chart's history, in a savepoint of its own.

        The current reading was just accepted and must stay if the history refuses its row.
        """
        if sample_age_ms > CAPACITY_HISTORY_MAX_AGE_S * 1000:
            # Too late for a curve that cannot say so; the current reading shows its age.
            return
        point = history_point_write_from_block(
            capacity,
            sampled_at=accepted["capacity_sampled_at"],
            sample_id=str(accepted["capacity_sample_id"]),
        )
        try:
            async with conn.transaction():
                await insert_capacity_history_point(
                    conn,
                    host=host,
                    capacity_epoch=accepted["capacity_epoch"],
                    point=point,
                )
        except Exception:
            logger.warning(
                "agent_host_capacity_history_write_failed",
                exc_info=True,
                extra={"event": "agent_host_capacity_history_write_failed", "host": host},
            )

    @staticmethod
    async def _record_host_capacity(
        conn: Any,
        *,
        host: str,
        credential_hash: str,
        capacity: Mapping[str, Any],
        sample_age_ms: int,
    ) -> Any:
        """Store a capacity observation, iff it is new, newer, and still ours.

        ``credential_hash`` must still match: a re-enrollment has cleared the row, which a
        delayed request must not refill with the previous machine's numbers. ``sample_id`` must
        differ and ``sampled_at`` be newer: retries and replicas arrive again and out of order.
        ``sampled_at`` is the server's ``NOW()`` less the reported age, never the runner's clock.

        Returns the epoch, instant and identity the row now holds, or None when refused.
        """
        return await conn.fetchrow(
            """
            UPDATE agent_runner_hosts
            SET capacity_snapshot = $3::jsonb,
                capacity_received_at = NOW(),
                capacity_sampled_at = NOW() - make_interval(secs => $4::double precision),
                capacity_sample_id = $5::uuid
            WHERE host = $1
              AND credential_hash = $2
              AND capacity_sample_id IS DISTINCT FROM $5::uuid
              AND (
                  capacity_sampled_at IS NULL
                  OR capacity_sampled_at < NOW() - make_interval(secs => $4::double precision)
              )
            RETURNING capacity_epoch, capacity_sampled_at, capacity_sample_id
            """,
            host,
            credential_hash,
            json.dumps(capacity),
            sample_age_ms / 1000.0,
            str(capacity["sample_id"]),
        )

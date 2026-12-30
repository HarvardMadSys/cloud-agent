"""Installation snapshots: which one a new workspace may start from, and their lifecycle.

A row is created when a build is wanted (``queued``), claimed with the environment run that
builds it (``building``), and becomes ``ready`` only from that run's host receipt. Hosts
upload, download and delete the objects; this only records what they report.
"""

from __future__ import annotations

import json
import re
import secrets
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from cloud_agent.domain.execution_profiles import default_execution_profile
from cloud_agent.domain.metrics import BackgroundQueue
from cloud_agent.sandbox_archive.sandbox_archive_credentials import stored_archive_policy
from cloud_agent.storage._sql.environment_runs import env_run_holds_slot
from cloud_agent.storage._sql.environment_snapshots import (
    discard_environment_snapshots,
    lock_environment_snapshots,
    lock_team_environment_snapshots,
)
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.queue_figures import queue_figures_sql
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage.repositories.environments import retire_changed_snapshots
from cloud_agent_shared.environment_snapshots import (
    SNAPSHOT_MAX_AGE_DAYS,
    SNAPSHOT_OWNER_QUOTA_BYTES,
    SNAPSHOT_SUPERSEDED_GRACE_HOURS,
    SNAPSHOT_UNUSED_DAYS,
    SnapshotArchiveReceipt,
    owner_hash,
    snapshot_object_key,
    valid_lockfiles,
)
from cloud_agent_shared.sandbox_archive_keys import recorded_version_id
from cloud_agent_shared.sandbox_restore import pullable_image

if TYPE_CHECKING:
    import builtins
    from collections.abc import Iterable, Mapping

    import asyncpg

    from cloud_agent.ports.change_wakes import ChangeWakes

#: What a runner reports after it was handed a snapshot for a new workspace.
SNAPSHOT_OUTCOMES = frozenset(
    {
        "used",
        # None was handed out: it installed in full, and a build for its commit is wanted.
        "absent",
        # The task's lockfiles differ: as above.
        "lockfiles_changed",
        # The host's sandbox image differs: as above.
        "image_changed",
        # The object could not be fetched or loaded; it is not known to be wrong.
        "unavailable",
        # The object did not match its receipt or failed the archive checks.
        "invalid",
    }
)
_SUMMARY_STATES = ("queued", "building", "ready", "failed")
#: How long a deletion handed to one host is withheld from the others. Hosts ask every ten
#: minutes.
DELETION_LEASE_S = 15 * 60
#: Stored objects one host is handed at a time.
DELETIONS_PER_READ = 20


def _deletion_due_sql(lease_seconds: str) -> str:
    """Of a snapshot: its object is to be deleted, and no host was handed that lately."""
    return f"""state='deleting'
                    AND (deletion_host IS NULL
                         OR updated_at < NOW() - make_interval(secs => {lease_seconds}))"""


#: A deletion is handed out until a host confirms it, so none is given up.
SNAPSHOT_DELETION_FIGURES_SQL = queue_figures_sql(
    BackgroundQueue.SNAPSHOT_DELETIONS,
    f"""
    SELECT CASE WHEN deletion_host IS NULL THEN updated_at
                ELSE updated_at + make_interval(secs => {DELETION_LEASE_S}) END AS due_since,
           FALSE AS given_up
    FROM agent_environment_snapshots WHERE {_deletion_due_sql(str(DELETION_LEASE_S))}
    """,
)

#: A snapshot a job (user ``$2``, binding ``$3``) may report on: its own, or any member's of
#: the team environment its binding names.
_JOB_MAY_USE = (
    "(user_id = $2 OR environment_id = ("
    "SELECT v.environment_id FROM agent_environment_bindings b "
    "JOIN agent_environment_versions v ON v.id = b.environment_version_id "
    "WHERE b.id = $3 AND b.team_id IS NOT NULL))"
)
#: After a failed build, tasks stop queueing new ones for this long, so a failing setup does
#: not rerun beside every task. The owner can still ask for one.
FAILED_BUILD_BACKOFF_HOURS = 6
#: Owners one maintenance pass checks for snapshots of an installation they have changed.
OWNERS_CHECKED_PER_PASS = 20


def _ref(row: Mapping[str, Any]) -> dict[str, Any]:
    """The value-free description a claim hands to a host."""
    return {
        "snapshot_id": row["id"],
        "owner": owner_hash(row["user_id"]),
        "object_key": row["object_key"],
        "version_id": row["object_version_id"],
        "sha256": row["sha256"],
        "size_bytes": int(row["size_bytes"]),
        "base_image": row["base_image"],
        "source_sha": row["source_sha"],
        "lockfiles": load_json(row["lockfiles"]) or {},
        "built_at": row["ready_at"].isoformat(),
    }


class PostgresEnvironmentSnapshotRepository:
    """Snapshot matching, build queueing, receipts and cleanup over one pool."""

    def __init__(self, pool: asyncpg.Pool, wakes: ChangeWakes) -> None:
        """Reuse the pool; ``wakes`` is told of each queued build once it has committed."""
        self._pool = pool
        self._wakes = wakes
        # Where the next maintenance pass goes on.
        self._checked_owner = ""

    @staticmethod
    async def _enabled(conn: Any) -> bool:
        """Snapshots ride on checkpoints: both need the archive policy and its bucket."""
        row = await conn.fetchrow(
            "SELECT sandbox_archive_settings, sandbox_archive_revision FROM agent_runner_policy WHERE id"
        )
        if row is None:
            return False
        try:
            policy = stored_archive_policy(row)
        except ValueError:
            return False
        return bool(policy.enabled and policy.checkpoints_enabled)

    async def enabled(self) -> bool:
        """Whether this deployment stores snapshots at all."""
        async with self._pool.acquire() as conn:
            return await self._enabled(conn)

    async def snapshot_for_claim(
        self, *, user_id: str, binding_id: str, base_image: str | None
    ) -> dict[str, Any] | None:
        """The newest usable snapshot for a binding on a host with ``base_image``."""
        if not pullable_image(base_image):
            return None
        async with self._pool.acquire() as conn:
            if not await self._enabled(conn):
                return None
            row = await conn.fetchrow(
                f"""
                SELECT s.* FROM agent_environment_bindings b
                JOIN agent_environment_versions v ON v.id = b.environment_version_id
                JOIN agent_environment_snapshots s
                  ON s.environment_id = v.environment_id
                 AND s.setup_fingerprint = b.setup_fingerprint
                 -- A team's installation does not depend on who runs it, and its
                 -- members trust each other with it.
                 AND (s.user_id = b.user_id OR b.team_id IS NOT NULL)
                -- Only a prebuild's container is an installation alone.
                JOIN agent_environment_runs r ON r.id = s.run_id AND r.purpose = 'prebuild'
                WHERE b.id = $1 AND b.user_id = $2 AND s.state = 'ready'
                  AND s.base_image = $3
                  AND s.ready_at > NOW() - INTERVAL '{SNAPSHOT_MAX_AGE_DAYS} days'
                ORDER BY s.ready_at DESC LIMIT 1
                """,
                binding_id,
                user_id,
                base_image,
            )
        return _ref(row) if row is not None else None

    async def queue_prebuild(
        self,
        *,
        user_id: str,
        binding_id: str,
        repo: str,
        base_sha: str,
        requested: bool = False,
    ) -> str | None:
        """Queue one build of a binding's installation unless one is pending or failed lately.

        Returns the snapshot id, or ``None`` when nothing was queued: snapshots
        are off, the binding has no setup to snapshot, its environment is
        archived, a build of the same installation is already waiting, or one
        failed recently and the owner did not ask (``requested``) for another.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            if not await self._enabled(conn):
                return None
            binding = await conn.fetchrow(
                "SELECT b.setup_fingerprint, v.environment_id, v.revision FROM agent_environment_bindings b "
                "JOIN agent_environment_versions v ON v.id = b.environment_version_id "
                "JOIN agent_environments e ON e.id = v.environment_id "
                "WHERE b.id = $1 AND b.user_id = $2 AND e.archived_at IS NULL",
                binding_id,
                user_id,
            )
            if binding is None or not binding["setup_fingerprint"]:
                return None
            if not requested and await conn.fetchval(
                f"""
                SELECT EXISTS(SELECT 1 FROM agent_environment_snapshots
                    WHERE environment_id=$1 AND setup_fingerprint=$2 AND state='failed'
                      AND updated_at > NOW() - INTERVAL '{FAILED_BUILD_BACKOFF_HOURS} hours')
                """,
                binding["environment_id"],
                binding["setup_fingerprint"],
            ):
                return None
            snapshot_id = secrets.token_hex(16)
            inserted = await conn.fetchval(
                """
                INSERT INTO agent_environment_snapshots
                    (id, user_id, environment_id, revision, setup_fingerprint)
                VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (environment_id, setup_fingerprint)
                    WHERE state IN ('queued', 'building') DO NOTHING
                RETURNING id
                """,
                snapshot_id,
                user_id,
                binding["environment_id"],
                binding["revision"],
                binding["setup_fingerprint"],
            )
            if inserted is None:
                return None
            run_id = secrets.token_hex(16)
            await conn.execute(
                "INSERT INTO agent_environment_runs"
                "(id,user_id,repo,base_sha,binding_id,execution_profile,purpose,snapshot_id) "
                "VALUES($1,$2,$3,$4,$5,$6,'prebuild',$7)",
                run_id,
                user_id,
                repo,
                base_sha,
                binding_id,
                default_execution_profile().value,
                snapshot_id,
            )
            await conn.execute(
                "UPDATE agent_environment_snapshots SET run_id = $2 WHERE id = $1",
                snapshot_id,
                run_id,
            )
        await self._wakes.committed(environment_runs=(run_id,))
        return snapshot_id

    async def capture_target(self, run: Mapping[str, Any], host: str) -> dict[str, Any] | None:
        """What a host that just claimed ``run`` should save, if anything (prebuilds only).

        Only a prebuild saves a snapshot: the one it was queued for, unless
        that was deleted since. A test runs the start and verify scripts with
        runtime values, so its container is never saved; a passing one queues
        a prebuild instead (:meth:`queue_after_test`).
        """
        if run.get("purpose") != "prebuild":
            return None
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE agent_environment_snapshots SET state='building', host=$3, updated_at=NOW() "
                "WHERE id=$1 AND run_id=$2 AND state IN ('queued','building') RETURNING user_id",
                run.get("snapshot_id"),
                run["id"],
                host,
            )
        if row is None:
            return None
        return {"snapshot_id": run["snapshot_id"], "owner": owner_hash(row["user_id"])}

    async def queue_after_test(self, run_id: str) -> str | None:
        """Queue a prebuild of the installation a test just passed with.

        Nothing is queued when the installation already has a ready snapshot
        of the tested commit. The owner asked for the test, so a recent failed
        build does not hold this one back.
        """
        async with self._pool.acquire() as conn:
            run = await conn.fetchrow(
                "SELECT r.user_id, r.repo, r.base_sha, r.binding_id FROM agent_environment_runs r "
                "JOIN agent_environment_bindings b ON b.id = r.binding_id "
                "JOIN agent_environment_versions v ON v.id = b.environment_version_id "
                "WHERE r.id=$1 AND r.purpose='test' AND r.state='succeeded' AND NOT EXISTS ("
                "SELECT 1 FROM agent_environment_snapshots s WHERE s.environment_id=v.environment_id "
                "AND s.setup_fingerprint=b.setup_fingerprint AND s.state='ready' AND s.source_sha=r.base_sha)",
                run_id,
            )
        if run is None or not run["repo"]:
            return None
        return await self.queue_prebuild(
            user_id=run["user_id"],
            binding_id=run["binding_id"],
            repo=run["repo"],
            base_sha=run["base_sha"],
            requested=True,
        )

    async def record_capture(
        self, *, run_id: str, host: str, generation: int, receipt: Mapping[str, Any]
    ) -> bool:
        """Make a building snapshot ready from its own run's host receipt.

        The receipt is checked against what the control plane decided: the
        run, its live lease, the snapshot it builds, and the one object key
        that snapshot may have. A host can only report the snapshot it was
        handed, and only while its run may still report at all: the run row is
        locked with the snapshot, so a cancel or an expired lease cannot slip
        between this check and the snapshot becoming ready. The owner's
        snapshot lock comes first, as for a deletion of the same snapshots;
        for a team environment, every owner's of its snapshots.
        """
        snapshot_id = str(receipt.get("snapshot_id") or "")
        lockfiles = receipt.get("lockfiles")
        if not valid_lockfiles(lockfiles) or not isinstance(lockfiles, dict):
            return False
        if not pullable_image(receipt.get("base_image")):
            return False
        # A use is signed a read of exactly this version (archive_requests).
        if not recorded_version_id(receipt.get("version_id")):
            return False
        if not isinstance(receipt.get("source_sha"), str) or not re.fullmatch(
            r"(?:[0-9a-f]{40}|[0-9a-f]{64})", receipt["source_sha"]
        ):
            return False
        try:
            archive = SnapshotArchiveReceipt.model_validate(dict(receipt))
        except ValidationError:
            return False
        async with self._pool.acquire() as conn, conn.transaction():
            built = await conn.fetchrow(
                "SELECT s.user_id, s.environment_id, e.team_id FROM agent_environment_snapshots s "
                "JOIN agent_environments e ON e.id = s.environment_id WHERE s.id=$1",
                snapshot_id,
            )
            if built is None:
                return False
            # The builds it supersedes may be other members' of a team environment.
            if built["team_id"]:
                await lock_team_environment_snapshots(conn, [built["environment_id"]])
            else:
                await lock_environment_snapshots(conn, built["user_id"])
            row = await conn.fetchrow(
                "SELECT s.* FROM agent_environment_snapshots s JOIN agent_environment_runs r ON r.id = s.run_id "
                "WHERE s.id=$1 AND r.id=$2 AND r.host=$3 AND r.lease_generation=$4 AND s.state='building' "
                "AND r.purpose='prebuild' AND r.state='running' AND NOT r.cancel_requested "
                f"AND {env_run_holds_slot('r')} "
                "FOR UPDATE OF s, r",
                snapshot_id,
                run_id,
                host,
                generation,
            )
            if row is None:
                # The host sends its receipt again when the answer to the first was lost. Read under
                # the lock, for the first may have waited there too.
                return bool(
                    await conn.fetchval(
                        "SELECT EXISTS(SELECT 1 FROM agent_environment_snapshots WHERE id=$1 AND run_id=$2 "
                        "AND host=$3 AND object_key=$4 AND object_version_id=$5 AND sha256=$6)",
                        snapshot_id,
                        run_id,
                        host,
                        receipt.get("object_key"),
                        receipt["version_id"],
                        archive.sha256,
                    )
                )
            if receipt.get("object_key") != snapshot_object_key(
                owner_hash(row["user_id"]), snapshot_id
            ):
                return False
            await conn.execute(
                """
                UPDATE agent_environment_snapshots SET
                    state='ready', base_image=$2, source_sha=$3, lockfiles=$4::jsonb,
                    object_key=$5, object_version_id=$6, sha256=$7, size_bytes=$8,
                    new_layer_bytes=$9, durations_ms=$10::jsonb, host=$11,
                    ready_at=NOW(), updated_at=NOW()
                WHERE id=$1
                """,
                snapshot_id,
                receipt["base_image"],
                receipt["source_sha"],
                json.dumps(lockfiles),
                receipt["object_key"],
                receipt["version_id"],
                archive.sha256,
                archive.size_bytes,
                archive.new_layer_bytes or 0,
                json.dumps(archive.durations_ms or {}),
                host,
            )
            # Replaces older builds on the same image, after a grace for workspaces using them.
            await conn.execute(
                "UPDATE agent_environment_snapshots SET state='superseded', updated_at=NOW() "
                "WHERE environment_id=$1 AND setup_fingerprint=$2 AND base_image=$3 AND state='ready' AND id<>$4",
                row["environment_id"],
                row["setup_fingerprint"],
                receipt["base_image"],
                snapshot_id,
            )
            # A build queued before the owner changed the installation is recorded, so that it
            # gets deleted, but never handed out.
            await retire_changed_snapshots(conn, row["user_id"], [row["environment_id"]])
            await self._enforce_quota(conn, row["user_id"])
            return True

    @staticmethod
    async def _enforce_quota(conn: Any, user_id: str) -> None:
        """Keep an owner's ready snapshots within quota, least recently used out first."""
        rows = await conn.fetch(
            "SELECT id, size_bytes FROM agent_environment_snapshots WHERE user_id=$1 AND state='ready' "
            "ORDER BY COALESCE(last_used_at, ready_at) DESC",
            user_id,
        )
        total = 0
        evicted = []
        for row in rows:
            total += int(row["size_bytes"])
            if total > SNAPSHOT_OWNER_QUOTA_BYTES:
                evicted.append(row["id"])
        if evicted:
            await conn.execute(
                "UPDATE agent_environment_snapshots SET state='deleting', detail='Owner snapshot quota reached', "
                "updated_at=NOW() WHERE id=ANY($1::text[])",
                evicted,
            )

    async def fail_capture(self, *, run_id: str, detail: str) -> None:
        """Mark the snapshot a finished run did not save as failed."""
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_environment_snapshots SET state=CASE WHEN object_key IS NULL THEN 'failed' ELSE 'deleting' END, "
                "detail=$2, updated_at=NOW() WHERE run_id=$1 AND state IN ('queued','building')",
                run_id,
                detail[:500],
            )

    async def record_use(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        snapshot_id: str | None,
        outcome: str,
        base_sha: str | None,
    ) -> bool:
        """Account for a new workspace's snapshot and queue a build when it had none.

        ``base_sha`` is the commit the workspace checked out; a build is queued
        for it, so the next task on that commit finds a snapshot.

        Only the attempt that holds the job's live lease, on a host still
        enrolled, is heard: a worker token names its attempt's fence and
        outlives both its turn and its host, and an invalid report deletes a
        snapshot every workspace of the environment starts from. Any other
        report changes nothing and returns ``False``.
        """
        if outcome not in SNAPSHOT_OUTCOMES:
            raise ValueError("unknown snapshot outcome")
        if (snapshot_id is None) != (outcome == "absent"):
            raise ValueError("only an absent snapshot has no id")
        async with self._pool.acquire() as conn, conn.transaction():
            # Share-locked: a supersession or finish waits for the write below or is seen here.
            job = await conn.fetchrow(
                f"""
                SELECT t.user_id, t.environment_binding_id, t.repo
                FROM agent_attempts a
                JOIN agent_jobs j ON j.id = a.job_id
                JOIN agent_threads t ON t.id = j.thread_id
                WHERE {leased_attempt_sql("$2", "$3")}
                  AND j.id = $1 AND j.current_attempt_id = a.id AND j.state = 'running'
                  AND {LIVE_ATTEMPT_HOST}
                FOR SHARE OF a
                """,
                job_id,
                attempt_id,
                lease_generation,
            )
            if job is None:
                return False
            if outcome == "used":
                await conn.execute(
                    "UPDATE agent_environment_snapshots SET last_used_at=NOW(), use_count=use_count+1 "
                    f"WHERE id=$1 AND {_JOB_MAY_USE} AND state IN ('ready','superseded')",
                    snapshot_id,
                    job["user_id"],
                    job["environment_binding_id"],
                )
                return True
            if outcome == "invalid":
                await conn.execute(
                    "UPDATE agent_environment_snapshots SET state='deleting', "
                    "detail='The stored snapshot did not match its record', updated_at=NOW() "
                    f"WHERE id=$1 AND {_JOB_MAY_USE} AND state IN ('ready','superseded')",
                    snapshot_id,
                    job["user_id"],
                    job["environment_binding_id"],
                )
        if outcome in {"absent", "lockfiles_changed", "image_changed"} and job["repo"] and base_sha:
            await self.queue_prebuild(
                user_id=job["user_id"],
                binding_id=job["environment_binding_id"],
                repo=job["repo"],
                base_sha=base_sha,
            )
        return True

    async def summaries(
        self, user_id: str, fingerprints: Mapping[str, str | None]
    ) -> dict[str, dict[str, Any] | None]:
        """The latest snapshot of each environment's current installation.

        Each environment is matched with its own fingerprint: a copy installs
        what the original did, so one environment's earlier snapshot can carry
        another's current fingerprint. A team environment's is whichever
        member's built it; a personal one's, the owner's own. ``fingerprints``
        names only environments the caller may use.
        """
        wanted = {env: fp for env, fp in fingerprints.items() if fp}
        result: dict[str, dict[str, Any] | None] = dict.fromkeys(fingerprints)
        if not wanted:
            return result
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT DISTINCT ON (s.environment_id) s.environment_id, s.id, s.state,
                       s.created_at, s.ready_at, s.last_used_at, s.size_bytes, s.detail
                FROM agent_environment_snapshots s
                JOIN agent_environments e ON e.id = s.environment_id
                WHERE (s.user_id = $1 OR e.team_id IS NOT NULL)
                  AND (s.environment_id, s.setup_fingerprint) IN (
                      SELECT * FROM unnest($2::text[], $3::text[]))
                  AND s.state = ANY($4::text[])
                ORDER BY s.environment_id, s.created_at DESC
                """,
                user_id,
                list(wanted),
                list(wanted.values()),
                list(_SUMMARY_STATES),
            )
        for row in rows:
            result[row["environment_id"]] = {
                "id": row["id"],
                "state": row["state"],
                "created_at": row["created_at"],
                "ready_at": row["ready_at"],
                "last_used_at": row["last_used_at"],
                "size_bytes": row["size_bytes"],
                "detail": row["detail"],
            }
        return result

    async def discard(self, user_id: str, environment_id: str, *, team: bool = False) -> int:
        """Delete an environment's snapshots and cancel their pending prebuilds.

        A prebuild is cancelled the way an owner cancels a test: a queued one
        is never claimed, and a running one's host is refused at its next
        report and stops. ``team`` deletes every member's snapshots of a team
        environment; the caller has checked that ``user_id`` may change it.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            if team:
                owners = await lock_team_environment_snapshots(conn, [environment_id])
            else:
                await lock_environment_snapshots(conn, user_id)
                owners = [user_id]
            return await discard_environment_snapshots(
                conn, owners, [environment_id], "Deleted by the owner"
            )

    async def maintain(self) -> None:
        """Expire, retire and abandon snapshots.

        Snapshots already due for deletion go first, so a stale one that is
        also expired or unused is deleted now rather than after the grace a
        retired one gets. A queued prebuild whose snapshot is no longer pending
        is failed with it: no claim takes it, so it would otherwise wait for
        good, counted as queued work by the autoscaler.
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                f"""
                UPDATE agent_environment_snapshots s SET state='deleting', updated_at=NOW(),
                    detail=CASE
                        WHEN e.archived_at IS NOT NULL THEN 'Environment archived'
                        WHEN s.state='superseded' THEN COALESCE(s.detail, 'Replaced by a newer snapshot')
                        WHEN s.ready_at <= NOW() - INTERVAL '{SNAPSHOT_MAX_AGE_DAYS} days' THEN 'Snapshot expired'
                        ELSE 'Not used for {SNAPSHOT_UNUSED_DAYS} days' END
                FROM agent_environments e
                WHERE e.id = s.environment_id AND (
                    (s.state IN ('ready','superseded') AND e.archived_at IS NOT NULL)
                    OR (s.state='superseded' AND s.updated_at <= NOW() - INTERVAL '{SNAPSHOT_SUPERSEDED_GRACE_HOURS} hours')
                    OR (s.state='ready' AND s.ready_at <= NOW() - INTERVAL '{SNAPSHOT_MAX_AGE_DAYS} days')
                    OR (s.state='ready' AND COALESCE(s.last_used_at, s.ready_at)
                        <= NOW() - INTERVAL '{SNAPSHOT_UNUSED_DAYS} days'))
                """
            )
            # A build whose run ended, or that never started within a day, will not finish.
            await conn.execute(
                """
                UPDATE agent_environment_snapshots s SET
                    state=CASE WHEN s.object_key IS NULL THEN 'failed' ELSE 'deleting' END,
                    detail=COALESCE(s.detail, 'Snapshot build did not finish'), updated_at=NOW()
                WHERE s.state IN ('queued','building') AND (
                    s.created_at <= NOW() - INTERVAL '1 day'
                    OR EXISTS (SELECT 1 FROM agent_environment_runs r WHERE r.id = s.run_id
                               AND r.state IN ('succeeded','failed','cancelled')
                               AND r.finished_at <= NOW() - INTERVAL '5 minutes'))
                """
            )
            # Its run goes with it: a claim skips a prebuild whose snapshot is not pending.
            # Locks only runs no claim holds, so nothing here waits.
            await conn.execute(
                """
                WITH abandoned AS MATERIALIZED (
                    SELECT r.id FROM agent_environment_runs r
                    WHERE r.state='queued' AND r.purpose='prebuild' AND NOT EXISTS (
                        SELECT 1 FROM agent_environment_snapshots s
                        WHERE s.id = r.snapshot_id AND s.state IN ('queued','building'))
                    FOR UPDATE OF r SKIP LOCKED
                )
                UPDATE agent_environment_runs r SET state='failed', cleanup_complete=TRUE,
                    detail='The installation snapshot is no longer being built',
                    finished_at=NOW(), updated_at=NOW()
                FROM abandoned WHERE r.id = abandoned.id
                """
            )
        await self._retire_changed_installations()

    async def _retire_changed_installations(self) -> None:
        """Check the next owners' ready snapshots against what they install now.

        For a snapshot that went stale with neither a publish nor a build to notice, which could
        keep a rotated Secret for weeks. Each owner is checked under their snapshot lock, which
        every publish takes, so the configuration read here cannot change meanwhile.
        """
        async with self._pool.acquire() as conn:
            owners = [
                row["user_id"]
                for row in await conn.fetch(
                    "SELECT DISTINCT user_id FROM agent_environment_snapshots "
                    "WHERE state='ready' AND user_id > $1 ORDER BY user_id LIMIT $2",
                    self._checked_owner,
                    OWNERS_CHECKED_PER_PASS,
                )
            ]
        last = len(owners) < OWNERS_CHECKED_PER_PASS
        for owner in owners:
            # Before the check, so an owner whose check fails holds back nobody.
            self._checked_owner = owner
            async with self._pool.acquire() as conn, conn.transaction():
                await retire_changed_snapshots(conn, owner)
        if last:
            self._checked_owner = ""

    async def deletions(self, host: str) -> builtins.list[dict[str, Any]]:
        """Stored objects ``host`` should delete, those waiting longest first.

        Handing one out counts as an attempt and moves it to the back, so
        objects a bucket refuses to delete (the permission is optional) never
        hold back the rest. It also names ``host`` as the one whose
        confirmation closes it (:meth:`confirm_deleted`), and leases it to that
        host for :data:`DELETION_LEASE_S`: another host's pass skips it, so two
        hosts never delete one object at once and the first one's confirmation
        is not voided mid-delete. An object still stored when the lease ends is
        handed out again.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                WITH due AS MATERIALIZED (
                    SELECT id FROM agent_environment_snapshots WHERE {_deletion_due_sql("$2")}
                    ORDER BY updated_at, id LIMIT $3 FOR UPDATE SKIP LOCKED)
                UPDATE agent_environment_snapshots SET updated_at=NOW(), deletion_host=$1
                WHERE id IN (SELECT id FROM due)
                RETURNING id, user_id, object_key, object_version_id
                """,
                host,
                DELETION_LEASE_S,
                DELETIONS_PER_READ,
            )
        return [
            {
                "snapshot_id": row["id"],
                "owner": owner_hash(row["user_id"]),
                "object_key": row["object_key"],
                "version_id": row["object_version_id"],
            }
            for row in rows
        ]

    async def retired_images(self, snapshot_ids: Iterable[str]) -> builtins.list[dict[str, Any]]:
        """Which of the snapshot images a host holds it should drop.

        The host names the images it has, so each host clears all of its own
        however many snapshots were retired elsewhere. An image this
        deployment has no record of is left alone.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, user_id FROM agent_environment_snapshots "
                "WHERE id = ANY($1::text[]) AND state IN ('deleting','deleted','failed')",
                list(snapshot_ids),
            )
        return [{"snapshot_id": row["id"], "owner": owner_hash(row["user_id"])} for row in rows]

    async def confirm_deleted(self, snapshot_id: str, host: str) -> bool:
        """Record that ``host``, the one it was handed to, deleted a snapshot's object.

        Only the host the deletion was last handed to may close it: another
        host's word would end the retries while the object stays stored.
        """
        async with self._pool.acquire() as conn:
            result = await conn.execute(
                "UPDATE agent_environment_snapshots SET state='deleted', deleted_at=NOW(), updated_at=NOW() "
                "WHERE id=$1 AND state='deleting' AND deletion_host=$2",
                snapshot_id,
                host,
            )
        return result == "UPDATE 1"

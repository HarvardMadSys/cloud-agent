"""Reconciling the Docker observations a host reports for its groups."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.domain.sandbox_group import DELETED_GROUP_STATES
from cloud_agent.storage._sql.sandbox_observations import (
    LOCK_GROUP_MEMBERS_SQL,
    MEMBERS_STOPPED_SQL,
    RECORD_USAGE_DAY_SQL,
    observation_changes_nothing,
    observed_groups,
    only_lost_members,
    record_observed_measurements,
    record_running_container,
    record_stopped_container,
    stored_terminal_count,
    write_observed_container,
    write_reported_members,
)
from cloud_agent.storage._sql.sandbox_transitions import (
    CLEAR_RESOURCE_SAMPLE_SQL,
    RECORD_RESOURCE_SAMPLE_SQL,
    RECORD_TERMINAL_COUNT_SQL,
    STOP_LOST_ONLY_GROUP_SQL,
    STOP_ORPHANED_PROVISIONING_GROUP_SQL,
)
from cloud_agent.storage.deadlocks import retry_deadlock_victim
from cloud_agent.storage.repositories.sandbox import observation_chunks
from cloud_agent.storage.repositories.sandbox._common import (
    SandboxRepositoryBase,
    logger,
)
from cloud_agent_shared.sandbox_resources import parse_sandbox_resource_sample

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


class ObservationMixin(SandboxRepositoryBase):
    """Join a host's group observations with the durable group and members."""

    async def reconcile_thread_sandbox_observation(
        self,
        *,
        thread_id: str,
        host: str,
        sandbox_id: str,
        container_id: str,
        sandbox_generation: int,
        running: bool,
        activity_active: bool | None = None,
        idle_remaining_seconds: float | None = None,
        members: list[dict[str, Any]] | None = None,
        resource_usage: dict[str, Any] | None = None,
        terminal_count: int | None = None,
    ) -> str | None:
        """Reconcile one authenticated shared-group Docker observation."""
        return await self._reconcile_shared_sandbox_observation(
            thread_id=thread_id,
            host=host,
            sandbox_id=sandbox_id,
            container_id=container_id,
            sandbox_generation=sandbox_generation,
            running=running,
            activity_active=activity_active,
            idle_remaining_seconds=idle_remaining_seconds,
            members=members or [],
            resource_usage=resource_usage,
            terminal_count=terminal_count,
        )

    async def reconcile_thread_sandbox_observations(
        self, *, host: str, observations: Sequence[Mapping[str, Any]]
    ) -> list[str | None]:
        """Reconcile every group one heartbeat reports, writing only what changed.

        Each observation carries the arguments of
        :meth:`reconcile_thread_sandbox_observation` but the host, and gets its
        answer, in order. One that changes nothing, as one unlocked read finds
        the groups, takes no lock and is answered ``None``
        (:mod:`cloud_agent.storage._sql.sandbox_observations`). A running
        container's group changes something on every beat; those groups are
        reconciled a chunk at a time, each chunk in one fenced transaction
        that decides each group as its own would
        (:mod:`~cloud_agent.storage.repositories.sandbox.observation_chunks`).
        A stopped container's group is reconciled in a fenced transaction of
        its own, and so is any later sighting of a group in the same beat,
        which the read no longer describes, once the group's earlier sighting
        is written. A group the host did not report is not read.
        """
        if not observations:
            return []
        async with self._pool.acquire() as conn:
            groups, members = await observed_groups(
                conn, [str(observation["sandbox_id"]) for observation in observations]
            )
        results: list[str | None] = [None] * len(observations)
        fenced: set[str] = set()
        chunk: list[tuple[int, Mapping[str, Any]]] = []

        async def reconcile_chunk() -> None:
            answers = await self._reconcile_running_chunk(
                host=host, observations=[observation for _, observation in chunk]
            )
            for (index, _), answer in zip(chunk, answers, strict=True):
                results[index] = answer
            chunk.clear()

        for index, observation in enumerate(observations):
            sandbox_id = str(observation["sandbox_id"])
            first = sandbox_id not in fenced
            if first and observation_changes_nothing(
                observation,
                host=host,
                group=groups.get(sandbox_id),
                members=members.get(sandbox_id, {}),
            ):
                continue
            fenced.add(sandbox_id)
            if first and observation["running"]:
                chunk.append((index, observation))
                if len(chunk) >= observation_chunks.RECONCILE_CHUNK_GROUPS:
                    await reconcile_chunk()
                continue
            if any(str(listed["sandbox_id"]) == sandbox_id for _, listed in chunk):
                await reconcile_chunk()
            results[index] = await self.reconcile_thread_sandbox_observation(
                host=host, **observation
            )
        if chunk:
            await reconcile_chunk()
        return results

    async def _reconcile_running_chunk(
        self, *, host: str, observations: Sequence[Mapping[str, Any]]
    ) -> list[str | None]:
        """Reconcile running containers of different groups in one fenced transaction.

        It locks several groups' memberships, then the groups, in the storage
        lock order, and runs again if Postgres picks it as a deadlock's victim.
        A lock it cannot take within 50 ms rolls it back, and its groups are
        reconciled in order, each in a fenced transaction of its own that
        waits for its locks, as every running group was before chunks.
        """

        async def reconcile() -> list[str | None]:
            async with self._pool.acquire() as conn, conn.transaction():
                return await observation_chunks.reconcile_running_chunk(
                    conn,
                    host,
                    observations,
                    terminals=self._record_terminal_observation,
                    resources=self._record_resource_observation,
                )

        try:
            return await retry_deadlock_victim("reconcile_running_sandbox_observations", reconcile)
        except asyncpg.exceptions.LockNotAvailableError:
            logger.warning(
                "sandbox_observation_chunk_contended",
                exc_info=True,
                extra={
                    "event": "sandbox_observation_chunk_contended",
                    "groups": len(observations),
                },
            )
        return [
            await self.reconcile_thread_sandbox_observation(host=host, **observation)
            for observation in observations
        ]

    async def _reconcile_shared_sandbox_observation(
        self,
        *,
        thread_id: str,
        host: str,
        sandbox_id: str,
        container_id: str,
        sandbox_generation: int,
        running: bool,
        activity_active: bool | None,
        idle_remaining_seconds: float | None,
        members: list[dict[str, Any]],
        resource_usage: dict[str, Any] | None,
        terminal_count: int | None,
    ) -> str | None:
        """Join one Docker group observation with independently fenced members."""
        async with self._pool.acquire() as conn, conn.transaction():
            # The stopped path updates every durable member, including one a
            # partial host census omitted. Lock the complete bounded group in
            # deterministic order before its sandbox row. Settlement,
            # admission, fork, and terminal writers use the same membership
            # -> sandbox order; taking only reported members would recreate
            # the inverse order when the bulk stopped-state update runs. The
            # rows stay the whole group as it is now until commit, so what this
            # reconcile decides about members is decided on them.
            locked = await conn.fetch(LOCK_GROUP_MEMBERS_SQL, sandbox_id)
            group = await conn.fetchrow(
                """
                SELECT * FROM agent_sandboxes
                WHERE id = $1 AND origin_thread_id = $2 AND host = $3
                  AND generation = $4
                FOR UPDATE
                """,
                sandbox_id,
                thread_id,
                host,
                sandbox_generation,
            )
            if group is None:
                return None
            if group["container_id"] not in {None, container_id}:
                return None
            if group["deletion_state"] in DELETED_GROUP_STATES:
                # Host samples predate this transaction. They cannot reopen
                # admission or resurrect a container fenced for deletion.
                return None
            if group["state"] in {"cold", "restoring"}:
                # Only a checkpoint holds this group until the restore that
                # claimed it confirms the recreated container. A container the
                # restoring host reports before then is not yet the group's.
                return None
            # Each step writes only what changes the row locked here: a beat
            # that repeats what is recorded rewrites nothing.
            await write_observed_container(conn, group, container_id=container_id, running=running)
            await record_observed_measurements(
                conn,
                group,
                running=running,
                terminal_count=terminal_count,
                resource_usage=resource_usage,
                terminals=self._record_terminal_observation,
                resources=self._record_resource_observation,
            )
            await write_reported_members(conn, sandbox_id, members, locked)

            active_member = any(member["turn_running"] for member in locked)
            # A host heartbeat is an observation sampled before this database
            # transaction.  It may say "locally idle" just before a native
            # fork/snapshot coordinator increments its durable operation
            # fence.  Never let that stale sample re-arm an idle deadline in
            # the middle of the externally visible mutation.
            durable_activity = active_member or int(group["active_operation_count"]) > 0
            # A runner may have died after every durable member context became
            # LOST while the sandbox manager still holds a stale local lease.
            # That lease must not keep the shared container RUNNING forever.
            lost_only_group = (
                not durable_activity
                and (running or (group["state"] == "running" and group["idle_deadline"] is None))
                and only_lost_members(locked)
            )
            # Docker creation can outlive the runner that requested it. An
            # explicit pre-admission abandon leaves the group PROVISIONING
            # with no active member; if Docker reports that exact labelled
            # object afterwards, it is an orphan to stop, not a fresh active
            # group to adopt. This recovery fence prevents a sandbox-manager-local
            # lease from keeping an unowned container resident forever.
            if group["state"] == "provisioning" and not durable_activity:
                recovered = await conn.fetchval(
                    STOP_ORPHANED_PROVISIONING_GROUP_SQL,
                    sandbox_id,
                    running,
                )
                if recovered == "stopped":
                    await conn.execute(MEMBERS_STOPPED_SQL, sandbox_id)
                return None if recovered is None else str(recovered)
            if running and lost_only_group and not durable_activity:
                row = await conn.fetchrow(
                    STOP_LOST_ONLY_GROUP_SQL,
                    sandbox_id,
                )
                # Unwritten, the group already stands where this would put it.
                return str(group["state"] if row is None else row["state"])
            if running:
                return await record_running_container(
                    conn,
                    group,
                    activity_active=activity_active,
                    idle_remaining_seconds=idle_remaining_seconds,
                    durable_activity=durable_activity,
                )
            if active_member:
                return None
            return await record_stopped_container(conn, group)

    @staticmethod
    async def _record_terminal_observation(
        conn: asyncpg.Connection,
        *,
        sandbox_id: str,
        running: bool,
        terminal_count: int | None,
    ) -> None:
        """Persist current terminal safety data for an already fenced container."""
        count = stored_terminal_count(running, terminal_count)
        await conn.execute(
            RECORD_TERMINAL_COUNT_SQL,
            sandbox_id,
            count,
        )

    @staticmethod
    async def _record_resource_observation(
        conn: asyncpg.Connection,
        *,
        sandbox_id: str,
        running: bool,
        resource_usage: dict[str, Any] | None,
    ) -> None:
        """Store only new, valid counters for an already fenced container."""
        if not running:
            await conn.execute(
                CLEAR_RESOURCE_SAMPLE_SQL,
                sandbox_id,
            )
            return
        sample = parse_sandbox_resource_sample(resource_usage)
        if sample is None:
            return
        # The CTE reads the row as this statement found it, so the previous
        # sample's time comes back beside the one replacing it.
        accepted = await conn.fetchrow(
            RECORD_RESOURCE_SAMPLE_SQL,
            sandbox_id,
            json.dumps(sample.model_dump(mode="json")),
            sample.sample_age_ms / 1000.0,
            sample.sample_id,
        )
        if accepted is None:
            return
        rows = observation_chunks.usage_day_rows({**accepted, "id": sandbox_id}, sample)
        if not rows:
            return
        # The owner's history is optional too: losing one day's addition must
        # not lose the sample the admin inventory shows.
        try:
            async with conn.transaction():
                for row in rows:
                    await conn.execute(RECORD_USAGE_DAY_SQL, *row)
        except Exception:
            logger.warning("sandbox_usage_day_unavailable", exc_info=True)

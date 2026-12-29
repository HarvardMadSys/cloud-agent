"""Where the auto-scaling policy is stored, and what a save of it does to the pool."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, ClassVar, override

from cloud_agent.domain.audited_changes import audited_changes
from cloud_agent.domain.compute import pool_checks
from cloud_agent.domain.compute_forms import POOL_PARAMETERS, SSH_KEY, flattened_pool
from cloud_agent.domain.compute_values import CloudLabAutoscalingPolicy
from cloud_agent.domain.configuration import PoolMoved
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.storage._sql.configuration import Document
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from cloud_agent.domain.configuration import SettingRefusal

_FIELDS = tuple(CloudLabAutoscalingPolicy.model_fields)
_POLICY_SQL = "SELECT * FROM agent_cloudlab_autoscaling_policy WHERE id"

#: A server added by hand that has the setup.
_MANUAL_OWNER_SQL = """
SELECT a.id FROM agent_compute_allocations a
LEFT JOIN agent_cloudlab_autoscaling_members m ON m.allocation_id=a.id
WHERE a.deployment_profile->>'id'=$1
  AND a.observed_state NOT IN ('terminated','absent')
  AND m.allocation_id IS NULL LIMIT 1"""


class AutoscalingDocument(Document):
    """The auto-scaling policy. A save of it also reserves server setups and reaches the pool."""

    order = 4
    changes_policy = True
    actions = ("agent.compute.cloudlab_autoscaling.set",)
    target_id = "cloudlab_autoscaling"
    secrets: ClassVar[Mapping[str, Collection[str]]] = {POOL_PARAMETERS: ()}
    unset: ClassVar = flattened_pool(CloudLabAutoscalingPolicy().model_dump(mode="json"))
    #: Saving the same policy again clears what the pool gave up on, for the page of its own form.
    again: ClassVar[bool] = False

    @override
    def knows(self, key: str) -> bool:
        return key in _FIELDS or key.startswith(("configuration.", "renewal_policy."))

    @override
    async def load(self, conn: Any, *, lock: bool = False) -> None:
        row = await conn.fetchrow(f"{_POLICY_SQL} FOR UPDATE" if lock else _POLICY_SQL)
        self._current: dict[str, Any] | None = None
        if row is None:
            return
        self.revision = row["revision"]
        self._current = {key: row[key] for key in _FIELDS}
        for key in ("configuration", "renewal_policy"):
            self._current[key] = load_json(row[key]) or {}
        self._current["deployment_profiles"] = list(row["deployment_profiles"])
        self.before = flattened_pool(self._current)

    @override
    async def hold(self, conn: Any) -> None:
        """Lock the policy and its runtime, and take what was prepared for the save.

        Raises:
            PoolMoved: The policy was saved after the preparation read it.
        """
        await super().hold(conn)
        runtime = await conn.fetchrow(
            "SELECT generation FROM agent_cloudlab_autoscaling_runtime WHERE id FOR UPDATE"
        )
        if self._current is None or runtime is None:
            raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
        if self.edit.pool is None:
            # A value of it was refused already, so nothing is saved.
            return
        if self.edit.pool.revision != self.revision:
            raise PoolMoved
        self._policy = dict(self.edit.pool.policy)
        self.after = flattened_pool(self._policy)
        self._checks_account, self._needed_setups = pool_checks(self._current, self._policy)

    @property
    @override
    def changes(self) -> dict[str, dict[str, Any]]:
        """Also what the preparation filled in, from the defaults of new servers."""
        if self.edit.pool is None or self._current is None:
            return super().changes
        return audited_changes(
            self._current,
            self._policy,
            unset=CloudLabAutoscalingPolicy().model_dump(mode="json"),
            secrets=self.secrets,
        )

    @property
    @override
    def saved_again(self) -> bool:
        return self.again

    @property
    @override
    def unseen(self) -> list[str]:
        return []

    @override
    async def refusals(self, conn: Any) -> list[SettingRefusal]:
        if self.edit.pool is None:
            return []
        refusals = []
        policy, provider = self._policy, self._policy["provider_id"]
        if not self._needed_setups <= self.edit.pool.setups.keys():
            message = "Every server setup must be prepared and ready."
            refusals.append(self.refusal("deployment_profiles", message, "setup_unavailable"))
        if policy["enabled"] and await self._pinned(conn):
            message = "Set the server for new sandboxes to Automatic before auto-scaling is on."
            refusals.append(self.refusal("enabled", message, "placement_pinned"))
        assert self._current is not None
        # Members keep their own provider, so the pool switches only once it is empty.
        if provider != self._current["provider_id"] and await conn.fetchval(
            """SELECT 1 FROM agent_cloudlab_autoscaling_members m
               JOIN agent_compute_allocations a ON a.id=m.allocation_id
               WHERE m.state<>'released'
                 AND a.observed_state NOT IN ('terminated','absent') LIMIT 1"""
        ):
            message = "Remove every server of the pool before it uses another provider."
            refusals.append(self.refusal("provider_id", message, "provider_in_use"))
        if self._checks_account:
            refusals += await self._unverified(conn)
        for setup in sorted(self._needed_setups):
            refusals += await self._unfit_setup(conn, setup)
        return refusals

    async def _pinned(self, conn: Any) -> bool:
        servers = self.beside.get("servers")
        if servers is not None:
            return bool(servers.after.get("active_host"))
        return bool(await conn.fetchval("SELECT active_host FROM agent_runner_policy WHERE id"))

    async def _unverified(self, conn: Any) -> list[SettingRefusal]:
        """The account, and the one SSH key every server signs in with, must have been checked."""
        account, needed = self._policy.get("connection_id"), []
        if account is not None:
            needed.append((account, self._policy["provider_id"], "Check this account first."))
        if account is not None or self._policy["enabled"]:
            compute = self.beside.get("compute")
            key = (
                compute.after.get(SSH_KEY)
                if compute is not None
                else await conn.fetchval(
                    "SELECT compute_defaults ->> 'ssh_connection_id' FROM agent_runner_policy "
                    "WHERE id"
                )
            )
            message = "Choose and check the SSH key of new servers first."
            needed.append((key, "existing_ssh", message))
        return [
            self.refusal("connection_id", message, "connection_unverified")
            for connection, provider, message in needed
            if connection is None
            or not await conn.fetchval(
                """SELECT 1 FROM agent_compute_connections
                   WHERE id=$1 AND provider_id=$2 AND status='verified'
                   FOR SHARE""",
                connection,
                provider,
            )
        ]

    async def _unfit_setup(self, conn: Any, setup: str) -> list[SettingRefusal]:
        assert self.edit.pool is not None
        if await conn.fetchval(_MANUAL_OWNER_SQL, setup):
            message = f"A server you added uses the setup {setup}."
            return [self.refusal("deployment_profiles", message, "setup_in_use")]
        source = self.edit.pool.setups.get(setup, {}).get("source_bundle")
        # The caller read it before taking the compute fence, which removal takes too.
        if source == f"stored-profile:{setup}:bundle" and not await conn.fetchval(
            "SELECT 1 FROM agent_compute_deployment_profiles WHERE id=$1", setup
        ):
            message = f"The setup {setup} was removed."
            return [self.refusal("deployment_profiles", message, "setup_removed")]
        return []

    @override
    async def write(self, conn: Any, *, raised: int = 1) -> int:
        policy, selected = self._policy, list(self._policy["deployment_profiles"])
        for setup in sorted(self._needed_setups):
            await self._reserve(conn, setup)
        await conn.execute(
            """DELETE FROM agent_cloudlab_autoscaling_profile_reservations
               WHERE allocation_id IS NULL
                 AND NOT (deployment_profile=ANY($1::text[]))""",
            selected,
        )
        revision = await conn.fetchval(
            """UPDATE agent_cloudlab_autoscaling_policy SET
               enabled=$2,min_hosts=$3,max_hosts=$4,connection_id=$5,
               configuration=$6::jsonb,
               deployment_profiles=$7::text[],sandbox_storage_path=$8,
               renewal_policy=$9::jsonb,
               scale_up_sustain_seconds=$10,scale_down_idle_seconds=$11,
               cooldown_seconds=$12,scale_down_enabled=$13,
               revision=revision+$1,updated_by=$14,updated_at=NOW(),
               provider_id=$15
               WHERE id RETURNING revision""",
            raised,
            policy["enabled"],
            policy["min_hosts"],
            policy["max_hosts"],
            policy.get("connection_id"),
            json.dumps(policy["configuration"]),
            selected,
            policy.get("sandbox_storage_path"),
            json.dumps(policy["renewal_policy"]),
            policy["scale_up_sustain_seconds"],
            policy["scale_down_idle_seconds"],
            policy["cooldown_seconds"],
            policy["scale_down_enabled"],
            self.actor_id,
            policy["provider_id"],
        )
        await self._reach_the_pool(conn)
        return revision

    async def _reserve(self, conn: Any, setup: str) -> None:
        assert self.edit.pool is not None
        snapshot = json.dumps(self.edit.pool.setups[setup])
        reservation = await conn.fetchrow(
            """SELECT allocation_id
               FROM agent_cloudlab_autoscaling_profile_reservations
               WHERE deployment_profile=$1 FOR UPDATE""",
            setup,
        )
        if reservation is None:
            await conn.execute(
                """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
                   (deployment_profile,profile_snapshot)
                   VALUES ($1,$2::jsonb)""",
                setup,
                snapshot,
            )
        elif reservation["allocation_id"] is None:
            await conn.execute(
                """UPDATE agent_cloudlab_autoscaling_profile_reservations
                   SET profile_snapshot=$2::jsonb,updated_at=NOW()
                   WHERE deployment_profile=$1""",
                setup,
                snapshot,
            )

    async def _reach_the_pool(self, conn: Any) -> None:
        """Give each server of the pool the renewal policy, and let decisions start anew."""
        await conn.execute(
            """UPDATE agent_compute_allocations a
               SET policy=$1::jsonb,revision=a.revision+1,updated_at=NOW()
               FROM agent_cloudlab_autoscaling_members m
               WHERE m.allocation_id=a.id
                 AND m.state<>'released'
                 AND a.observed_state NOT IN ('terminated','absent')
                 AND a.policy IS DISTINCT FROM $1::jsonb""",
            json.dumps(self._policy["renewal_policy"]),
        )
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_runtime
               SET generation=generation+1,pressure_since=NULL,idle_since=NULL,
                   cooldown_until=NULL,blocker_code=NULL,blocker_message=NULL,
                   last_decision=CASE WHEN last_decision ? 'failed_servers'
                       THEN jsonb_set(last_decision,'{failed_servers,count}','0')
                           #- '{failed_servers,failed_at}' #- '{failed_servers,unplaced}'
                       ELSE last_decision END,
                   updated_at=NOW() WHERE id"""
        )


class ResavedPolicy(AutoscalingDocument):
    """The whole policy as its own form saves it. Every save starts a new revision."""

    again = True

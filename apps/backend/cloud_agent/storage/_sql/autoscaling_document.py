"""Where the auto-scaling policy is stored, and what a save of it does to the pool."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, ClassVar, override

from cloud_agent.domain.audited_changes import audited_changes
from cloud_agent.domain.compute import CONNECTION_NEEDS_TOKEN, pool_checks
from cloud_agent.domain.compute_forms import (
    CHAMELEON,
    CLOUDLAB,
    POOL_GROUP,
    POOL_PARAMETERS,
    SSH_KEY,
    flattened_pool,
    provider_of,
)
from cloud_agent.domain.compute_values import CloudLabAutoscalingPolicy
from cloud_agent.domain.configuration import Edit, PoolMoved, SettingRefusal
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.settings_pages import settings_of
from cloud_agent.storage._sql.compute_accounts import CLOUDLAB_ADDRESS, present_status
from cloud_agent.storage._sql.compute_document import ComputeDocument
from cloud_agent.storage._sql.configuration import Document
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

_FIELDS = tuple(CloudLabAutoscalingPolicy.model_fields)
_POLICY_SQL = "SELECT * FROM agent_cloudlab_autoscaling_policy WHERE id"
_SET = "agent.compute.cloudlab_autoscaling.set"
#: What only one provider's servers have. An earlier release recorded it without the provider, so of
#: the rest nobody can tell whose it was.
_OF_ONE_PROVIDER = {
    **dict.fromkeys(CLOUDLAB.fields.keys() - CHAMELEON.fields.keys(), CLOUDLAB.name),
    **dict.fromkeys(CHAMELEON.fields.keys() - CLOUDLAB.fields.keys(), CHAMELEON.name),
    **{key.partition(".")[2]: CLOUDLAB.name for key in (POOL_GROUP, POOL_PARAMETERS)},
}

#: A server added by hand that has the setup.
_MANUAL_OWNER_SQL = """
SELECT a.id FROM agent_compute_allocations a
LEFT JOIN agent_cloudlab_autoscaling_members m ON m.allocation_id=a.id
WHERE a.deployment_profile->>'id'=$1
  AND a.observed_state NOT IN ('terminated','absent')
  AND m.allocation_id IS NULL LIMIT 1"""

#: Decisions start anew: the pool waits for nothing, and adds servers again after failures.
START_ANEW_SQL = """
UPDATE agent_cloudlab_autoscaling_runtime
SET generation=generation+1,pressure_since=NULL,idle_since=NULL,
    cooldown_until=NULL,blocker_code=NULL,blocker_message=NULL,
    last_decision=CASE WHEN last_decision ? 'failed_servers'
        THEN jsonb_set(last_decision,'{failed_servers,count}','0')
            #- '{failed_servers,failed_at}' #- '{failed_servers,unplaced}'
        ELSE last_decision END,
    updated_at=NOW() WHERE id"""


class AutoscalingDocument(Document):
    """The auto-scaling policy. A save of it also reserves server setups and reaches the pool."""

    order = 4
    changes_policy = True
    actions = (_SET,)
    target_id = "cloudlab_autoscaling"
    secrets: ClassVar[Mapping[str, Collection[str]]] = {POOL_PARAMETERS: ()}
    #: Someone who turned the pool off again wants it off, whatever it was before.
    forgives_changes_put_back = False
    former_names: ClassVar = {
        (_SET, f"configuration.{path}"): f"{provider}.{path}"
        for path, provider in _OF_ONE_PROVIDER.items()
    }
    former_values_fit = True
    unset: ClassVar = flattened_pool(CloudLabAutoscalingPolicy().model_dump(mode="json"))
    #: Saving the same policy again clears what the pool gave up on, for the page of its own form.
    again: ClassVar[bool] = False

    @override
    def knows(self, key: str) -> bool:
        return key in _FIELDS or key.startswith("renewal_policy.") or provider_of(key) is not None

    @override
    def seen(self, key: str, stored: Any) -> Any:
        if stored is None and key in ComputeDocument.unset:
            # A pool that was not given it starts from what every new server does.
            return self._compute.current(key)
        return super().seen(key, stored)

    @override
    def asks(self, key: str) -> bool:
        """Turning the pool off stops what costs money, so nothing holds it up."""
        return key != "enabled" or bool(self.after.get(key))

    @override
    def was(self, key: str, stored: Any) -> Any:
        """A default that was saved since the review may have been another one then."""
        reviewed = self._compute.revision == self.edit.defaults_revision
        if stored is None and key in ComputeDocument.unset and not reviewed:
            return None
        return super().was(key, stored)

    @override
    def goes_with(self, key: str) -> Collection[str]:
        """A save that leaves the pool on was reviewed with everything the pool has.

        One setting of the save stands for that, so that it is asked once: of those that the save
        changes the one that was reviewed longest ago, since the settings that were entered later
        may have been reviewed with the pool as it is now. Among several, whether the pool is on.
        """
        changes = self.changes
        by = min(
            (one for one in self.edit.changes if one in changes),
            key=lambda one: (self.edit.reviewed_at(one), one != "enabled"),
            default=None,
        )
        if key != by or not self.after.get("enabled"):
            return super().goes_with(key)
        provider = self.before.get("provider_id")
        return [
            one
            for one in settings_of("autoscaling")
            if one != key and provider_of(one) in (None, provider)
        ]

    @property
    @override
    def defaults(self) -> Document:
        return self._compute

    @override
    def takes_defaults(self, key: str) -> Collection[str]:
        """Those that a pool is given when it is turned on or changes its provider.

        One that the save returns to its default is taken by itself.
        """
        if not self.after.get("enabled"):
            # A pool that is off shows the defaults of now and stores none.
            return ()
        provider, sent = self.after.get("provider_id"), self.edit.changes
        refused = {one.key for one in self.refused}
        taken = [
            one
            for one in ComputeDocument.unset
            if provider_of(one) == provider
            and one not in refused
            and (self.before.get(one) if one not in sent else sent[one]) is None
        ]
        if key in taken:
            return [key]
        by = next(one for one in ("enabled", "provider_id", *sent) if one in sent)
        return [one for one in taken if one not in sent] if key == by else ()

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
            PoolMoved: The policy, or what new servers start from, was saved after the
                preparation read it.
        """
        beside = self.beside.get(("compute", None))
        if isinstance(beside, ComputeDocument):
            # It is held before this one, and not written yet.
            self._compute = beside
        else:
            # The policy lock, which every save of it takes too, keeps it as it is.
            self._compute = ComputeDocument(Edit("compute", {}))
            await self._compute.load(conn)
        await super().hold(conn)
        runtime = await conn.fetchrow(
            "SELECT generation FROM agent_cloudlab_autoscaling_runtime WHERE id FOR UPDATE"
        )
        if self._current is None or runtime is None:
            raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
        pool = self.edit.pool
        if pool is None:
            # A value of it was refused already, so nothing is saved.
            return
        if pool.revision != self.revision:
            raise PoolMoved
        if pool.compute_revision not in (None, self._compute.revision):
            raise PoolMoved
        self._policy = dict(pool.policy)
        self.after = flattened_pool(self._policy)
        self._checks_account, self._needed_setups = pool_checks(self._current, self._policy)

    @property
    @override
    def changes(self) -> dict[str, dict[str, Any]]:
        """Also what the preparation filled in, from the defaults of new servers."""
        if self.edit.pool is None:
            return super().changes
        return audited_changes(self.before, self.after, unset=self.unset, secrets=self.secrets)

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
        if policy["enabled"]:
            refusals += await self._unusable_key(conn)
        if not self._needed_setups <= self.edit.pool.setups.keys():
            message = "Every server setup must be prepared and ready."
            refusals.append(self.refusal("deployment_profiles", message, "setup_unavailable"))
        if policy["enabled"] and await self._pinned(conn):
            message = "Set the server for new sandboxes to Any server before auto-scaling is on."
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
        account = policy.get("connection_id")
        if self._checks_account and account is not None:
            status = await self._status(conn, account, provider)
            if status != "verified":
                message = "Check this account first."
                if status == CONNECTION_NEEDS_TOKEN:
                    message = (
                        "Enter the token of this account again first: the API address changed."
                    )
                refusals.append(self.refusal("connection_id", message, "connection_unverified"))
        for setup in sorted(self._needed_setups):
            refusals += await self._unfit_setup(conn, setup)
        return refusals

    async def _pinned(self, conn: Any) -> bool:
        servers = self.beside.get(("servers", None))
        if servers is not None:
            return bool(servers.after.get("active_host"))
        return bool(await conn.fetchval("SELECT active_host FROM agent_runner_policy WHERE id"))

    async def _unusable_key(self, conn: Any) -> list[SettingRefusal]:
        """Every server signs in with the one SSH key, which must have been checked."""
        compute = self._compute
        if SSH_KEY in compute.changes or SSH_KEY in {one.key for one in compute.refused}:
            # The save names another key, and what is wrong with it is said there.
            return []
        key = compute.current(SSH_KEY)
        if key and await self._status(conn, key, "existing_ssh") == "verified":
            return []
        message = "Check this SSH key first." if key else "Choose the SSH key of new servers."
        return [
            SettingRefusal(
                "compute",
                None,
                SSH_KEY,
                f"{message} Auto-scaling signs in with it.",
                "connection_unverified",
            )
        ]

    async def _status(self, conn: Any, connection: str, provider: str) -> str | None:
        account = await conn.fetchrow(
            """SELECT status, entered_for FROM agent_compute_connections
               WHERE id=$1 AND provider_id=$2 FOR SHARE""",
            connection,
            provider,
        )
        if account is None:
            return None
        application = self.beside.get(("application", None))
        address = application.after.get(CLOUDLAB_ADDRESS, "") if application else None
        return present_status(provider, *account, address=address)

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
               SET policy=$1::jsonb,policy_revision=a.policy_revision+1,
                   revision=a.revision+1,updated_at=NOW()
               FROM agent_cloudlab_autoscaling_members m
               WHERE m.allocation_id=a.id
                 AND m.state<>'released'
                 AND a.observed_state NOT IN ('terminated','absent')
                 AND a.policy IS DISTINCT FROM $1::jsonb""",
            json.dumps(self._policy["renewal_policy"]),
        )
        await conn.execute(START_ANEW_SQL)


class ResavedPolicy(AutoscalingDocument):
    """The whole policy as its own form saves it. Every save starts a new revision."""

    again = True

    @override
    def takes_defaults(self, key: str) -> Collection[str]:
        """None: the form sends the values themselves."""
        return ()

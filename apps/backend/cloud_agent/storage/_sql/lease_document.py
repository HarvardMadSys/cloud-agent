"""Where the lease settings of one allocation are stored, and what refuses them."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, ClassVar, override

from pydantic import ValidationError

from cloud_agent.domain.compute import LEASE_IS_ON_THE_OTHER_NODE, replacement_refusal
from cloud_agent.domain.compute_forms import LEASE, LeaseSettings, refusal_of
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.settings_pages.lease import LEASE_SETTINGS
from cloud_agent.storage._sql.configuration import Document
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.domain.configuration import Edit, SettingRefusal

_MODE = "management_mode"
_LEASE_SQL = """
SELECT a.*,
       (SELECT min(h.host) FROM agent_runner_hosts h
        JOIN agent_compute_nodes n ON n.id = h.compute_node_id
        WHERE n.allocation_id = a.id) AS host,
       EXISTS (
           SELECT 1 FROM agent_cloudlab_autoscaling_members m WHERE m.allocation_id = a.id
       ) AS autoscaling_owned
FROM agent_compute_allocations a WHERE a.id = $1"""
#: Whether the allocation is one end of a move, and the Host is on the other end: a node that is
#: being prepared, or one that was left. The lease settings of the Host's node go along with it.
_WITHOUT_ITS_HOST_SQL = """
SELECT EXISTS (
    SELECT 1 FROM agent_compute_allocations a
    JOIN agent_compute_allocations other
      ON other.id = a.predecessor_id OR other.predecessor_id = a.id
    JOIN agent_compute_nodes n ON n.allocation_id = other.id
    JOIN agent_runner_hosts h ON h.compute_node_id = n.id
    WHERE a.id = $1
) AND NOT EXISTS (
    SELECT 1 FROM agent_compute_nodes n JOIN agent_runner_hosts h ON h.compute_node_id = n.id
    WHERE n.allocation_id = $1
)"""


class LeaseDocument(Document):
    """The renewal policy of an allocation, and whether this deployment manages it.

    While a server moves to a new node, only the allocation of the node that has its Host is saved.
    """

    order = 5
    changes_admission = True
    target_type = "compute_server"
    actions = ("agent.compute.allocation.policy",)
    # A server that moved has had several allocations, and its lease settings went along. The records
    # name the server; ``predecessor_id`` is gone soon after the move.
    of_target_sql = """(
        l.target_id = {target} OR EXISTS (
            SELECT 1 FROM agent_runner_hosts h
            JOIN agent_compute_nodes n ON n.id = h.compute_node_id
            WHERE n.allocation_id = {target} AND h.host = l.details ->> 'host'
              AND h.first_seen_at <= l.created_at))"""
    unset: ClassVar = LeaseSettings().model_dump(mode="json")

    #: The allocation, or ``None`` when there is none of that id.
    row: Any = None

    @property
    @override
    def target_id(self) -> str:
        assert self.edit.target is not None
        return self.edit.target

    @override
    @classmethod
    def recorded_host(cls, target_id: str, details: Mapping[str, Any]) -> str | None:
        return details.get("host")

    @override
    def knows(self, key: str) -> bool:
        return key in LEASE.fields

    @override
    async def load(self, conn: Any, *, lock: bool = False) -> None:
        row = await conn.fetchrow(
            f"{_LEASE_SQL} FOR UPDATE OF a" if lock else _LEASE_SQL, self.target_id
        )
        self.row = row
        if row is not None:
            self.revision = row["policy_revision"]
            stored = {**(load_json(row["policy"]) or {}), _MODE: row[_MODE]}
            self.before = {key: value for key, value in stored.items() if self.knows(key)}

    @property
    @override
    def missing(self) -> bool:
        return self.row is None

    @property
    @override
    def unseen(self) -> list[str]:
        """None: the whole policy is stored, defaults too."""
        return []

    @override
    async def refusals(self, conn: Any) -> list[SettingRefusal]:
        if self.row is None:
            message = "The allocation does not exist."
            return [self.refusal(key, message) for key in self.edit.changes]
        if await self._is_without_its_host(conn):
            return [self.refusal(key, LEASE_IS_ON_THE_OTHER_NODE) for key in self.changes]
        if self.row["autoscaling_owned"]:
            message = "Auto-scaling sets the lease of this server."
            return [self.refusal(key, message, "autoscaling_managed") for key in self.changes]
        if self.row["release_committed_at"] is not None:
            return [self.refusal(key, "This server is being released.") for key in self.changes]
        return self._unfit() if self.changes else []

    async def _is_without_its_host(self, conn: Any) -> bool:
        """Under the save's fence no Host changes its node, so the answer holds for the save."""
        return await conn.fetchval(_WITHOUT_ITS_HOST_SQL, self.target_id)

    def _unfit(self) -> list[SettingRefusal]:
        """What the values refuse of each other, and the lease and its provider of them."""
        assert self.row is not None
        try:
            lease = LeaseSettings.model_validate({**self.unset, **self.after})
        except ValidationError as exc:
            return [
                self.refusal(path, refusal_of(LEASE_SETTINGS[path], words))
                for path, words in LEASE.refused(exc).items()
            ]
        refusals, managed = [], lease.management_mode == "manage"
        if managed and not self.row["scope_complete"] and _MODE in self.changes:
            message = "What belongs to this lease has not been read completely yet."
            refusals.append(self.refusal(_MODE, message))
        if lease.enabled:
            if self.row["provider_id"] not in self.edit.support.renews:
                refusals.append(self.refusal("enabled", "This lease cannot be renewed from here."))
            elif not managed or not self.row["scope_complete"]:
                message = (
                    "Only a lease this deployment manages, and has read completely, is renewed."
                )
                refusals.append(self.refusal("enabled", message))
        if lease.rotation_enabled:
            allocation = {
                **dict(self.row),
                "configuration": load_json(self.row["configuration"]),
                "deployment_profile": load_json(self.row["deployment_profile"]),
            }
            replaces = self.row["provider_id"] in self.edit.support.replaces
            refused = replacement_refusal(allocation, provider_replaces=replaces)
            if refused is not None:
                refusals.append(self.refusal("rotation_enabled", refused[1]))
        return refusals

    @override
    async def write(self, conn: Any, *, raised: int = 1) -> int:
        policy = {**self.unset, **self.after}
        mode = policy.pop(_MODE)
        return await conn.fetchval(
            """UPDATE agent_compute_allocations
               SET policy=$2::jsonb,management_mode=$3,policy_revision=policy_revision+$4,
                   revision=revision+$4,updated_at=NOW()
               WHERE id=$1 RETURNING policy_revision""",
            self.target_id,
            json.dumps(policy),
            mode,
            raised,
        )

    @override
    def record(self) -> tuple[str, dict[str, Any]]:
        assert self.row is not None
        host = {} if self.row["host"] is None else {"host": self.row["host"]}
        return self.actions[0], {"allocation_id": self.target_id, **host}


class ResavedLease(LeaseDocument):
    """The whole policy of one allocation as its own form saves it, checked by its caller.

    Every save starts a new revision. The form was read at a revision of the allocation, which also
    counts what is no setting.
    """

    def __init__(self, edit: Edit, *, expected_revision: int) -> None:
        super().__init__(edit)
        self._expected_revision = expected_revision

    @override
    async def hold(self, conn: Any) -> None:
        await super().hold(conn)
        if await self._is_without_its_host(conn):
            raise StorageConflict(ConflictCode.ALLOCATION_WITHOUT_ITS_HOST)
        if (
            self.row is None
            or self.row["revision"] != self._expected_revision
            or self.row["release_committed_at"] is not None
        ):
            raise StorageConflict(ConflictCode.REVISION_CONFLICT)

    @property
    @override
    def saved_again(self) -> bool:
        return True

    @override
    async def refusals(self, conn: Any) -> list[SettingRefusal]:
        return []

"""Where each document of the configuration is stored, and what only the database can refuse."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, ClassVar, override

from cloud_agent import settings
from cloud_agent.domain.signup_domains import SIGNUP_DOMAINS, domain_entries
from cloud_agent.storage._sql.archive_document import ArchiveDocument
from cloud_agent.storage._sql.autoscaling_document import AutoscalingDocument
from cloud_agent.storage._sql.compute_admission import host_compute_admission
from cloud_agent.storage._sql.compute_document import ComputeDocument
from cloud_agent.storage._sql.configuration import Document, Record, read_records
from cloud_agent.storage._sql.lease_document import LeaseDocument
from cloud_agent.storage._sql.rows import load_json
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY, admin_values

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.domain.configuration import DocumentName, SettingRefusal

#: The server for new sandboxes, a setting of ``servers`` with a column of its own.
ACTIVE_HOST = "active_host"
#: The turns one server is asked to run at once, a setting of ``server`` with a column of its own.
SLOTS = "slots"


_APPLICATION_SQL = 'SELECT revision, "values" FROM agent_settings WHERE id = TRUE'
_SERVERS_SQL = """
SELECT host_settings, active_host, host_settings_revision FROM agent_runner_policy WHERE id"""
_SERVER_SQL = """
SELECT h.settings_desired, h.slots_desired, h.slots_total, h.settings_revision,
       EXISTS (
           SELECT 1 FROM agent_compute_nodes n
           JOIN agent_cloudlab_autoscaling_members m ON m.allocation_id = n.allocation_id
           WHERE n.id = h.compute_node_id AND m.state <> 'released'
       ) AS autoscaling_managed
FROM agent_runner_hosts h WHERE h.host = $1"""


def settings_snapshot(row: Any) -> tuple[int, dict[str, Any]]:
    """The revision and the values of the application row; ``(-1, {})`` without one."""
    if row is None:
        return -1, {}
    values = row["values"]
    if isinstance(values, str):
        values = json.loads(values)
    return int(row["revision"]), dict(values)


async def saved_settings(conn: Any) -> dict[str, Any]:
    """The application settings as they are saved now, for a decision in this transaction.

    Encoded, and without those that nobody has saved. A process adopts what another one saves a
    few seconds later.
    """
    return settings_snapshot(await conn.fetchrow(_APPLICATION_SQL))[1]


async def saved_setting(conn: Any, key: str) -> str:
    """One of them that is no secret, with its default where nobody has saved it."""
    return str((await saved_settings(conn)).get(key, settings.SETTINGS_BY_KEY[key].default))


class ApplicationDocument(Document):
    """The application settings: one row, whose secrets are encrypted."""

    order = 0
    actions = ("agent.settings.update",)
    target_id = "application"
    unset: ClassVar = {
        setting.key: setting.default for setting in settings.SETTINGS if not setting.secret
    }
    secrets: ClassVar = {
        setting.key: setting.sent_to for setting in settings.SETTINGS if setting.secret
    }

    @override
    def knows(self, key: str) -> bool:
        return key in settings.SETTINGS_BY_KEY

    @override
    async def load(self, conn: Any, *, lock: bool = False) -> None:
        row = await conn.fetchrow(f"{_APPLICATION_SQL} FOR UPDATE" if lock else _APPLICATION_SQL)
        if row is None:
            raise RuntimeError("Agent settings have not been initialized.")
        self.revision, self.before = settings_snapshot(row)

    @override
    async def fixed(self, conn: Any) -> dict[str, str]:
        saved = [key for key in settings.KEPT_KEYS if self.before.get(key)]
        return dict.fromkeys(saved, "Cannot be replaced: stored credentials are encrypted with it.")

    @override
    async def hold(self, conn: Any) -> None:
        await super().hold(conn)
        found = {refusal.key: ValueError(refusal.message) for refusal in self.refused}
        self.after = settings.validate_settings_update(self.before, self.merged(), found)
        for refusal in self.refused:
            del found[refusal.key]
        self._found = found

    @override
    async def refusals(self, conn: Any) -> list[SettingRefusal]:
        return [self.refusal(key, str(refused)) for key, refused in self._found.items()]

    @property
    @override
    def changes(self) -> dict[str, dict[str, Any]]:
        changes = super().changes
        if SIGNUP_DOMAINS in changes:
            before, after = (
                dict.fromkeys(domain_entries(values.get(SIGNUP_DOMAINS) or ""))
                for values in (self.before, self.after)
            )
            # A longer list is cut in the record, where a domain at its end would be missing.
            changes[SIGNUP_DOMAINS] |= {
                "added": [entry for entry in after if entry not in before],
                "removed": [entry for entry in before if entry not in after],
            }
        return changes

    @override
    async def write(self, conn: Any, *, raised: int = 1) -> int:
        return await conn.fetchval(
            """
            UPDATE agent_settings
            SET revision = revision + $2, "values" = $1::jsonb, updated_at = NOW()
            WHERE id = TRUE
            RETURNING revision
            """,
            json.dumps(self.after),
            raised,
        )


class ServersDocument(Document):
    """The settings of every server, and the server for new sandboxes."""

    order = 1
    changes_policy = True
    actions = ("agent.host_settings.set", "agent.runner_host.set_active")
    alone: ClassVar = {"agent.runner_host.set_active": ACTIVE_HOST}
    former_names: ClassVar = {("agent.runner_host.set_active", "host"): ACTIVE_HOST}
    target_id = "host_defaults"

    @override
    def knows(self, key: str) -> bool:
        return key == ACTIVE_HOST or key in HOST_SETTINGS_BY_KEY

    @override
    def seen(self, key: str, stored: Any) -> Any:
        """A setting nobody saved is its default on every server."""
        if stored is None and key == ACTIVE_HOST:
            return ""
        setting = HOST_SETTINGS_BY_KEY.get(key)
        return setting.default if stored is None and setting else stored

    @property
    @override
    def changes(self) -> dict[str, dict[str, Any]]:
        """A stored default that is no longer stored changes nothing on a server."""
        return {
            key: change
            for key, change in super().changes.items()
            if key in self.after or change["previous"] != self.seen(key, None)
        }

    @override
    async def load(self, conn: Any, *, lock: bool = False) -> None:
        row = await conn.fetchrow(f"{_SERVERS_SQL} FOR UPDATE" if lock else _SERVERS_SQL)
        if row is not None:
            self.revision = row["host_settings_revision"]
            self.before = dict(load_json(row["host_settings"]) or {})
            if row["active_host"] is not None:
                self.before[ACTIVE_HOST] = row["active_host"]
        for key in self.before.keys() - admin_values(self.before).keys() - {ACTIVE_HOST}:
            if key in HOST_SETTINGS_BY_KEY:
                self.problems[key] = (
                    "The saved value is outside the limits of this release. Servers use the default."
                )

    @override
    async def refusals(self, conn: Any) -> list[SettingRefusal]:
        host = self.after.get(ACTIVE_HOST)
        if ACTIVE_HOST not in self.changes or host is None:
            return []
        # Locked, or a concurrent removal could leave the queue pinned to a gone host.
        known = await conn.fetchval(
            "SELECT 1 FROM agent_runner_hosts WHERE host = $1 FOR SHARE", host
        )
        if not known:
            return [self.refusal(ACTIVE_HOST, f"There is no server {host}.", "unknown_server")]
        admitted, _ = await host_compute_admission(conn, host)
        if admitted:
            return []
        return [
            self.refusal(
                ACTIVE_HOST,
                f"{host} takes no new sandboxes: its compute resource is unavailable, expiring "
                "or being removed.",
            )
        ]

    @override
    async def write(self, conn: Any, *, raised: int = 1) -> int:
        values = dict(self.after)
        host = values.pop(ACTIVE_HOST, None)
        # An upsert: against a database whose singleton row is missing, a bare UPDATE touches
        # nothing and still reports success.
        return await conn.fetchval(
            """
            INSERT INTO agent_runner_policy
                (id, active_host, host_settings, host_settings_import_excluded,
                 host_settings_revision)
            VALUES (TRUE, $1, $2::jsonb, $3::text[], $4)
            ON CONFLICT (id) DO UPDATE
            SET active_host = EXCLUDED.active_host,
                host_settings = EXCLUDED.host_settings,
                host_settings_revision = agent_runner_policy.host_settings_revision + $4,
                host_settings_import_excluded = ARRAY(
                    SELECT DISTINCT key FROM unnest(
                        agent_runner_policy.host_settings_import_excluded ||
                        EXCLUDED.host_settings_import_excluded
                    ) AS touched(key)
                ),
                updated_at = NOW()
            RETURNING host_settings_revision
            """,
            host,
            json.dumps(values),
            [key for key in (*self.changes, *self.unseen) if key != ACTIVE_HOST],
            raised,
        )

    @override
    def record(self) -> tuple[str, dict[str, Any]]:
        if set(self.changes) == {ACTIVE_HOST}:
            return self.actions[1], {"new_host": self.after.get(ACTIVE_HOST)}
        return super().record()

    @override
    async def records(self, conn: Any, after: int) -> list[Record]:
        records = await super().records(conn, after)
        if len(records) == self.revision - after:
            return records
        # A choice of the server for new sandboxes alone is filed under that server.
        chosen = await conn.fetch(
            """
            SELECT action, details::text AS details, COALESCE(actor_label, actor_id) AS by,
                   created_at AS at
            FROM agent_admin_audit_log
            WHERE target_type = 'host' AND action = $1
            ORDER BY id DESC LIMIT $2
            """,
            self.actions[1],
            self.revision - after,
        )
        records += [record for record in read_records(chosen, {}) if record.revision > after]
        return sorted(records, key=lambda record: record.revision, reverse=True)


class ServerDocument(Document):
    """One server's own settings, and the turns it is asked to run at once."""

    order = 6
    target_type = "host"
    actions = ("agent.runner_host.set_settings", "agent.runner_host.set_slots")
    alone: ClassVar = {"agent.runner_host.set_slots": SLOTS}
    # A server that was added again under the same id starts anew.
    of_target_sql = """l.target_id = {target} AND l.created_at >= COALESCE(
        (SELECT first_seen_at FROM agent_runner_hosts WHERE host = {target}), '-infinity')"""

    @override
    @classmethod
    def recorded_host(cls, target_id: str, details: Mapping[str, Any]) -> str | None:
        return target_id

    @property
    @override
    def target_id(self) -> str:
        assert self.edit.target is not None
        return self.edit.target

    @override
    def knows(self, key: str) -> bool:
        return key == SLOTS or key in HOST_SETTINGS_BY_KEY

    @override
    async def load(self, conn: Any, *, lock: bool = False) -> None:
        self._row = await conn.fetchrow(
            f"{_SERVER_SQL} FOR UPDATE OF h" if lock else _SERVER_SQL,
            self.edit.target,
        )
        if self._row is not None:
            self.revision = self._row["settings_revision"]
            self.before = dict(load_json(self._row["settings_desired"]) or {})
            if self._row["slots_desired"] is not None:
                self.before[SLOTS] = self._row["slots_desired"]

    @property
    @override
    def missing(self) -> bool:
        return self._row is None

    @override
    async def refusals(self, conn: Any) -> list[SettingRefusal]:
        if self._row is None:
            message = f"There is no server {self.edit.target}."
            return [self.refusal(key, message, "unknown_server") for key in self.edit.changes]
        if SLOTS in self.changes and self._row["autoscaling_managed"]:
            message = "Auto-scaling sets how many turns this server runs at once."
            return [self.refusal(SLOTS, message, "autoscaling_managed")]
        return []

    @override
    async def write(self, conn: Any, *, raised: int = 1) -> int:
        values = dict(self.after)
        slots = values.pop(SLOTS, None)
        return await conn.fetchval(
            """
            UPDATE agent_runner_hosts
            SET settings_desired = $2::jsonb,
                slots_desired = $3,
                settings_revision = settings_revision + $5,
                settings_import_excluded = ARRAY(
                    SELECT DISTINCT key
                    FROM unnest(settings_import_excluded || $4::text[]) AS touched(key)
                )
            WHERE host = $1
            RETURNING settings_revision
            """,
            self.edit.target,
            json.dumps(values),
            slots,
            [key for key in self.changes if key != SLOTS],
            raised,
        )

    @override
    def record(self) -> tuple[str, dict[str, Any]]:
        assert self._row is not None
        details = {"host": self.edit.target}
        if set(self.changes) == {SLOTS}:
            return self.actions[1], {**details, "reported": self._row["slots_total"]}
        return self.actions[0], details


DOCUMENTS: dict[DocumentName, type[Document]] = {
    "application": ApplicationDocument,
    "servers": ServersDocument,
    "server": ServerDocument,
    "sandbox-archive": ArchiveDocument,
    "compute": ComputeDocument,
    "autoscaling": AutoscalingDocument,
    "lease": LeaseDocument,
}

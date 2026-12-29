"""Where the compute defaults are stored: the SSH key, each provider's form and Server setup's."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, ClassVar, override

from cloud_agent.domain.audit import ACTIONS
from cloud_agent.domain.compute_forms import (
    COMPUTE_FORMS,
    SERVER_SETUP,
    SSH_KEY,
    default_of,
    flattened,
    nested,
    refusal_of,
)
from cloud_agent.settings_pages import settings_of
from cloud_agent.storage._sql.configuration import Document, Record, read_records
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from cloud_agent.domain.configuration import SettingRefusal

#: The key a run of Server setup signs in with. Only a run says it, and no page shows it.
SETUP_KEY = f"{SERVER_SETUP.name}.control.connection_id"
_SEVERAL = "agent.compute.defaults.set"
#: The action of a save that changes one part alone, by the part.
_ACTIONS = {
    SSH_KEY: "agent.compute.ssh_key.set",
    "cloudlab": "agent.compute.cloudlab_defaults.set",
    "chameleon": "agent.compute.chameleon_defaults.set",
    SERVER_SETUP.name: "agent.compute.server_setup.set",
}

_COMPUTE_SQL = """
SELECT compute_defaults, compute_defaults_revision FROM agent_runner_policy WHERE id"""


def setup_values(automatic: dict[str, Any]) -> dict[str, Any]:
    """Server setup's values: those saved since its last run, or else what that run was given."""
    values = automatic.get("values", automatic.get("request")) or {}
    return {key: value for key, value in values.items() if key != "request_id"}


class ComputeDocument(Document):
    """What a new server starts from. A provider's values are defaults of its form."""

    order = 3
    changes_policy = True
    actions = (_SEVERAL, *_ACTIONS.values())
    target_id = "compute_defaults"
    unset: ClassVar = {key: default_of(key) for key in settings_of("compute")}
    #: An earlier release wrote the path in the form alone.
    former_names: ClassVar = {
        (_ACTIONS[part], path): f"{part}.{path}"
        for part, _, path in (key.partition(".") for key in (*unset, SETUP_KEY))
        if path
    }

    @override
    def knows(self, key: str) -> bool:
        return key in self.unset or key == SETUP_KEY

    @override
    async def load(self, conn: Any, *, lock: bool = False) -> None:
        row = await conn.fetchrow(f"{_COMPUTE_SQL} FOR UPDATE" if lock else _COMPUTE_SQL)
        self._stored: dict[str, Any] = {}
        if row is not None:
            self.revision = row["compute_defaults_revision"]
            self._stored = dict(load_json(row["compute_defaults"]) or {})
        forms = {
            **self._stored,
            SERVER_SETUP.name: setup_values(self._stored.get("automatic_setup") or {}),
        }
        self.before = {
            f"{name}.{path}": value
            for name in COMPUTE_FORMS
            for path, value in flattened(forms.get(name) or {}).items()
            if value is not None and self.knows(f"{name}.{path}")
        }
        if self._stored.get(SSH_KEY):
            self.before[SSH_KEY] = self._stored[SSH_KEY]
        self.problems = self._checked(self.before)[1]

    def _checked(self, values: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        """The values as their models write them, and why one is refused."""
        written, refused = dict(values), {}
        for name, form in COMPUTE_FORMS.items():
            mine = {
                path: values[f"{name}.{path}"] for path in form.fields if f"{name}.{path}" in values
            }
            checked, unfit = form.check(mine)
            written.update({f"{name}.{path}": value for path, value in checked.items()})
            for path, message in unfit.items():
                setting = settings_of("compute")[f"{name}.{path}"]
                refused[setting.key] = refusal_of(setting, message)
        return written, refused

    @override
    async def hold(self, conn: Any) -> None:
        await super().hold(conn)
        written, unfit = self._checked(self.after)
        self.after = written
        touched = {key.partition(".")[0] for key in self.edit.changes}
        # A form is stored whole, so what cannot be used has to be replaced with any change of it.
        self._unfit = {
            key: message for key, message in unfit.items() if key.partition(".")[0] in touched
        }

    @override
    async def refusals(self, conn: Any) -> list[SettingRefusal]:
        refusals = [self.refusal(key, message) for key, message in self._unfit.items()]
        key = self.after.get(SSH_KEY)
        if SSH_KEY not in self.changes:
            return refusals
        if key is None:
            if await self._scales(conn):
                message = (
                    "Auto-scaling is on and signs in with this SSH key. Choose another or turn "
                    "auto-scaling off first."
                )
                refusals.append(self.refusal(SSH_KEY, message, "key_in_use"))
            return refusals
        status = await conn.fetchval(
            """SELECT status FROM agent_compute_connections
               WHERE id=$1 AND provider_id='existing_ssh' FOR SHARE""",
            key,
        )
        if status is None:
            refusals.append(self.refusal(SSH_KEY, "There is no such SSH key.", "unknown_key"))
        elif status != "verified" and await self._scales(conn):
            message = "Check this SSH key first: auto-scaling is on and signs in with it."
            refusals.append(self.refusal(SSH_KEY, message, "unverified_key"))
        return refusals

    async def _scales(self, conn: Any) -> bool:
        pool = self.beside.get("autoscaling")
        if pool is not None:
            return bool(pool.after.get("enabled"))
        return bool(
            await conn.fetchval("SELECT enabled FROM agent_cloudlab_autoscaling_policy WHERE id")
        )

    @override
    async def write(self, conn: Any, *, raised: int = 1) -> int:
        stored = {key: value for key, value in self._stored.items() if key != SSH_KEY}
        if SSH_KEY in self.after:
            stored[SSH_KEY] = self.after[SSH_KEY]
        for name in COMPUTE_FORMS:
            if name not in {key.partition(".")[0] for key in self.edit.changes}:
                continue
            values = nested(
                {
                    key.partition(".")[2]: value
                    for key, value in self.after.items()
                    if key.startswith(f"{name}.")
                }
            )
            if name == SERVER_SETUP.name:
                stored["automatic_setup"] = {
                    **(stored.get("automatic_setup") or {}),
                    "values": values,
                }
            else:
                stored[name] = values
        return await conn.fetchval(
            """
            INSERT INTO agent_runner_policy (id, compute_defaults, compute_defaults_revision)
            VALUES (TRUE, $1::jsonb, $2)
            ON CONFLICT (id) DO UPDATE
            SET compute_defaults = EXCLUDED.compute_defaults,
                compute_defaults_revision = agent_runner_policy.compute_defaults_revision + $2,
                updated_at = NOW()
            RETURNING compute_defaults_revision
            """,
            json.dumps(stored),
            raised,
        )

    @override
    def record(self) -> tuple[str, dict[str, Any]]:
        parts = {key.partition(".")[0] for key in self.changes}
        return (_ACTIONS[parts.pop()] if len(parts) == 1 else _SEVERAL), {}

    @override
    async def records(self, conn: Any, after: int) -> list[Record]:
        # Each part's records are filed under the part.
        rows = await conn.fetch(
            """
            SELECT action, details::text AS details, COALESCE(actor_label, actor_id) AS by,
                   created_at AS at
            FROM agent_admin_audit_log
            WHERE target_type = 'setting' AND target_id = ANY($1::text[])
              AND action = ANY($2::text[])
            ORDER BY id DESC LIMIT $3
            """,
            [ACTIONS[action].fixed_target for action in self.actions],
            list(self.actions),
            self.revision - after,
        )
        return [
            Record(
                record.revision,
                {
                    self.former_names.get((row["action"], key), key): change
                    for key, change in record.changes.items()
                },
                record.by,
                record.at,
            )
            for row in rows
            for record in read_records([row])
            if after < record.revision <= self.revision
        ]

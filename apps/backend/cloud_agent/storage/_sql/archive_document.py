"""Where the sandbox archive settings are stored, and when their bucket stays."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, ClassVar, override

from cloud_agent.domain.sandbox_group import DeletionState, GroupState
from cloud_agent.sandbox_archive.archive_values import ARCHIVE_SETTINGS, unfit_archive_values
from cloud_agent.sandbox_archive.sandbox_archive_credentials import (
    open_archive_secret,
    stored_archive_policy,
)
from cloud_agent.storage._sql.configuration import Document
from cloud_agent.storage._sql.hosts import CONTINUABLE_GROUP_SQL
from cloud_agent.storage._sql.rows import load_json
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

if TYPE_CHECKING:
    from cloud_agent.domain.configuration import SettingRefusal

_KEY_ID = "aws_access_key_id"
_SECRET = "aws_secret_access_key"

#: What the current bucket holds that is read back or deleted through it.
#: Checkpoints: those of every group whose deletion has not completed. A
#: ``pending`` or ``archived`` deletion that fails returns the group to
#: service, as a ``failed`` one already has, and it is restored from its
#: checkpoint like any other. Of a lost group only its restore point counts,
#: from which an administrator can have it restored again while one of its chats
#: can go on; deleting the group retires it. Environment snapshots: those being
#: built, offered (``superseded`` ones during their grace period) or being
#: deleted, whose delete is signed for the bucket the policy names then.
_STORED_IN_BUCKET_SQL = f"""
SELECT
    (SELECT count(*) FROM agent_sandbox_checkpoints c
     JOIN agent_sandboxes g ON g.id = c.sandbox_id
     WHERE g.deletion_state <> {DeletionState.DELETED.sql}
       AND (g.state <> {GroupState.LOST.sql}
            OR (g.container_id IS NULL AND c.id = g.restore_checkpoint_id
                AND c.state IN ('reported', 'verified') AND {CONTINUABLE_GROUP_SQL}))
    ) AS checkpoints,
    (SELECT count(*) FROM agent_environment_snapshots
     WHERE state IN ('building', 'ready', 'superseded', 'deleting')) AS snapshots
"""


def _counted(count: int, one: str, many: str) -> str:
    return f"1 {one}" if count == 1 else f"{count} {many}"


async def _bucket_in_use(conn: Any, current: SandboxArchivePolicy) -> str | None:
    """Why the bucket stays, or ``None`` while nothing is read back from it.

    The bucket is set once (#1014). Checkpoint and snapshot rows record a key
    and an object version but no bucket, and restores and snapshot loads read
    the bucket in force now, so once one of them exists the bucket stays; a
    new deployment still chooses its own, and a mistyped one can be corrected
    until the first lands. Moving a deployment to another bucket is not
    supported. Hosts play no part: each is sent the policy as it is saved.

    The caller holds the runner policy lock exclusively, and every checkpoint
    receipt is recorded under the shared lock (``lock_compute_entry``), so the
    count sees every receipt recorded before the change, and none is recorded
    until it commits. A snapshot build does not take that lock, but the
    control plane signs each archive request only for the bucket the policy
    names when it signs, so an upload signed after the change goes to the new
    bucket or is refused. An object uploaded with a request signed before the
    change and reported after it is not seen here; see the operations guide.
    """
    stored = await conn.fetchrow(_STORED_IN_BUCKET_SQL)
    counts = (
        (
            int(stored["checkpoints"]),
            "checkpoint of a sandbox that may still be restored",
            "checkpoints of sandboxes that may still be restored",
        ),
        (int(stored["snapshots"]), "environment snapshot", "environment snapshots"),
    )
    total = sum(count for count, _, _ in counts)
    if not total:
        return None
    held = " and ".join(_counted(*named) for named in counts if named[0])
    return (
        f"The archive bucket cannot be changed: {held} "
        f"{'is' if total == 1 else 'are'} stored in {current.s3_uri} "
        "and can be read back or deleted only in that bucket. "
        "Moving a deployment to another bucket is not supported."
    )


class ArchiveDocument(Document):
    """The sandbox archive settings. What is stored is what servers receive, and the access key."""

    order = 2
    changes_policy = True
    actions = ("agent.sandbox_archive_settings.set",)
    target_id = "sandbox_archive"
    unset: ClassVar = {
        setting.key: setting.default for setting in ARCHIVE_SETTINGS.values() if not setting.secret
    }
    secrets: ClassVar = {
        setting.key: setting.sent_to for setting in ARCHIVE_SETTINGS.values() if setting.secret
    }

    @override
    def knows(self, key: str) -> bool:
        return key in ARCHIVE_SETTINGS

    @override
    async def hold(self, conn: Any) -> None:
        row = await conn.fetchrow(
            "SELECT sandbox_archive_settings, sandbox_archive_revision "
            "FROM agent_runner_policy WHERE id FOR UPDATE"
        )
        self._policy = stored_archive_policy(row)
        self.revision = self._policy.revision
        stored = dict(load_json(row["sandbox_archive_settings"]) or {}) if row else {}
        # As stored, not as the policy reads: it calls checkpoints off while archives are.
        self.before = {key: value for key, value in stored.items() if key in ARCHIVE_SETTINGS}
        self.before["bucket"] = self._policy.bucket
        self.after = self.merged()
        if open_archive_secret(self.after) == open_archive_secret(self.before):
            # The same key was entered again, under another ciphertext.
            self.after.update({key: self.before[key] for key in self.secrets if key in self.before})

    @override
    async def refusals(self, conn: Any) -> list[SettingRefusal]:
        refused = {refusal.key for refusal in self.refused}
        unfit = unfit_archive_values({**self.unset, **self.after}, refused)
        kept = _SECRET not in self.edit.changes and _SECRET not in refused and _SECRET in self.after
        if kept and _KEY_ID in self.changes and self.after.get(_KEY_ID):
            unfit[_SECRET] = "Enter the secret access key of the new access key ID."
        refusals = [self.refusal(key, message) for key, message in unfit.items()]
        if "bucket" in self.changes:
            in_use = await _bucket_in_use(conn, self._policy)
            if in_use is not None:
                refusals.append(self.refusal("bucket", in_use, "bucket_in_use"))
        return refusals

    @override
    async def write(self, conn: Any, *, raised: int = 1) -> int:
        values = {**self.unset, **self.after, _SECRET: open_archive_secret(self.after)}
        stored = SandboxArchivePolicy(**values).as_storage_dict()
        if _SECRET in stored:
            stored[_SECRET] = self.after[_SECRET]
        if not values["checkpoints_enabled"]:
            stored["checkpoints_enabled"] = False
        for key in self.unset.keys() - self.after:
            # Every reader fills in the default.
            stored.pop(key, None)
        return await conn.fetchval(
            """
            INSERT INTO agent_runner_policy
                (id, sandbox_archive_settings, sandbox_archive_revision, sandbox_archive_updated_at)
            VALUES (TRUE, $1::jsonb, $2, NOW())
            ON CONFLICT (id) DO UPDATE
            SET sandbox_archive_settings = EXCLUDED.sandbox_archive_settings,
                sandbox_archive_revision = agent_runner_policy.sandbox_archive_revision + $2,
                sandbox_archive_updated_at = NOW(),
                updated_at = NOW()
            RETURNING sandbox_archive_revision
            """,
            json.dumps(stored),
            raised,
        )

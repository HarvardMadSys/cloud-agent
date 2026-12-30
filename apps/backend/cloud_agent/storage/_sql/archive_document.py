"""Where the sandbox archive settings are stored, and when their bucket stays."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Any, ClassVar, override

from cloud_agent.domain.audited_changes import RecordedChange
from cloud_agent.domain.sandbox_group import DeletionState, GroupState
from cloud_agent.sandbox_archive.archive_values import (
    ARCHIVE_SETTINGS,
    archive_problems,
    stored_bucket,
    unfit_archive_values,
)
from cloud_agent.sandbox_archive.sandbox_archive_credentials import open_archive_secret
from cloud_agent.storage._sql.configuration import Document
from cloud_agent.storage._sql.hosts import CONTINUABLE_GROUP_SQL
from cloud_agent.storage._sql.rows import load_json
from cloud_agent_shared.sandbox_archive_settings import SANDBOX_ARCHIVE_PREFIX, SandboxArchivePolicy

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.domain.configuration import SettingRefusal

_ARCHIVE_SQL = """
SELECT sandbox_archive_settings, sandbox_archive_revision FROM agent_runner_policy WHERE id"""

_SAVED = "agent.sandbox_archive_settings.set"
_KEY_ID = "aws_access_key_id"
_SECRET = "aws_secret_access_key"
#: What the stored policy leaves out where it is the default.
_LEFT_OUT = ("bucket", "checkpoints_enabled", _KEY_ID)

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


async def _bucket_in_use(conn: Any, bucket: str) -> str | None:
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
        f"{'is' if total == 1 else 'are'} stored in s3://{bucket}/{SANDBOX_ARCHIVE_PREFIX} "
        "and can be read back or deleted only in that bucket. "
        "Moving a deployment to another bucket is not supported."
    )


class ArchiveDocument(Document):
    """The sandbox archive settings. What is stored is what servers receive, and the access key."""

    order = 2
    changes_policy = True
    actions = (_SAVED,)
    former_names: ClassVar = {
        (_SAVED, "s3_uri"): "bucket",
        (_SAVED, "aws_secret_access_key_configured"): _SECRET,
    }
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
    @classmethod
    def recorded(cls, action: str, details: Mapping[str, Any]) -> list[RecordedChange]:
        changes = [
            replace(one, previous=stored_bucket(one.previous), value=stored_bucket(one.value))
            if one.key == "bucket"
            else one
            for one in super().recorded(action, details)
        ]
        if not changes and "new_settings" in details:
            # The whole policy but for the secret, of a save that changed something.
            return [RecordedChange(_SECRET, True, True, True, secret=True)]
        return changes

    @override
    async def load(self, conn: Any, *, lock: bool = False) -> None:
        row = await conn.fetchrow(f"{_ARCHIVE_SQL} FOR UPDATE" if lock else _ARCHIVE_SQL)
        if row is None:
            return
        self.revision = row["sandbox_archive_revision"]
        stored = dict(load_json(row["sandbox_archive_settings"]) or {})
        # Not through the policy: it calls checkpoints off while archives are, and does not say
        # which of its values cannot be read.
        self.before = {key: value for key, value in stored.items() if key in ARCHIVE_SETTINGS}
        if "s3_uri" in stored:
            self.before["bucket"] = stored_bucket(stored["s3_uri"])
        self.problems = archive_problems(self.before)

    @override
    async def fixed(self, conn: Any) -> dict[str, str]:
        in_use = await self._bucket_in_use(conn)
        return {} if in_use is None else {"bucket": in_use}

    async def _bucket_in_use(self, conn: Any) -> str | None:
        # A bucket that cannot be read holds nothing that can be.
        if "bucket" in self.problems:
            return None
        return await _bucket_in_use(conn, self.current("bucket"))

    @override
    async def hold(self, conn: Any) -> None:
        await super().hold(conn)
        for key in _LEFT_OUT:
            if self.after.get(key) == self.unset[key]:
                del self.after[key]
        if _SECRET in self.problems or _SECRET not in self.before:
            return
        if open_archive_secret(self.after) == open_archive_secret(self.before):
            # The same key was entered again, under another ciphertext.
            self.after[_SECRET] = self.before[_SECRET]

    @override
    async def refusals(self, conn: Any) -> list[SettingRefusal]:
        refused = {refusal.key for refusal in self.refused}
        # The policy is stored whole, so what cannot be used has to be replaced with any change.
        kept_broken = self.problems.keys() - self.edit.changes.keys() - refused
        usable = {key: value for key, value in self.after.items() if key not in kept_broken}
        unfit = unfit_archive_values({**self.unset, **usable}, refused | kept_broken)
        for key in kept_broken:
            unfit.setdefault(key, self.problems[key])
        kept = _SECRET not in self.edit.changes and _SECRET not in refused and _SECRET in self.after
        if kept and _KEY_ID in self.changes and self.after.get(_KEY_ID):
            unfit[_SECRET] = "Enter the secret access key of the new access key ID."
        refusals = [self.refusal(key, message) for key, message in unfit.items()]
        if "bucket" in self.changes:
            in_use = await self._bucket_in_use(conn)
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

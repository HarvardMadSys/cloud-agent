"""The sandbox archive settings in the one save, beside the policy that servers receive."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from tests.support.audit import BY_ADMIN
from tests.support.host_pool import archive_settings

from cloud_agent import settings
from cloud_agent.application.configuration import checked_edits
from cloud_agent.domain.configuration import ConfigurationChanged, Edit, SettingsRefused

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEN = {"actor_id": "admin:ben", "admin_ip": "192.0.2.2"}
_KEY = {"aws_access_key_id": "AKIAIOSFODNN7EXAMPLE", "aws_secret_access_key": "x" * 40}
_ON = archive_settings(bucket="example-archives")


@pytest_asyncio.fixture(name="archive")
async def _archive(host_pool_db, host_pool_store, hosts, monkeypatch):
    """The save of the archive settings, and what it left."""
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-save-tests-00001")
    await host_pool_store.settings.seed_settings(settings.initial_settings())

    async def save(reviewed: int | None, *others: Edit, by=BY_ADMIN, **changes: Any) -> int:
        edits = [*others, Edit("sandbox-archive", changes, None, reviewed)]
        checked, refused = checked_edits(edits)
        saved = await host_pool_store.configuration.save(checked, refused=refused, **by)
        return saved[-1].revision

    async def refused(reviewed: int, **changes: Any) -> dict[str, str]:
        with pytest.raises(SettingsRefused) as raised:
            await save(reviewed, **changes)
        return {one.key: one.message for one in raised.value.refusals}

    async def conflicts(reviewed: int, **changes: Any) -> dict[str, Any]:
        with pytest.raises(ConfigurationChanged) as raised:
            await save(reviewed, **changes)
        return {one.key: (one.value, one.by) for one in raised.value.conflicts}

    async def stored() -> dict[str, Any]:
        return json.loads(
            await host_pool_db.fetchval(
                "SELECT sandbox_archive_settings::text FROM agent_runner_policy"
            )
        )

    async def records() -> list[dict[str, Any]]:
        rows = await host_pool_db.fetch(
            "SELECT details::text FROM agent_admin_audit_log "
            "WHERE action = 'agent.sandbox_archive_settings.set' ORDER BY id"
        )
        return [json.loads(row["details"]) for row in rows]

    return SimpleNamespace(
        save=save,
        refused=refused,
        conflicts=conflicts,
        stored=stored,
        records=records,
        policy=hosts.sandbox_archive_policy,
        hosts=hosts,
        store=host_pool_store,
        db=host_pool_db,
    )


async def test_the_archive_is_saved_with_other_documents_or_not_at_all(archive):
    name = Edit("application", {"site.app_name": "Example"}, None, 1)
    with pytest.raises(SettingsRefused):
        await archive.save(0, name, enabled=True)
    assert (await archive.store.settings.read_settings())[0] == 1
    assert (await archive.policy()).revision == 0

    assert await archive.save(0, name, **_ON) == 1

    assert (await archive.store.settings.read_settings())[0] == 2
    policy = await archive.policy()
    assert (policy.enabled, policy.bucket, policy.revision) == (True, "example-archives", 1)
    assert policy.checkpoints_enabled
    assert (await archive.hosts.sandbox_archive_settings())["updated_at"] is not None


async def test_an_absent_policy_row_is_written(archive):
    await archive.db.execute("DELETE FROM agent_runner_policy")
    assert await archive.save(0, **_ON) == 1
    assert (await archive.policy()).enabled


async def test_each_setting_that_does_not_fit_is_named(archive):
    assert await archive.refused(0, enabled=True, region="us-east-1") == {
        "expected_bucket_owner": "Enter the expected bucket owner.",
        "kms_key_arn": "Enter the customer-managed KMS key ARN.",
    }
    assert set(await archive.refused(0, enabled=True, max_archive_bytes=1, unknown=1)) == {
        "region",
        "expected_bucket_owner",
        "kms_key_arn",
        "multipart_threshold_bytes",
        "unknown",
    }


async def test_a_value_that_is_wrong_alone_or_beside_another_is_named(archive):
    await archive.save(0, **_ON)
    for changes in (
        {"enabled": 1},
        {"bucket": "s3://example-archives/other-prefix"},
        {"aws_access_key_id": "must-not-be-stored", "aws_secret_access_key": "nor this"},
        {"expected_bucket_owner": "123"},
        {"kms_key_arn": "arn:aws:kms:us-east-1:123456789012:alias/archive"},
        {"max_archive_bytes": True},
        {"multipart_part_bytes": 1024},
    ):
        assert set(await archive.refused(1, **changes)) == set(changes)
    assert await archive.refused(1, region="us-west-2") == {
        "kms_key_arn": "The KMS key region must match the archive region."
    }
    assert await archive.refused(1, expected_bucket_owner="999999999999") == {
        "kms_key_arn": "The KMS key account must match the expected bucket owner."
    }
    assert (await archive.policy()).revision == 1


async def test_two_administrators_who_changed_different_archive_settings_both_succeed(archive):
    await archive.save(0, **_ON)
    await archive.save(1, max_archive_bytes=3 * 1024**3, by=_BEN)
    assert await archive.save(1, checkpoints_enabled=False) == 3
    policy = await archive.policy()
    assert (policy.max_archive_bytes, policy.checkpoints_enabled) == (3 * 1024**3, False)

    assert await archive.conflicts(1, max_archive_bytes=1024**3, checkpoints_enabled=False) == {
        "max_archive_bytes": (3 * 1024**3, "admin:ben")
    }


async def test_checkpoints_keep_what_was_chosen_while_archives_are_off(archive):
    await archive.save(0, **_ON, checkpoints_enabled=False)
    await archive.save(1, enabled=False)
    assert not (await archive.policy()).checkpoints_enabled
    await archive.save(2, enabled=True)
    assert (await archive.policy()).checkpoints_opted_out

    await archive.save(3, checkpoints_enabled=None)
    await archive.save(4, enabled=False)
    await archive.save(5, enabled=True)
    assert (await archive.policy()).checkpoints_enabled
    assert [set(record["changes"]) for record in (await archive.records())[1:]] == [
        {"enabled"},
        {"enabled"},
        {"checkpoints_enabled"},
        {"enabled"},
        {"enabled"},
    ]


async def test_an_access_key_is_stored_sealed_and_never_told(archive):
    await archive.save(0, enabled=True, region="us-east-1", **_KEY)
    sealed = (await archive.stored())["aws_secret_access_key"]
    assert set(sealed) == {"ciphertext"}
    assert (await archive.policy()).aws_secret_access_key == "x" * 40

    # The same key again is no change, and another setting leaves its ciphertext.
    assert await archive.save(1, aws_secret_access_key="x" * 40) == 1
    await archive.save(1, max_archive_bytes=1024**3)
    assert (await archive.stored())["aws_secret_access_key"] == sealed

    told = json.dumps(await archive.records())
    assert "xxxx" not in told
    assert "ciphertext" not in told
    await archive.save(2, aws_secret_access_key="y" * 40, by=_BEN)
    assert await archive.conflicts(2, aws_secret_access_key="z" * 40) == {
        "aws_secret_access_key": (True, "admin:ben")
    }


async def test_an_access_key_changes_with_both_halves(archive):
    await archive.save(0, enabled=True, region="us-east-1", **_KEY)
    other = "OTHERKEYIDEXAMPLE123"
    assert await archive.refused(1, aws_access_key_id=other) == {
        "aws_secret_access_key": "Enter the secret access key of the new access key ID."
    }
    assert await archive.refused(1, aws_access_key_id=None) == {
        "aws_access_key_id": "Enter the AWS access key ID."
    }
    assert await archive.save(1, aws_access_key_id=other, aws_secret_access_key="y" * 40) == 2
    # Without a key the control plane signs as itself, which needs the owner and the KMS key.
    none = {"aws_access_key_id": None, "aws_secret_access_key": None}
    assert set(await archive.refused(2, **none)) == {"expected_bucket_owner", "kms_key_arn"}
    assert await archive.save(2, enabled=False, **none) == 3
    assert not (await archive.policy()).access_key_auth


async def test_a_bucket_that_holds_copies_stays(archive):
    await archive.save(0, **_ON)
    await archive.save(1, bucket="other-archives")
    await archive.db.execute(
        """INSERT INTO agent_environment_snapshots
               (id, user_id, environment_id, revision, setup_fingerprint, state, object_key)
           VALUES (repeat('d', 32), 'u1', 'env-1', 1, repeat('f', 64), 'building', 'cloud-agent/sandbox/env/snap')"""
    )
    documents, _ = await archive.store.configuration.read()
    assert set(documents[2].fixed) == {"bucket"}
    refused = await archive.refused(2, bucket=None, region="")
    assert set(refused) == {"bucket", "region"}
    assert "1 environment snapshot is stored in s3://other-archives/" in refused["bucket"]
    assert await archive.save(2, bucket="other-archives", max_archive_bytes=1024**3) == 3


@pytest.mark.parametrize(
    ("damage", "key", "repair"),
    [
        (
            """'{aws_secret_access_key,ciphertext}', '"broken"'""",
            "aws_secret_access_key",
            {"aws_secret_access_key": "y" * 40},
        ),
        ("""'{s3_uri}', '"ftp://somewhere"'""", "bucket", {"bucket": "other-archives"}),
        (
            """'{expected_bucket_owner}', '"mine"'""",
            "expected_bucket_owner",
            {"expected_bucket_owner": None},
        ),
    ],
)
async def test_a_stored_value_that_cannot_be_read_is_named_and_replaced(
    archive, damage, key, repair
):
    await archive.save(0, **_ON, **_KEY)
    await archive.db.execute(
        "UPDATE agent_runner_policy SET sandbox_archive_settings = "
        f"jsonb_set(sandbox_archive_settings, {damage})"
    )
    documents, _ = await archive.store.configuration.read()
    assert [one.document for one in documents] == [
        "application",
        "servers",
        "sandbox-archive",
        "compute",
        "autoscaling",
    ]
    assert set(documents[2].problems) == {key}

    # Every reader takes the policy whole.
    assert set(await archive.refused(1, max_archive_bytes=1024**3)) == {key}
    assert await archive.save(1, **repair) == 2
    assert (await archive.policy()).enabled
    documents, _ = await archive.store.configuration.read()
    assert documents[2].problems == {}


async def test_a_stored_default_of_the_archive_is_forgotten_without_a_change(archive):
    default = (await archive.policy()).max_archive_bytes
    await archive.save(0, **{**_ON, **_KEY, "max_archive_bytes": default * 2})
    await archive.save(1, max_archive_bytes=default)
    before = await archive.policy()

    assert await archive.save(2, max_archive_bytes=None) == 2

    stored = await archive.db.fetchval("SELECT sandbox_archive_settings FROM agent_runner_policy")
    assert "max_archive_bytes" not in json.loads(stored)
    assert (await archive.policy()).equivalent(before)


async def test_a_record_that_names_the_address_is_not_understood(archive):
    """The release before recorded the bucket as ``s3_uri``."""
    await archive.save(0, **_ON)
    await archive.db.execute(
        """UPDATE agent_admin_audit_log SET details =
           '{"revision": 1, "changes": {"s3_uri": {"previous": "s3://a", "value": "s3://b"}}}'"""
    )
    assert await archive.conflicts(0, max_archive_bytes=1024**3) == {
        "max_archive_bytes": (2 * 1024**3, None)
    }

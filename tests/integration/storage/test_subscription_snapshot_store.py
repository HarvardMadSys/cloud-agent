"""Real PostgreSQL behaviour of passive subscription account and quota snapshots."""

from __future__ import annotations

import pytest
from tests.support.agent_jobs import claim_job, create_job
from tests.support.model_connections import OTHER_OWNER_ID, OWNER_ID, admit_owner

from cloud_agent.storage._sql.subscription_logins import forget_every_login

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _running_turn(store, *, owner=OWNER_ID, runtime="codex", source=None) -> dict:
    """One claimed turn of ``owner`` on ``runtime``'s subscription, or on ``source``."""
    await admit_owner(store, owner)
    job = await create_job(
        store,
        user_id=owner,
        runtime=runtime,
        model="model-a",
        model_connection_id=source or f"sub_{runtime}",
    )
    claim = await claim_job(store, worker_id=f"worker-{job['id']}", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]
    return claim


async def test_upsert_list_merge_account_switch_and_delete(job_store) -> None:
    logins = job_store.subscription_logins
    assert await logins.list_snapshots(user_id=OWNER_ID) == []

    # Initial login identity snapshot with no windows yet.
    await logins.upsert_snapshot(
        user_id=OWNER_ID,
        runtime="codex",
        account_label="alice@example.com",
        plan_tier="Pro",
    )
    rows = await logins.list_snapshots(user_id=OWNER_ID)
    assert len(rows) == 1
    assert rows[0]["runtime"] == "codex"
    assert rows[0]["account_label"] == "alice@example.com"
    assert rows[0]["plan_tier"] == "Pro"
    assert rows[0]["windows"] == []
    assert rows[0]["updated_at"] is not None

    # Quota update preserves existing account_label and replaces windows.
    codex_windows = [
        {
            "id": "primary",
            "label": "5h",
            "used_percent": 30.0,
            "resets_at": "2026-12-25T18:00:00Z",
            "status": "allowed",
        },
        {
            "id": "secondary",
            "label": "7d",
            "used_percent": 65.0,
            "resets_at": "2026-12-30T18:00:00Z",
            "status": "allowed",
        },
    ]
    await logins.upsert_snapshot(
        user_id=OWNER_ID,
        runtime="codex",
        windows=codex_windows,
        merge_windows=False,
    )
    (row,) = await logins.list_snapshots(user_id=OWNER_ID)
    assert row["account_label"] == "alice@example.com"
    assert row["plan_tier"] == "Pro"
    assert row["windows"] == codex_windows

    # Re-signing in with the same account preserves windows.
    await logins.upsert_snapshot(
        user_id=OWNER_ID,
        runtime="codex",
        account_label="alice@example.com",
        plan_tier="Pro",
    )
    (row,) = await logins.list_snapshots(user_id=OWNER_ID)
    assert row["windows"] == codex_windows

    # Switching to a different account clears stale quota windows from the previous account.
    await logins.upsert_snapshot(
        user_id=OWNER_ID,
        runtime="codex",
        account_label="bob@example.com",
        plan_tier="Plus",
    )
    (row,) = await logins.list_snapshots(user_id=OWNER_ID)
    assert (row["account_label"], row["plan_tier"], row["windows"]) == (
        "bob@example.com",
        "Plus",
        [],
    )

    # Owner isolation.
    await logins.upsert_snapshot(
        user_id=OTHER_OWNER_ID,
        runtime="codex",
        account_label="other@example.com",
        plan_tier="Team",
    )
    assert [r["account_label"] for r in await logins.list_snapshots(user_id=OTHER_OWNER_ID)] == [
        "other@example.com"
    ]

    assert await logins.delete_snapshot(user_id=OWNER_ID, runtime="codex") is True
    assert await logins.delete_snapshot(user_id=OWNER_ID, runtime="codex") is False
    assert await logins.list_snapshots(user_id=OWNER_ID) == []
    assert len(await logins.list_snapshots(user_id=OTHER_OWNER_ID)) == 1


async def test_fenced_rate_limit_ingestion_for_claude_and_codex(job_store) -> None:
    logins = job_store.subscription_logins
    claude_turn = await _running_turn(job_store, runtime="claude-code")
    codex_turn = await _running_turn(job_store, runtime="codex")
    keyed_turn = await _running_turn(
        job_store, owner=OTHER_OWNER_ID, runtime="codex", source="mconn_" + "0" * 32
    )

    # Stale lease, wrong job, and non-subscription turns are ignored.
    sample_codex = {
        "rateLimits": {
            "primary": {"usedPercent": 22, "windowDurationMins": 300, "resetsAt": 1776105600},
            "secondary": {"usedPercent": 84, "windowDurationMins": 10080, "resetsAt": 1776710400},
            "planType": "pro",
        }
    }
    assert (
        await logins.record_job_rate_limit(
            job_id=codex_turn["id"],
            attempt_id=codex_turn["attempt_id"],
            lease_generation=codex_turn["lease_generation"] + 1,
            info=sample_codex,
        )
        is False
    )
    assert (
        await logins.record_job_rate_limit(
            job_id=keyed_turn["id"],
            attempt_id=keyed_turn["attempt_id"],
            lease_generation=keyed_turn["lease_generation"],
            info=sample_codex,
        )
        is False
    )

    # Claude Code merges incremental five_hour and seven_day rate_limit events.
    assert (
        await logins.record_job_rate_limit(
            job_id=claude_turn["id"],
            attempt_id=claude_turn["attempt_id"],
            lease_generation=claude_turn["lease_generation"],
            info={
                "status": "allowed",
                "rateLimitType": "five_hour",
                "utilization": 0.45,
                "resetsAt": 1776105600,
            },
        )
        is True
    )
    assert (
        await logins.record_job_rate_limit(
            job_id=claude_turn["id"],
            attempt_id=claude_turn["attempt_id"],
            lease_generation=claude_turn["lease_generation"],
            info={
                "status": "allowed_warning",
                "rateLimitType": "seven_day",
                "utilization": 0.85,
                "resetsAt": 1776710400,
            },
        )
        is True
    )
    assert (
        await logins.record_job_rate_limit(
            job_id=claude_turn["id"],
            attempt_id=claude_turn["attempt_id"],
            lease_generation=claude_turn["lease_generation"],
            info={
                "status": "rejected",
                "rateLimitType": "five_hour",
                "utilization": 1.0,
                "resetsAt": 1776109200,
            },
        )
        is True
    )

    # Codex keeps login account metadata and updates plan + windows from passive notification.
    assert (
        await logins.record_job_snapshot(
            job_id=codex_turn["id"],
            attempt_id=codex_turn["attempt_id"],
            lease_generation=codex_turn["lease_generation"],
            runtime="codex",
            account_label="alice@example.com",
            plan_tier="Plus",
        )
        is True
    )
    assert (
        await logins.record_job_rate_limit(
            job_id=codex_turn["id"],
            attempt_id=codex_turn["attempt_id"],
            lease_generation=codex_turn["lease_generation"],
            info=sample_codex,
        )
        is True
    )

    snapshots = {row["runtime"]: row for row in await logins.list_snapshots(user_id=OWNER_ID)}
    assert set(snapshots) == {"claude-code", "codex"}

    claude_row = snapshots["claude-code"]
    assert claude_row["account_label"] is None
    assert [
        (w["id"], w["label"], w["used_percent"], w["status"]) for w in claude_row["windows"]
    ] == [
        ("five_hour", "5h", 100.0, "rejected"),
        ("seven_day", "7d", 85.0, "warning"),
    ]

    codex_row = snapshots["codex"]
    assert codex_row["account_label"] == "alice@example.com"
    assert codex_row["plan_tier"] == "Pro"
    assert [
        (w["id"], w["label"], w["used_percent"], w["status"]) for w in codex_row["windows"]
    ] == [
        ("primary", "5h", 22.0, "allowed"),
        ("secondary", "7d", 84.0, "warning"),
    ]
    assert await logins.list_snapshots(user_id=OTHER_OWNER_ID) == []


async def test_forget_login_and_account_reclaim_clear_snapshots(job_store, job_pool) -> None:
    logins = job_store.subscription_logins
    await logins.keep_owner_login(
        user_id=OWNER_ID,
        job_id=None,
        runtime="codex",
        ciphertext="cipher-codex",
        digest="a" * 64,
    )
    await logins.keep_owner_login(
        user_id=OWNER_ID,
        job_id=None,
        runtime="grok",
        ciphertext="cipher-grok",
        digest="b" * 64,
    )
    await logins.upsert_snapshot(
        user_id=OWNER_ID, runtime="codex", account_label="alice@example.com", plan_tier="Pro"
    )
    await logins.upsert_snapshot(
        user_id=OWNER_ID, runtime="grok", account_label="alice@x.ai", plan_tier="SuperGrok"
    )
    await logins.upsert_snapshot(
        user_id=OTHER_OWNER_ID, runtime="codex", account_label="other@example.com"
    )

    # Forgetting one kept login removes only that runtime's snapshot.
    assert await logins.forget_login(user_id=OWNER_ID, runtime="codex") is True
    assert [row["runtime"] for row in await logins.list_snapshots(user_id=OWNER_ID)] == ["grok"]
    assert [row["runtime"] for row in await logins.list_snapshots(user_id=OTHER_OWNER_ID)] == [
        "codex"
    ]

    # Account reclaim forgets every login and deletes every snapshot for that user only.
    async with job_pool.acquire() as conn, conn.transaction():
        forgotten = await forget_every_login(conn, OWNER_ID)
    assert forgotten == ["grok"]
    assert await logins.list_snapshots(user_id=OWNER_ID) == []
    assert [row["runtime"] for row in await logins.list_snapshots(user_id=OTHER_OWNER_ID)] == [
        "codex"
    ]

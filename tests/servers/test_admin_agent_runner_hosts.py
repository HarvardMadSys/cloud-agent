"""Tests for the admin agent runner host pool endpoints."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services
from tests.support.storage import AllCapabilities

from cloud_agent.api import admin_hosts as admin_router
from cloud_agent.api.deps import get_storage
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.domain.errors import Refused

ADMIN = {"Authorization": "Bearer test-admin"}


class _AuditTrail:
    """The audit capability, in the shape ``Storage`` really exposes it."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    async def record_admin_action(self, **kwargs: Any) -> int:
        self.rows.append(kwargs)
        return len(self.rows)

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict[str, Any]:
        return self.rows[index]


class FakeHostStore(AllCapabilities):
    """The runner-host capability, in memory."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        # The singleton policy row: three facts, in one place, as in the store.
        self.active_host: str | None = None
        self.runtime_versions: dict[str, str] = {}
        self.global_settings: dict[str, Any] = {}
        self.autoscaling_managed: set[str] = set()
        self.archive_settings: dict[str, Any] = {
            "enabled": False,
            "s3_uri": "s3://freeinference/cloud-agent/sandbox",
            "region": "",
            "kms_key_arn": "",
            "expected_bucket_owner": "",
            "max_archive_bytes": 2 * 1024**3,
            "multipart_threshold_bytes": 8 * 1024**2,
            "multipart_part_bytes": 8 * 1024**2,
            "revision": 0,
            "updated_at": datetime.now(UTC),
        }
        #: When set, a bucket change is refused with this message.
        self.archive_bucket_refusal: str | None = None
        self.audit = _AuditTrail()
        #: Each change this store was asked to save and record: the change and its author. The
        #: records themselves are checked in ``tests/integration/storage/test_configuration_audit.py``.
        self.recorded: list[tuple[str, str, str]] = []

    def seed(self, host: str, *, active: bool = False, seen_minutes_ago: float = 0.0) -> None:
        seen = datetime.now(UTC) - timedelta(minutes=seen_minutes_ago)
        self.rows[host] = {
            "settings_revision": 0,
            "host": host,
            "first_seen_at": seen,
            "last_seen_at": seen,
            "drain_fence_epoch": uuid4(),
            "runtime_versions": {"claude-code": "2.1.220"},
            "runtime_versions_available": {"claude-code": ["2.1.220", "2.1.235"]},
        }
        if active:
            self.active_host = host

    async def active_runner_host(self) -> str | None:
        return self.active_host

    async def runner_pool(
        self,
    ) -> tuple[list[dict[str, Any]], str | None, dict[str, str], datetime]:
        rows = sorted(
            ({**row, "is_active": row["host"] == self.active_host} for row in self.rows.values()),
            key=lambda row: row["last_seen_at"],
            reverse=True,
        )
        return rows, self.active_host, dict(self.runtime_versions), datetime.now(UTC)

    async def set_runtime_version(
        self, *, runtime: str, version: str | None, actor_id: str, admin_ip: str
    ) -> bool:
        # Mirrors the store: a version no host offers is refused, never stored.
        if version is None:
            self.runtime_versions.pop(runtime, None)
            self.recorded.append(("runtime version", actor_id, admin_ip))
            return True
        offered = any(
            version in ((row.get("runtime_versions_available") or {}).get(runtime) or [])
            for row in self.rows.values()
        )
        if not offered:
            return False
        self.runtime_versions[runtime] = version
        self.recorded.append(("runtime version", actor_id, admin_ip))
        return True

    async def set_active_runner_host(
        self, *, host: str | None, actor_id: str, admin_ip: str
    ) -> bool:
        # Mirrors the store: an unknown host changes nothing at all.
        if host is not None and host not in self.rows:
            return False
        self.active_host = host
        self.recorded.append(("active host", actor_id, admin_ip))
        return True

    async def forget_runner_host(self, *, host: str) -> str:
        # The active-host refusal is the store's, not the caller's.
        if host == self.active_host:
            return "active"
        return "deleted" if self.rows.pop(host, None) is not None else "unknown"

    async def get_host(self, *, host: str) -> dict[str, Any] | None:
        row = self.rows.get(host)
        return None if row is None else dict(row)

    async def set_host_slots_desired(
        self, *, host: str, slots: int | None, actor_id: str, admin_ip: str
    ) -> str:
        # Mirrors the store: the row decides, and any size the schema let
        # through is stored — the host grows into it.
        row = self.rows.get(host)
        if row is None:
            return "unknown"
        if host in self.autoscaling_managed:
            return "autoscaling_managed"
        row["slots_desired"] = slots
        self.recorded.append(("slots", actor_id, admin_ip))
        return "ok"

    async def host_settings(self) -> tuple[int, dict[str, Any]]:
        return 7, dict(self.global_settings)

    async def set_host_settings(
        self, *, changes: dict[str, int | None], actor_id: str, admin_ip: str
    ) -> None:
        self.global_settings = _changed(self.global_settings, changes)
        self.recorded.append(("host settings", actor_id, admin_ip))

    def _archive_payload(self) -> dict[str, Any]:
        """As the store's ``archive_settings_payload`` resolves both flags."""
        settings = self.archive_settings
        return {
            "checkpoints_enabled": False,
            **settings,
            "aws_secret_access_key_configured": bool(settings.get("aws_secret_access_key")),
        }

    async def sandbox_archive_settings(self) -> dict[str, Any]:
        return self._archive_payload()

    async def set_sandbox_archive_settings(
        self, *, expected_revision: int, settings: dict[str, Any], actor_id: str, admin_ip: str
    ) -> dict[str, Any] | None:
        if expected_revision > self.archive_settings["revision"]:
            return None
        same = all(self.archive_settings.get(key) == value for key, value in settings.items())
        if same:
            return self._archive_payload()
        if expected_revision != self.archive_settings["revision"]:
            return None
        # The store's set-once refusal, whatever holds the bucket.
        if (
            self.archive_bucket_refusal is not None
            and settings.get("s3_uri") != self.archive_settings["s3_uri"]
        ):
            raise Refused("conflict", "archive_bucket_locked", self.archive_bucket_refusal)
        self.archive_settings = {
            **settings,
            "revision": expected_revision + 1,
            "updated_at": datetime.now(UTC),
        }
        self.recorded.append(("archive settings", actor_id, admin_ip))
        return self._archive_payload()

    async def set_runner_host_settings(
        self, *, host: str, changes: dict[str, int | None], actor_id: str, admin_ip: str
    ) -> bool:
        # Mirrors the store: an unknown host changes nothing and says so.
        row = self.rows.get(host)
        if row is None:
            return False
        row["settings_desired"] = _changed(row.get("settings_desired") or {}, changes)
        self.recorded.append(("one host's settings", actor_id, admin_ip))
        return True


def _changed(stored: dict[str, Any], changes: dict[str, int | None]) -> dict[str, Any]:
    """Merge an admin's change the way the store does: None clears one key."""
    updated = dict(stored)
    for key, value in changes.items():
        if value is None:
            updated.pop(key, None)
        else:
            updated[key] = value
    return updated


def _admin_app(store: FakeHostStore | None) -> FastAPI:
    """Mount the admin router over one store."""
    app = FastAPI()
    use_services(app, storage=store)
    app.include_router(admin_router.router)
    install_domain_errors(app)
    app.dependency_overrides[get_storage] = lambda: store
    return app


@pytest.fixture
async def admin_client(monkeypatch):
    store = FakeHostStore()
    app = _admin_app(store)
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin")
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "unit-test-secret")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, store


@pytest.mark.asyncio
async def test_listing_reports_poll_age_and_the_versions_offered_and_chosen(admin_client):
    client, store = admin_client
    store.seed("runner-a", active=True)
    store.seed("runner-b", seen_minutes_ago=45)

    body = (await client.get("/admin/agent/runner-hosts", headers=ADMIN)).json()

    assert body["active_host"] == "runner-a"
    by_host = {row["host"]: row for row in body["hosts"]}
    assert by_host["runner-a"]["active"] is True
    assert by_host["runner-a"]["seconds_since_seen"] < 60
    assert 2600 < by_host["runner-b"]["seconds_since_seen"] < 2800
    assert by_host["runner-b"]["active"] is False
    # Both halves in one response: the menu per host, the choice pool-wide.
    assert by_host["runner-a"]["runtime_versions_available"] == {
        "claude-code": ["2.1.220", "2.1.235"]
    }
    assert by_host["runner-a"]["runtime_versions"] == {"claude-code": "2.1.220"}
    # Nothing selected is the state every deployment starts in, and it must be
    # distinguishable from "selected the default".
    assert body["runtime_versions"] == {}


@pytest.mark.asyncio
async def test_switching_host_returns_the_new_pool_state(admin_client):
    client, store = admin_client
    store.seed("runner-a", active=True)
    store.seed("runner-b")

    response = await client.put(
        "/admin/agent/runner-hosts/active", json={"host": "runner-b"}, headers=ADMIN
    )

    assert response.status_code == 200
    assert response.json()["active_host"] == "runner-b"
    assert store.active_host == "runner-b"


@pytest.mark.asyncio
async def test_pinning_an_unknown_host_is_refused(admin_client):
    """Regression: a typo here parks the queue with nothing in the logs."""
    client, store = admin_client
    store.seed("runner-a", active=True)

    response = await client.put(
        "/admin/agent/runner-hosts/active", json={"host": "runner-b-typo"}, headers=ADMIN
    )

    assert response.status_code == 404
    assert "has ever polled" in response.json()["detail"]
    # And the previously active host keeps running jobs.
    assert store.active_host == "runner-a"


@pytest.mark.asyncio
async def test_forgetting_the_active_host_is_refused(admin_client):
    """Removing it would silently unpin — every other machine starts claiming."""
    client, store = admin_client
    store.seed("runner-b", active=True)

    response = await client.delete("/admin/agent/runner-hosts/runner-b", headers=ADMIN)

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "placement_pinned"
    assert "runner-b" in store.rows


@pytest.mark.asyncio
async def test_forgetting_an_unknown_host_is_a_404(admin_client):
    client, _ = admin_client

    response = await client.delete("/admin/agent/runner-hosts/never-existed", headers=ADMIN)

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_the_pool_is_admin_only(admin_client):
    """The list names internal machines, and the switch redirects all agent work."""
    client, _ = admin_client

    assert (await client.get("/admin/agent/runner-hosts")).status_code in (401, 403)
    assert (
        await client.put("/admin/agent/runner-hosts/active", json={"host": None})
    ).status_code in (401, 403)


@pytest.mark.asyncio
async def test_endpoints_report_unconfigured_deployments_as_503(monkeypatch):
    """A deployment without agent jobs answers 'not configured', not 500."""
    app = _admin_app(None)
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin")
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "unit-test-secret")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/admin/agent/runner-hosts", headers=ADMIN)

    assert response.status_code == 503


# ── Choosing the harness version ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_selecting_a_version_the_pool_offers_returns_the_new_state(admin_client):
    client, store = admin_client
    store.seed("runner-a")

    response = await client.put(
        "/admin/agent/runtime-versions",
        json={"runtime": "claude-code", "version": "2.1.235"},
        headers=ADMIN,
    )

    assert response.status_code == 200
    assert response.json()["runtime_versions"] == {"claude-code": "2.1.235"}
    assert store.runtime_versions == {"claude-code": "2.1.235"}


@pytest.mark.asyncio
async def test_a_version_no_image_holds_is_refused_rather_than_stored(admin_client):
    """Storing it would put a version on the page that no job ever runs."""
    client, store = admin_client
    store.seed("runner-a")

    response = await client.put(
        "/admin/agent/runtime-versions",
        json={"runtime": "claude-code", "version": "9.9.9"},
        headers=ADMIN,
    )

    assert response.status_code == 404
    # The refusal has to say how to make it true, or it is a dead end. An
    # agent the Agents page can update is downloaded by updating to the version…
    detail = response.json()["detail"]
    assert "Update to it from Admin → Agents" in detail
    assert "SHARED_SANDBOX_RUNTIME_PINS" not in detail
    # …and only one it cannot, Kilo, changes with the image's reviewed pin.
    kilo = await client.put(
        "/admin/agent/runtime-versions",
        json={"runtime": "kilo", "version": "9.9.9"},
        headers=ADMIN,
    )
    assert kilo.status_code == 404
    kilo_detail = kilo.json()["detail"]
    assert "pinned in the sandbox image" in kilo_detail
    assert "SHARED_SANDBOX_RUNTIME_PINS" in kilo_detail
    assert "Update to it from Admin → Agents" not in kilo_detail
    assert store.runtime_versions == {}


@pytest.mark.asyncio
async def test_inventory_reports_the_server_owned_new_chat_policy(admin_client, monkeypatch):
    client, _ = admin_client
    for profile in ("untrusted-kata-v1", "trusted-v1"):
        monkeypatch.setenv("AGENT_DEFAULT_EXECUTION_PROFILE", profile)
        response = await client.get("/admin/agent/runner-hosts", headers=ADMIN)
        assert response.status_code == 200
        assert response.json()["execution_profile"] == profile


@pytest.mark.asyncio
async def test_an_admin_action_is_recorded_against_the_administrator(admin_client):
    """The trail says who forgot the host, not only from which address."""
    client, store = admin_client
    store.seed("runner-a", active=True)
    store.seed("old-box", seen_minutes_ago=6000)

    response = await client.delete("/admin/agent/runner-hosts/old-box", headers=ADMIN)

    assert response.status_code == 200
    assert [row["host"] for row in response.json()["hosts"]] == ["runner-a"]
    assert len(store.audit) == 1
    entry = store.audit[0]
    assert entry["action"] == "agent.runner_host.forget"
    assert isinstance(entry["actor_id"], str) and entry["actor_id"]
    assert entry["details"] == {"host": "old-box"}


# ── Requested executor count ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sizing_a_host_returns_the_pool_with_the_requested_count(admin_client):
    client, store = admin_client
    store.seed("runner-a")
    store.rows["runner-a"].update(slots_total=4, slots_used=1, slots_desired=3)

    response = await client.put(
        "/admin/agent/runner-hosts/runner-a/slots", json={"slots": 8}, headers=ADMIN
    )

    assert response.status_code == 200
    row = next(item for item in response.json()["hosts"] if item["host"] == "runner-a")
    assert row["slots_desired"] == 8
    # The reported count is untouched: the heartbeat owns it, and the page
    # shows the two side by side while the host grows into the request.
    assert row["slots_total"] == 4
    assert store.rows["runner-a"]["slots_desired"] == 8
    assert store.recorded == [("slots", "admin-token", "127.0.0.1")]
    # The store wrote the record with the change; a second one here would show it twice.
    assert len(store.audit) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("slots", [1, 129])
async def test_a_size_outside_the_pools_bounds_is_refused_before_the_store_is_asked(
    admin_client, slots
):
    """One executor would run a fork's sibling behind its parent; 129 is a typo."""
    client, store = admin_client
    store.seed("runner-a")
    store.rows["runner-a"].update(slots_total=3)

    response = await client.put(
        "/admin/agent/runner-hosts/runner-a/slots", json={"slots": slots}, headers=ADMIN
    )

    assert response.status_code == 422
    assert store.rows["runner-a"].get("slots_desired") is None


@pytest.mark.asyncio
async def test_sizing_an_unknown_host_is_a_404(admin_client):
    client, _ = admin_client

    response = await client.put(
        "/admin/agent/runner-hosts/nope/slots", json={"slots": 2}, headers=ADMIN
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_sizing_an_autoscaling_managed_host_is_refused(admin_client):
    client, store = admin_client
    store.seed("runner-a")
    store.rows["runner-a"]["slots_desired"] = 6
    store.autoscaling_managed.add("runner-a")

    response = await client.put(
        "/admin/agent/runner-hosts/runner-a/slots", json={"slots": 8}, headers=ADMIN
    )

    assert response.status_code == 409
    assert "managed by autoscaling" in response.json()["detail"]
    assert store.rows["runner-a"]["slots_desired"] == 6
    assert store.recorded == []


@pytest.mark.asyncio
async def test_container_sizes_can_be_set_globally_overridden_and_reset(admin_client):
    client, store = admin_client
    store.seed("runner-a")
    sizes = {
        "sandbox_cpu_millicores": 1250,
        "sandbox_memory_mib": 8192,
        "sandbox_disk_mib": 20480,
    }
    response = await client.put(
        "/admin/agent/host-settings", json={"settings": sizes}, headers=ADMIN
    )
    assert response.status_code == 200
    assert response.json()["host_settings"] == sizes

    response = await client.put(
        "/admin/agent/runner-hosts/runner-a/settings",
        json={"settings": {"sandbox_cpu_millicores": 500, "sandbox_disk_mib": 0}},
        headers=ADMIN,
    )
    assert response.status_code == 200
    assert response.json()["hosts"][0]["settings_desired"] == {
        "sandbox_cpu_millicores": 500,
        "sandbox_disk_mib": 0,
    }

    response = await client.put(
        "/admin/agent/runner-hosts/runner-a/settings",
        json={"settings": {"sandbox_cpu_millicores": None, "sandbox_disk_mib": None}},
        headers=ADMIN,
    )
    assert response.status_code == 200
    assert response.json()["hosts"][0]["settings_desired"] == {}
    assert response.json()["host_settings"] == sizes


def _archive_policy(*, revision: int = 0, **changes: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "enabled": True,
        "region": "us-east-1",
        "kms_key_arn": (
            "arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000"
        ),
        "expected_bucket_owner": "123456789012",
        "max_archive_bytes": 2 * 1024**3,
        "multipart_threshold_bytes": 8 * 1024**2,
        "multipart_part_bytes": 8 * 1024**2,
        "revision": revision,
    }
    values.update(changes)
    return values


@pytest.mark.asyncio
async def test_archive_policy_is_read_and_saved_in_the_administrators_name(admin_client):
    client, store = admin_client

    before = await client.get("/admin/agent/sandbox-archive-settings", headers=ADMIN)
    assert before.status_code == 200
    assert before.json()["enabled"] is False
    assert before.json()["s3_uri"] == "s3://freeinference/cloud-agent/sandbox"

    response = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(),
        headers=ADMIN,
    )

    assert response.status_code == 200
    assert response.json() | {"updated_at": None} == {
        **_archive_policy(revision=1),
        "s3_uri": "s3://freeinference/cloud-agent/sandbox",
        "aws_access_key_id": "",
        "aws_secret_access_key_configured": False,
        "updated_at": None,
        "checkpoints_enabled": True,
    }
    assert "aws_secret_access_key" not in response.json()

    no_op = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(revision=1),
        headers=ADMIN,
    )
    retry = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(revision=0),
        headers=ADMIN,
    )
    future = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(revision=99),
        headers=ADMIN,
    )
    assert no_op.status_code == retry.status_code == 200
    assert no_op.json()["revision"] == retry.json()["revision"] == 1
    assert future.status_code == 409
    assert store.recorded == [("archive settings", "admin-token", "127.0.0.1")]
    assert len(store.audit) == 0


@pytest.mark.asyncio
async def test_archive_policy_saves_another_bucket_and_keeps_it_when_omitted(admin_client):
    client, store = admin_client
    uri = "s3://example-archives/cloud-agent/sandbox"

    saved = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json={**_archive_policy(), "s3_uri": uri},
        headers=ADMIN,
    )
    assert saved.status_code == 200
    assert saved.json()["s3_uri"] == uri

    # An editor that does not send the destination keeps it, rather than
    # moving archives back to the default bucket.
    kept = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(revision=1, max_archive_bytes=1024**3),
        headers=ADMIN,
    )
    assert kept.status_code == 200
    assert kept.json()["s3_uri"] == uri
    assert kept.json()["revision"] == 2

    elsewhere = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json={**_archive_policy(revision=2), "s3_uri": "s3://example-archives/other-prefix"},
        headers=ADMIN,
    )
    assert elsewhere.status_code == 422
    assert store.archive_settings["s3_uri"] == uri


@pytest.mark.asyncio
async def test_a_refused_bucket_change_is_a_typed_conflict_and_changes_nothing(admin_client):
    """The bucket is set once: the store refuses, and the page shows the reason."""
    client, store = admin_client
    saved = await client.put(
        "/admin/agent/sandbox-archive-settings", json=_archive_policy(), headers=ADMIN
    )
    assert saved.status_code == 200
    bucket = store.archive_settings["s3_uri"]
    store.archive_bucket_refusal = (
        "The archive bucket cannot be changed: 1 checkpoint of a sandbox that may still be "
        f"restored is stored in {bucket} and can be read back or deleted only in that bucket. "
        "Moving a deployment to another bucket is not supported."
    )

    refused = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json={**_archive_policy(revision=1), "s3_uri": "s3://example-archives/cloud-agent/sandbox"},
        headers=ADMIN,
    )

    assert refused.status_code == 409
    assert refused.json() == {
        "detail": {
            "error": {"type": "archive_bucket_locked", "message": store.archive_bucket_refusal}
        }
    }
    assert store.archive_settings["s3_uri"] == bucket
    assert store.archive_settings["revision"] == 1
    assert len(store.recorded) == 1

    # The rest of the policy still saves in the bucket it has.
    kept = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(revision=1, max_archive_bytes=1024**3),
        headers=ADMIN,
    )
    assert kept.status_code == 200
    assert kept.json()["revision"] == 2


@pytest.mark.asyncio
async def test_archive_policy_rejects_stale_or_unsafe_writes(admin_client):
    client, store = admin_client
    first = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(),
        headers=ADMIN,
    )
    assert first.status_code == 200

    stale = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(region="us-west-2"),
        headers=ADMIN,
    )
    assert stale.status_code == 422  # KMS region mismatch is rejected before the CAS.

    stale = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(expected_bucket_owner="999999999999"),
        headers=ADMIN,
    )
    assert stale.status_code == 422

    stale = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(enabled=False, region=""),
        headers=ADMIN,
    )
    assert stale.status_code == 409
    assert store.archive_settings["revision"] == 1

    injected = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json={**_archive_policy(revision=1), "aws_access_key_id": "must-not-be-stored"},
        headers=ADMIN,
    )
    assert injected.status_code == 422
    redirected = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json={**_archive_policy(revision=1), "s3_uri": "s3://attacker-bucket/elsewhere"},
        headers=ADMIN,
    )
    assert redirected.status_code == 422
    bool_enabled = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json={**_archive_policy(revision=1), "enabled": 1},
        headers=ADMIN,
    )
    assert bool_enabled.status_code == 422
    assert len(store.recorded) == 1


@pytest.mark.asyncio
async def test_archive_policy_stores_an_access_key_without_returning_the_secret(admin_client):
    client, store = admin_client
    secret = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
    access_key = "AKIAIOSFODNN7EXAMPLE"
    saved = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(
            kms_key_arn="",
            expected_bucket_owner="",
            aws_access_key_id=access_key,
            aws_secret_access_key=secret,
        ),
        headers=ADMIN,
    )

    assert saved.status_code == 200
    body = saved.json()
    assert body["aws_access_key_id"] == access_key
    assert body["aws_secret_access_key_configured"] is True
    assert "aws_secret_access_key" not in body
    assert body["kms_key_arn"] == ""
    assert body["expected_bucket_owner"] == ""
    assert store.archive_settings["aws_secret_access_key"] == secret

    kept = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(
            revision=1,
            kms_key_arn="",
            expected_bucket_owner="",
            aws_access_key_id=access_key,
            aws_secret_access_key="",
        ),
        headers=ADMIN,
    )
    assert kept.status_code == 200
    assert kept.json()["revision"] == 1
    assert store.archive_settings["aws_secret_access_key"] == secret


@pytest.mark.asyncio
async def test_archive_policy_null_optional_limits_restore_safe_defaults(admin_client):
    client, _ = admin_client

    response = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json={
            **_archive_policy(),
            "max_archive_bytes": None,
            "multipart_threshold_bytes": None,
            "multipart_part_bytes": None,
        },
        headers=ADMIN,
    )

    assert response.status_code == 200
    assert response.json()["max_archive_bytes"] == 2 * 1024**3
    assert response.json()["multipart_threshold_bytes"] == 8 * 1024**2
    assert response.json()["multipart_part_bytes"] == 8 * 1024**2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "settings",
    [
        {"agent_timeout_s": 59},
        {"no_such_setting": 1},
        {"terminal_max_sessions": True},
        {},
    ],
)
async def test_a_setting_outside_its_bounds_is_refused_and_nothing_is_stored(
    admin_client, settings
):
    client, store = admin_client
    store.seed("runner-a")

    for path in ("/admin/agent/host-settings", "/admin/agent/runner-hosts/runner-a/settings"):
        response = await client.put(path, json={"settings": settings}, headers=ADMIN)
        assert response.status_code == 422

    assert store.global_settings == {}
    assert not store.rows["runner-a"].get("settings_desired")
    assert store.recorded == []


@pytest.mark.asyncio
async def test_a_server_setting_is_kept_on_its_row_and_reported_beside_the_hosts_own(
    admin_client,
):
    client, store = admin_client
    store.seed("runner-a")
    store.rows["runner-a"].update(
        settings_applied={"source_import_max_mib": 1024},
        settings_local={"source_import_max_mib": 1024},
    )

    response = await client.put(
        "/admin/agent/runner-hosts/runner-a/settings",
        json={"settings": {"source_import_max_mib": 4096}},
        headers=ADMIN,
    )

    assert response.status_code == 200
    (row,) = response.json()["hosts"]
    # Saved, not yet applied: the host still reports the value it runs with.
    assert row["settings_desired"] == {"source_import_max_mib": 4096}
    assert row["settings_applied"] == {"source_import_max_mib": 1024}
    assert row["settings_local"] == {"source_import_max_mib": 1024}


@pytest.mark.asyncio
async def test_setting_an_unknown_server_is_a_404(admin_client):
    client, _ = admin_client

    response = await client.put(
        "/admin/agent/runner-hosts/nope/settings",
        json={"settings": {"agent_timeout_s": 900}},
        headers=ADMIN,
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_a_value_no_host_could_apply_is_not_shown_as_set(admin_client):
    """What the page shows is what the heartbeat would send, nothing more."""
    client, store = admin_client
    store.seed("runner-a")
    store.global_settings = {"terminal_max_sessions": 0, "retired": 3, "agent_timeout_s": 900}
    store.rows["runner-a"]["settings_desired"] = {"agent_timeout_s": 10**9}

    body = (await client.get("/admin/agent/runner-hosts", headers=ADMIN)).json()

    assert (body["host_settings_revision"], body["host_settings"]) == (7, {"agent_timeout_s": 900})
    assert body["hosts"][0]["settings_desired"] == {}


@pytest.mark.asyncio
async def test_setting_changes_are_saved_in_the_administrators_name(admin_client):
    client, store = admin_client
    store.seed("runner-a")
    store.global_settings = {"agent_timeout_s": 7200}
    store.rows["runner-a"]["settings_desired"] = {"terminal_max_sessions": 8}

    await client.put(
        "/admin/agent/host-settings",
        json={"settings": {"agent_timeout_s": 900, "chat_idle_timeout_s": 600}},
        headers=ADMIN,
    )
    await client.put(
        "/admin/agent/runner-hosts/runner-a/settings",
        json={"settings": {"terminal_max_sessions": None}},
        headers=ADMIN,
    )

    assert store.global_settings == {"agent_timeout_s": 900, "chat_idle_timeout_s": 600}
    assert store.rows["runner-a"]["settings_desired"] == {}
    assert store.recorded == [
        ("host settings", "admin-token", "127.0.0.1"),
        ("one host's settings", "admin-token", "127.0.0.1"),
    ]
    assert len(store.audit) == 0


@pytest.mark.asyncio
async def test_forgetting_resource_bound_host_returns_conflict_without_mutation(
    admin_client, monkeypatch
):
    client, store = admin_client
    store.seed("bound-host")

    async def refuse(*, host):
        assert host == "bound-host"
        return "resource_bound"

    monkeypatch.setattr(store, "forget_runner_host", refuse)
    response = await client.delete("/admin/agent/runner-hosts/bound-host", headers=ADMIN)
    assert response.status_code == 409
    error = response.json()["detail"]["error"]
    assert error["type"] == "resource_bound"
    assert "resource bound" in error["message"]
    assert "bound-host" in store.rows


@pytest.mark.asyncio
async def test_global_placement_reports_known_compute_admission_refusal(admin_client, monkeypatch):
    client, store = admin_client
    store.seed("held-host")

    async def refuse(*, host, **_author):
        assert host == "held-host"
        return False

    monkeypatch.setattr(store, "set_active_runner_host", refuse)
    response = await client.put(
        "/admin/agent/runner-hosts/active", headers=ADMIN, json={"host": "held-host"}
    )
    assert response.status_code == 409
    assert "compute resource" in response.json()["detail"]
    assert store.active_host is None


@pytest.mark.asyncio
async def test_checkpoints_follow_archives_unless_an_admin_opts_out(admin_client):
    client, _ = admin_client

    default = await client.put(
        "/admin/agent/sandbox-archive-settings", json=_archive_policy(), headers=ADMIN
    )
    opted_out = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(revision=1) | {"checkpoints_enabled": False},
        headers=ADMIN,
    )

    assert default.status_code == opted_out.status_code == 200
    assert default.json()["checkpoints_enabled"] is True
    assert opted_out.json()["checkpoints_enabled"] is False
    read_back = await client.get("/admin/agent/sandbox-archive-settings", headers=ADMIN)
    assert read_back.json()["checkpoints_enabled"] is False

    disabled = await client.put(
        "/admin/agent/sandbox-archive-settings",
        json=_archive_policy(
            revision=2, enabled=False, region="", kms_key_arn="", expected_bucket_owner=""
        )
        | {"checkpoints_enabled": True},
        headers=ADMIN,
    )
    assert disabled.status_code == 200
    assert disabled.json()["checkpoints_enabled"] is False

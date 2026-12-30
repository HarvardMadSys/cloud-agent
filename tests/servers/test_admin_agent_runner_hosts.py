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

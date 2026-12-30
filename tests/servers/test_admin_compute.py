"""Resource API contracts with the real command service and administrator gate."""

from __future__ import annotations

import asyncio
import base64
import io
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.saved_settings import adopt_settings
from tests.support.services import use_services
from tests.support.storage import partial_storage

from cloud_agent.api import admin_compute
from cloud_agent.application.compute import compute_resources
from cloud_agent.application.compute.cloudlab_inventory import CloudLabInventoryUnavailable
from cloud_agent.application.compute.compute_resources import ComputeCommands
from cloud_agent.domain.cloudlab import DEFAULT_CLOUDLAB_NODE_TYPES
from cloud_agent.domain.compute import ComputeRefusal
from cloud_agent.domain.compute_values import (
    AutomaticDeploymentSetup,
    ChameleonDefaults,
    CloudLabDefaults,
    RenewalPolicy,
)
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderCapabilities
from cloud_agent.providers.compute import compute_registry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore

ADMIN = {"Authorization": "Bearer test-compute-admin"}


class MemoryResources:
    """A command-store fake: external work is never executed by HTTP handlers."""

    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.reserved_profiles: set[str] = set()
        self.autoscaling = {
            "policy": {
                "revision": 0,
                "enabled": False,
                "min_hosts": 0,
                "max_hosts": 0,
                "connection_id": None,
                "configuration": {},
                "deployment_profiles": [],
                "sandbox_storage_path": None,
                "renewal_policy": {},
                "scale_up_sustain_seconds": 120,
                "scale_down_idle_seconds": 3600,
                "cooldown_seconds": 600,
                "scale_down_enabled": False,
                "created_at": now,
                "updated_at": now,
            },
            "runtime": {
                "generation": 0,
                "pressure_since": None,
                "idle_since": None,
                "cooldown_until": None,
                "queue_pressure": 0,
                "slot_status": [],
                "last_decision": {},
                "last_decision_at": None,
                "blocker_code": None,
                "blocker_message": None,
                "observed_at": None,
                "updated_at": now,
            },
            "members": [],
            "profile_reservations": [],
            "observed_at": now,
        }
        self.profiles: dict[str, dict[str, Any]] = {}
        self.connections: dict[str, dict[str, Any]] = {}
        self.allocations: dict[str, dict[str, Any]] = {}
        self.operations: dict[str, dict[str, Any]] = {}
        self.defaults: dict[str, dict[str, Any]] = {}
        #: The one SSH key every server signs in with.
        self.key: str | None = None
        self.audit_rows: list[dict[str, Any]] = []
        #: The saved forms the store was asked to record itself: the form and its author. The
        #: records are checked in ``tests/integration/storage/test_configuration_audit.py``.
        self.recorded: list[tuple[str, str, str]] = []

    async def list_deployment_profiles(self):
        return [
            {
                key: value
                for key, value in row.items()
                if key not in {"source_bundle", "secret_ciphertext"}
            }
            for row in self.profiles.values()
        ]

    async def get_deployment_profile(self, profile_id):
        return self.profiles.get(profile_id)

    async def save_deployment_profile(self, **kwargs):
        profile_id = kwargs.pop("profile_id")
        if profile_id in self.profiles:
            raise StorageConflict(ConflictCode.DEPLOYMENT_PROFILE_EXISTS)
        row = {"id": profile_id, **kwargs, "revision": 1}
        self.profiles[profile_id] = row
        return row

    async def record_admin_action(self, **kwargs: Any) -> None:
        self.audit_rows.append(kwargs)

    async def first_actions(self, *, action, target_type, target_ids):
        """Who added a connection, as the trail reads it: its rows name it in their details."""
        assert target_type == "compute_connection"
        first: dict[str, dict[str, Any]] = {}
        for row in (row for row in self.audit_rows if row["action"] == action):
            target = (row["details"] or {}).get("connection_id")
            kind = "break_glass" if row["actor_id"] == "admin-token" else "admin"
            actor = {
                "actor_type": kind,
                "actor_label": None,
                "actor_deleted": False,
                "actor_erased": False,
            }
            if target in target_ids:
                first.setdefault(target, {**row, **actor})
        return first

    async def provider_defaults(self, provider_id):
        return self.defaults.get(provider_id, {})

    async def set_provider_defaults(self, provider_id, defaults, *, actor_id, admin_ip):
        self.defaults[provider_id] = defaults
        self.recorded.append((f"{provider_id} defaults", actor_id, admin_ip))
        return len(self.recorded)

    async def compute_defaults_revision(self):
        return len(self.recorded)

    async def save_setup_request(self, saved, *, reviewed_revision=None, actor_id, admin_ip):
        self.defaults["automatic_setup"] = saved

    async def sign_in_key(self):
        return self.key

    async def set_sign_in_key(self, connection_id, *, actor_id, admin_ip):
        # As the store does: only a saved SSH key is named.
        key = self.connections.get(connection_id) or {}
        if key.get("provider_id") != "existing_ssh":
            raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
        if key.get("status") != "verified" and self.autoscaling["policy"]["enabled"]:
            raise StorageConflict(ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED)
        self.key = connection_id
        self.recorded.append(("SSH key", actor_id, admin_ip))
        return len(self.recorded)

    async def list_connections(self):
        return list(self.connections.values())

    async def get_connection(self, connection_id):
        return self.connections.get(connection_id)

    async def save_connection(self, **kwargs):
        connection_id = kwargs.pop("connection_id")
        expected = kwargs.pop("expected_revision", None)
        old = self.connections.get(connection_id)
        if old and expected != old["revision"]:
            raise StorageConflict(ConflictCode.REVISION_CONFLICT)
        if kwargs.get("status") is None:
            kwargs["status"] = old["status"] if old else "unverified"
        row = {"id": connection_id, **kwargs, "revision": old["revision"] + 1 if old else 1}
        # As the table's default: the time the row was first saved.
        row["created_at"] = old.get("created_at") if old else datetime.now(UTC)
        self.connections[connection_id] = row
        return row

    async def get_cloudlab_autoscaling(self):
        return self.autoscaling

    async def update_cloudlab_autoscaling(
        self, *, expected_revision, policy, profile_snapshots, actor_id, admin_ip
    ):
        if expected_revision != self.autoscaling["policy"]["revision"]:
            raise StorageConflict(ConflictCode.REVISION_CONFLICT)
        revision = expected_revision + 1
        self.recorded.append(("autoscaling", actor_id, admin_ip))
        self.reserved_profiles.update(policy["deployment_profiles"])
        self.autoscaling["policy"] = {
            **policy,
            "revision": revision,
            "created_at": self.autoscaling["policy"]["created_at"],
            "updated_at": datetime.now(UTC),
        }
        self.autoscaling["profile_reservations"] = [
            {
                "deployment_profile": profile,
                "allocation_id": None,
                "created_at": datetime.now(UTC),
                "updated_at": datetime.now(UTC),
            }
            for profile in sorted(self.reserved_profiles)
        ]
        return self.autoscaling

    async def list_reserved_deployment_profiles(self):
        return sorted(self.reserved_profiles)

    async def list_allocations(self):
        return list(self.allocations.values())

    async def get_allocation(self, allocation_id):
        return self.allocations.get(allocation_id)

    async def list_operations(self, *, request_id=None):
        return [
            row
            for row in self.operations.values()
            if request_id is None or row["request_id"] == request_id
        ]

    async def get_operation(self, operation_id):
        return self.operations.get(operation_id)

    async def create_operation(self, **kwargs):
        for old in self.operations.values():
            if old["request_id"] == kwargs["request_id"]:
                if old["fingerprint"] != kwargs["fingerprint"]:
                    raise StorageConflict(ConflictCode.IDEMPOTENCY_CONFLICT)
                return old
        row = {
            "id": f"op-{len(self.operations)}",
            **kwargs,
            "state": "pending",
            "step": "queued",
            "message": "",
            "created_at": datetime.now(UTC),
            "updated_at": datetime.now(UTC),
            "result": {},
        }
        self.operations[row["id"]] = row
        return row

    async def create_allocation_operation(self, *, allocation, **kwargs):
        allocation_id = f"allocation-{len(self.allocations)}"
        row = {
            "id": allocation_id,
            "revision": 1,
            "scope_complete": False,
            "nodes": [],
            "hosts": [],
            "management_mode": "observe",
            **allocation,
        }
        self.allocations[allocation_id] = row
        return await self.create_operation(allocation_id=allocation_id, **kwargs)

    async def update_policy(
        self, *, allocation_id, expected_revision, policy, management_mode=None, **_who
    ):
        row = self.allocations[allocation_id]
        if expected_revision != row["revision"]:
            raise StorageConflict(ConflictCode.REVISION_CONFLICT)
        row.update(policy=policy, revision=row["revision"] + 1)
        if management_mode:
            row["management_mode"] = management_mode
        return row

    async def server_inventory(self):
        return {
            "allocations": list(self.allocations.values()),
            "hosts": [],
            "active_host": None,
            "observed_at": datetime.now(UTC),
        }

    async def retirement_impact(self, allocation_id):
        row = self.allocations[allocation_id]
        return {
            "allocation_id": allocation_id,
            "revision": row["revision"],
            "provider_id": row["provider_id"],
            "management_mode": row["management_mode"],
            "deployment_profile_configured": bool(row.get("deployment_profile")),
            "scope_complete": row["scope_complete"],
            "nodes": row["nodes"],
            "hosts": row["hosts"],
            "active_attempts": 2,
            "retained_groups": [{"id": "retained-a"}],
            "global_active_host": "host-a",
            "blocked_reasons": ["retained_groups_present"],
            "release_committed": bool(row.get("release_committed_at")),
        }

    async def copied_replacement(self, operation_id):
        return None

    async def cancel_operation(
        self, operation_id, *, acknowledged_reason=None, source_shows_files=False
    ):
        row = self.operations[operation_id]
        if self.allocations[row["allocation_id"]].get("release_committed_at"):
            raise StorageConflict(ConflictCode.RELEASE_COMMITTED)
        row["state"] = "cancelled"
        return row

    async def confirm_acquisition_absent(self, *, operation_id):
        row = self.operations[operation_id]
        row.update(state="cancelled", result={**row["result"], "confirmed_absent": True})
        self.allocations[row["allocation_id"]].update(
            desired_state="absent", observed_state="absent"
        )
        return row


class NoProviderCalls:
    """Any cloud side effect during an API request fails this suite."""

    def capabilities(self):
        return ProviderCapabilities(
            acquisition_modes=("attach", "provision"), can_extend=True, can_release=True
        )

    def validate_config(self, mode, config):
        return config

    async def acquire(self, *args):
        raise AssertionError("resource acquisition belongs to the worker")


@pytest.fixture
async def compute_api(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-compute-admin")
    repo = MemoryResources()
    registry = compute_registry.ComputeProviderRegistry(
        [
            compute_registry.ComputeProviderRegistration(
                id="cloudlab",
                label="CloudLab",
                provider=NoProviderCalls(),
                fields=(
                    {"key": "project", "label": "Project", "type": "text"},
                    {"key": "duration", "label": "Duration", "type": "number"},
                    {"key": "profile_project", "label": "Profile project", "type": "text"},
                    {"key": "profile_name", "label": "Profile name", "type": "text"},
                    {
                        "key": "node_types",
                        "label": "Preferred node types",
                        "type": "string_list",
                        "modes": ["provision"],
                    },
                    {
                        "key": "node_type_binding",
                        "label": "Node type parameter",
                        "type": "text",
                        "modes": ["provision"],
                    },
                    {
                        "key": "ssh_username",
                        "label": "SSH user",
                        "type": "text",
                        "deployment_only": True,
                    },
                ),
            )
        ]
    )
    adopt_settings(monkeypatch, {"compute.observation_seconds": 75})
    repo.profiles["kata"] = {
        "id": "kata",
        "label": "Kata",
        "source_sha256": "a" * 64,
        "configuration": {"deployment_sha": "b" * 40, "deploy_root": "/opt/cloud-agent"},
        "revision": 1,
    }
    cloudlab_inventory = SimpleNamespace(
        preferred_nodes=AsyncMock(
            return_value={
                "nodes": [
                    {
                        "node_type": "c6620",
                        "site": "Utah",
                        "available": 54,
                        "total": 132,
                        "introduced_year": 2025,
                        "physical_cores": 28,
                        "logical_threads": 56,
                        "memory_gib": 128,
                    }
                ],
                "observed_at": "2026-10-11T12:00:00+00:00",
                "source": "CloudLab public hardware inventory",
                "filters": {
                    "total_greater_than": 20,
                    "minimum_introduced_year": 2021,
                    "minimum_physical_cores": 16,
                    "minimum_memory_gib": 128,
                    "general_purpose_only": True,
                },
            }
        )
    )
    commands = ComputeCommands(
        store=partial_storage(compute_resources=repo),
        registry=registry,
        secrets=ComputeSecretStore(repo, key="test-compute-key-material" * 2),
        cloudlab_inventory=cast("Any", cloudlab_inventory),
    )
    app = FastAPI()
    use_services(
        app, compute_commands=commands, storage=SimpleNamespace(audit=repo, audit_log=repo)
    )
    app.include_router(admin_compute.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, repo, app


async def connection(client):
    response = await client.post(
        "/admin/agent/compute-connections",
        headers=ADMIN,
        json={
            "name": "Research account",
            "provider_id": "cloudlab",
            "secret": "credential-canary",
            "configuration": {},
        },
    )
    assert response.status_code == 201
    return response.json()["connection"]["id"]


async def allocation(client):
    connection_id = await connection(client)
    body = {
        "name": "Experiment",
        "request_id": "request-a",
        "provider_id": "cloudlab",
        "mode": "provision",
        "connection_id": connection_id,
        "configuration": {"project": "research"},
        "deployment_profile": "kata",
    }
    response = await client.post("/admin/agent/servers", headers=ADMIN, json=body)
    assert response.status_code == 202, response.text
    return body, response.json()["operation"]


@pytest.mark.asyncio
async def test_every_route_requires_real_admin_gate(compute_api):
    client, _, _ = compute_api
    for route in admin_compute.router.routes:
        path = (
            route.path.replace("{connection_id}", "c")
            .replace("{allocation_id}", "a")
            .replace("{operation_id}", "o")
        )
        for method in route.methods:
            if method in {"HEAD", "OPTIONS"}:
                continue
            response = await client.request(method, path, json={} if method != "GET" else None)
            assert response.status_code == 401, (path, response.text)
            assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_remove_is_available_when_provider_is_unconfigured(compute_api):
    client, _, app = compute_api
    _, operation = await allocation(client)
    app.state.services.compute_commands.registry = compute_registry.ComputeProviderRegistry([])
    app.state.services.compute_commands.queries.registry = (
        app.state.services.compute_commands.registry
    )

    response = await client.get("/admin/agent/servers", headers=ADMIN)

    assert response.status_code == 200, response.text
    server = next(
        row for row in response.json()["allocations"] if row["id"] == operation["allocation_id"]
    )
    assert server["allowed_actions"] == ["remove"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("revision_conflict", 409),
        ("allocation_not_found", 404),
    ],
)
async def test_remove_server_reports_safe_refusals_without_auditing(
    compute_api, monkeypatch, code, status
):
    client, repo, _ = compute_api
    remove = AsyncMock(side_effect=StorageConflict(ConflictCode(code)))
    monkeypatch.setattr(repo, "remove_allocation", remove, raising=False)

    response = await client.request(
        "DELETE",
        "/admin/agent/servers/allocation-a",
        headers=ADMIN,
        json={"expected_revision": 4},
    )

    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    assert response.headers["cache-control"] == "no-store"
    assert repo.audit_rows == []


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{}, {"expected_revision": 1, "force": True}])
async def test_remove_server_requires_a_valid_reviewed_revision(compute_api, monkeypatch, payload):
    client, repo, _ = compute_api
    remove = AsyncMock()
    monkeypatch.setattr(repo, "remove_allocation", remove, raising=False)

    response = await client.request(
        "DELETE", "/admin/agent/servers/allocation-a", headers=ADMIN, json=payload
    )

    assert response.status_code == 422
    remove.assert_not_awaited()
    assert repo.audit_rows == []


@pytest.mark.asyncio
async def test_cloudlab_autoscaling_revision_zero_is_safe_and_defaulted(compute_api):
    client, _, _ = compute_api

    response = await client.get("/admin/agent/compute-autoscaling/cloudlab", headers=ADMIN)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["policy"]["revision"] == 0
    assert body["policy"]["enabled"] is False
    assert body["policy"]["connection_id"] is None
    # Autoscaled servers sign in with the one key in Settings; the policy names none.
    assert "ssh_connection_id" not in body["policy"]
    assert body["policy"]["deployment_profiles"] == []
    assert "created_at" not in body["policy"]
    assert body["runtime"]["last_decision"] == {}
    assert body["members"] == []
    assert body["profile_reservations"] == []


@pytest.mark.asyncio
async def test_cloudlab_preferred_nodes_fail_closed_with_safe_error(compute_api):
    client, _, app = compute_api
    app.state.services.compute_commands.cloudlab_inventory.preferred_nodes.side_effect = (
        CloudLabInventoryUnavailable()
    )

    response = await client.get("/admin/agent/compute-availability/cloudlab", headers=ADMIN)

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"] == {
        "code": "cloudlab_availability_unavailable",
        "message": "CloudLab node availability is temporarily unavailable.",
    }


@pytest.mark.asyncio
async def test_cloudlab_autoscaling_v1_rejects_rotation_enabled(compute_api):
    client, repo, _ = compute_api

    response = await client.put(
        "/admin/agent/compute-autoscaling/cloudlab",
        headers=ADMIN,
        json={
            "expected_revision": 0,
            "policy": {
                "renewal_policy": {
                    "enabled": True,
                    "reason": "Keep autoscaled staging capacity available",
                    "renew_before_seconds": 3 * 3600,
                    "extend_to_horizon_seconds": 8 * 3600,
                    "rotation_enabled": True,
                    "node_types": ["m510"],
                }
            },
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "invalid_configuration"
    assert repo.autoscaling["policy"]["revision"] == 0


@pytest.mark.asyncio
async def test_cloudlab_autoscaling_put_is_canonical_revisioned_audited_and_pausable(compute_api):
    client, repo, app = compute_api
    commands = app.state.services.compute_commands
    cloudlab = commands.registry.get("cloudlab")
    commands.registry = compute_registry.ComputeProviderRegistry(
        [
            compute_registry.ComputeProviderRegistration(
                id=cloudlab.id,
                label=cloudlab.label,
                provider=cloudlab.provider,
                ssh_credential_fields=("ssh_credential_ref", "ssh_known_hosts_ref"),
                fields=(
                    *cloudlab.fields,
                    {
                        "key": "host_key_source",
                        "label": "Host-key source",
                        "type": "select",
                    },
                ),
            )
        ]
    )
    repo.connections.update(
        {
            "cloudlab-verified": {
                "id": "cloudlab-verified",
                "name": "CloudLab",
                "provider_id": "cloudlab",
                "configuration": {},
                "secret_ciphertext": "cloudlab-private-canary",
                "masked_summary": "configured",
                "status": "verified",
                "revision": 1,
            },
            "ssh-verified": {
                "id": "ssh-verified",
                "name": "SSH",
                "provider_id": "existing_ssh",
                "configuration": {},
                "secret_ciphertext": "ssh-private-canary",
                "masked_summary": "configured",
                "status": "verified",
                "revision": 1,
            },
        }
    )
    policy = {
        "enabled": True,
        "min_hosts": 1,
        "max_hosts": 1,
        "connection_id": "cloudlab-verified",
        "configuration": {
            "project": "research",
            "profile_project": "templates",
            "profile_name": "worker",
            "duration": 8,
            "ssh_username": "ubuntu",
            "host_key_source": "registration",
        },
        "deployment_profiles": ["kata"],
        "sandbox_storage_path": "/mnt/cloud-agent",
        "scale_up_sustain_seconds": 30,
        "scale_down_idle_seconds": 900,
        "cooldown_seconds": 120,
        "scale_down_enabled": True,
    }

    # No SSH key named in Settings: autoscaled servers would have none to sign in with.
    keyless = await client.put(
        "/admin/agent/compute-autoscaling/cloudlab",
        headers=ADMIN,
        json={"expected_revision": 0, "policy": policy},
    )
    assert keyless.status_code == 422
    assert keyless.json()["detail"]["code"] == "ssh_connection_required"

    repo.key = "ssh-verified"
    response = await client.put(
        "/admin/agent/compute-autoscaling/cloudlab",
        headers=ADMIN,
        json={"expected_revision": 0, "policy": policy},
    )

    assert response.status_code == 200, response.text
    saved = response.json()["policy"]
    assert saved["revision"] == 1
    # Every server of the pool registers its host keys, so that is not stored as a choice.
    chosen = dict(policy["configuration"])
    del chosen["host_key_source"]
    assert saved["configuration"] == {
        **chosen,
        "node_types": list(DEFAULT_CLOUDLAB_NODE_TYPES),
        "node_type_binding": "phystype",
    }
    assert "credential_ref" not in response.text
    assert "private-canary" not in response.text
    assert repo.autoscaling["profile_reservations"][0]["deployment_profile"] == "kata"
    assert repo.recorded == [("autoscaling", "admin-token", "127.0.0.1")]
    # The store wrote the record with the change; a second one here would show it twice.
    assert repo.audit_rows == []

    conflict = await client.put(
        "/admin/agent/compute-autoscaling/cloudlab",
        headers=ADMIN,
        json={"expected_revision": 0, "policy": policy},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "revision_conflict"

    repo.connections["cloudlab-verified"]["status"] = "unverified"
    repo.connections["ssh-verified"]["status"] = "unverified"
    paused_policy = {key: value for key, value in saved.items() if key != "revision"}
    paused_policy["enabled"] = False
    commands.deployment_profiles = AsyncMock(
        side_effect=AssertionError("an exact pause must not load deployment profiles")
    )
    paused = await client.put(
        "/admin/agent/compute-autoscaling/cloudlab",
        headers=ADMIN,
        json={"expected_revision": 1, "policy": paused_policy},
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["policy"]["revision"] == 2
    assert paused.json()["policy"]["enabled"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit", [True, False])
async def test_manual_server_cannot_take_autoscaling_reserved_profile(compute_api, explicit):
    client, repo, _ = compute_api
    repo.reserved_profiles.add("kata")
    body = {
        "name": "Manual",
        "request_id": f"manual-reserved-{explicit}",
        "provider_id": "cloudlab",
        "mode": "provision",
        "connection_id": await connection(client),
        "configuration": {"project": "research"},
    }
    if explicit:
        body["deployment_profile"] = "kata"

    response = await client.post("/admin/agent/servers", headers=ADMIN, json=body)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == (
        "deployment_profile_reserved" if explicit else "profile_unavailable"
    )
    assert repo.allocations == {}


def automatic_setup_request() -> dict[str, Any]:
    """Use infrastructure descriptors without including deployment credentials."""
    return {
        "request_id": "automatic-setup-once",
        "control": {
            "connection_id": "control-key",
            "address": "control-input-canary.example.org",
            "username": "control_operator",
        },
        "chat_network_pool": "172.29.0.0/16",
        "dns_server": "1.1.1.1",
        "protected_cidrs": ["198.51.100.0/24", "192.0.2.0/24"],
    }


@pytest.mark.asyncio
async def test_automatic_setup_readiness_is_awaited_and_not_audited(compute_api):
    client, repo, app = compute_api
    status = {
        "available": True,
        "deployment_sha": "c" * 40,
        "blocked_reasons": [],
        "defaults": AutomaticDeploymentSetup.model_validate(automatic_setup_request()).model_dump(
            mode="json", exclude={"request_id"}
        ),
        "pending_request_id": "automatic-setup-once",
        "finished_request_ids": ["an-earlier-setup"],
    }
    service = SimpleNamespace(read_status=AsyncMock(return_value=status), create=AsyncMock())
    app.state.services.compute_commands.automatic_setup = service

    response = await client.get("/admin/agent/compute-automatic-setup", headers=ADMIN)

    assert response.status_code == 200
    assert response.json() == {"revision": 0, **status}
    assert response.headers["cache-control"] == "no-store"
    service.read_status.assert_awaited_once_with()
    service.create.assert_not_awaited()
    assert repo.audit_rows == []


@pytest.mark.asyncio
async def test_automatic_setup_parses_targets_and_audits_only_profile_ids(compute_api):
    client, repo, app = compute_api
    public_result = {
        "profiles": [
            {"id": "automatic-primary", "label": "Primary"},
            {"id": "automatic-spare", "label": "Spare"},
        ]
    }
    service = SimpleNamespace(
        read_status=AsyncMock(),
        create=AsyncMock(return_value=public_result),
        private_key="generated-private-key-canary",
    )
    app.state.services.compute_commands.automatic_setup = service
    body = automatic_setup_request()

    response = await client.post(
        "/admin/agent/compute-deployment-profiles/automatic", headers=ADMIN, json=body
    )

    assert response.status_code == 201, response.text
    assert response.json() == public_result
    assert response.headers["cache-control"] == "no-store"
    service.create.assert_awaited_once()
    parsed = service.create.await_args.args[0]
    assert isinstance(parsed, AutomaticDeploymentSetup)
    assert parsed.request_id == body["request_id"]
    assert parsed.control.connection_id == "control-key"
    assert parsed.control.address == body["control"]["address"]
    assert parsed.control.username == "control_operator"
    assert parsed.control.port == 22
    assert parsed.slots == 2
    assert parsed.protected_cidrs == ["192.0.2.0/24", "198.51.100.0/24"]
    assert len(repo.audit_rows) == 1
    assert repo.audit_rows[0]["action"] == "agent.compute.profile.automatic_create"
    assert repo.audit_rows[0]["actor_id"] == "admin-token"
    assert repo.audit_rows[0]["details"] == {"profile_id": "automatic-primary,automatic-spare"}
    for canary in (
        body["control"]["address"],
        service.private_key,
    ):
        assert canary not in response.text
        assert canary not in str(repo.audit_rows)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid",
    [
        {"dns_server": "172.29.0.53"},
        {"chat_network_pool": "203.0.113.0/24"},
    ],
    ids=["dns-in-pool", "public-pool"],
)
async def test_automatic_setup_network_validation_precedes_external_work(compute_api, invalid):
    client, repo, app = compute_api
    service = SimpleNamespace(read_status=AsyncMock(), create=AsyncMock())
    app.state.services.compute_commands.automatic_setup = service
    body = {**automatic_setup_request(), **invalid}

    response = await client.post(
        "/admin/agent/compute-deployment-profiles/automatic", headers=ADMIN, json=body
    )

    assert response.status_code == 422
    assert response.json() == {
        "detail": {
            "code": "invalid_configuration",
            "message": "Check the required fields and configuration values.",
        }
    }
    assert response.headers["cache-control"] == "no-store"
    assert "canary" not in response.text
    service.create.assert_not_awaited()
    assert repo.audit_rows == []


@pytest.mark.asyncio
async def test_automatic_setup_refusal_returns_safe_503_without_input_or_audit(compute_api):
    client, repo, app = compute_api
    service = SimpleNamespace(
        read_status=AsyncMock(),
        create=AsyncMock(
            side_effect=ComputeRefusal(
                "automatic_release_unavailable",
                "Automatic setup needs the Host bundle included in this release.",
                status=503,
            )
        ),
    )
    app.state.services.compute_commands.automatic_setup = service

    response = await client.post(
        "/admin/agent/compute-deployment-profiles/automatic",
        headers=ADMIN,
        json=automatic_setup_request(),
    )

    assert response.status_code == 503
    assert response.json() == {
        "detail": {
            "code": "automatic_release_unavailable",
            "message": "Automatic setup needs the Host bundle included in this release.",
        }
    }
    assert response.headers["cache-control"] == "no-store"
    assert "canary" not in response.text
    service.create.assert_awaited_once()
    assert repo.audit_rows == []


@pytest.mark.asyncio
async def test_cloudlab_defaults_are_saved_and_exposed_in_the_catalog(compute_api):
    client, repo, _ = compute_api
    defaults = {
        "project": "mad-cloudlab",
        "duration": 12,
        "profile_project": "cloud-agent",
        "profile_name": "kata-node",
        "ssh_username": "researcher",
    }

    initial = await client.get("/admin/agent/compute-defaults/cloudlab", headers=ADMIN)
    assert initial.status_code == 200
    assert initial.json()["defaults"]["duration"] == 4
    assert initial.json()["defaults"]["node_types"] == list(DEFAULT_CLOUDLAB_NODE_TYPES)
    assert initial.json()["defaults"]["node_type_binding"] == "phystype"

    saved = await client.put("/admin/agent/compute-defaults/cloudlab", headers=ADMIN, json=defaults)
    assert saved.status_code == 200
    effective = {
        **defaults,
        "node_types": list(DEFAULT_CLOUDLAB_NODE_TYPES),
        "node_type_binding": "phystype",
    }
    assert (initial.json()["revision"], saved.json()) == (0, {"revision": 1, "defaults": effective})
    assert repo.defaults == {"cloudlab": effective}
    assert repo.recorded == [("cloudlab defaults", "admin-token", "127.0.0.1")]
    assert repo.audit_rows == []

    catalog = (await client.get("/admin/agent/compute-providers", headers=ADMIN)).json()
    fields = {field["key"]: field for field in catalog["providers"][0]["fields"]}
    assert {key: fields[key]["default"] for key in defaults} == defaults


@pytest.mark.asyncio
async def test_every_server_signs_in_with_the_one_key_settings_name(compute_api):
    client, repo, app = compute_api
    commands = app.state.services.compute_commands
    cloudlab = commands.registry.get("cloudlab")
    commands.registry = compute_registry.ComputeProviderRegistry(
        [
            compute_registry.ComputeProviderRegistration(
                id=cloudlab.id,
                label=cloudlab.label,
                provider=cloudlab.provider,
                ssh_credential_fields=("ssh_credential_ref", "ssh_known_hosts_ref"),
                fields=cloudlab.fields,
            ),
            compute_registry.ComputeProviderRegistration(
                id="existing_ssh",
                label="Existing SSH server",
                provider=NoProviderCalls(),
                credential_kind="ssh_key",
                fields=(
                    {"key": "address", "label": "Address", "type": "text"},
                    {"key": "username", "label": "SSH user", "type": "text"},
                ),
            ),
        ]
    )
    body = {
        "name": "Experiment",
        "request_id": "one-sign-in-key",
        "provider_id": "cloudlab",
        "mode": "provision",
        "connection_id": await connection(client),
        "configuration": {"project": "research"},
        "deployment_profile": "kata",
    }

    unset = await client.post("/admin/agent/servers", headers=ADMIN, json=body)
    assert unset.status_code == 422, unset.text
    assert unset.json()["detail"]["code"] == "ssh_connection_required"
    assert "Settings → Servers" in unset.json()["detail"]["message"]

    unknown = await client.put(
        "/admin/agent/compute-ssh-key", headers=ADMIN, json={"ssh_connection_id": "no-such-key"}
    )
    assert unknown.status_code == 404, unknown.text
    repo.connections["node-key"] = {
        "id": "node-key",
        "name": "Node key",
        "provider_id": "existing_ssh",
        "configuration": {},
        "secret_ciphertext": "ssh-private-canary",
        "masked_summary": "configured",
        "status": "unverified",
        "revision": 1,
    }
    # While autoscaling is on, its next acquisition would refuse an unchecked key.
    repo.autoscaling["policy"]["enabled"] = True
    refused = await client.put(
        "/admin/agent/compute-ssh-key", headers=ADMIN, json={"ssh_connection_id": "node-key"}
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "ssh_connection_unverified"
    assert "under SSH keys" in refused.json()["detail"]["message"]
    repo.autoscaling["policy"]["enabled"] = False
    repo.connections["node-key"]["status"] = "verified"
    saved = await client.put(
        "/admin/agent/compute-ssh-key", headers=ADMIN, json={"ssh_connection_id": "node-key"}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"revision": 1, "ssh_connection_id": "node-key"}
    assert repo.recorded == [("SSH key", "admin-token", "127.0.0.1")]
    assert [row["action"] for row in repo.audit_rows] == ["agent.compute.connection.create"]
    catalog = (await client.get("/admin/agent/compute-providers", headers=ADMIN)).json()
    assert (catalog["revision"], catalog["ssh_connection_id"]) == (1, "node-key")
    assert all("ssh_connection_id" not in provider for provider in catalog["providers"])

    response = await client.post("/admin/agent/servers", headers=ADMIN, json=body)
    assert response.status_code == 202, response.text
    allocation = next(iter(repo.allocations.values()))
    assert allocation["ssh_connection_id"] == "node-key"
    assert allocation["configuration"]["ssh_credential_ref"] == "node-key"
    assert "canary" not in response.text

    # An existing SSH server names no key: it signs in with the same one.
    machine = {
        "name": "Lab machine",
        "request_id": "one-key-machine",
        "provider_id": "existing_ssh",
        "mode": "attach",
        "configuration": {"address": "lab.example", "username": "agent"},
        "deployment_profile": "kata",
    }
    named = await client.post(
        "/admin/agent/servers", headers=ADMIN, json={**machine, "connection_id": "node-key"}
    )
    assert named.status_code == 422, named.text
    response = await client.post("/admin/agent/servers", headers=ADMIN, json=machine)
    assert response.status_code == 202, response.text
    (added,) = [a for a in repo.allocations.values() if a["provider_id"] == "existing_ssh"]
    assert added["connection_id"] == "node-key"
    assert added["configuration"]["known_hosts_ref"] == "node-key:known_hosts"


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit_types", [None, []])
async def test_new_cloudlab_allocations_snapshot_ordered_defaults_and_allow_overrides(
    compute_api, explicit_types
):
    client, repo, _ = compute_api
    defaults = {"node_types": ["r6525", "r650"], "node_type_binding": "hardware"}
    saved = await client.put("/admin/agent/compute-defaults/cloudlab", headers=ADMIN, json=defaults)
    assert saved.status_code == 200, saved.text
    configured = {"project": "research"}
    if explicit_types is not None:
        configured.update(node_types=explicit_types, node_type_binding="phystype")
    response = await client.post(
        "/admin/agent/servers",
        headers=ADMIN,
        json={
            "name": "Experiment",
            "request_id": "ordered-node-defaults",
            "provider_id": "cloudlab",
            "mode": "provision",
            "connection_id": await connection(client),
            "configuration": configured,
            "deployment_profile": "kata",
        },
    )
    assert response.status_code == 202, response.text
    allocation = next(iter(repo.allocations.values()))
    expected = explicit_types if explicit_types is not None else ["r6525", "r650"]
    assert allocation["configuration"]["node_types"] == expected
    assert allocation["configuration"]["node_type_binding"] == (
        "phystype" if explicit_types is not None else "hardware"
    )
    await client.put(
        "/admin/agent/compute-defaults/cloudlab",
        headers=ADMIN,
        json={"node_types": ["c6525-25g"]},
    )
    assert allocation["configuration"]["node_types"] == expected


@pytest.mark.asyncio
async def test_a_new_cloudlab_server_takes_its_account_settings_from_cloudlab_defaults(
    compute_api,
):
    """Add server sends no field Settings owns; the saved CloudLab defaults fill them."""
    client, repo, _ = compute_api
    defaults = {
        "project": "research",
        "profile_project": "templates",
        "profile_name": "worker",
    }
    saved = await client.put("/admin/agent/compute-defaults/cloudlab", headers=ADMIN, json=defaults)
    assert saved.status_code == 200, saved.text

    response = await client.post(
        "/admin/agent/servers",
        headers=ADMIN,
        json={
            "name": "Experiment",
            "request_id": "settings-owned-fields",
            "provider_id": "cloudlab",
            "mode": "provision",
            "connection_id": await connection(client),
            "configuration": {"duration": 6},
            "deployment_profile": "kata",
        },
    )

    assert response.status_code == 202, response.text
    configuration = next(iter(repo.allocations.values()))["configuration"]
    assert {key: configuration[key] for key in defaults} == defaults
    assert configuration["duration"] == 6


@pytest.mark.parametrize(
    ("provider_id", "defaults"), [("cloudlab", CloudLabDefaults), ("chameleon", ChameleonDefaults)]
)
def test_every_field_settings_owns_is_a_saved_provider_default(monkeypatch, provider_id, defaults):
    """Add server hides a "setting" field, so the provider's defaults must be able to hold it."""
    adopt_settings(monkeypatch, {"compute.cloudlab_api_url": "https://cloudlab.example"})
    registry = compute_registry.build_registry(
        resolver=AsyncMock(),
        transport=AsyncMock(),
    )
    owned = {field["key"] for field in registry.get(provider_id).fields if field.get("setting")}
    # The sign-in SSH key is no configuration field: the catalog names it beside them.
    assert owned == set(defaults.model_fields) - {"duration"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid",
    [
        {"node_types": ["r6615", "r6615"]},
        {"node_type_binding": "invalid.parameter"},
        # Longer than an SSH connection's user may be: the experiment would be
        # created, then its node refused.
        {"ssh_username": "u" * 65},
    ],
)
async def test_cloudlab_defaults_reject_invalid_preferences_and_ssh_user(compute_api, invalid):
    client, repo, _ = compute_api
    response = await client.put(
        "/admin/agent/compute-defaults/cloudlab", headers=ADMIN, json=invalid
    )
    assert response.status_code == 422, response.text
    assert repo.defaults == {}


@pytest.mark.asyncio
async def test_credentials_are_encrypted_and_never_returned_or_audited(compute_api):
    client, repo, _ = compute_api
    connection_id = await connection(client)
    raw = repo.connections[connection_id]
    assert "credential-canary" not in raw["secret_ciphertext"]
    response = await client.get("/admin/agent/compute-connections", headers=ADMIN)
    assert response.status_code == 200
    assert "secret_ciphertext" not in response.text
    assert "credential-canary" not in response.text
    assert "credential-canary" not in str(repo.audit_rows)
    assert repo.audit_rows[0]["actor_id"] == "admin-token"
    assert repo.audit_rows[0]["details"] == {"connection_id": connection_id}
    # The list read itself is not an action: the Servers page polls it.
    assert [row["action"] for row in repo.audit_rows] == ["agent.compute.connection.create"]
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_server_access_projection_links_credentials_without_transport_secrets(compute_api):
    client, repo, _ = compute_api
    body, operation = await allocation(client)
    row = repo.allocations[operation["allocation_id"]]
    row["ssh_connection_id"] = "ssh-access-id"
    row["nodes"] = [
        {
            "id": "node-a",
            "name": "Research node",
            "connection": {
                "address": "node.example",
                "port": 2222,
                "username": "researcher",
                "credential_ref": "private-reference-canary",
                "known_hosts_ref": "private-known-hosts-canary",
            },
            "instance_identity": "private-identity-canary",
        }
    ]
    row["configuration"].update(
        extra="private-config-canary",
        host_key_source="known_hosts",
        ssh_known_hosts_ref="ssh-access-id:known_hosts",
    )
    row["hosts"] = [
        {"host": "host-a", "compute_node_id": "node-a", "credential_hash": "private-hash-canary"}
    ]
    response = await client.get("/admin/agent/servers", headers=ADMIN)
    assert response.status_code == 200
    public = response.json()["allocations"][0]
    assert public["connection_id"] == body["connection_id"]
    assert public["ssh_connection_id"] == "ssh-access-id"
    assert public["ssh_host_key_policy"] == "known_hosts"
    assert public["nodes"] == [
        {
            "id": "node-a",
            "name": "Research node",
            "hosts": ["host-a"],
            "address": "node.example",
            "port": 2222,
            "username": "researcher",
        }
    ]
    assert "canary" not in response.text
    assert "ssh-access-id:known_hosts" not in response.text
    assert "configuration" not in public
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("configuration", "expected"),
    [
        ({}, "known_hosts"),
        ({"host_key_source": "registration"}, "registration"),
    ],
)
async def test_inventory_projects_only_the_effective_cloudlab_host_key_policy(
    compute_api, configuration, expected
):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    repo.allocations[operation["allocation_id"]]["configuration"] = configuration

    response = await client.get("/admin/agent/servers", headers=ADMIN)

    assert response.status_code == 200
    public = response.json()["allocations"][0]
    assert public["ssh_host_key_policy"] == expected
    assert "configuration" not in public


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"name": "Bad", "provider_id": "cloudlab", "secret": {"token": "credential-canary"}},
    ],
)
async def test_validation_never_echoes_secret_input(compute_api, body):
    client, repo, _ = compute_api
    response = await client.post("/admin/agent/compute-connections", headers=ADMIN, json=body)
    assert response.status_code == 422
    assert "credential-canary" not in response.text
    assert "input" not in response.text
    assert not repo.connections
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_malformed_json_does_not_echo_credentials(compute_api):
    client, _, _ = compute_api
    response = await client.post(
        "/admin/agent/compute-connections",
        headers={**ADMIN, "Content-Type": "application/json"},
        content='{"secret":"credential-canary",',
    )
    assert response.status_code == 422
    assert "credential-canary" not in response.text


@pytest.mark.asyncio
async def test_request_identity_recovers_one_operation_and_refuses_changed_inputs(compute_api):
    client, repo, _ = compute_api
    body, original = await allocation(client)
    replay = await client.post("/admin/agent/servers", headers=ADMIN, json=body)
    assert replay.status_code == 202
    assert replay.json()["operation"]["id"] == original["id"]
    assert len(repo.allocations) == 1
    assert len(repo.operations) == 1
    result = await client.get("/admin/agent/compute-operations?request_id=request-a", headers=ADMIN)
    assert result.json()["operations"][0]["id"] == original["id"]
    assert "parameters" not in result.text
    assert "stored-profile:kata" not in result.text
    conflict = await client.post(
        "/admin/agent/servers", headers=ADMIN, json={**body, "name": "Changed"}
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "idempotency_conflict"
    assert len(repo.allocations) == 1


@pytest.mark.asyncio
async def test_storage_path_is_persisted_per_server_and_replay_keeps_it(compute_api):
    client, repo, _app = compute_api
    original_profile = dict(repo.profiles["kata"]["configuration"])
    body = {
        "name": "Storage configured",
        "request_id": "storage-a",
        "provider_id": "cloudlab",
        "mode": "provision",
        "connection_id": await connection(client),
        "configuration": {"project": "research"},
        "sandbox_storage_path": " /mnt/sandbox-data/ ",
    }
    response = await client.post("/admin/agent/servers", headers=ADMIN, json=body)
    assert response.status_code == 202, response.text
    operation = response.json()["operation"]
    saved = repo.allocations[operation["allocation_id"]]["deployment_profile"]
    assert saved["sandbox_storage_path"] == "/mnt/sandbox-data"
    assert repo.operations[operation["id"]]["parameters"]["sandbox_storage_path"] == (
        "/mnt/sandbox-data"
    )
    assert repo.profiles["kata"]["configuration"] == original_profile
    assert "sandbox_storage_path" not in original_profile
    inventory = await client.get("/admin/agent/servers", headers=ADMIN)
    assert inventory.status_code == 200
    assert inventory.json()["allocations"][0]["sandbox_storage_path"] == "/mnt/sandbox-data"

    repo.profiles.clear()
    replay = await client.post(
        "/admin/agent/servers",
        headers=ADMIN,
        json={**body, "sandbox_storage_path": "/mnt/sandbox-data"},
    )
    assert replay.status_code == 202
    assert replay.json()["operation"]["id"] == operation["id"]
    assert len(repo.allocations) == len(repo.operations) == 1
    conflict = await client.post(
        "/admin/agent/servers",
        headers=ADMIN,
        json={**body, "sandbox_storage_path": "/mnt/another-disk"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "idempotency_conflict"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "relative/storage",
        "/mnt",
        "/etc/storage",
        "/var/lib/docker",
        "/mnt/../data",
        "/mnt//data",
        "/" + "x" * 4096,
    ],
)
async def test_invalid_storage_path_is_rejected_before_any_operation(compute_api, path):
    client, repo, _ = compute_api
    body = {
        "name": "Invalid storage",
        "request_id": "storage-invalid",
        "provider_id": "cloudlab",
        "mode": "provision",
        "connection_id": await connection(client),
        "sandbox_storage_path": path,
    }
    response = await client.post("/admin/agent/servers", headers=ADMIN, json=body)
    assert response.status_code == 422, response.text
    assert not repo.allocations and not repo.operations


@pytest.mark.asyncio
async def test_omitted_storage_path_preserves_the_profile_mount(compute_api):
    client, repo, _app = compute_api
    repo.profiles["kata"]["configuration"]["data_mount"] = "/profile-data"
    _, operation = await allocation(client)
    saved = repo.allocations[operation["allocation_id"]]["deployment_profile"]
    assert saved["sandbox_storage_path"] is None
    assert saved["data_mount"] == "/profile-data"
    assert repo.operations[operation["id"]]["parameters"]["sandbox_storage_path"] is None
    inventory = await client.get("/admin/agent/servers", headers=ADMIN)
    assert inventory.status_code == 200
    assert inventory.json()["allocations"][0]["sandbox_storage_path"] == "/profile-data"


@pytest.mark.asyncio
@pytest.mark.parametrize("changed_input", [False, True])
async def test_concurrent_setup_selection_recovers_duplicate_before_capacity_refusal(
    compute_api, monkeypatch, changed_input
):
    client, repo, app = compute_api
    commands = app.state.services.compute_commands
    configure = commands._configuration
    allocate = repo.create_allocation_operation
    first_request_entered = asyncio.Event()
    both_requests_entered = asyncio.Event()
    first_allocated = asyncio.Event()
    entered = 0

    async def interleaved_configuration(*args, **kwargs):
        nonlocal entered
        entered += 1
        if entered == 1:
            first_request_entered.set()
            await both_requests_entered.wait()
        else:
            both_requests_entered.set()
            await first_allocated.wait()
        return await configure(*args, **kwargs)

    async def signal_allocation(**kwargs):
        operation = await allocate(**kwargs)
        first_allocated.set()
        return operation

    monkeypatch.setattr(commands, "_configuration", interleaved_configuration)
    monkeypatch.setattr(repo, "create_allocation_operation", signal_allocation)
    body = {
        "name": "Concurrent setup",
        "request_id": "automatic-concurrent",
        "provider_id": "cloudlab",
        "mode": "provision",
        "connection_id": await connection(client),
    }
    second_body = {**body, "name": "Changed"} if changed_input else body

    async def submit_second_request():
        # HTTP dependencies can reorder requests before they reach the command.
        # Start the duplicate only once the original is blocked in configuration.
        await first_request_entered.wait()
        return await client.post("/admin/agent/servers", headers=ADMIN, json=second_body)

    first, second = await asyncio.wait_for(
        asyncio.gather(
            client.post("/admin/agent/servers", headers=ADMIN, json=body),
            submit_second_request(),
        ),
        timeout=30,
    )
    assert entered == 2
    assert first.status_code == 202, first.text
    if changed_input:
        assert second.status_code == 409
        assert second.json()["detail"]["code"] == "idempotency_conflict"
    else:
        assert second.status_code == 202, second.text
        assert second.json()["operation"]["id"] == first.json()["operation"]["id"]
    assert len(repo.allocations) == len(repo.operations) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["ready", "unknown"])
async def test_automatic_server_setup_skips_live_profile(compute_api, state):
    client, repo, _app = compute_api
    body, existing = await allocation(client)
    repo.allocations[existing["allocation_id"]]["observed_state"] = state
    repo.profiles["second"] = {**repo.profiles["kata"], "id": "second"}
    del body["deployment_profile"]
    body["request_id"] = "automatic-second"
    response = await client.post("/admin/agent/servers", headers=ADMIN, json=body)
    assert response.status_code == 202, response.text
    created = repo.allocations[response.json()["operation"]["allocation_id"]]
    expected = ComputeCommands._stored_profile(repo.profiles["second"])
    assert created["deployment_profile"] == expected.model_dump(mode="json")
    assert len(repo.allocations) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("running", "chosen"),
    [
        ("c" * 40, "current"),
        ("d" * 40, "older"),
        (None, "older"),
        (RuntimeError("unreadable bundle"), "older"),
    ],
)
async def test_automatic_server_setup_prefers_a_free_setup_on_the_running_release(
    compute_api, monkeypatch, running, chosen
):
    client, repo, app = compute_api
    body, _ = await allocation(client)
    kata = repo.profiles["kata"]
    for profile_id, commit in (("older", "a" * 40), ("current", "c" * 40)):
        configuration = {**kata["configuration"], "deployment_sha": commit}
        repo.profiles[profile_id] = {**kata, "id": profile_id, "configuration": configuration}

    def release(directory):
        assert directory == Path("/release")
        if isinstance(running, Exception):
            raise running
        return None if running is None else SimpleNamespace(sha=running)

    monkeypatch.setattr(compute_resources, "load_control_plane_host_release", release)
    app.state.services.compute_commands.automatic_setup = SimpleNamespace(
        release_directory=Path("/release")
    )
    del body["deployment_profile"]
    body["request_id"] = "automatic-running-release"

    response = await client.post("/admin/agent/servers", headers=ADMIN, json=body)

    # The release read only orders the choice: one that fails still adds the server.
    assert response.status_code == 202, response.text
    created = repo.allocations[response.json()["operation"]["allocation_id"]]
    assert created["deployment_profile"]["id"] == chosen


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["terminated"])
async def test_automatic_server_setup_reuses_only_confirmed_released_profile(compute_api, state):
    client, repo, _ = compute_api
    body, existing = await allocation(client)
    repo.allocations[existing["allocation_id"]]["observed_state"] = state
    del body["deployment_profile"]
    body["request_id"] = "automatic-replacement"
    response = await client.post("/admin/agent/servers", headers=ADMIN, json=body)
    assert response.status_code == 202, response.text
    created = repo.allocations[response.json()["operation"]["allocation_id"]]
    assert created["deployment_profile"]["id"] == "kata"


@pytest.mark.asyncio
@pytest.mark.parametrize("configured", [True, False])
async def test_automatic_server_setup_refuses_without_available_capacity(compute_api, configured):
    client, repo, _app = compute_api
    body, _ = await allocation(client)
    if not configured:
        repo.profiles.clear()
    del body["deployment_profile"]
    body["request_id"] = "automatic-unavailable"
    response = await client.post("/admin/agent/servers", headers=ADMIN, json=body)
    assert response.status_code == (409 if configured else 422)
    assert response.json()["detail"]["code"] == "profile_unavailable"
    assert len(repo.allocations) == len(repo.operations) == 1


@pytest.mark.asyncio
async def test_automatic_server_setup_preserves_repository_race_refusal(compute_api, monkeypatch):
    client, repo, _ = compute_api

    async def occupied_after_selection(**kwargs):
        assert kwargs["allocation"]["deployment_profile"]["id"] == "kata"
        raise StorageConflict(ConflictCode.DEPLOYMENT_PROFILE_IN_USE)

    monkeypatch.setattr(repo, "create_allocation_operation", occupied_after_selection)
    response = await client.post(
        "/admin/agent/servers",
        headers=ADMIN,
        json={
            "name": "Racing addition",
            "request_id": "automatic-race",
            "provider_id": "cloudlab",
            "mode": "provision",
            "connection_id": await connection(client),
        },
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "deployment_profile_in_use"
    assert not repo.allocations
    assert not repo.operations


@pytest.mark.asyncio
async def test_rotation_checks_revision_and_marks_credential_unverified(compute_api):
    client, repo, _ = compute_api
    connection_id = await connection(client)
    response = await client.patch(
        f"/admin/agent/compute-connections/{connection_id}",
        headers=ADMIN,
        json={"expected_revision": 1, "secret": "rotated-canary"},
    )
    assert response.status_code == 200
    assert response.json()["connection"]["revision"] == 2
    assert response.json()["connection"]["status"] == "unverified"
    assert "rotated-canary" not in response.text
    conflict = await client.patch(
        f"/admin/agent/compute-connections/{connection_id}",
        headers=ADMIN,
        json={"expected_revision": 1, "secret": "stale-canary"},
    )
    assert conflict.status_code == 409
    assert repo.connections[connection_id]["revision"] == 2
    assert "stale-canary" not in conflict.text


@pytest.mark.asyncio
async def test_policy_is_revisioned_and_does_not_call_extend(compute_api):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    allocation_id = operation["allocation_id"]
    repo.allocations[allocation_id]["scope_complete"] = True
    policy = RenewalPolicy(enabled=True, reason="Finish evaluation").model_dump()
    response = await client.patch(
        f"/admin/agent/compute-allocations/{allocation_id}/policy",
        headers=ADMIN,
        json={"expected_revision": 1, "policy": policy},
    )
    assert response.status_code == 200
    assert response.json()["allocation"]["policy"]["enabled"] is True
    assert len(repo.operations) == 1
    conflict = await client.patch(
        f"/admin/agent/compute-allocations/{allocation_id}/policy",
        headers=ADMIN,
        json={"expected_revision": 1, "policy": policy},
    )
    assert conflict.status_code == 409


@pytest.mark.asyncio
async def test_impact_whitelists_scope_and_irreversible_release_disables_actions(compute_api):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    row = repo.allocations[operation["allocation_id"]]
    row["nodes"] = [
        {"id": "node-a", "name": "Machine A", "connection": {"credential_ref": "private-reference"}}
    ]
    row["hosts"] = [
        {"host": "host-a", "compute_node_id": "node-a", "credential_hash": "private-hash"}
    ]
    response = await client.get(
        f"/admin/agent/compute-allocations/{row['id']}/retirement-impact", headers=ADMIN
    )
    assert response.status_code == 200
    assert response.json()["retained_groups"] == 1
    assert response.json()["hosts"] == ["host-a"]
    assert response.json()["revision"] == row["revision"]
    assert response.json()["allowed_actions"] == ["retire"]
    assert "private-reference" not in response.text
    assert "private-hash" not in response.text
    repo.operations[operation["id"]].update(kind="retire", state="unknown")
    row["release_committed_at"] = datetime.now(UTC)
    observed = await client.get(f"/admin/agent/compute-operations/{operation['id']}", headers=ADMIN)
    assert observed.json()["operation"]["allowed_actions"] == ["retry"]
    cancel = await client.post(
        f"/admin/agent/compute-operations/{operation['id']}/cancel", headers=ADMIN, json={}
    )
    assert cancel.status_code == 409


@pytest.mark.asyncio
async def test_a_release_that_stopped_its_runners_shows_its_scan_and_cannot_be_cancelled(
    compute_api,
):
    """Cancelling would reopen a Host whose runner nothing starts again."""
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    repo.operations[operation["id"]].update(
        kind="retire",
        state="blocked",
        step="checking_retention",
        result={
            "runners_stopping": True,
            "inventory": [
                {
                    "node_id": "node-1",
                    "probes_removed": 2,
                    "complete": True,
                    "retained_containers": 0,
                    "unknown_containers": True,
                    "orphan_state": False,
                    "blocked_reasons": ["unmanaged_containers_present", "Not A Code"],
                    "address": "10.0.0.7",
                },
                "not a scan",
            ],
        },
    )

    observed = await client.get(f"/admin/agent/compute-operations/{operation['id']}", headers=ADMIN)

    view = observed.json()["operation"]
    assert view["allowed_actions"] == ["retry"]
    # Known fields of the right type, reason codes only: never anything else
    # a node's answer could carry.
    assert view["result"]["inventory"] == [
        {
            "node_id": "node-1",
            "probes_removed": 2,
            "complete": True,
            "retained_containers": 0,
            "orphan_state": False,
            "blocked_reasons": ["unmanaged_containers_present"],
        }
    ]
    assert "10.0.0.7" not in observed.text
    cancel = await client.post(
        f"/admin/agent/compute-operations/{operation['id']}/cancel", headers=ADMIN, json={}
    )
    assert cancel.status_code == 409
    assert repo.operations[operation["id"]]["state"] == "blocked"


@pytest.mark.asyncio
async def test_definite_pre_submit_autoscale_rejection_can_be_cancelled(compute_api):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    allocation_row = repo.allocations[operation["allocation_id"]]
    allocation_row["autoscaling_owned"] = True
    repo.operations[operation["id"]].update(
        state="blocked",
        step="pending",
        result={"external_pending": False},
    )

    observed = await client.get(f"/admin/agent/compute-operations/{operation['id']}", headers=ADMIN)

    assert observed.status_code == 200
    assert observed.json()["operation"]["allowed_actions"] == ["retry", "cancel"]
    cancelled = await client.post(
        f"/admin/agent/compute-operations/{operation['id']}/cancel",
        headers=ADMIN,
        json={},
    )
    assert cancelled.status_code == 202
    assert cancelled.json()["operation"]["state"] == "cancelled"


@pytest.mark.asyncio
async def test_terminal_autoscale_acquisition_cannot_be_retried(compute_api):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    allocation_row = repo.allocations[operation["allocation_id"]]
    allocation_row.update(
        autoscaling_owned=True,
        autoscaling_member_state="released",
        observed_state="terminated",
    )
    repo.operations[operation["id"]].update(
        state="failed",
        result={"external_pending": False},
    )

    observed = await client.get(f"/admin/agent/compute-operations/{operation['id']}", headers=ADMIN)

    assert observed.status_code == 200
    assert observed.json()["operation"]["allowed_actions"] == []
    retried = await client.post(
        f"/admin/agent/compute-operations/{operation['id']}/retry",
        headers=ADMIN,
        json={},
    )
    assert retried.status_code == 409


@pytest.mark.asyncio
async def test_released_allocation_extension_cannot_be_retried(compute_api):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    repo.allocations[operation["allocation_id"]]["release_committed_at"] = datetime.now(UTC)
    repo.operations[operation["id"]].update(kind="extend", state="blocked")

    observed = await client.get(f"/admin/agent/compute-operations/{operation['id']}", headers=ADMIN)

    assert observed.status_code == 200
    assert observed.json()["operation"]["allowed_actions"] == []
    retried = await client.post(
        f"/admin/agent/compute-operations/{operation['id']}/retry",
        headers=ADMIN,
        json={},
    )
    assert retried.status_code == 409


@pytest.mark.asyncio
async def test_released_unknown_acquisition_cannot_be_resolved(compute_api):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    repo.allocations[operation["allocation_id"]]["release_committed_at"] = datetime.now(UTC)
    repo.operations[operation["id"]].update(state="unknown", result={})

    observed = await client.get(f"/admin/agent/compute-operations/{operation['id']}", headers=ADMIN)
    assert observed.json()["operation"]["allowed_actions"] == []
    resolved = await client.post(
        f"/admin/agent/compute-operations/{operation['id']}/resolve",
        headers=ADMIN,
        json={"external_id": "already-released"},
    )
    assert resolved.status_code == 409


@pytest.mark.asyncio
async def test_unknown_acquisition_closes_as_never_created_and_is_audited(compute_api):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    repo.operations[operation["id"]].update(state="unknown", result={"external_pending": True})
    path = f"/admin/agent/compute-operations/{operation['id']}"

    observed = await client.get(path, headers=ADMIN)
    assert "confirm_absent" in observed.json()["operation"]["allowed_actions"]
    closed = await client.post(f"{path}/confirm-absent", headers=ADMIN, json={})

    assert closed.status_code == 202, closed.text
    assert closed.json()["operation"]["state"] == "cancelled"
    assert closed.json()["operation"]["allowed_actions"] == []
    assert repo.audit_rows[-1]["action"] == "agent.compute.operation.confirm_absent"
    again = await client.post(f"{path}/confirm-absent", headers=ADMIN, json={})
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "absence_not_confirmable"


@pytest.mark.asyncio
async def test_acquisition_that_named_its_resource_is_not_closed_as_never_created(compute_api):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    repo.operations[operation["id"]].update(
        state="unknown", result={"resource_ref": {"external_id": "experiment"}}
    )
    path = f"/admin/agent/compute-operations/{operation['id']}"

    observed = await client.get(path, headers=ADMIN)
    assert "confirm_absent" not in observed.json()["operation"]["allowed_actions"]
    refused = await client.post(f"{path}/confirm-absent", headers=ADMIN, json={})

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "absence_not_confirmable"
    assert repo.operations[operation["id"]]["state"] == "unknown"
    assert not any(row["action"].endswith("confirm_absent") for row in repo.audit_rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["retire"])
async def test_terminal_autoscale_lifecycle_advertises_neither_retry_nor_cancel(compute_api, kind):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    allocation_row = repo.allocations[operation["allocation_id"]]
    allocation_row.update(
        autoscaling_owned=True,
        autoscaling_member_state="released",
        observed_state="terminated",
        release_committed_at=datetime.now(UTC),
    )
    repo.operations[operation["id"]].update(
        kind=kind,
        state="blocked",
        result={"external_pending": False},
    )

    observed = await client.get(f"/admin/agent/compute-operations/{operation['id']}", headers=ADMIN)

    assert observed.status_code == 200
    assert observed.json()["operation"]["allowed_actions"] == []
    for action in ("retry", "cancel"):
        refused = await client.post(
            f"/admin/agent/compute-operations/{operation['id']}/{action}",
            headers=ADMIN,
            json={},
        )
        assert refused.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "result", "external_id"),
    [
        ("unknown", {"external_pending": False}, None),
        ("blocked", {"external_pending": False}, "experiment-a"),
    ],
    ids=["unknown", "allocation-identity"],
)
async def test_unsafe_autoscale_acquisition_does_not_advertise_cancel(
    compute_api, state, result, external_id
):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    allocation_row = repo.allocations[operation["allocation_id"]]
    allocation_row.update(autoscaling_owned=True, external_id=external_id)
    repo.operations[operation["id"]].update(
        state=state,
        step="pending",
        result=result,
    )

    observed = await client.get(f"/admin/agent/compute-operations/{operation['id']}", headers=ADMIN)

    assert observed.status_code == 200
    assert "cancel" not in observed.json()["operation"]["allowed_actions"]
    cancelled = await client.post(
        f"/admin/agent/compute-operations/{operation['id']}/cancel",
        headers=ADMIN,
        json={},
    )
    assert cancelled.status_code == 409
    assert repo.operations[operation["id"]]["state"] == state


@pytest.mark.asyncio
async def test_unresolved_external_result_returns_safe_conflict(compute_api, monkeypatch):
    """Storage fencing stays an actionable refusal when a prior provider call is unknown."""
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    repo.operations[operation["id"]].update(
        kind="retire", state="blocked", step="awaiting_reconciliation"
    )

    async def refuse_cancel(operation_id, *, acknowledged_reason=None, source_shows_files=False):
        assert operation_id == operation["id"]
        raise StorageConflict(ConflictCode.EXTERNAL_OPERATION_UNRESOLVED)

    monkeypatch.setattr(repo, "cancel_operation", refuse_cancel)
    response = await client.post(
        f"/admin/agent/compute-operations/{operation['id']}/cancel", headers=ADMIN, json={}
    )
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "external_operation_unresolved",
        "message": "The external operation is unresolved; reconcile its result before continuing.",
    }
    assert response.headers["cache-control"] == "no-store"
    assert repo.operations[operation["id"]]["state"] == "blocked"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "external_id", "provider_id", "expected", "stale"),
    [
        ("ready", "experiment-a", "cloudlab", 75, True),
        ("unknown", None, "cloudlab", None, True),
        ("terminated", "experiment-a", "cloudlab", None, False),
        ("ready", "experiment-a", "unconfigured", None, True),
    ],
)
async def test_inventory_reports_configured_period_only_for_observable_resources(
    compute_api, state, external_id, provider_id, expected, stale
):
    """A periodic interval is configuration, not a promised next execution timestamp."""
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    repo.allocations[operation["allocation_id"]].update(
        observed_state=state,
        external_id=external_id,
        provider_id=provider_id,
        observation_error="credentials_expired",
    )
    response = await client.get("/admin/agent/servers", headers=ADMIN)
    assert response.status_code == 200
    resource = response.json()["allocations"][0]
    assert resource["check_interval_seconds"] == expected
    assert "next_check_at" not in resource
    reasons = resource["blocked_reasons"]
    assert any(reason["code"] == "observation_stale" for reason in reasons) is stale


@pytest.mark.asyncio
async def test_inventory_keeps_stale_observation_warning_until_release_is_confirmed(compute_api):
    client, repo, _ = compute_api
    _, operation = await allocation(client)
    repo.allocations[operation["allocation_id"]].update(
        observed_state="unknown",
        observation_error="credentials_expired",
        release_committed_at=datetime.now(UTC),
    )

    response = await client.get("/admin/agent/servers", headers=ADMIN)

    assert response.status_code == 200
    reasons = response.json()["allocations"][0]["blocked_reasons"]
    assert [reason["code"] for reason in reasons] == ["observation_stale"]


def deployment_bundle() -> str:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for name in (
            "deploy/host/sandbox_host.sh",
            "deploy/host/setup_kata_runtime.sh",
            "deploy/host/docker-compose.sandbox.yml",
            "pyproject.toml",
        ):
            data = b"fixture"
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return base64.b64encode(output.getvalue()).decode()


@pytest.mark.asyncio
async def test_admin_profile_inputs_are_encrypted_and_never_returned(compute_api):
    client, repo, _ = compute_api
    response = await client.post(
        "/admin/agent/compute-deployment-profiles",
        headers=ADMIN,
        json={
            "id": "admin-kata",
            "label": "Admin Kata",
            "deployment_sha": "c" * 40,
            "deploy_root": "/opt/cloud-agent-admin",
            "environment": "AGENT_SANDBOX_IMAGE=image",
            "files": {
                ".compute-secrets/gateway.key": "private-key-canary",
                ".compute-secrets/gateway.known_hosts": "known-host-canary",
            },
            "source_bundle_base64": deployment_bundle(),
        },
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"profile": {"id": "admin-kata", "label": "Admin Kata"}}
    assert "private-key-canary" not in response.text
    stored = repo.profiles["admin-kata"]
    assert "private-key-canary" not in stored["secret_ciphertext"]
    assert "private-key-canary" not in str(stored["configuration"])

    catalog = await client.get("/admin/agent/compute-providers", headers=ADMIN)
    assert catalog.status_code == 200
    assert catalog.json()["deployment_profiles"] == [
        {"id": "kata", "label": "Kata"},
        {"id": "admin-kata", "label": "Admin Kata"},
    ]
    assert "private-key-canary" not in catalog.text
    assert "stored-profile:" not in catalog.text
    assert "environment_ref" not in catalog.text

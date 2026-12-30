"""Chameleon's saved defaults: an administrator reads and saves them, Add server's
form starts from them, and a new server or an auto-scaling policy takes them for
whatever it leaves out when it is saved."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from tests.servers.test_admin_compute import ADMIN, compute_api as compute_api

from cloud_agent.domain.chameleon import (
    CHAMELEON_SANDBOX_STORAGE_PATH,
    DEFAULT_CHAMELEON_NODE_TYPES,
)
from cloud_agent.providers.compute.compute_registry import (
    ComputeProviderRegistry,
    build_registry,
)

pytestmark = pytest.mark.asyncio

DEFAULTS = "/admin/agent/compute-defaults/chameleon"
POLICY = "/admin/agent/compute-autoscaling/cloudlab"
SITE = "https://chi.tacc.chameleoncloud.org:5000/v3"
SAVED = {
    "duration": 48,
    "node_types": ["compute_zen3", "compute_cascadelake_r"],
    "image": "CC-Ubuntu22.04",
    "network": "sharednet2",
}
EFFECTIVE = {
    **SAVED,
    "flavor": "baremetal",
    "public_network": "public",
    "ssh_username": "cc",
}


def _with_chameleon(app) -> None:
    """Add the real Chameleon entry, with its form fields, beside the fixture's."""
    commands = app.state.services.compute_commands
    chameleon = build_registry(resolver=AsyncMock(), transport=AsyncMock()).get("chameleon")
    commands.registry = ComputeProviderRegistry([*commands.registry.entries.values(), chameleon])


async def test_an_administrator_saves_chameleon_defaults_and_the_form_starts_from_them(
    compute_api,
):
    client, repo, app = compute_api
    _with_chameleon(app)

    initial = await client.get(DEFAULTS, headers=ADMIN)
    assert initial.status_code == 200
    assert initial.json()["defaults"] == {
        "duration": 24,
        "node_types": list(DEFAULT_CHAMELEON_NODE_TYPES),
        "image": "CC-Ubuntu24.04",
        "flavor": "baremetal",
        "network": "sharednet1",
        "public_network": "public",
        "ssh_username": "cc",
    }

    saved = await client.put(DEFAULTS, headers=ADMIN, json=SAVED)
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"revision": 1, "defaults": EFFECTIVE}
    assert repo.defaults["chameleon"] == EFFECTIVE
    assert repo.recorded == [("chameleon defaults", "admin-token", "127.0.0.1")]
    assert repo.audit_rows == []

    catalog = (await client.get("/admin/agent/compute-providers", headers=ADMIN)).json()
    (chameleon,) = [p for p in catalog["providers"] if p["id"] == "chameleon"]
    fields = {field["key"]: field for field in chameleon["fields"]}
    assert {key: fields[key]["default"] for key in SAVED} == SAVED
    # What the defaults do not cover keeps the form's own.
    assert fields["host_key_source"]["default"] == "registration"


async def test_defaults_reviewed_at_an_earlier_revision_are_refused_and_the_saved_ones_kept(
    compute_api,
):
    client, repo, app = compute_api
    _with_chameleon(app)
    first = await client.put(DEFAULTS, headers=ADMIN, json={**SAVED, "expected_revision": 0})
    assert first.status_code == 200, first.text
    assert first.json() == {"revision": 1, "defaults": EFFECTIVE}

    late = {**SAVED, "duration": 6, "expected_revision": 0}
    refused = await client.put(DEFAULTS, headers=ADMIN, json=late)

    assert (refused.status_code, refused.json()["detail"]["code"]) == (
        409,
        "revision_conflict",
    )
    assert repo.defaults["chameleon"] == EFFECTIVE


@pytest.mark.parametrize(
    "invalid",
    [
        {"duration": 169},
        {"node_types": ["compute_zen3", "compute_zen3"]},
        {"image": "x; rm -rf /"},
        {"ssh_username": "1root"},
        # Longer than an SSH connection's user may be: every lease would be
        # created and billed, then the node refused.
        {"ssh_username": "u" * 65},
        # Every server signs in with the one key in Settings, not Chameleon's own.
        {"ssh_connection_id": "node-key"},
    ],
)
async def test_invalid_chameleon_defaults_are_refused_and_the_saved_ones_kept(compute_api, invalid):
    client, repo, app = compute_api
    _with_chameleon(app)
    assert (await client.put(DEFAULTS, headers=ADMIN, json=SAVED)).status_code == 200

    refused = await client.put(DEFAULTS, headers=ADMIN, json={**SAVED, **invalid})

    assert refused.status_code == 422
    assert repo.defaults["chameleon"] == EFFECTIVE


async def test_a_new_chameleon_server_takes_saved_defaults_for_what_it_leaves_out(compute_api):
    client, repo, app = compute_api
    _with_chameleon(app)
    account = await client.post(
        "/admin/agent/compute-connections",
        headers=ADMIN,
        json={
            "name": "Chameleon",
            "provider_id": "chameleon",
            "secret": "secret-canary",
            "configuration": {"auth_url": SITE, "application_credential_id": "credential-id"},
        },
    )
    assert account.status_code == 201, account.text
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
    repo.key = "node-key"
    assert (await client.put(DEFAULTS, headers=ADMIN, json=SAVED)).status_code == 200

    response = await client.post(
        "/admin/agent/servers",
        headers=ADMIN,
        json={
            "name": "Bare metal",
            "request_id": "chameleon-defaults",
            "provider_id": "chameleon",
            "mode": "provision",
            "connection_id": account.json()["connection"]["id"],
            "configuration": {"duration": 6, "image": "CC-Ubuntu24.04"},
            "deployment_profile": "kata",
        },
    )

    assert response.status_code == 202, response.text
    allocation = next(iter(repo.allocations.values()))
    # The server signs in with the one key every server does.
    assert allocation["ssh_connection_id"] == "node-key"
    configuration = allocation["configuration"]
    assert configuration["duration"] == 6
    assert configuration["image"] == "CC-Ubuntu24.04"
    assert configuration["node_types"] == SAVED["node_types"]
    assert configuration["network"] == "sharednet2"
    assert configuration["ssh_username"] == "cc"
    assert configuration["host_key_source"] == "registration"
    assert "canary" not in response.text
    # No storage path was sent: the node prepares its own, which the form shows.
    profile = allocation["deployment_profile"]
    assert profile["sandbox_storage_path"] == CHAMELEON_SANDBOX_STORAGE_PATH
    catalog = (await client.get("/admin/agent/compute-providers", headers=ADMIN)).json()
    paths = {p["id"]: p["provision_storage_path"] for p in catalog["providers"]}
    assert paths["chameleon"] == CHAMELEON_SANDBOX_STORAGE_PATH
    assert paths["cloudlab"] is None


async def test_empty_node_types_are_saved_and_the_form_starts_from_any_node(compute_api):
    client, _repo, app = compute_api
    _with_chameleon(app)

    saved = await client.put(DEFAULTS, headers=ADMIN, json={**SAVED, "node_types": []})

    assert saved.status_code == 200, saved.text
    assert saved.json()["defaults"]["node_types"] == []
    assert (await client.get(DEFAULTS, headers=ADMIN)).json()["defaults"]["node_types"] == []
    catalog = (await client.get("/admin/agent/compute-providers", headers=ADMIN)).json()
    (chameleon,) = [p for p in catalog["providers"] if p["id"] == "chameleon"]
    # An empty list lets Chameleon pick any bare-metal node.
    assert {f["key"]: f for f in chameleon["fields"]}["node_types"]["default"] == []


def _verified_accounts(repo) -> None:
    """A checked Chameleon account and the one SSH key, as an auto-scaling policy needs."""
    for connection_id, provider_id, configuration in (
        (
            "chameleon-verified",
            "chameleon",
            {"auth_url": SITE, "application_credential_id": "credential-id"},
        ),
        ("ssh-verified", "existing_ssh", {}),
    ):
        repo.connections[connection_id] = {
            "id": connection_id,
            "name": connection_id,
            "provider_id": provider_id,
            "configuration": configuration,
            "secret_ciphertext": "private-canary",
            "masked_summary": "configured",
            "status": "verified",
            "revision": 1,
        }
    # The one key every server signs in with.
    repo.key = "ssh-verified"


async def test_an_autoscaling_policy_keeps_the_defaults_it_was_saved_with(compute_api):
    client, repo, app = compute_api
    _with_chameleon(app)
    _verified_accounts(repo)
    assert (await client.put(DEFAULTS, headers=ADMIN, json=SAVED)).status_code == 200

    response = await client.put(
        POLICY,
        headers=ADMIN,
        json={
            "expected_revision": 0,
            "policy": {
                "enabled": True,
                "min_hosts": 1,
                "max_hosts": 1,
                "provider_id": "chameleon",
                "connection_id": "chameleon-verified",
                "configuration": {"duration": 6, "host_key_source": "registration"},
                "deployment_profiles": ["kata"],
                "sandbox_storage_path": "/mnt/cloud-agent",
            },
        },
    )

    assert response.status_code == 200, response.text
    saved = response.json()["policy"]["configuration"]
    # What the policy leaves out takes the defaults in effect when it is saved.
    assert saved["duration"] == 6
    assert {key: saved[key] for key in ("node_types", "image", "network")} == {
        key: SAVED[key] for key in ("node_types", "image", "network")
    }

    changed = {**SAVED, "node_types": ["compute_icelake_r650"], "image": "CC-Ubuntu24.04"}
    assert (await client.put(DEFAULTS, headers=ADMIN, json=changed)).status_code == 200

    # Defaults changed later do not reach the saved policy, which its leases are built from
    # (``test_a_chameleon_pool_creates_chameleon_servers``).
    kept = (await client.get(POLICY, headers=ADMIN)).json()["policy"]
    assert kept["configuration"] == saved

"""Chameleon's saved defaults: an administrator reads and saves them, Add server's
form starts from them, and a new server takes them for whatever it leaves out."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from tests.servers.test_admin_compute import ADMIN, compute_api as compute_api

from cloud_agent.domain.chameleon import DEFAULT_CHAMELEON_NODE_TYPES
from cloud_agent.providers.compute.compute_config import ComputeConfiguration
from cloud_agent.providers.compute.compute_registry import (
    ComputeProviderRegistry,
    build_registry,
)

pytestmark = pytest.mark.asyncio

DEFAULTS = "/admin/agent/compute-defaults/chameleon"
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
    "ssh_public_key": "",
}


def _with_chameleon(app) -> None:
    """Add the real Chameleon entry, with its form fields, beside the fixture's."""
    commands = app.state.compute_commands
    chameleon = build_registry(
        ComputeConfiguration(), resolver=AsyncMock(), transport=AsyncMock()
    ).get("chameleon")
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
        "ssh_public_key": "",
    }

    saved = await client.put(DEFAULTS, headers=ADMIN, json=SAVED)
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"defaults": EFFECTIVE}
    assert repo.defaults["chameleon"] == EFFECTIVE
    assert repo.audit_rows[-1]["action"] == "agent.compute.chameleon_defaults.set"
    assert repo.audit_rows[-1]["details"] == {}

    catalog = (await client.get("/admin/agent/compute-providers", headers=ADMIN)).json()
    (chameleon,) = [p for p in catalog["providers"] if p["id"] == "chameleon"]
    fields = {field["key"]: field for field in chameleon["fields"]}
    assert {key: fields[key]["default"] for key in SAVED} == SAVED
    # What the defaults do not cover keeps the form's own.
    assert fields["host_key_source"]["default"] == "registration"


@pytest.mark.parametrize(
    "invalid",
    [
        {"duration": 169},
        {"node_types": ["compute_zen3", "compute_zen3"]},
        {"image": "x; rm -rf /"},
        {"ssh_username": "1root"},
        {"ssh_public_key": "ssh-ed25519 not-a-real-key"},
    ],
)
async def test_invalid_chameleon_defaults_are_refused_and_the_saved_ones_kept(compute_api, invalid):
    client, repo, app = compute_api
    _with_chameleon(app)
    assert (await client.put(DEFAULTS, headers=ADMIN, json=SAVED)).status_code == 200

    refused = await client.put(DEFAULTS, headers=ADMIN, json={**SAVED, **invalid})

    assert refused.status_code == 422
    assert "not-a-real-key" not in refused.text
    assert repo.defaults["chameleon"] == EFFECTIVE


async def test_a_new_chameleon_server_takes_saved_defaults_for_what_it_leaves_out(compute_api):
    client, repo, app = compute_api
    _with_chameleon(app)
    assert (await client.put(DEFAULTS, headers=ADMIN, json=SAVED)).status_code == 200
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

    response = await client.post(
        "/admin/agent/servers",
        headers=ADMIN,
        json={
            "name": "Bare metal",
            "request_id": "chameleon-defaults",
            "provider_id": "chameleon",
            "mode": "provision",
            "connection_id": account.json()["connection"]["id"],
            "ssh_connection_id": "node-key",
            "configuration": {"duration": 6, "image": "CC-Ubuntu24.04"},
            "deployment_profile": "kata",
        },
    )

    assert response.status_code == 202, response.text
    configuration = next(iter(repo.allocations.values()))["configuration"]
    assert configuration["duration"] == 6
    assert configuration["image"] == "CC-Ubuntu24.04"
    assert configuration["node_types"] == SAVED["node_types"]
    assert configuration["network"] == "sharednet2"
    assert configuration["ssh_username"] == "cc"
    assert configuration["host_key_source"] == "registration"
    assert "canary" not in response.text

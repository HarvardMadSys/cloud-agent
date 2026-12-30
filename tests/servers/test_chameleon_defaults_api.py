"""Chameleon's saved defaults: Add server's form starts from them, and a new server takes them for
whatever it leaves out."""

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

SITE = "https://chi.tacc.chameleoncloud.org:5000/v3"
SAVED = {
    "duration": 48,
    "node_types": ["compute_zen3", "compute_cascadelake_r"],
    "image": "CC-Ubuntu22.04",
    "network": "sharednet2",
}


def _with_chameleon(app) -> None:
    """Add the real Chameleon entry, with its form fields, beside the fixture's."""
    commands = app.state.services.compute_commands
    chameleon = build_registry(resolver=AsyncMock(), transport=AsyncMock()).get("chameleon")
    commands.registry = ComputeProviderRegistry([*commands.registry.entries.values(), chameleon])


async def _form(client) -> dict[str, dict]:
    catalog = (await client.get("/admin/agent/compute-providers", headers=ADMIN)).json()
    (chameleon,) = [p for p in catalog["providers"] if p["id"] == "chameleon"]
    return {field["key"]: field for field in chameleon["fields"]}


async def test_the_form_starts_from_the_saved_defaults(compute_api):
    client, repo, app = compute_api
    _with_chameleon(app)
    assert (await _form(client))["node_types"]["default"] == list(DEFAULT_CHAMELEON_NODE_TYPES)

    repo.defaults["chameleon"] = SAVED

    fields = await _form(client)
    assert {key: fields[key]["default"] for key in SAVED} == SAVED
    # What the defaults do not cover keeps the form's own.
    assert fields["host_key_source"]["default"] == "registration"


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
    repo.defaults["chameleon"] = SAVED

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


async def test_the_form_starts_from_any_node_after_empty_node_types_were_saved(compute_api):
    client, repo, app = compute_api
    _with_chameleon(app)
    repo.defaults["chameleon"] = {**SAVED, "node_types": []}

    # An empty list lets Chameleon pick any bare-metal node.
    assert (await _form(client))["node_types"]["default"] == []

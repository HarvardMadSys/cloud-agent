"""SSH keys in Accounts & SSH keys: one the control plane makes shows only its
public half and keeps its private half encrypted like a pasted key's, every key
shows the public half it derives, and Check verifies a key without host keys,
which nodes that register their own never use."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock

import asyncpg
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa, x25519
from tests.servers.test_admin_compute import ADMIN, compute_api as compute_api

from cloud_agent.providers.compute.compute_config import ComputeConfiguration
from cloud_agent.providers.compute.compute_registry import (
    ComputeProviderRegistry,
    build_registry,
)

pytestmark = pytest.mark.asyncio

KEYS = "/admin/agent/compute-connections"


def _with_ssh_keys(app) -> None:
    """Add the real SSH key entry beside the fixture's CloudLab one."""
    commands = app.state.compute_commands
    ssh = build_registry(ComputeConfiguration(), resolver=AsyncMock(), transport=AsyncMock()).get(
        "existing_ssh"
    )
    commands.registry = ComputeProviderRegistry([*commands.registry.entries.values(), ssh])


def _public_half(private_key) -> str:
    return (
        private_key.public_key()
        .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
        .decode()
    )


async def test_a_made_key_shows_only_its_public_half_and_checks_without_host_keys(compute_api):
    client, repo, app = compute_api
    _with_ssh_keys(app)

    response = await client.post(f"{KEYS}/ssh-key", headers=ADMIN, json={"name": "Chameleon nodes"})

    assert response.status_code == 201, response.text
    assert "PRIVATE KEY" not in response.text
    made = response.json()["connection"]
    assert (made["name"], made["provider_id"], made["status"]) == (
        "Chameleon nodes",
        "existing_ssh",
        "unverified",
    )
    public_key = made["configuration"]["public_key"]
    assert public_key.startswith("ssh-ed25519 ")
    assert made["configuration"]["known_hosts"] == ""
    stored = repo.connections[made["id"]]
    private = app.state.compute_commands.secrets.decrypt(
        made["id"], "existing_ssh", stored["secret_ciphertext"]
    )
    loaded = serialization.load_ssh_private_key(private.encode(), password=None)
    assert _public_half(loaded) == public_key
    assert repo.audit_rows[-1]["action"] == "agent.compute.connection.create"
    assert repo.audit_rows[-1]["details"] == {"connection_id": made["id"]}
    assert "Chameleon nodes" not in str(repo.audit_rows)

    checked = await client.post(f"{KEYS}/{made['id']}/validate", headers=ADMIN)

    assert checked.status_code == 200, checked.text
    assert checked.json()["connection"]["status"] == "verified"
    listed = (await client.get(KEYS, headers=ADMIN)).json()["connections"]
    assert [row["configuration"]["public_key"] for row in listed] == [public_key]


async def test_each_key_names_when_it_was_added_and_who_added_it(compute_api):
    """The key's row does not keep who added it; its ``connection.create`` audit row does."""
    client, repo, app = compute_api
    _with_ssh_keys(app)
    admin_token = {
        "actor_id": "admin-token",
        "actor_type": "break_glass",
        "actor_account_id": None,
        "actor_label": None,
        "actor_deleted": False,
        "actor_erased": False,
    }

    made = (await client.post(f"{KEYS}/ssh-key", headers=ADMIN, json={"name": "Nodes"})).json()[
        "connection"
    ]
    checked = (await client.post(f"{KEYS}/{made['id']}/validate", headers=ADMIN)).json()[
        "connection"
    ]
    listed = (await client.get(KEYS, headers=ADMIN)).json()["connections"]

    assert made["added_by"] == checked["added_by"] == admin_token
    assert [(row["id"], row["added_by"]) for row in listed] == [(made["id"], admin_token)]
    assert made["created_at"] and listed[0]["created_at"] == made["created_at"]

    # A key whose audit row was never written is named by no one.
    repo.audit_rows.clear()
    listed = (await client.get(KEYS, headers=ADMIN)).json()["connections"]
    assert [row["added_by"] for row in listed] == [None]


async def test_a_failed_read_of_who_added_a_key_leaves_the_saved_key_saved(compute_api, caplog):
    """Who added a key is read after the key is saved, so a failed read names no one.

    An error would report a saved key as not saved, and Generate retried would
    save a second key with the same name.
    """
    client, repo, app = compute_api
    _with_ssh_keys(app)
    repo.first_actions = AsyncMock(
        side_effect=asyncpg.ConnectionDoesNotExistError("connection was closed")
    )

    with caplog.at_level(logging.WARNING, logger="cloud_agent.api.admin_compute"):
        made = await client.post(f"{KEYS}/ssh-key", headers=ADMIN, json={"name": "Nodes"})
        listed = await client.get(KEYS, headers=ADMIN)

    assert made.status_code == 201, made.text
    key = made.json()["connection"]
    assert (key["name"], key["added_by"]) == ("Nodes", None)
    assert key["created_at"]
    assert listed.status_code == 200, listed.text
    assert [(row["id"], row["added_by"]) for row in listed.json()["connections"]] == [
        (key["id"], None)
    ]
    assert list(repo.connections) == [key["id"]]
    assert repo.first_actions.await_count == 2
    # The compute routes' own warnings: the recovery token's use is logged too.
    assert [
        record.getMessage()
        for record in caplog.records
        if record.name == "cloud_agent.api.admin_compute"
    ] == ["compute_connection_added_by_read_failed"] * 2


async def test_each_made_key_is_new(compute_api):
    client, _repo, app = compute_api
    _with_ssh_keys(app)

    made = [
        (await client.post(f"{KEYS}/ssh-key", headers=ADMIN, json={"name": name})).json()
        for name in ("First", "Second")
    ]

    assert made[0]["connection"]["id"] != made[1]["connection"]["id"]
    assert (
        made[0]["connection"]["configuration"]["public_key"]
        != made[1]["connection"]["configuration"]["public_key"]
    )


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "x" * 121}, {"name": "A", "extra": 1}])
async def test_a_made_key_needs_a_name_and_nothing_else(compute_api, body):
    client, repo, app = compute_api
    _with_ssh_keys(app)

    response = await client.post(f"{KEYS}/ssh-key", headers=ADMIN, json=body)

    assert response.status_code == 422
    assert repo.connections == {}
    assert repo.audit_rows == []


@pytest.mark.parametrize("kind", ["openssh-ed25519", "pem-rsa"])
async def test_a_pasted_key_shows_the_public_half_it_derives_not_one_sent_in(compute_api, kind):
    client, _repo, app = compute_api
    _with_ssh_keys(app)
    if kind == "openssh-ed25519":
        key = ed25519.Ed25519PrivateKey.generate()
        encoding = serialization.PrivateFormat.OpenSSH
    else:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        encoding = serialization.PrivateFormat.TraditionalOpenSSL
    private = key.private_bytes(
        serialization.Encoding.PEM, encoding, serialization.NoEncryption()
    ).decode()

    response = await client.post(
        KEYS,
        headers=ADMIN,
        json={
            "name": "Pasted",
            "provider_id": "existing_ssh",
            "secret": private,
            "configuration": {"public_key": "ssh-ed25519 AAAAsentin"},
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["connection"]["configuration"] == {
        "known_hosts": "",
        "public_key": _public_half(key),
    }


async def test_an_edit_keeps_the_derived_public_half_and_check_fills_in_a_missing_one(
    compute_api,
):
    client, repo, app = compute_api
    _with_ssh_keys(app)
    key = ed25519.Ed25519PrivateKey.generate()
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    ).decode()
    saved = (
        await client.post(
            KEYS,
            headers=ADMIN,
            json={"name": "Pasted", "provider_id": "existing_ssh", "secret": private},
        )
    ).json()["connection"]

    # An edit that keeps the private key cannot plant another public half.
    edited = await client.patch(
        f"{KEYS}/{saved['id']}",
        headers=ADMIN,
        json={
            "expected_revision": saved["revision"],
            "configuration": {"known_hosts": "", "public_key": "ssh-ed25519 AAAAsentin"},
        },
    )

    assert edited.status_code == 200, edited.text
    assert edited.json()["connection"]["configuration"]["public_key"] == _public_half(key)

    # A key saved before keys kept their public half gains it on Check.
    del repo.connections[saved["id"]]["configuration"]["public_key"]
    checked = await client.post(f"{KEYS}/{saved['id']}/validate", headers=ADMIN)

    assert checked.status_code == 200, checked.text
    assert checked.json()["connection"]["configuration"]["public_key"] == _public_half(key)
    assert repo.connections[saved["id"]]["configuration"]["public_key"] == _public_half(key)


async def test_a_pasted_private_key_ssh_cannot_use_is_refused(compute_api):
    client, repo, app = compute_api
    _with_ssh_keys(app)
    # It loads as a private key, but has no OpenSSH public form.
    private = (
        x25519.X25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )

    response = await client.post(
        KEYS,
        headers=ADMIN,
        json={"name": "Not SSH", "provider_id": "existing_ssh", "secret": private},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "invalid_ssh_key"
    assert repo.connections == {}


def _host_key_lines() -> tuple[str, str]:
    """A host-key line OpenSSH reads, and the same key pasted with a stray character."""
    key_type, blob = _public_half(ed25519.Ed25519PrivateKey.generate()).split()
    return f"203.0.113.7 {key_type} {blob}", f"203.0.113.8 {key_type} {blob[:12]}.{blob[12:]}"


async def _save_key(client, known_hosts: str) -> dict:
    private = (
        ed25519.Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.NoEncryption(),
        )
        .decode()
    )
    return await client.post(
        KEYS,
        headers=ADMIN,
        json={
            "name": "Lab machines",
            "provider_id": "existing_ssh",
            "secret": private,
            "configuration": {"known_hosts": known_hosts},
        },
    )


async def test_a_host_key_line_openssh_would_skip_is_refused_by_its_number(compute_api):
    client, repo, app = compute_api
    _with_ssh_keys(app)
    good, pasted = _host_key_lines()

    refused = await _save_key(client, f"{good}\n{pasted}\n")

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "invalid_host_keys"
    assert "can't read line 2 of the verified SSH host keys" in refused.json()["detail"]["message"]
    assert repo.connections == {}

    # An edit is refused the same way and changes nothing.
    saved = (await _save_key(client, good)).json()["connection"]
    edited = await client.patch(
        f"{KEYS}/{saved['id']}",
        headers=ADMIN,
        json={
            "expected_revision": saved["revision"],
            "configuration": {"known_hosts": f"{good}\n{pasted}"},
        },
    )

    assert edited.status_code == 422, edited.text
    assert repo.connections[saved["id"]]["configuration"]["known_hosts"] == good


async def test_a_key_saved_with_a_line_openssh_skips_still_checks_and_renames(compute_api):
    client, repo, app = compute_api
    _with_ssh_keys(app)
    good, pasted = _host_key_lines()
    saved = (await _save_key(client, good)).json()["connection"]
    # Saved before saving refused such lines: a pasted line beside a readable one.
    known = f"{good}\n{pasted}"
    repo.connections[saved["id"]]["configuration"]["known_hosts"] = known

    checked = await client.post(f"{KEYS}/{saved['id']}/validate", headers=ADMIN)

    assert checked.status_code == 200, checked.text
    assert checked.json()["connection"]["unreadable_host_keys"] == 1

    renamed = await client.patch(
        f"{KEYS}/{saved['id']}",
        headers=ADMIN,
        json={"expected_revision": checked.json()["connection"]["revision"], "name": "Old lab"},
    )

    assert renamed.status_code == 200, renamed.text
    assert repo.connections[saved["id"]]["configuration"]["known_hosts"] == known

    # A changed list is held to the rule, the line saved earlier included.
    edited = await client.patch(
        f"{KEYS}/{saved['id']}",
        headers=ADMIN,
        json={
            "expected_revision": renamed.json()["connection"]["revision"],
            "configuration": {"known_hosts": f"{known}\n# reviewed"},
        },
    )

    assert edited.status_code == 422, edited.text
    assert "can't read line 2 of the verified SSH host keys" in edited.json()["detail"]["message"]

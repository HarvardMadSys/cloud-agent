"""A new CloudLab experiment accepts its server's SSH key, as a Chameleon node does.

Chameleon always installed the public half of the SSH key a server signs in
with. CloudLab installed only the key pasted in CloudLab defaults, so a server
whose SSH key was not pasted there, or added to the CloudLab account by hand,
came up refusing the key it was set up with. CloudLab takes one extra key per
experiment: the server's own goes there unless CloudLab defaults name another.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from tests.unit.test_compute_providers import (
    EXPERIMENT,
    REGISTERING,
    SSH_PRIVATE_KEY,
    TOKEN,
    _profile_list,
    intent,
    openssh_user_key,
    provider,
)

from cloud_agent.domain.compute import ComputeRefusal
from cloud_agent.ports.external.compute_provider import (
    AcquireRequest,
    NodeRegistration,
    ProviderError,
)
from cloud_agent.providers.compute.compute_config import ComputeConfiguration
from cloud_agent.providers.compute.compute_registry import build_registry

CONFIG = {
    "credential_ref": "account-1",
    "project": "research",
    "profile_name": "one-node",
    "profile_project": "PortalProfiles",
    "ssh_username": "researcher",
    "ssh_credential_ref": "ssh-1",
    "ssh_known_hosts_ref": "ssh-1:known_hosts",
}
PUBLIC_HALF = (
    serialization.load_ssh_private_key(SSH_PRIVATE_KEY.encode(), None)
    .public_key()
    .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
    .decode()
)


def _cloudlab():
    """A CloudLab adapter, and the experiment requests it sends."""
    sent: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/profiles/"):
            return _profile_list()
        sent.append(request)
        return httpx.Response(201, json={"id": EXPERIMENT})

    return provider(respond), sent


@pytest.mark.asyncio
async def test_a_new_experiment_gets_the_server_ssh_keys_public_half():
    adapter, sent = _cloudlab()

    receipt = await adapter.acquire(AcquireRequest(mode="provision", config=CONFIG), intent())

    body = sent[0].content.decode()
    assert json.loads(body)["sshpubkey"] == PUBLIC_HALF
    assert SSH_PRIVATE_KEY.splitlines()[1] not in body and TOKEN not in body
    # Derived again for each experiment, never saved with the server.
    assert PUBLIC_HALF not in json.dumps(receipt.resource.config)


@pytest.mark.asyncio
async def test_each_capacity_fallback_request_carries_it():
    payloads = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return _profile_list()
        payloads.append(json.loads(request.content))
        if len(payloads) == 1:
            return httpx.Response(429, json={"error": "Insufficient physical nodes"})
        return httpx.Response(201, json={"id": EXPERIMENT})

    request = AcquireRequest(
        mode="provision",
        config={**REGISTERING, "bindings": {}, "node_types": ["r6615", "c6620"]},
        registration=NodeRegistration(url="https://example.org/register", token="r" * 43),
    )
    await provider(respond).acquire(request, intent())

    assert [payload["bindings"]["phystype"] for payload in payloads] == ["r6615", "c6620"]
    assert [payload["sshpubkey"] for payload in payloads] == [PUBLIC_HALF, PUBLIC_HALF]


@pytest.mark.asyncio
async def test_an_experiment_without_an_ssh_key_gets_no_key():
    adapter, sent = _cloudlab()
    bare = {name: value for name, value in CONFIG.items() if not name.startswith("ssh_")}

    await adapter.acquire(AcquireRequest(mode="provision", config=bare), intent())

    assert "sshpubkey" not in json.loads(sent[0].content)
    # Only the account's token is read: there is no SSH key to read.
    assert {call.args for call in adapter._resolver.resolve.await_args_list} == {("account-1",)}


@pytest.mark.asyncio
async def test_a_key_set_in_cloudlab_defaults_goes_in_its_place():
    extra = openssh_user_key()
    adapter, sent = _cloudlab()

    await adapter.acquire(
        AcquireRequest(mode="provision", config={**CONFIG, "ssh_public_key": extra}), intent()
    )

    assert json.loads(sent[0].content)["sshpubkey"] == extra
    assert ("ssh-1",) not in [call.args for call in adapter._resolver.resolve.await_args_list]


@pytest.mark.asyncio
async def test_a_server_key_that_cannot_be_read_creates_no_experiment():
    adapter, sent = _cloudlab()
    adapter._resolver.resolve.side_effect = lambda ref: TOKEN

    with pytest.raises(ProviderError) as refused:
        await adapter.acquire(AcquireRequest(mode="provision", config=CONFIG), intent())

    assert refused.value.code == "credential_invalid"
    assert str(refused.value) == "The server's SSH key cannot be read"
    assert sent == []


def test_a_key_that_needs_a_passphrase_is_never_saved():
    """So every saved SSH key loads when a new experiment is created."""
    encrypted = (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(b"passphrase"),
        )
        .decode()
    )
    registry = build_registry(ComputeConfiguration(), resolver=AsyncMock(), transport=AsyncMock())

    with pytest.raises(ComputeRefusal) as refused:
        registry.get("existing_ssh").validate_secret({}, encrypted)

    assert refused.value.code == "invalid_ssh_key"

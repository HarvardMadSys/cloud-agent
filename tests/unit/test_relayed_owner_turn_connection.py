"""A turn on an owner's connection to the sign-in provider, while the deployment holds a secret.

The provider must be sent a secret no sandbox may hold, so the turn is relayed
like one on a provided connection: no key in the claim, a placeholder in the
residency. The connection stays the owner's own in every other way.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from tests.support.owners import CONNECTION_ID, TEST_PROVIDER_KEY, connection_row

from cloud_agent.application import model_sign_in_secret as secret
from cloud_agent.application.model_connections import (
    access_for_job,
    claim_model_connection,
    residency_credential,
)
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.model_sign_in import KEY_BASE_URL, KEY_SECRET
from cloud_agent.tokens import ENV_SIGNING_SECRET, parse_residency_model_token
from cloud_agent_shared.model_connections import (
    HOST_MODEL_CONNECTION_CAPABILITIES,
    MODEL_RELAY_CAPABILITY,
    MODEL_RELAY_OWNER_CAPABILITY,
)

pytestmark = pytest.mark.asyncio

_SECRET = "s3cret-" + "a" * 32
_RELAY_HOST = [
    *HOST_MODEL_CONNECTION_CAPABILITIES,
    MODEL_RELAY_CAPABILITY,
    MODEL_RELAY_OWNER_CAPABILITY,
]


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setenv(ENV_SIGNING_SECRET, "relayed-owner-turn-test-secret")
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "relayed-owner-turn-credential-key")


@pytest.fixture
def provider_secret(monkeypatch):
    """The deployment holds a secret for the provider every row here points at."""
    values = {KEY_BASE_URL: "https://provider.example/v1", KEY_SECRET: _SECRET}
    monkeypatch.setattr(secret, "text_setting", lambda key: values.get(key, ""))


class _Connections:
    """The owner-connection store, with one connection of ``owner``'s."""

    def __init__(self, **changes: Any) -> None:
        self.row = {**connection_row("owner", models=("model-1",)), **changes}
        self.bound: list[dict[str, Any]] = []
        self.bind_answer = True

    async def get_model_connection(self, *, user_id, connection_id):
        return self.row if (user_id, connection_id) == ("owner", CONNECTION_ID) else None

    async def operator_connection(self, **_kwargs):
        raise AssertionError("an owner's connection is never read as a provided one")

    async def bind_operator_residency(self, **_binding):
        raise AssertionError("an owner's connection is never bound as a provided one")

    async def bind_residency(self, **binding):
        self.bound.append(binding)
        return self.bind_answer


def _job(**changes: Any) -> dict[str, Any]:
    return {
        "id": "ajob_1",
        "attempt_id": 7,
        "lease_generation": 1,
        "user_id": "owner",
        "thread_id": "athr_1",
        "runtime": "opencode",
        "model": "model-1",
        "reasoning_effort": None,
        "model_connection_id": CONNECTION_ID,
        **changes,
    }


def _claim_store(connections) -> SimpleNamespace:
    return SimpleNamespace(
        model_connections=connections,
        attempt_commands=SimpleNamespace(
            release_claim=AsyncMock(return_value=True), transition=AsyncMock(return_value=True)
        ),
    )


def _residency_store(connections) -> SimpleNamespace:
    return SimpleNamespace(
        model_connections=connections,
        residency=SimpleNamespace(release_residency=AsyncMock(return_value=True)),
        attempt_commands=SimpleNamespace(transition=AsyncMock(return_value=True)),
    )


_FENCE = {"job_id": "ajob_1", "attempt_id": 7, "lease_generation": 1}


# -- the claim -----------------------------------------------------------------------


async def test_the_claim_is_relayed_and_holds_no_key(provider_secret) -> None:
    access = await access_for_job(_Connections(), _job())
    assert access is not None and access.relayed
    assert access.api_key == ""
    assert access.source == f"{CONNECTION_ID}@1"
    sent = access.model_dump_json()
    assert TEST_PROVIDER_KEY not in sent and _SECRET not in sent
    assert access.launch_fields()["inference_relayed"] == "1"


async def test_without_a_secret_the_claim_is_what_it_was() -> None:
    access = await access_for_job(_Connections(), _job())
    assert access is not None and not access.relayed
    assert access.api_key == TEST_PROVIDER_KEY
    assert "inference_relayed" not in access.launch_fields()


async def test_a_connection_to_any_other_provider_is_untouched(provider_secret) -> None:
    connections = _Connections(base_url="https://other.example/v1")
    access = await access_for_job(connections, _job())
    assert access is not None and not access.relayed
    assert access.api_key == TEST_PROVIDER_KEY


async def test_a_host_that_relays_owner_connections_is_handed_the_turn(provider_secret) -> None:
    store = _claim_store(_Connections())
    access = await claim_model_connection(store, _job(), _RELAY_HOST)
    assert access.relayed and access.api_key == ""
    store.attempt_commands.release_claim.assert_not_awaited()


@pytest.mark.parametrize(
    "capabilities",
    [
        list(HOST_MODEL_CONNECTION_CAPABILITIES),
        # A host of the release before reaches the relay but refuses this launch.
        [*HOST_MODEL_CONNECTION_CAPABILITIES, MODEL_RELAY_CAPABILITY],
        [*HOST_MODEL_CONNECTION_CAPABILITIES, MODEL_RELAY_OWNER_CAPABILITY],
    ],
)
async def test_any_other_host_gets_the_claim_back(provider_secret, capabilities) -> None:
    store = _claim_store(_Connections())
    with pytest.raises(Unavailable):
        await claim_model_connection(store, _job(), capabilities)
    store.attempt_commands.release_claim.assert_awaited_once()
    store.attempt_commands.transition.assert_not_awaited()


async def test_without_a_secret_any_connection_capable_host_runs_it() -> None:
    store = _claim_store(_Connections())
    access = await claim_model_connection(store, _job(), list(HOST_MODEL_CONNECTION_CAPABILITIES))
    assert not access.relayed
    store.attempt_commands.release_claim.assert_not_awaited()


# -- the residency -------------------------------------------------------------------


async def test_a_residency_is_handed_a_placeholder_and_no_key_is_kept(provider_secret) -> None:
    connections = _Connections(credential_revision=6)
    connections.row["model_checks"]["model-1"]["revision"] = 1
    store = _residency_store(connections)
    credential, revision, plan = await residency_credential(
        store, job=_job(), row={**_job(), "generation": 9}, host="runner-a", fence=_FENCE
    )
    assert TEST_PROVIDER_KEY not in str(credential)
    assert parse_residency_model_token(str(credential)) == {
        "thread_id": "athr_1",
        "residency_generation": 9,
    }
    assert (revision, plan) == (6, "chat_completions>chat_completions")
    # Bound as the owner's own, so a change to it finds and closes the process.
    # No scan copy: the group was handed a placeholder, not the key.
    assert connections.bound == [
        {
            "user_id": "owner",
            "connection_id": CONNECTION_ID,
            "revision": 6,
            "thread_id": "athr_1",
            "generation": 9,
            "scan_key_ciphertext": None,
        }
    ]


async def test_without_a_secret_the_residency_holds_the_key_and_its_scan_copy() -> None:
    connections = _Connections()
    store = _residency_store(connections)
    credential, _revision, _plan = await residency_credential(
        store, job=_job(), row={**_job(), "generation": 9}, host="runner-a", fence=_FENCE
    )
    assert credential == TEST_PROVIDER_KEY
    [binding] = connections.bound
    assert binding["scan_key_ciphertext"]


async def test_a_connection_changed_while_the_turn_started_releases_the_residency(
    provider_secret,
) -> None:
    connections = _Connections()
    connections.bind_answer = False
    store = _residency_store(connections)
    with pytest.raises(Refused) as refused:
        await residency_credential(
            store, job=_job(), row={**_job(), "generation": 9}, host="runner-a", fence=_FENCE
        )
    assert refused.value.details == {"reason": "changed"}
    store.residency.release_residency.assert_awaited_once()


async def test_somebody_elses_connection_is_still_not_theirs_to_relay(provider_secret) -> None:
    store = _claim_store(_Connections())
    with pytest.raises(Refused) as refused:
        await claim_model_connection(store, _job(user_id="somebody-else"), _RELAY_HOST)
    assert refused.value.details == {"reason": "not_found"}

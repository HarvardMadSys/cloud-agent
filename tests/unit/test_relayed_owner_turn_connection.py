"""A turn on an owner's connection to the sign-in provider, while the deployment holds a secret."""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from tests.support.owners import CONNECTION_ID, TEST_PROVIDER_KEY, connection_row
from tests.support.storage import partial_storage

from cloud_agent.application.models import model_sign_in_secret as secret
from cloud_agent.application.models.model_connections import (
    access_for_job,
    claim_model_connection,
    residency_credential,
)
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.model_connections import CONTEXT_LENGTH
from cloud_agent.domain.model_sign_in import KEY_BASE_URL, KEY_SECRET
from cloud_agent.tokens import ENV_SIGNING_SECRET, parse_residency_model_token
from cloud_agent_shared.model_connections import MODEL_CONTEXT_CAPABILITY, MODEL_RELAY_CAPABILITY

pytestmark = pytest.mark.asyncio

_SECRET = "s3cret-" + "a" * 32
_RELAY_HOST = [MODEL_RELAY_CAPABILITY]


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
    access = await access_for_job(partial_storage(model_connections=_Connections()), _job())
    assert access is not None and access.relayed
    assert access.api_key == ""
    assert access.source == f"{CONNECTION_ID}@1"
    sent = access.model_dump_json()
    assert TEST_PROVIDER_KEY not in sent and _SECRET not in sent
    assert access.launch_fields()["inference_relayed"] == "1"


async def test_without_a_secret_the_claim_is_what_it_was() -> None:
    access = await access_for_job(partial_storage(model_connections=_Connections()), _job())
    assert access is not None and not access.relayed
    assert access.api_key == TEST_PROVIDER_KEY
    assert "inference_relayed" not in access.launch_fields()


async def test_a_connection_to_any_other_provider_is_untouched(provider_secret) -> None:
    connections = _Connections(base_url="https://other.example/v1")
    access = await access_for_job(partial_storage(model_connections=connections), _job())
    assert access is not None and not access.relayed
    assert access.api_key == TEST_PROVIDER_KEY


async def test_a_host_that_relays_owner_connections_is_handed_the_turn(provider_secret) -> None:
    store = _claim_store(_Connections())
    access = await claim_model_connection(store, _job(), _RELAY_HOST)
    assert access.relayed and access.api_key == ""
    store.attempt_commands.release_claim.assert_not_awaited()


async def test_without_a_secret_any_host_runs_it() -> None:
    store = _claim_store(_Connections())
    access = await claim_model_connection(store, _job(), [])
    assert not access.relayed
    store.attempt_commands.release_claim.assert_not_awaited()


async def test_the_claims_context_size_is_the_one_on_the_connection_it_runs_on() -> None:
    """A second read could answer for a connection changed since the first."""

    class Changing(_Connections):
        reads = 0

        async def get_model_connection(self, *, user_id, connection_id):
            row = await super().get_model_connection(user_id=user_id, connection_id=connection_id)
            self.reads += 1
            row = copy.deepcopy(row)
            row["model_checks"]["model-1"][CONTEXT_LENGTH] = 100_000 * self.reads
            return row

    connections = Changing()
    access = await claim_model_connection(
        _claim_store(connections), _job(), [MODEL_CONTEXT_CAPABILITY]
    )
    assert access.context_length == 100_000
    assert connections.reads == 1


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
    assert connections.bound == [
        {
            "user_id": "owner",
            "connection_id": CONNECTION_ID,
            "revision": 6,
            "thread_id": "athr_1",
            "generation": 9,
        }
    ]


async def test_without_a_secret_the_residency_holds_the_key() -> None:
    connections = _Connections()
    store = _residency_store(connections)
    credential, _revision, _plan = await residency_credential(
        store, job=_job(), row={**_job(), "generation": 9}, host="runner-a", fence=_FENCE
    )
    assert credential == TEST_PROVIDER_KEY


async def test_somebody_elses_connection_is_still_not_theirs_to_relay(provider_secret) -> None:
    store = _claim_store(_Connections())
    with pytest.raises(Refused) as refused:
        await claim_model_connection(store, _job(user_id="somebody-else"), _RELAY_HOST)
    assert refused.value.details == {"reason": "not_found"}

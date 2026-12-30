"""A turn on a connection the deployment provides: resolved like an owner's, never holding a key."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from tests.support.owners import CONNECTION_ID, connection_row
from tests.support.storage import partial_storage

from cloud_agent.application.messages.job_admission import require_connection_source
from cloud_agent.application.models.model_connections import (
    access_for_job,
    claim_model_connection,
    operator_connection_cipher,
    residency_credential,
    resolve_turn_connection,
)
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.model_connections import ModelConnectionUnusable
from cloud_agent.tokens import ENV_SIGNING_SECRET, parse_residency_model_token
from cloud_agent_shared.model_connections import (
    MODEL_CONTEXT_CAPABILITY,
    MODEL_RELAY_CAPABILITY,
)

pytestmark = pytest.mark.asyncio

PROVIDED = "oconn_" + "a" * 32
_KEY = "sk-deployment-key-never-leaves"


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setenv(ENV_SIGNING_SECRET, "provided-turn-test-secret")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "provided-turn-settings-root-key")
    # Owner connections are not configured at all on this deployment.
    monkeypatch.delenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", raising=False)


def _row(**changes: Any) -> dict[str, Any]:
    row = connection_row("nobody", connection_id=PROVIDED, models=("model-1", "model-2"))
    row.pop("user_id")
    row["api_key_ciphertext"] = operator_connection_cipher().encrypt(_KEY)
    return {**row, **changes}


class _Connections:
    """The owner-connection store, with one provided connection beside it."""

    def __init__(self, row: dict[str, Any] | None) -> None:
        self.row = row
        self.bound: list[dict[str, Any]] = []
        self.bind_answer = True

    async def get_model_connection(self, *, user_id, connection_id):
        raise AssertionError("a provided connection is never read as an owner's")

    async def operator_connection(self, *, connection_id):
        return self.row if connection_id == PROVIDED else None

    async def operator_context_length(self, *, connection_id, model):
        return {(PROVIDED, "model-1"): 200_000}.get((connection_id, model))

    async def bind_operator_residency(self, **binding):
        self.bound.append(binding)
        return self.bind_answer

    async def bind_residency(self, **_binding):
        raise AssertionError("no key of a provided connection is kept for scanning")


def _connections(row: dict[str, Any] | None = None):
    return _Connections(_row() if row is None else row)


async def _resolve(connections, **changes: Any):
    turn = {
        "user_id": "owner",
        "connection_id": PROVIDED,
        "runtime": "codex",
        "model": "model-1",
        **changes,
    }
    return await resolve_turn_connection(partial_storage(model_connections=connections), **turn)


async def test_any_admitted_owner_runs_on_it() -> None:
    """Admission admits a listed model with no limit of its own, for every owner."""
    for user_id in ("owner", "somebody-else"):
        await require_connection_source(
            partial_storage(model_connections=_connections()),
            user_id=user_id,
            connection_id=PROVIDED,
            runtime="codex",
            model="model-1",
            reasoning_effort=None,
        )
        row, plan = await _resolve(_connections(), user_id=user_id)
        assert row["id"] == PROVIDED and plan.client_protocol == "responses"


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ({"enabled": False}, "provided_unavailable"),
        # What an owner could fix on their own connection is the administrator's here.
        ({"models": ["model-2"]}, "provided_model_unavailable"),
        ({"config_revision": 2}, "provided_model_unavailable"),
    ],
)
async def test_what_the_deployment_stopped_providing_reads_as_that(row, reason) -> None:
    connections = _connections()
    connections.row = None if row is None else _row(**row)
    with pytest.raises(ModelConnectionUnusable) as refused:
        await _resolve(connections)
    assert refused.value.reason == reason
    assert "Enable it" not in str(refused.value) and "Settings" not in str(refused.value)


async def test_the_master_switch_stops_provided_models_too(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "0")
    with pytest.raises(Refused) as refused:
        await require_connection_source(
            partial_storage(model_connections=_connections()),
            user_id="owner",
            connection_id=PROVIDED,
            runtime="codex",
            model="model-1",
            reasoning_effort=None,
        )
    assert refused.value.details == {"reason": "feature_disabled"}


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
        "model_connection_id": PROVIDED,
        **changes,
    }


async def test_a_translated_member_gets_its_own_token_without_the_owner_key_configured() -> None:
    row = _row()
    row["model_checks"]["model-1"]["protocols"] = {"chat_completions": {"status": "supported"}}
    access = await access_for_job(
        partial_storage(model_connections=_connections(row)), _job(runtime="codex")
    )
    assert access is not None and access.plan.translated and len(access.local_token) == 64
    sibling = await access_for_job(
        partial_storage(model_connections=_connections(row)), _job(runtime="codex"), member="athr_2"
    )
    assert sibling is not None and sibling.local_token != access.local_token


def _claim_store(connections) -> SimpleNamespace:
    return SimpleNamespace(
        model_connections=connections,
        attempt_commands=SimpleNamespace(
            release_claim=AsyncMock(return_value=True), transition=AsyncMock(return_value=True)
        ),
    )


@pytest.mark.parametrize(
    ("runtime", "model", "length"),
    [
        ("pi", "model-1", 200_000),
        ("codex", "model-1", 200_000),
        ("codex", "model-2", None),
        ("opencode", "model-1", 200_000),
        ("kilo", "model-1", 200_000),
        ("claude-code", "model-1", 200_000),
    ],
)
async def test_an_agent_that_works_by_it_is_told_the_listed_context_size_of_its_model(
    runtime, model, length
) -> None:
    capabilities = [MODEL_RELAY_CAPABILITY, MODEL_CONTEXT_CAPABILITY]
    job = _job(runtime=runtime, model=model)
    access = await claim_model_connection(_claim_store(_connections()), job, capabilities)

    assert access.context_length == length
    assert access.launch_fields().get("inference_context_length") == length
    # A claim without one looks as it did.
    assert ("context_length" in access.model_dump()) == (length is not None)


async def test_what_a_fork_sends_a_host_never_names_the_context_size() -> None:
    """A Fork has no claim that says whether its host reads the field."""
    access = await access_for_job(
        partial_storage(model_connections=_connections()), _job(runtime="pi")
    )
    assert "inference_context_length" not in access.launch_fields()


async def test_a_host_that_reaches_the_relay_is_handed_the_turn_holding_no_key() -> None:
    store = _claim_store(_connections())
    access = await claim_model_connection(store, _job(), [MODEL_RELAY_CAPABILITY])
    assert access.relayed
    assert access.api_key == ""
    assert access.base_url == "https://provider.example/v1"
    assert access.source == f"{PROVIDED}@1"
    assert _KEY not in access.model_dump_json()
    store.attempt_commands.release_claim.assert_not_awaited()


async def test_a_host_without_the_relay_gets_the_claim_back() -> None:
    store = _claim_store(_connections())
    with pytest.raises(Unavailable):
        await claim_model_connection(store, _job(), [])
    store.attempt_commands.release_claim.assert_awaited_once()
    store.attempt_commands.transition.assert_not_awaited()


def _residency_store(connections) -> SimpleNamespace:
    return SimpleNamespace(
        model_connections=connections,
        residency=SimpleNamespace(release_residency=AsyncMock(return_value=True)),
        attempt_commands=SimpleNamespace(transition=AsyncMock(return_value=True)),
    )


_FENCE = {"job_id": "ajob_1", "attempt_id": 7, "lease_generation": 1}


async def test_a_residency_is_handed_a_placeholder_bound_to_the_revision() -> None:
    connections = _connections(_row(credential_revision=6))
    store = _residency_store(connections)
    credential, revision, plan = await residency_credential(
        store, job=_job(), row={**_job(), "generation": 9}, host="runner-a", fence=_FENCE
    )
    assert credential != _KEY and _KEY not in str(credential)
    assert parse_residency_model_token(str(credential)) == {
        "thread_id": "athr_1",
        "residency_generation": 9,
    }
    assert (revision, plan) == (6, "chat_completions>chat_completions")
    assert connections.bound == [
        {
            "user_id": "owner",
            "connection_id": PROVIDED,
            "revision": 6,
            "thread_id": "athr_1",
            "generation": 9,
        }
    ]


async def test_a_connection_changed_while_the_turn_started_releases_the_residency() -> None:
    connections = _connections()
    connections.bind_answer = False
    store = _residency_store(connections)
    with pytest.raises(Refused) as refused:
        await residency_credential(
            store, job=_job(), row={**_job(), "generation": 9}, host="runner-a", fence=_FENCE
        )
    assert refused.value.details == {"reason": "changed"}
    store.residency.release_residency.assert_awaited_once()
    assert store.attempt_commands.transition.await_args.kwargs["to_state"] == "failed"


async def test_nothing_falls_back_between_the_two_kinds() -> None:
    """A turn naming an owner's connection never reads a provided one."""

    class _OwnerOnly:
        async def get_model_connection(self, *, user_id, connection_id):
            return None

        async def operator_connection(self, **_kwargs):
            raise AssertionError("an owner's connection is never read as a provided one")

    with pytest.raises(ModelConnectionUnusable) as refused:
        await resolve_turn_connection(
            partial_storage(model_connections=_OwnerOnly()),
            user_id="owner",
            connection_id=CONNECTION_ID,
            runtime="codex",
            model="model-1",
        )
    assert refused.value.reason == "not_found"

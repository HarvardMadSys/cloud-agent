"""The order an acquisition records, sends and confirms its steps in, and where each one stops."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from tests.unit.test_compute_reconcile import NODE, NOW, PROFILE, REF, harness, observed

from cloud_agent.application.compute import compute_reconcile
from cloud_agent.ports.external.compute_provider import (
    AcquisitionResolution,
    NodeObservation,
    ProviderError,
    ProviderReceipt,
)
from cloud_agent.ports.external.host_bootstrap import BootstrapResult
from cloud_agent.providers.compute.chameleon import ChameleonProvider
from cloud_agent.providers.compute.cloudlab import CloudLabProvider
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

SECOND_NODE = NodeObservation(
    provider_node_id="node-2", instance_identity="boot-identity-2", display_name="Machine B"
)
NOT_READY = BootstrapResult(
    ready=False, host="compute-nodeid", deployment_sha=PROFILE.deployment_sha
)

# A new server: the intent is recorded, the create sent, then its identity recorded.
CREATE = [
    "checkpoint acquiring",
    "assert_autoscale_acquire_connections_verified",
    "acquire",
    "checkpoint resource_identified",
]
# The provider is read again after the first ready answer and before any binding.
CONFIRM = [
    "observe_allocation",
    "checkpoint resource_ready",
    "get_allocation",
    "inspect",
    "observe_allocation",
    "get_allocation",
]
BIND = ["prepare_bootstrap_binding", "get_host"]
DEPLOY = ["checkpoint deploying", "deploy", "checkpoint verifying_host"]
VERIFY = ["readiness", "get_host"]
# Saving an observation also refreshes both holds, in the shared step; not listed again here.
HOLDS = {"set_admission_hold", "set_move_out_hold"}
WAIT = ["finish waiting waiting_for_resource 30"]

# Each provider adds its own diagnostics to a refusal of what it read.
PROVIDERS = {"cloudlab": CloudLabProvider, "chameleon": ChameleonProvider}


def _effects(h) -> list[str]:
    """Record every awaited effect from here on, in order, with the step it saves."""
    effects: list[str] = []

    def recorded(name, mock):
        async def call(*args, **kwargs):
            if name == "checkpoint_operation":
                effects.append(f"checkpoint {kwargs['step']}")
            elif name == "finish_operation":
                retry = kwargs["retry_after_seconds"]
                effects.append(
                    f"finish {kwargs['state']} {kwargs['step']}" + (f" {retry}" if retry else "")
                )
            else:
                effects.append(name)
            return await mock(*args, **kwargs)

        return call

    for port in (h.repository, h.provider, h.bootstrap, h.host_pool, h.sandbox_manager):
        for name, mock in list(vars(port).items()):
            if isinstance(mock, AsyncMock) and name not in HOLDS:
                setattr(port, name, recorded(name, mock))
    return effects


async def _run(h) -> list[str]:
    """Run the operation once; return its effects after reading the allocation."""
    effects = _effects(h)
    await h.reconciler.execute(h.operation)
    assert effects[0] == "get_allocation"
    return effects[1:]


def _reason(h) -> str:
    return h.operation["result"]["blocked_reasons"][0]["code"]


@pytest.mark.asyncio
async def test_a_new_server_is_recorded_created_confirmed_deployed_and_verified_in_order(
    monkeypatch,
):
    h = harness(monkeypatch)
    # The Host enrolls while it is deployed.
    h.host_pool.get_host.side_effect = [None, h.allocation["hosts"][0]]
    deploy = h.bootstrap.deploy
    assert await _run(h) == [
        *CREATE,
        *CONFIRM,
        *BIND,
        "checkpoint deploying",
        "issue_enroll_token",
        "deploy",
        "checkpoint verifying_host",
        *VERIFY,
        "health",
        "checkpoint verifying_host",
        "clear_bootstrap_hold",
        "finish succeeded ready",
    ]
    assert deploy.await_args.args[3].get_secret_value()
    assert h.operation["result"]["nodes_ready"] == 1


@pytest.mark.asyncio
async def test_a_host_with_a_heartbeat_is_deployed_without_a_new_token(monkeypatch):
    h = harness(monkeypatch)
    deploy = h.bootstrap.deploy
    effects = await _run(h)
    assert "issue_enroll_token" not in effects
    assert deploy.await_args.args[3] is None


@pytest.mark.asyncio
async def test_an_enrolled_host_that_never_sent_a_heartbeat_gets_a_new_token(monkeypatch):
    """Its credential may have been stored here without ever reaching the node."""
    h = harness(monkeypatch)
    enrolled = h.allocation["hosts"][0]
    h.host_pool.get_host.side_effect = [{**enrolled, "last_heartbeat_at": None}, enrolled]
    deploy = h.bootstrap.deploy
    assert "issue_enroll_token" in await _run(h)
    assert deploy.await_args.args[3].get_secret_value()


@pytest.mark.asyncio
async def test_a_deployed_host_is_verified_without_deploying_again(monkeypatch):
    h = harness(monkeypatch, identified=True)
    h.operation.update(step="waiting_for_heartbeat", result={"deployed": True})
    assert await _run(h) == [
        "inspect",
        *CONFIRM,
        *BIND,
        *VERIFY,
        "health",
        "checkpoint resource_ready",
        "clear_bootstrap_hold",
        "finish succeeded ready",
    ]


@pytest.mark.asyncio
async def test_a_recovered_create_is_taken_over_and_never_sent_again(monkeypatch):
    h = harness(monkeypatch)
    h.operation["step"] = "acquiring"
    h.provider.recover_acquire.return_value = AcquisitionResolution(
        outcome="confirmed",
        receipt=ProviderReceipt(outcome="pending", resource=REF),
    )
    h.provider.inspect.return_value = observed(state="pending")
    assert await _run(h) == [
        "recover_acquire",
        "checkpoint resource_identified",
        "inspect",
        "observe_allocation",
        # How long the server was waited for.
        "checkpoint resource_identified",
        *WAIT,
    ]


@pytest.mark.asyncio
async def test_a_create_known_never_to_have_happened_is_recorded_before_it_is_sent_again(
    monkeypatch,
):
    h = harness(monkeypatch)
    h.operation["step"] = "acquiring"
    h.provider.recover_acquire.return_value = AcquisitionResolution(outcome="not_created")
    effects = await _run(h)
    assert effects[: len(CREATE) + 1] == ["recover_acquire", *CREATE]
    assert h.operation["state"] == "succeeded"


@pytest.mark.asyncio
async def test_a_failed_read_of_an_identified_create_neither_releases_nor_repeats_it(monkeypatch):
    h = harness(monkeypatch)
    h.operation.update(
        step="resource_identified", result={"resource_ref": REF.model_dump(mode="json")}
    )
    h.provider.inspect.side_effect = ProviderError(
        "provider_unavailable", "No answer", retryable=True
    )
    effects = await _run(h)
    assert effects[0] == "inspect"
    assert not {"acquire", "recover_acquire", "release"} & set(effects)
    assert h.operation["state"] == "waiting"


@pytest.mark.asyncio
async def test_a_receipt_that_names_nothing_leaves_the_create_unresolved(monkeypatch):
    h = harness(monkeypatch)
    h.provider.acquire.return_value = ProviderReceipt(outcome="unknown")
    effects = await _run(h)
    assert effects[:3] == CREATE[:3]
    assert "checkpoint resource_identified" not in effects
    assert "observe_allocation" not in effects
    assert h.operation["state"] == "unknown"
    assert h.operation["result"]["unresolved_creates"] == 1


@pytest.mark.asyncio
async def test_an_import_is_observed_and_gets_no_host(monkeypatch):
    h = harness(monkeypatch, kind="import", identified=True)
    assert await _run(h) == [
        "inspect",
        "observe_allocation",
        "checkpoint resource_ready",
        "finish succeeded observed",
    ]


@pytest.mark.parametrize("provider_id", ["cloudlab", "chameleon"])
@pytest.mark.parametrize("second_read", [False, True])
@pytest.mark.asyncio
async def test_a_server_of_two_nodes_is_kept_for_review_and_never_deployed(
    monkeypatch, provider_id, second_read
):
    h = harness(monkeypatch, identified=True)
    h.allocation["provider_id"] = provider_id
    h.provider.observation_diagnostics = PROVIDERS[provider_id].observation_diagnostics
    two = observed().model_copy(update={"nodes": (NODE, SECOND_NODE)})
    h.provider.inspect.side_effect = [observed(), two] if second_read else [two]
    effects = await _run(h)
    seen = ["inspect", *CONFIRM[:-1]] if second_read else ["inspect", *CONFIRM[:2]]
    assert effects[: len(seen)] == seen
    assert "prepare_bootstrap_binding" not in effects
    assert (h.operation["state"], h.operation["step"]) == ("blocked", "resource_ready")
    assert _reason(h) == "unsupported_node_count"
    diagnostic = h.operation["result"].get("provider_diagnostic") or {}
    assert diagnostic.get("provider_reason_code") == (
        "unsupported_node_count" if provider_id == "cloudlab" else None
    )


@pytest.mark.parametrize("provider_id", ["cloudlab", "chameleon"])
@pytest.mark.asyncio
async def test_a_server_that_fails_at_the_second_read_is_released(monkeypatch, provider_id):
    h = harness(monkeypatch, identified=True)
    h.allocation["provider_id"] = provider_id
    h.provider.observation_diagnostics = PROVIDERS[provider_id].observation_diagnostics
    h.provider.inspect.side_effect = [observed(), observed(state="failed")]
    effects = await _run(h)
    assert effects[: len(CONFIRM) + 5] == [
        "inspect",
        *CONFIRM[:-1],
        "get_allocation",
        "checkpoint releasing_failed",
        "release",
        "observe_allocation",
        "checkpoint failed_resource_released",
    ]
    assert "prepare_bootstrap_binding" not in effects
    assert _reason(h) == "resource_failed"
    diagnostic = h.operation["result"].get("provider_diagnostic") or {}
    assert diagnostic.get("provider_reason_code") == (
        "experiment_failed_no_provider_reason" if provider_id == "cloudlab" else None
    )


@pytest.mark.asyncio
async def test_a_server_that_ends_at_the_second_read_is_neither_released_nor_deployed(monkeypatch):
    h = harness(monkeypatch, identified=True)
    h.provider.inspect.side_effect = [observed(), observed(state="terminated")]
    effects = await _run(h)
    assert effects[: len(CONFIRM)] == ["inspect", *CONFIRM[:-1]]
    assert not {"release", "prepare_bootstrap_binding"} & set(effects)
    assert h.operation["state"] == "failed"


@pytest.mark.asyncio
async def test_an_incomplete_second_read_waits(monkeypatch):
    h = harness(monkeypatch, identified=True)
    h.provider.inspect.side_effect = [
        observed(),
        observed().model_copy(update={"scope_complete": False}),
    ]
    assert await _run(h) == ["inspect", *CONFIRM[:-1], *WAIT]


@pytest.mark.parametrize(
    "stored",
    [
        {"scope_complete": False},
        {"observed_state": "pending"},
        {"observation_error": "resource_identity_changed"},
        {"nodes": []},
        {"observed_at": None},
        {"observed_at": NOW - timedelta(days=1)},
    ],
)
@pytest.mark.asyncio
async def test_the_stored_server_must_also_be_complete_ready_and_fresh(monkeypatch, stored):
    h = harness(monkeypatch, identified=True)
    h.repository.get_allocation.side_effect = [
        h.allocation,
        h.allocation,
        {**h.allocation, "observed_state": "ready", **stored},
    ]
    assert await _run(h) == ["inspect", *CONFIRM, *WAIT]


@pytest.mark.asyncio
async def test_a_replacement_server_is_staged_and_never_deployed_here(monkeypatch):
    h = harness(monkeypatch, identified=True)
    h.operation["parameters"]["rotation_operation_id"] = "rotation-a"
    h.reconciler.rotation.stage_candidate = AsyncMock()
    assert await _run(h) == ["inspect", *CONFIRM]
    operation, allocation, node, profile, intent = (
        h.reconciler.rotation.stage_candidate.await_args.args
    )
    assert operation is h.operation
    assert allocation["id"] == "allocation-a"
    assert (node, profile, intent.host) == (NODE, PROFILE, "compute-nodeid")


@pytest.mark.parametrize("provider_id", ["cloudlab", "chameleon"])
@pytest.mark.parametrize("step", ["deploying", "verifying_host"])
@pytest.mark.asyncio
async def test_a_host_that_did_not_start_or_pass_its_checks_blocks_at_that_step(
    monkeypatch, provider_id, step
):
    h = harness(monkeypatch, identified=True)
    h.allocation["provider_id"] = provider_id
    h.provider.observation_diagnostics = PROVIDERS[provider_id].observation_diagnostics
    failing = h.bootstrap.deploy if step == "deploying" else h.bootstrap.readiness
    failing.return_value = NOT_READY
    done = DEPLOY[:-1] if step == "deploying" else [*DEPLOY, "readiness"]
    # The last read decides whether the stop needs an alert.
    stop = ["get_allocation", f"finish blocked {step}"]
    assert await _run(h) == ["inspect", *CONFIRM, *BIND, *done, *stop]
    assert _reason(h) == "bootstrap_not_ready"
    diagnostic = h.operation["result"].get("provider_diagnostic") or {}
    assert bool(diagnostic) is (provider_id == "cloudlab")


@pytest.mark.parametrize("change", [None, {"status": "offline"}, {"enrolled": False}])
@pytest.mark.asyncio
async def test_a_host_not_yet_online_is_waited_for(monkeypatch, change):
    h = harness(monkeypatch, identified=True)
    host = h.allocation["hosts"][0]
    h.host_pool.get_host.side_effect = [host, None if change is None else {**host, **change}]
    assert await _run(h) == [
        "inspect",
        *CONFIRM,
        *BIND,
        *DEPLOY,
        *VERIFY,
        # How long it has been waited for.
        "checkpoint verifying_host",
        "finish waiting waiting_for_heartbeat 15",
    ]


@pytest.mark.parametrize("beat", [None, NOW - timedelta(seconds=91)])
@pytest.mark.asyncio
async def test_a_host_without_a_recent_heartbeat_is_checked_again(monkeypatch, beat):
    h = harness(monkeypatch, identified=True)
    h.allocation["hosts"][0]["last_heartbeat_at"] = beat
    effects = await _run(h)
    assert not {"health", "clear_bootstrap_hold"} & set(effects)
    assert h.operation["state"] == "waiting"
    assert _reason(h) == "host_stale"


@pytest.mark.parametrize("known", [False, True])
@pytest.mark.asyncio
async def test_a_host_whose_sandbox_manager_does_not_answer_is_checked_again(monkeypatch, known):
    h = harness(monkeypatch, identified=True)
    if known:
        h.sandbox_manager.health.side_effect = SandboxManagerError(503, "private detail")
    else:
        monkeypatch.setattr(compute_reconcile, "sandbox_manager_for_host", Mock(return_value=None))
    effects = await _run(h)
    assert ("health" in effects) is known
    assert "clear_bootstrap_hold" not in effects
    assert h.operation["state"] == "waiting"
    assert _reason(h) == "sandbox_manager_unreachable"
    assert "private detail" not in str(h.operation["result"])


@pytest.mark.asyncio
async def test_a_binding_changed_during_the_checks_blocks_the_server(monkeypatch):
    h = harness(monkeypatch, identified=True)
    h.repository.clear_bootstrap_hold.return_value = False
    effects = await _run(h)
    assert effects[-3:] == [
        "clear_bootstrap_hold",
        "get_allocation",
        "finish blocked verifying_host",
    ]
    assert _reason(h) == "resource_state_conflict"

"""A provider that builds a server in several requests takes each step on a poll."""

from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest
from tests.unit.test_compute_reconcile import REF, harness, observed, registering

from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.ports.external.compute_provider import (
    ProviderCapabilities,
    ProviderError,
    ProviderReceipt,
)
from cloud_agent.workers.compute_resources import ComputeResourceWorker


def _advancing(h) -> AsyncMock:
    h.provider.capabilities = Mock(
        return_value=ProviderCapabilities(
            acquisition_modes=("attach", "provision"),
            can_extend=True,
            can_release=True,
            can_advance=True,
        )
    )
    h.provider.advance = AsyncMock(return_value=True)
    return h.provider.advance


@pytest.mark.asyncio
async def test_a_pending_provision_is_advanced_after_a_checkpoint(monkeypatch):
    h = harness(monkeypatch)
    advance = _advancing(h)
    pending = observed(state="pending")
    h.provider.acquire.return_value = ProviderReceipt(
        outcome="pending", resource=REF, observation=pending
    )
    h.provider.inspect.return_value = pending

    await h.reconciler.execute(h.operation)

    advance.assert_awaited_once()
    assert advance.await_args.args[0] == REF
    # The node does not register, so no token is minted for it.
    assert advance.await_args.kwargs["registration"] is None
    assert advance.await_args.kwargs["unconfirmed_since"] is None
    steps = [call.kwargs.get("step") for call in h.repository.checkpoint_operation.await_args_list]
    assert "advancing" in steps
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "waiting_for_resource")


@pytest.mark.asyncio
async def test_a_provider_without_the_capability_is_never_advanced(monkeypatch):
    h = harness(monkeypatch)
    h.provider.advance = AsyncMock()
    h.provider.inspect.return_value = observed(state="pending")
    h.provider.acquire.return_value = ProviderReceipt(
        outcome="pending", resource=REF, observation=observed(state="pending")
    )

    await h.reconciler.execute(h.operation)

    h.provider.advance.assert_not_awaited()
    steps = [call.kwargs.get("step") for call in h.repository.checkpoint_operation.await_args_list]
    assert "advancing" not in steps


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [{"mode": "attach"}, {"management_mode": "observe"}])
async def test_an_attached_or_observed_resource_is_never_changed(monkeypatch, change):
    h = harness(monkeypatch)
    advance = _advancing(h)
    h.allocation.update(change)
    h.provider.inspect.return_value = observed(state="pending")
    h.provider.acquire.return_value = ProviderReceipt(
        outcome="pending", resource=REF, observation=observed(state="pending")
    )

    await h.reconciler.execute(h.operation)

    advance.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_registering_node_mints_its_token_only_when_the_provider_asks(monkeypatch):
    h = registering(monkeypatch)
    advance = _advancing(h)
    ref = h.provider.acquire.return_value.resource
    pending = observed(state="pending").model_copy(update={"ref": ref})
    h.provider.acquire.return_value = ProviderReceipt(
        outcome="pending", resource=ref, observation=pending
    )
    h.provider.inspect.return_value = pending
    minted: list[str] = []

    async def boots_a_server(_ref, *, registration, unconfirmed_since, before_create):
        assert unconfirmed_since is None
        minted.append((await registration()).token.get_secret_value())
        return True

    advance.side_effect = boots_a_server

    await h.reconciler.execute(h.operation)

    # One token at submission, a newer one for the server the provider boots.
    assert h.repository.create_node_registration.await_count == 2
    stored = h.repository.create_node_registration.await_args.kwargs
    assert stored["token_hash"] == hash_secret(minted[-1])
    assert minted[-1] not in str(h.allocation) + str(h.operation)


def _creates(h, outcome: Exception | None) -> list[str | None]:
    """The provider sends a create, which ends in ``outcome``; what was saved when it was sent."""
    saved: list[str | None] = []

    async def advance(_ref, *, registration, unconfirmed_since, before_create):
        if unconfirmed_since is not None:
            return False
        await before_create()
        written = h.repository.checkpoint_operation.await_args.kwargs["result"]
        saved.append(written["advance_unconfirmed_at"])
        if outcome is not None:
            raise outcome
        return True

    pending = observed(state="pending")
    h.provider.acquire.return_value = ProviderReceipt(
        outcome="pending", resource=REF, observation=pending
    )
    h.provider.inspect.return_value = pending
    _advancing(h).side_effect = advance
    return saved


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [
        None,
        ProviderError("result_unknown", "Chameleon request outcome is unknown"),
        RuntimeError("an error nobody expected"),
    ],
    ids=["answered", "unanswered", "unexpected-error"],
)
async def test_a_create_is_recorded_before_it_is_sent_and_never_repeated_blindly(
    monkeypatch, outcome
):
    h = harness(monkeypatch)
    saved = _creates(h, outcome)
    worker = ComputeResourceWorker(h.reconciler, autoscaler=AsyncMock())

    await worker.execute_claimed(h.operation)
    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["advance_unconfirmed_at"] == saved[0]
    await worker.execute_claimed(h.operation)

    since = h.provider.advance.await_args.kwargs["unconfirmed_since"]
    assert since is not None and since.isoformat() == saved[0]
    assert len(saved) == 1


@pytest.mark.asyncio
async def test_a_refused_create_may_be_sent_again(monkeypatch):
    h = harness(monkeypatch)
    saved = _creates(h, ProviderError("rate_limited", "Request limit reached", retryable=True))

    await h.reconciler.execute(h.operation)
    dropped = h.repository.checkpoint_operation.await_args.kwargs["drop"]
    assert dropped == ("advance_unconfirmed_at",)
    await h.reconciler.execute(h.operation)

    assert len(saved) == 2

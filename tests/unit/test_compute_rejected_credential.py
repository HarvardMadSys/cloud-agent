"""A provider credential the provider refuses is shown, kept and not retried blindly."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.support.storage import partial_storage
from tests.unit.test_compute_providers import CONFIG, EXPERIMENT, TOKEN, provider
from tests.unit.test_compute_reconcile import NOW, harness

from cloud_agent.application.compute.compute_diagnostic_values import provider_diagnostic_result
from cloud_agent.application.compute.server_queries import ServerQueries
from cloud_agent.domain.compute import public_connection, rejected_recheck_seconds
from cloud_agent.domain.compute_values import RenewalPolicy
from cloud_agent.ports.external.compute_provider import (
    ProviderCapabilities,
    ProviderError,
    ResourceRef,
)
from cloud_agent.providers.compute.cloudlab import TOKEN_REJECTED, TOKEN_USER_GONE


async def _refusal(status: int, **body: object) -> ProviderError:
    def respond(_request):
        return httpx.Response(status, **body)

    with pytest.raises(ProviderError) as error:
        await provider(respond).inspect(ResourceRef(external_id=EXPERIMENT, config=CONFIG))
    return error.value


@pytest.mark.asyncio
async def test_a_token_of_a_removed_cloudlab_user_asks_for_a_token_from_an_active_user():
    error = await _refusal(401, json={"detail": "No such user: 1623059"})

    assert error.code == "credential_invalid"
    assert str(error) == TOKEN_USER_GONE
    assert error.diagnostics["provider_reason_code"] == "account_not_found"
    # The fixed text never repeats the Portal's own words or identifiers.
    assert "1623059" not in str(error)
    assert "1623059" not in repr(error.diagnostics)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"json": {"detail": "Token has been revoked"}},
        {"text": TOKEN},
        {"json": {"detail": [{"msg": "No such user", "input": TOKEN}]}},
    ],
)
async def test_other_rejected_tokens_ask_for_a_current_token_without_echoing_it(body):
    error = await _refusal(401, **body)

    assert error.code == "credential_invalid"
    assert TOKEN not in str(error)
    assert TOKEN not in repr(error.diagnostics)
    if "json" in body and isinstance(body["json"]["detail"], list):
        # A validation entry's public message is read; its input never is.
        assert str(error) == TOKEN_USER_GONE
    else:
        assert str(error) == TOKEN_REJECTED
        assert error.diagnostics["provider_reason_code"] == "authorization_denied"


@pytest.mark.asyncio
async def test_a_forbidden_request_is_not_mistaken_for_a_removed_user():
    error = await _refusal(403, json={"detail": "No such user: 1623059"})

    assert error.code == "permission_denied"
    assert str(error) == "CloudLab denied access"
    assert error.diagnostics["provider_reason_code"] == "authorization_denied"


def test_the_removed_user_reason_is_kept_on_the_operation():
    error = ProviderError(
        "credential_invalid",
        TOKEN_USER_GONE,
        diagnostics={"provider_reason_code": "account_not_found", "http_status": 401},
    )
    operation = {"id": "operation-a", "allocation_id": "allocation-a", "result": {}}

    result = provider_diagnostic_result(error, operation, outcome="blocked")

    assert result["provider_diagnostic"]["provider_reason_code"] == "account_not_found"


def test_a_rejected_connection_says_what_to_do():
    rejected = public_connection({"id": "c", "status": "rejected", "secret_ciphertext": "x"})
    unverified = public_connection({"id": "c", "status": "unverified"})
    verified = public_connection({"id": "c", "status": "verified"})

    assert [reason["code"] for reason in rejected["blocked_reasons"]] == ["credential_rejected"]
    assert "Edit the account" in rejected["blocked_reasons"][0]["message"]
    assert "secret_ciphertext" not in rejected
    assert [reason["code"] for reason in unverified["blocked_reasons"]] == ["connection_unverified"]
    assert verified["blocked_reasons"] == []


@pytest.mark.parametrize(
    ("entered_for", "why"),
    [
        ("https://portal.example.org", "was entered for another CloudLab API address"),
        (None, "It is not known which CloudLab API address"),
    ],
)
def test_an_account_whose_token_is_needed_again_does_not_blame_the_provider(entered_for, why):
    row = {"id": "c", "status": "needs_token", "entered_for": entered_for}
    [reason] = public_connection(row)["blocked_reasons"]
    assert reason["code"] == "credential_address_changed"
    assert why in reason["message"]
    assert "enter the token again" in reason["message"]
    assert "rejected" not in reason["message"]


def _rejecting_harness(monkeypatch, *, code="credential_invalid", revision=3):
    h = harness(monkeypatch, kind="inspect", identified=True)
    h.allocation.update(connection_id="account-1", connection_revision=revision)
    h.provider.inspect.side_effect = ProviderError(code, TOKEN_USER_GONE)
    h.repository.reject_connection = AsyncMock(return_value=True)
    return h


@pytest.mark.asyncio
async def test_a_refused_credential_marks_the_account_at_the_revision_read_before_the_call(
    monkeypatch,
):
    h = _rejecting_harness(monkeypatch)

    await h.reconciler.execute(h.operation)

    h.repository.reject_connection.assert_awaited_once_with(connection_id="account-1", revision=3)
    assert h.operation["state"] == "blocked"
    assert h.operation["result"]["blocked_reasons"] == [
        {"code": "credential_invalid", "message": TOKEN_USER_GONE}
    ]


@pytest.mark.asyncio
async def test_a_failure_to_mark_the_account_never_replaces_the_operations_outcome(monkeypatch):
    h = _rejecting_harness(monkeypatch)
    h.repository.reject_connection.side_effect = ConnectionError("database restarting")

    await h.reconciler.execute(h.operation)

    h.repository.reject_connection.assert_awaited_once()
    assert h.operation["state"] == "blocked"
    assert h.operation["result"]["blocked_reasons"] == [
        {"code": "credential_invalid", "message": TOKEN_USER_GONE}
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["rejected", None])
async def test_every_answered_read_goes_to_the_account_whatever_status_was_read(
    monkeypatch, status
):
    # The status read with the allocation may be out of date, so the
    # repository decides: it clears only a rejection.
    h = harness(monkeypatch, kind="inspect", identified=True)
    h.allocation.update(connection_id="account-1", connection_status=status, connection_revision=3)
    h.repository.accept_connection = AsyncMock(return_value=status == "rejected")

    await h.reconciler.execute(h.operation)

    assert h.operation["state"] == "succeeded"
    h.repository.accept_connection.assert_awaited_once_with(connection_id="account-1", revision=3)


@pytest.mark.asyncio
async def test_a_refusal_after_an_answered_read_marks_the_account_again(monkeypatch):
    # A renewal queued before the refusal reads the server first. That read
    # clears the rejection read with the allocation; the renewal itself is
    # then refused, which must mark the account again.
    h = harness(monkeypatch, kind="extend", identified=True)
    h.allocation.update(
        connection_id="account-1", connection_status="rejected", connection_revision=3
    )
    answers: list[str] = []
    h.repository.accept_connection = AsyncMock(
        side_effect=lambda **_kwargs: answers.append("accepted") or True
    )
    h.repository.reject_connection = AsyncMock(
        side_effect=lambda **_kwargs: answers.append("rejected") or True
    )
    h.provider.extend.side_effect = ProviderError("credential_invalid", TOKEN_REJECTED)

    await h.reconciler.execute(h.operation)

    assert answers == ["accepted", "rejected"]
    h.repository.reject_connection.assert_awaited_once_with(connection_id="account-1", revision=3)
    assert h.operation["state"] == "blocked"


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["permission_denied", "credential_address_changed"])
async def test_other_failures_leave_the_account_alone(monkeypatch, code):
    h = _rejecting_harness(monkeypatch, code=code)

    await h.reconciler.execute(h.operation)

    h.repository.reject_connection.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_allocation_without_a_known_account_revision_marks_nothing(monkeypatch):
    h = _rejecting_harness(monkeypatch, revision=None)

    await h.reconciler.execute(h.operation)

    h.repository.reject_connection.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "observed", "reads", "left"),
    [
        ("rejected", timedelta(minutes=10), 0, None),
        ("rejected", timedelta(minutes=61), 1, None),
        ("needs_token", timedelta(minutes=10), 0, None),
        ("verified", timedelta(minutes=10), 1, None),
        (None, timedelta(minutes=10), 1, None),
        # Sooner while a refusal that passes could still save the lease.
        ("rejected", timedelta(minutes=28), 1, timedelta(minutes=55)),
        ("rejected", timedelta(minutes=10), 0, timedelta(minutes=55)),
        ("rejected", timedelta(minutes=5), 1, timedelta(minutes=8)),
    ],
)
async def test_a_rejected_accounts_servers_are_read_hourly(
    monkeypatch, status, observed, reads, left
):
    h = harness(monkeypatch, kind="inspect", identified=True)
    h.allocation.update(
        connection_id="account-1",
        connection_status=status,
        observed_at=NOW - observed,
        expires_at=None if left is None else NOW + left,
        expiration_known=left is not None,
    )

    await h.reconciler.schedule()

    assert h.commands.queue_inspection.await_count == reads


def test_a_rejected_account_is_asked_often_enough_before_the_end():
    """Each interval is used for a while, because a request is told apart by its interval."""
    end = NOW + timedelta(hours=4)
    used = []
    for minute in range(240):
        now = NOW + timedelta(minutes=minute)
        seconds = rejected_recheck_seconds(end, now)
        assert 300 <= seconds <= max(300, min(3600, (end - now).total_seconds() / 2))
        if seconds not in used:
            used.append(seconds)
    assert used == [3600, 1800, 900, 450, 300]
    assert rejected_recheck_seconds(None, NOW) == rejected_recheck_seconds(NOW, NOW) == 3600


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected"), [("rejected", 0), ("needs_token", 0), ("verified", 1)]
)
async def test_renewal_and_node_replacement_wait_for_a_working_credential(
    monkeypatch, status, expected
):
    h = harness(monkeypatch, kind="inspect", identified=True)
    h.allocation.update(
        connection_id="account-1",
        connection_status=status,
        expires_at=NOW + timedelta(minutes=10),
        policy=RenewalPolicy(enabled=True, reason="Keep the sandboxes").model_dump(),
    )
    monkeypatch.setattr(h.reconciler.rotation, "due", lambda *_args: "node_age")
    monkeypatch.setattr(h.reconciler.rotation, "start", AsyncMock(return_value=True))

    await h.reconciler.schedule()

    assert h.commands.extend.await_count == expected
    assert h.reconciler.rotation.start.await_count == expected


def _view(extends_within_seconds: int | None = None, **row: object) -> dict:
    registry = SimpleNamespace(
        entries={
            "cloudlab": SimpleNamespace(
                label="CloudLab",
                provider=SimpleNamespace(
                    capabilities=lambda: ProviderCapabilities(
                        acquisition_modes=("attach", "provision"),
                        can_extend=True,
                        can_release=True,
                        extends_within_seconds=extends_within_seconds,
                    )
                ),
            )
        }
    )
    queries = ServerQueries(
        store=partial_storage(compute_resources=SimpleNamespace()),
        registry=registry,
        secrets=SimpleNamespace(configured=True),
        observation_seconds=lambda: 120,
    )
    return queries.allocation_view(
        {
            "id": "allocation-a",
            "name": "test",
            "provider_id": "cloudlab",
            "revision": 1,
            "external_id": EXPERIMENT,
            "observed_state": "unknown",
            "observation_error": "credential_invalid",
            "management_mode": "manage",
            "connection_id": "account-1",
            **row,
        }
    )


def test_a_server_whose_account_is_rejected_says_so_and_offers_no_renewal():
    rejected = _view(connection_status="rejected", connection_revision=3)
    verified = _view(connection_status="verified", connection_revision=3)

    # The cause leads, ahead of the stale observation it explains: a server's
    # card shows only its first reason.
    assert [reason["code"] for reason in rejected["blocked_reasons"]][:2] == [
        "credential_rejected",
        "observation_stale",
    ]
    assert rejected["check_interval_seconds"] == 3600
    assert "extend" not in rejected["allowed_actions"]
    assert "credential_rejected" not in [reason["code"] for reason in verified["blocked_reasons"]]
    assert verified["check_interval_seconds"] == 120
    assert "extend" in verified["allowed_actions"]
    # The account's state is projected as a reason, not as a raw column.
    assert "connection_status" not in rejected
    assert "connection_revision" not in rejected


def test_a_server_whose_token_is_for_another_address_says_that_first():
    view = _view(connection_status="needs_token", connection_entered_for="https://old.example.org")

    assert [reason["code"] for reason in view["blocked_reasons"]][:2] == [
        "credential_address_changed",
        "observation_stale",
    ]
    assert view["check_interval_seconds"] == 3600
    assert "extend" not in view["allowed_actions"]
    # Neither the raw columns nor the address are projected.
    assert "old.example.org" not in str(view)


@pytest.mark.parametrize("status", ["rejected", "needs_token"])
def test_a_released_server_does_not_report_its_account(status):
    released = _view(connection_status=status, observed_state="terminated")

    codes = {reason["code"] for reason in released["blocked_reasons"]}
    assert not codes & {"credential_rejected", "credential_address_changed"}


def test_a_server_says_from_when_its_lease_can_be_extended_only_where_that_is_not_always():
    end = NOW + timedelta(days=6)
    shown = _view(extends_within_seconds=48 * 3600, expires_at=end)

    assert shown["extendable_from"] == end - timedelta(hours=48)
    assert "extendable_from" not in _view(expires_at=end)
    assert "extendable_from" not in _view(extends_within_seconds=48 * 3600)

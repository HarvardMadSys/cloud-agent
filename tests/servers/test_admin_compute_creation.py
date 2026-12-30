"""What the servers list says of a server whose creation is not done, or stopped."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from tests.servers.test_admin_compute import ADMIN, allocation, compute_api as compute_api

NO_NODES = "CloudLab has no free node of this type."


async def creating(client, repo, **creation):
    """A server that was asked for, and the operation that creates it as the store hands it out."""
    _, operation = await allocation(client)
    row = repo.allocations[operation["allocation_id"]]
    row.update(management_mode="manage", observed_state="pending", external_id=None)
    row["creation"] = {
        **repo.operations[operation["id"]],
        "message": NO_NODES,
        "updated_at": datetime.now(UTC),
        "completed_at": None,
        **creation,
    }
    return row


async def listed(client):
    servers = (await client.get("/admin/agent/servers", headers=ADMIN)).json()
    [server] = servers["allocations"]
    return server


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "can_retry"),
    [
        ("pending", False),
        ("running", False),
        ("waiting", False),
        ("failed", True),
        ("blocked", True),
        ("unknown", True),
        ("cancelled", False),
    ],
)
async def test_a_server_says_how_its_creation_stands(compute_api, state, can_retry):
    client, repo, _ = compute_api
    row = await creating(client, repo, state=state)
    assert (await listed(client))["creation"] == {
        "id": row["creation"]["id"],
        "kind": "acquire",
        "state": state,
        "message": NO_NODES,
        "blocked_reasons": [],
        "can_retry": can_retry,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"creation": None},
        {"observed_state": "terminated"},
        {"observed_state": "absent"},
        {"release_committed_at": datetime(2026, 12, 21, tzinfo=UTC)},
        # Its release is asked for, and waits.
        {"desired_state": "absent"},
    ],
)
async def test_a_server_without_one_or_that_goes_says_nothing_of_it(compute_api, change):
    client, repo, _ = compute_api
    row = await creating(client, repo, state="failed")
    row.update(change)
    assert (await listed(client))["creation"] is None


@pytest.mark.asyncio
async def test_what_the_pool_has_let_go_cannot_be_retried(compute_api):
    """The provider has not confirmed its end yet, so the server is still listed."""
    client, repo, _ = compute_api
    row = await creating(client, repo, state="failed")
    row.update(autoscaling_owned=True, autoscaling_member_state="released")
    creation = (await listed(client))["creation"]
    assert (creation["state"], creation["can_retry"]) == ("failed", False)


@pytest.mark.asyncio
async def test_a_stopped_creation_says_what_to_fix(compute_api):
    client, repo, _ = compute_api
    reasons = [{"code": "kvm", "message": "KVM is required for sandbox isolation."}]
    await creating(client, repo, state="blocked", result={"blocked_reasons": reasons})
    assert (await listed(client))["creation"]["blocked_reasons"] == reasons


@pytest.mark.asyncio
async def test_an_account_that_needs_its_token_is_not_said_to_be_refused(compute_api):
    client, repo, _ = compute_api
    reasons = [{"code": "credential_address_changed", "message": "Enter the token again."}]
    row = await creating(client, repo, state="blocked", result={"blocked_reasons": reasons})
    row.update(connection_status="needs_token", connection_entered_for="https://old.example.org")
    server = await listed(client)
    assert server["creation"]["blocked_reasons"] == reasons
    assert [reason["code"] for reason in server["blocked_reasons"]] == [
        "credential_address_changed"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "said"), [("import", False), ("acquire", True)])
async def test_an_import_is_over_once_the_server_was_read(compute_api, kind, said):
    """An import only reads the server; one that is set up here is ready before its agent is."""
    client, repo, _ = compute_api
    row = await creating(client, repo, kind=kind, state="blocked")
    row.update(observed_state="ready", external_id="experiment-a")
    assert ((await listed(client))["creation"] is not None) is said


@pytest.mark.asyncio
async def test_a_creation_that_is_done_is_not_repeated(compute_api):
    client, repo, _ = compute_api
    await creating(client, repo, state="succeeded")
    assert (await listed(client))["creation"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("external_id", "messages"),
    [
        (
            "experiment-a",
            [
                "Cloud Agent did not set up this server, so it cannot release it. Release it at "
                "its provider."
            ],
        ),
        # Nothing was rented, so there is nothing to release either.
        (None, []),
    ],
)
async def test_says_why_a_server_it_did_not_set_up_cannot_be_released(
    compute_api, external_id, messages
):
    client, repo, _ = compute_api
    row = await creating(client, repo, state="failed")
    row.update(external_id=external_id, deployment_profile=None)
    server = await listed(client)
    assert "retire" not in server["allowed_actions"]
    assert [reason["message"] for reason in server["blocked_reasons"]] == messages

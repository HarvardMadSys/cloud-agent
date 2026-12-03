"""The admin API keeps a provider's refusal of an account credential on the account."""

from __future__ import annotations

import dataclasses

import pytest
from tests.servers.test_admin_compute import ADMIN, compute_api as compute_api, connection

from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.providers.compute.cloudlab_errors import TOKEN_USER_GONE

pytestmark = pytest.mark.asyncio


def _rejecting(repo) -> None:
    """The store's compare-and-set: only the revision that was checked is marked."""

    async def reject_connection(*, connection_id: str, revision: int) -> bool:
        row = repo.connections.get(connection_id)
        if row is None or row["revision"] != revision or row.get("status") == "rejected":
            return False
        row["status"] = "rejected"
        return True

    repo.reject_connection = reject_connection


def _probe(app, error: Exception | None) -> None:
    """Answer Check the way the provider would."""

    async def probe(_reference: str) -> None:
        if error is not None:
            raise error

    registry = app.state.compute_commands.registry
    registry._entries["cloudlab"] = dataclasses.replace(
        registry.get("cloudlab"), connection_probe=probe
    )


async def _account(client, connection_id: str) -> dict:
    response = await client.get("/admin/agent/compute-connections", headers=ADMIN)
    assert response.status_code == 200
    return next(row for row in response.json()["connections"] if row["id"] == connection_id)


async def _check(client, connection_id: str):
    return await client.post(
        f"/admin/agent/compute-connections/{connection_id}/validate", headers=ADMIN, json={}
    )


async def test_a_check_the_provider_refuses_marks_the_account_and_explains_why(compute_api):
    client, repo, app = compute_api
    _rejecting(repo)
    connection_id = await connection(client)
    _probe(app, None)
    assert (await _check(client, connection_id)).status_code == 200
    _probe(app, ProviderError("credential_invalid", TOKEN_USER_GONE))

    response = await _check(client, connection_id)

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "credential_invalid", "message": TOKEN_USER_GONE}
    account = await _account(client, connection_id)
    assert account["status"] == "rejected"
    assert [reason["code"] for reason in account["blocked_reasons"]] == ["credential_rejected"]
    assert "credential-canary" not in str(account)


async def test_a_check_that_could_not_reach_the_provider_changes_nothing(compute_api):
    client, repo, app = compute_api
    _rejecting(repo)
    connection_id = await connection(client)
    _probe(app, None)
    assert (await _check(client, connection_id)).status_code == 200
    _probe(app, ProviderError("temporarily_unavailable", "CloudLab could not be reached"))

    await _check(client, connection_id)

    assert (await _account(client, connection_id))["status"] == "verified"


async def test_no_server_is_added_with_a_rejected_account_until_its_credential_is_replaced(
    compute_api,
):
    client, repo, app = compute_api
    _rejecting(repo)
    connection_id = await connection(client)
    _probe(app, ProviderError("credential_invalid", TOKEN_USER_GONE))
    await _check(client, connection_id)
    body = {
        "name": "Experiment",
        "request_id": "request-rejected",
        "provider_id": "cloudlab",
        "mode": "provision",
        "connection_id": connection_id,
        "configuration": {"project": "research"},
        "deployment_profile": "kata",
    }

    refused = await client.post("/admin/agent/servers", headers=ADMIN, json=body)

    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "connection_rejected"
    assert "Research account" in refused.json()["detail"]["message"]
    assert repo.operations == {}

    revision = (await _account(client, connection_id))["revision"]
    replaced = await client.patch(
        f"/admin/agent/compute-connections/{connection_id}",
        headers=ADMIN,
        json={"secret": "credential-from-an-active-user", "expected_revision": revision},
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["connection"]["status"] == "unverified"
    accepted = await client.post(
        "/admin/agent/servers", headers=ADMIN, json={**body, "request_id": "request-replaced"}
    )
    assert accepted.status_code == 202, accepted.text

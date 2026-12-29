"""The admin API keeps a provider's refusal of an account credential on the account."""

from __future__ import annotations

import dataclasses

import pytest
from tests.servers.test_admin_compute import (
    ADMIN,
    allocation,
    compute_api as compute_api,
    connection,
)

from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.providers.compute.cloudlab import TOKEN_USER_GONE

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

    registry = app.state.services.compute_commands.registry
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


def _server(connection_id: str, request_id: str) -> dict:
    return {
        "name": "Experiment",
        "request_id": request_id,
        "provider_id": "cloudlab",
        "mode": "provision",
        "connection_id": connection_id,
        "configuration": {"project": "research"},
        "deployment_profile": "kata",
    }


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
    body = _server(connection_id, "request-rejected")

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


async def test_renaming_a_rejected_account_keeps_it_rejected(compute_api):
    client, repo, app = compute_api
    _rejecting(repo)
    connection_id = await connection(client)
    _probe(app, ProviderError("credential_invalid", TOKEN_USER_GONE))
    await _check(client, connection_id)
    revision = (await _account(client, connection_id))["revision"]

    renamed = await client.patch(
        f"/admin/agent/compute-connections/{connection_id}",
        headers=ADMIN,
        json={"name": "Old research account", "expected_revision": revision},
    )

    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["connection"]["status"] == "rejected"
    refused = await client.post(
        "/admin/agent/servers", headers=ADMIN, json=_server(connection_id, "request-renamed")
    )
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "connection_rejected"


async def test_check_keeps_the_providers_answer_when_the_account_cannot_be_marked(compute_api):
    client, repo, app = compute_api
    connection_id = await connection(client)

    async def unavailable(**_kwargs):
        raise ConnectionError("database restarting")

    repo.reject_connection = unavailable
    _probe(app, ProviderError("credential_invalid", TOKEN_USER_GONE))

    response = await _check(client, connection_id)

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "credential_invalid", "message": TOKEN_USER_GONE}


async def test_a_server_on_a_rejected_account_is_neither_extended_nor_moved(compute_api):
    client, repo, _app = compute_api
    _body, operation = await allocation(client)
    allocation_id = operation["allocation_id"]
    # As the store reports it, joined from the server's provider account.
    repo.allocations[allocation_id]["connection_status"] = "rejected"

    extended = await client.post(
        f"/admin/agent/compute-allocations/{allocation_id}/extend",
        headers=ADMIN,
        json={
            "request_id": "extend-rejected",
            "target_expires_at": "2099-01-01T00:00:00Z",
            "reason": "Keep the sandboxes",
        },
    )
    moved = await client.post(
        f"/admin/agent/compute-allocations/{allocation_id}/rotate",
        headers=ADMIN,
        json={"request_id": "rotate-rejected", "expected_revision": 1},
    )

    for refused in (extended, moved):
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "connection_rejected"
    assert {row["kind"] for row in repo.operations.values()} == {"acquire"}


async def test_the_stored_secret_changes_only_with_another_secret(compute_api):
    """It says which credential a server was seen with, whatever else of the account changed."""
    client, repo, _ = compute_api
    connection_id = await connection(client)

    async def save(**body) -> str:
        """The stored secret after saving that."""
        response = await client.patch(
            f"/admin/agent/compute-connections/{connection_id}",
            headers=ADMIN,
            json={"expected_revision": repo.connections[connection_id]["revision"], **body},
        )
        assert response.status_code == 200, response.text
        return repo.connections[connection_id]["secret_ciphertext"]

    first = repo.connections[connection_id]["secret_ciphertext"]
    replaced = await save(secret="another-token")
    assert replaced != first
    assert await save(name="Renamed") == replaced
    assert await save(secret="another-token") == replaced
    # One that cannot be decrypted any more can still be replaced.
    repo.connections[connection_id]["secret_ciphertext"] = "unreadable"
    assert await save(secret="another-token") != "unreadable"

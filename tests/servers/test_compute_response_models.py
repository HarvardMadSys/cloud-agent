"""The compute routes publish what they send, and send it as their commands build it.

Each answer here comes from the real command service behind the real routes. It must validate
against the model the OpenAPI document names for it and keep every key, none added and none
lost, and its times keep the offset the route has always written.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from tests.servers.test_admin_compute import ADMIN, allocation, compute_api as compute_api
from tests.servers.test_admin_compute_check import check_api as check_api, check_body
from tests.servers.test_compute_ssh_keys_api import _with_ssh_keys

from cloud_agent.api import admin_compute
from cloud_agent.schemas import compute_views as views

if TYPE_CHECKING:
    from pydantic import BaseModel

ROOT = "/admin/agent"
#: Routes that still answer free-form, with why. The auto-scaling snapshot sends its policy,
#: runtime and member rows as the tables hold them, every column included.
FREE_FORM = {
    ("GET", f"{ROOT}/compute-autoscaling/cloudlab"),
    ("PUT", f"{ROOT}/compute-autoscaling/cloudlab"),
    ("POST", f"{ROOT}/compute-autoscaling/retry"),
    # Server setups, which the web client reads elsewhere.
    ("GET", f"{ROOT}/compute-deployment-profiles"),
    ("DELETE", f"{ROOT}/compute-deployment-profiles/{{profile_id}}"),
}


def _keys(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _keys(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_keys(item) for item in value]
    return None


def described(model: type[BaseModel], body: Any) -> Any:
    """``body`` validates against ``model``, which keeps every key it has and adds none."""
    parsed = model.model_validate(body)
    assert _keys(parsed.model_dump(mode="json", exclude_unset=True)) == _keys(body)
    return body


async def answer(client, method: str, path: str, status: int = 200, **kwargs: Any) -> Any:
    response = await client.request(method, f"{ROOT}{path}", headers=ADMIN, **kwargs)
    assert response.status_code == status, response.text
    return response.json()


def test_every_compute_route_publishes_its_answer_without_filtering_it() -> None:
    app = FastAPI()
    app.include_router(admin_compute.router)
    paths = app.openapi()["paths"]
    served = set()
    for route in admin_compute.router.routes:
        for method in route.methods - {"HEAD"}:
            served.add((method, route.path))
            if not route.include_in_schema or (method, route.path) in FREE_FORM:
                continue
            responses = paths[route.path][method.lower()]["responses"]
            (success,) = (code for code in responses if code.startswith("2"))
            schema = responses[success]["content"]["application/json"]["schema"]
            assert schema["$ref"].startswith("#/components/schemas/"), (method, route.path)
            # The model only documents the answer: the route sends what its command built.
            assert route.response_model is None, (method, route.path)
    assert served >= FREE_FORM


@pytest.mark.asyncio
async def test_a_new_server_and_its_operation_are_described(compute_api) -> None:
    client, repo, _ = compute_api
    body, queued = await allocation(client)
    described(views.ComputeOperation, queued)
    operation = queued["id"]

    described(views.ComputeOperationList, await answer(client, "GET", "/compute-operations"))
    described(
        views.ComputeOperationResponse,
        await answer(client, "GET", f"/compute-operations/{operation}"),
    )
    servers = described(views.ComputeServerSnapshot, await answer(client, "GET", "/servers"))
    (server,) = servers["allocations"]
    assert servers["observed_at"].endswith("+00:00")

    saved = await answer(
        client,
        "PATCH",
        f"/compute-allocations/{server['id']}/policy",
        json={"policy": server["policy"], "expected_revision": server["revision"]},
    )
    described(views.ComputeAllocationResponse, saved)
    described(
        views.ComputeRetirementImpact,
        await answer(client, "GET", f"/compute-allocations/{server['id']}/retirement-impact"),
    )
    assert repo.operations[operation]["request_id"] == body["request_id"]


@pytest.mark.asyncio
async def test_a_server_with_a_node_a_host_and_a_move_is_described(compute_api) -> None:
    client, repo, _ = compute_api
    _, queued = await allocation(client)
    row = repo.allocations[queued["allocation_id"]]
    now = datetime.now(UTC)
    row.update(
        external_id="experiment-a",
        observed_state="ready",
        expires_at=now,
        created_at=now,
        nodes=[{"id": "node-a", "name": "node 1", "connection": {"address": "192.0.2.7"}}],
        hosts=[{"host": "host-a", "compute_node_id": "node-a"}],
        rotation={
            "id": "op-move",
            "state": "failed",
            "step": "rollback",
            "message": None,
            "result": {},
            "created_at": now,
            "updated_at": now,
            "completed_at": now,
        },
    )
    inventory = await repo.server_inventory()
    # The columns ``load_hosts`` selects, and the admission it adds.
    host = {
        "host": "host-a",
        "status": "online",
        "drain_fence_active": False,
        "removal_pending": False,
        "compute_node_id": "node-a",
        "allocation_id": row["id"],
        "slots_used": 1,
        "slots_total": 4,
        "slots_desired": None,
        "last_heartbeat_at": now,
        "physical_host": None,
        "sandbox_manager_url": "http://10.0.0.1:8080",
        "retained_groups": 2,
        "running_sandboxes": 1,
        "stopped_sandboxes": 1,
        "allows_new_groups": True,
        "allows_claims": True,
    }

    async def server_inventory() -> dict[str, Any]:
        return {**inventory, "hosts": [host], "active_host": "host-a"}

    repo.server_inventory = server_inventory
    servers = described(views.ComputeServerSnapshot, await answer(client, "GET", "/servers"))
    (server,) = servers["allocations"]
    assert server["nodes"][0]["address"] == "192.0.2.7"
    assert server["rotation"]["last"]["completed_at"].endswith("+00:00")


@pytest.mark.asyncio
async def test_an_extension_says_what_end_it_asks_for_and_who_asked(compute_api) -> None:
    client, repo, _ = compute_api
    _, queued = await allocation(client)
    repo.allocations[queued["allocation_id"]]["management_mode"] = "manage"
    target = "2099-01-08T12:00:00Z"
    path = f"/compute-allocations/{queued['allocation_id']}/extend"
    body = {"request_id": "extend-1", "target_expires_at": target, "reason": "A private course"}
    asked = await answer(client, "POST", path, 202, json=body)
    described(views.ComputeOperationResponse, asked)
    assert "A private course" not in str(asked)
    extension = asked["operation"]["extension"]
    assert datetime.fromisoformat(extension["target_expires_at"]) == datetime.fromisoformat(target)

    row = repo.operations[asked["operation"]["id"]]
    for actor, kind, account in (
        ("admin-token", "break_glass", None),
        ("admin:account-1", "admin", "account-1"),
        ("token:token-1", "named_token", None),
    ):
        row["requested_by"] = actor
        listed = await answer(client, "GET", "/compute-operations")
        described(views.ComputeOperationList, listed)
        acquisition, extend = listed["operations"]
        assert "extension" not in acquisition
        assert extend["extension"]["asked_by"] == {
            "actor_id": actor,
            "actor_type": kind,
            "actor_account_id": account,
        }
    row["requested_by"] = "compute-renewal"
    listed = await answer(client, "GET", "/compute-operations")
    described(views.ComputeOperationList, listed)
    assert listed["operations"][1]["extension"]["asked_by"] is None


@pytest.mark.asyncio
async def test_accounts_ssh_keys_and_the_catalog_are_described(compute_api) -> None:
    client, repo, app = compute_api
    _with_ssh_keys(app)
    made = await answer(client, "POST", "/compute-connections/ssh-key", 201, json={"name": "Key"})
    described(views.ComputeConnectionResponse, made)
    key = made["connection"]
    assert "host_keys" in key and key["created_at"].endswith("+00:00")
    account = await answer(
        client,
        "POST",
        "/compute-connections",
        201,
        json={"name": "Account", "provider_id": "cloudlab", "secret": "token", "configuration": {}},
    )
    described(views.ComputeConnectionResponse, account)
    assert "host_keys" not in account["connection"]
    checked = await answer(client, "POST", f"/compute-connections/{key['id']}/validate")
    described(views.ComputeConnectionResponse, checked)
    renamed = await answer(
        client,
        "PATCH",
        f"/compute-connections/{key['id']}",
        json={"name": "Lab key", "expected_revision": checked["connection"]["revision"]},
    )
    described(views.ComputeConnectionResponse, renamed)
    described(views.ComputeConnectionList, await answer(client, "GET", "/compute-connections"))
    described(
        views.ComputeSignInKey,
        await answer(client, "PUT", "/compute-ssh-key", json={"ssh_connection_id": key["id"]}),
    )
    described(views.ComputeCatalog, await answer(client, "GET", "/compute-providers"))
    repo.remove_connection = AsyncMock()
    removed = await answer(
        client,
        "DELETE",
        f"/compute-connections/{account['connection']['id']}",
        json={"expected_revision": account["connection"]["revision"]},
    )
    assert described(views.ComputeRemoved, removed) == {"removed": True}


@pytest.mark.asyncio
async def test_defaults_availability_and_setup_status_are_described(compute_api) -> None:
    client, _, _ = compute_api
    saved = await answer(client, "GET", "/compute-defaults/cloudlab")
    described(views.CloudLabDefaultsResponse, saved)
    described(
        views.CloudLabDefaultsResponse,
        await answer(client, "PUT", "/compute-defaults/cloudlab", json=saved["defaults"]),
    )
    described(
        views.CloudLabPreferredNodes, await answer(client, "GET", "/compute-availability/cloudlab")
    )
    status = await answer(client, "GET", "/compute-automatic-setup")
    assert set(described(views.ComputeAutomaticSetupStatus, status)) == {
        "revision",
        "available",
        "deployment_sha",
        "blocked_reasons",
    }


@pytest.mark.asyncio
async def test_a_server_check_is_described(check_api) -> None:
    client, _, _ = check_api
    checked = await answer(client, "POST", "/servers/check", json=check_body())
    described(views.ComputeServerCheckResponse, checked)

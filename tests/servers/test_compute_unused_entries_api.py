"""The admin API removes accounts and server setups nothing uses, and says what keeps the rest."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from tests.servers.test_admin_compute import (
    ADMIN,
    allocation,
    compute_api as compute_api,
    connection,
)

from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.providers.compute.setup_tunnels import tunnel_leftovers

pytestmark = pytest.mark.asyncio


def _removable(repo) -> None:
    """The store's refusals, as far as these routes need them."""

    async def remove_connection(*, connection_id: str, expected_revision: int) -> None:
        row = repo.connections.get(connection_id)
        if row is None:
            raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
        if row["revision"] != expected_revision:
            raise StorageConflict(ConflictCode.REVISION_CONFLICT)
        if any(
            connection_id in (server.get("connection_id"), server.get("ssh_connection_id"))
            for server in repo.allocations.values()
        ):
            raise StorageConflict(ConflictCode.CONNECTION_IN_USE)
        setup = repo.defaults.get("automatic_setup", {}).get("request", {})
        if setup.get("control", {}).get("connection_id") == connection_id:
            raise StorageConflict(ConflictCode.SETUP_CONNECTION_IN_USE)
        if any(
            repo.defaults.get(provider, {}).get("ssh_connection_id") == connection_id
            for provider in ("cloudlab", "chameleon")
        ):
            raise StorageConflict(ConflictCode.DEFAULTS_CONNECTION_IN_USE)
        del repo.connections[connection_id]

    async def remove_deployment_profile(*, profile_id: str, expected_revision: int) -> dict:
        row = repo.profiles.get(profile_id)
        if row is None:
            raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
        if row["revision"] != expected_revision:
            raise StorageConflict(ConflictCode.REVISION_CONFLICT)
        if any(
            (server.get("deployment_profile") or {}).get("id") == profile_id
            for server in repo.allocations.values()
        ):
            raise StorageConflict(ConflictCode.DEPLOYMENT_PROFILE_HAS_SERVER)
        if not row["configuration"].get("automatic_setup", {}).get("ready", True):
            raise StorageConflict(ConflictCode.DEPLOYMENT_PROFILE_PENDING)
        del repo.profiles[profile_id]
        return {k: v for k, v in row.items() if k not in {"source_bundle", "secret_ciphertext"}}

    repo.remove_connection = remove_connection
    repo.remove_deployment_profile = remove_deployment_profile


def _automatic(repo, profile_id: str, *, ready: bool = True, request: str = "old") -> None:
    repo.profiles[profile_id] = {
        "id": profile_id,
        "label": "Automatic Cloud Agent server 1",
        "source_sha256": "c" * 64,
        "source_bundle": b"bundle-canary",
        "secret_ciphertext": "inputs-canary",
        "configuration": {
            "deployment_sha": "d" * 40,
            "deploy_root": f"/opt/cloud-agent-{profile_id}",
            "automatic_setup": {
                "request_id": request,
                "ready": ready,
                "endpoint": {"model_port": 8002},
            },
        },
        "revision": 2,
        "created_at": datetime(2026, 12, 1, tzinfo=UTC),
    }


async def _revision(client, connection_id: str) -> int:
    response = await client.get("/admin/agent/compute-connections", headers=ADMIN)
    return next(row for row in response.json()["connections"] if row["id"] == connection_id)[
        "revision"
    ]


async def _setups(client) -> dict[str, dict]:
    response = await client.get("/admin/agent/compute-deployment-profiles", headers=ADMIN)
    assert response.status_code == 200
    assert "canary" not in response.text
    return {row["id"]: row for row in response.json()["setups"]}


def _removals(repo) -> list[dict]:
    return [row for row in repo.audit_rows if row["action"].endswith(".remove")]


async def test_an_unused_account_is_removed_and_the_removal_audited(compute_api):
    client, repo, _app = compute_api
    _removable(repo)
    connection_id = await connection(client)

    response = await client.request(
        "DELETE",
        f"/admin/agent/compute-connections/{connection_id}",
        headers=ADMIN,
        json={"expected_revision": await _revision(client, connection_id)},
    )

    assert response.status_code == 200
    assert response.json() == {"removed": True}
    listed = await client.get("/admin/agent/compute-connections", headers=ADMIN)
    assert connection_id not in {row["id"] for row in listed.json()["connections"]}
    (audit,) = _removals(repo)
    assert audit["action"] == "agent.compute.connection.remove"
    assert audit["details"] == {"connection_id": connection_id}


async def test_an_account_a_server_names_is_kept_and_the_reason_given(compute_api):
    client, repo, _app = compute_api
    _removable(repo)
    server, _operation = await allocation(client)
    connection_id = server["connection_id"]

    response = await client.request(
        "DELETE",
        f"/admin/agent/compute-connections/{connection_id}",
        headers=ADMIN,
        json={"expected_revision": await _revision(client, connection_id)},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "connection_in_use"
    assert "remove the server" in response.json()["detail"]["message"]
    assert connection_id in repo.connections
    assert not _removals(repo)


async def test_the_key_server_setup_names_is_kept_and_the_reason_given(compute_api):
    client, repo, _app = compute_api
    _removable(repo)
    connection_id = await connection(client)
    repo.defaults["automatic_setup"] = {"request": {"control": {"connection_id": connection_id}}}

    response = await client.request(
        "DELETE",
        f"/admin/agent/compute-connections/{connection_id}",
        headers=ADMIN,
        json={"expected_revision": await _revision(client, connection_id)},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "setup_connection_in_use"
    assert "Configure automatically" in response.json()["detail"]["message"]
    assert connection_id in repo.connections
    assert not _removals(repo)


@pytest.mark.parametrize("provider", ["cloudlab", "chameleon"])
async def test_the_key_new_servers_sign_in_with_is_kept_and_the_reason_given(compute_api, provider):
    client, repo, _app = compute_api
    _removable(repo)
    connection_id = await connection(client)
    repo.defaults[provider] = {"ssh_connection_id": connection_id}

    response = await client.request(
        "DELETE",
        f"/admin/agent/compute-connections/{connection_id}",
        headers=ADMIN,
        json={"expected_revision": await _revision(client, connection_id)},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "defaults_connection_in_use"
    assert "Settings → Compute" in response.json()["detail"]["message"]
    assert connection_id in repo.connections
    assert not _removals(repo)


async def test_only_an_administrator_removes_anything(compute_api):
    client, repo, _app = compute_api
    _removable(repo)
    connection_id = await connection(client)
    _automatic(repo, "auto-unused")

    for path in (
        f"/admin/agent/compute-connections/{connection_id}",
        "/admin/agent/compute-deployment-profiles/auto-unused",
    ):
        response = await client.request("DELETE", path, json={"expected_revision": 1})
        assert response.status_code in {401, 403}
    assert connection_id in repo.connections and "auto-unused" in repo.profiles


async def test_setups_say_what_keeps_them_and_never_show_their_inputs(compute_api):
    client, repo, _app = compute_api
    _automatic(repo, "auto-unused")
    _automatic(repo, "auto-autoscaled")
    _automatic(repo, "auto-preparing", ready=False, request="current")
    _automatic(repo, "auto-abandoned", ready=False, request="earlier")
    repo.autoscaling["policy"]["deployment_profiles"] = ["auto-autoscaled"]
    await repo.set_provider_defaults("automatic_setup", {"request": {"request_id": "current"}})
    await allocation(client)

    setups = await _setups(client)

    assert setups["kata"]["servers"] and not setups["kata"]["removable"]
    assert (setups["kata"]["automatic"], setups["kata"]["control_plane"]) == (False, None)
    assert setups["auto-autoscaled"]["autoscaling"] is True
    assert setups["auto-autoscaled"]["removable"] is False
    unused = setups["auto-unused"]
    assert (unused["removable"], unused["automatic"], unused["ready"]) == (True, True, True)
    assert unused["revision"] == 2
    assert unused["control_plane"] == tunnel_leftovers("auto-unused")
    # The saved request's run is still preparing one; an earlier run left the other.
    preparing, abandoned = setups["auto-preparing"], setups["auto-abandoned"]
    assert (preparing["pending"], preparing["removable"]) == (True, False)
    assert (abandoned["pending"], abandoned["removable"]) == (False, True)
    assert not unused["pending"] and not abandoned["ready"]


async def test_a_server_observed_gone_keeps_its_setup_while_it_still_deploys(compute_api):
    client, repo, _app = compute_api
    _body, operation = await allocation(client)
    repo.allocations[operation["allocation_id"]]["observed_state"] = "terminated"

    deploying = (await _setups(client))["kata"]
    repo.operations[operation["id"]]["state"] = "failed"
    settled = (await _setups(client))["kata"]

    assert [server["id"] for server in deploying["servers"]] == [operation["allocation_id"]]
    assert not deploying["removable"]
    assert (settled["servers"], settled["removable"]) == ([], True)


async def test_a_setup_still_being_prepared_is_kept_and_the_reason_given(compute_api):
    client, repo, _app = compute_api
    _removable(repo)
    _automatic(repo, "auto-preparing", ready=False, request="current")

    response = await client.request(
        "DELETE",
        "/admin/agent/compute-deployment-profiles/auto-preparing",
        headers=ADMIN,
        json={"expected_revision": 2},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "deployment_profile_pending"
    assert "start a new setup" in response.json()["detail"]["message"]
    assert "auto-preparing" in repo.profiles
    assert not _removals(repo)


async def test_removing_an_automatic_setup_names_the_accounts_it_left(compute_api):
    client, repo, _app = compute_api
    _removable(repo)
    _automatic(repo, "auto-unused")

    response = await client.request(
        "DELETE",
        "/admin/agent/compute-deployment-profiles/auto-unused",
        headers=ADMIN,
        json={"expected_revision": 2},
    )

    assert response.status_code == 200
    removed = response.json()
    assert removed == {"removed": True, "control_plane": tunnel_leftovers("auto-unused")}
    assert len(removed["control_plane"]["accounts"]) == 3
    assert "canary" not in str(removed)
    assert set(await _setups(client)) == {"kata"}
    assert [row["details"] for row in _removals(repo)] == [{"profile_id": "auto-unused"}]


async def test_a_setup_a_live_server_uses_is_kept(compute_api):
    client, repo, _app = compute_api
    _removable(repo)
    await allocation(client)

    response = await client.request(
        "DELETE",
        "/admin/agent/compute-deployment-profiles/kata",
        headers=ADMIN,
        json={"expected_revision": 1},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "deployment_profile_has_server"
    assert "kata" in repo.profiles
    assert not _removals(repo)

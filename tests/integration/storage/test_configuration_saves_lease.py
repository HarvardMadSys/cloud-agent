"""The lease of one allocation in one save with the rest of the configuration."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.compute_resources import resource
from tests.support.db import db_config, wait_for_lock_wait
from tests.support.host_pool import enrol
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.saved_settings import adopt_settings
from tests.support.services import use_services

from cloud_agent.api import admin_compute, admin_configuration
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.application.compute_resources import ComputeCommands
from cloud_agent.domain.compute import LEASE_IS_ON_THE_OTHER_NODE
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore
from cloud_agent.storage._sql.compute_admission import lock_compute_entry

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_URL = "/admin/agent/configuration"
_RENEWED = {"enabled": True, "reason": "A long evaluation", "extend_to_horizon_seconds": 28800}


@pytest.fixture(name="admin")
async def _admin(host_pool_db, host_pool_store, hosts, monkeypatch):
    store = host_pool_store
    allocation_id, _, _ = await resource(store, hosts, name="cedar")
    adopt_settings(monkeypatch, {"compute.cloudlab_api_url": "https://portal.example.org"})
    secrets = ComputeSecretStore(store.compute_resources, key="compute-key-for-lease-tests" * 2)
    commands = ComputeCommands(
        repository=store.compute_resources,
        registry=build_registry(resolver=secrets, transport=SimpleNamespace()),
        secrets=secrets,
    )
    app = FastAPI()
    app.include_router(admin_configuration.router)
    app.include_router(admin_compute.router)
    install_domain_errors(app)
    use_services(app, storage=store, compute_commands=commands)
    app.dependency_overrides[verify_admin_access] = lambda: "admin:ada"
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
    ) as client:

        async def shown(allocation: str = allocation_id) -> dict[str, Any]:
            servers = (await client.get("/admin/agent/servers")).json()
            return next(one for one in servers["allocations"] if one["id"] == allocation)

        async def save(
            changes: dict[str, Any], reviewed: int | None = None, allocation: str = allocation_id
        ):
            if reviewed is None:
                reviewed = (await shown(allocation))["policy_revision"]
            lease = {"document": "lease", "allocation_id": allocation, "changes": changes}
            return await client.put(
                _URL, json={"documents": [{**lease, "reviewed_revision": reviewed}]}
            )

        async def refused(changes: dict[str, Any], **more: Any) -> dict[str, str]:
            answer = await save(changes, **more)
            assert answer.status_code == 422, answer.text
            return {
                one["key"]: one["message"] for one in answer.json()["detail"]["error"]["settings"]
            }

        yield SimpleNamespace(
            client=client,
            db=host_pool_db,
            store=store,
            commands=commands,
            hosts=hosts,
            allocation_id=allocation_id,
            shown=shown,
            save=save,
            refused=refused,
            of_it=f"document=lease&allocation_id={allocation_id}",
        )


async def _history(admin: SimpleNamespace, of: str = "") -> list[tuple[Any, ...]]:
    answer = await admin.client.get(f"{_URL}/history?{of}")
    assert answer.status_code == 200, answer.text
    fields = ("host", "key", "previous", "value", "in_use")
    assert {one["document"] for one in answer.json()["changes"]} <= {"lease"}
    return [tuple(one[field] for field in fields) for one in answer.json()["changes"]]


async def test_a_lease_is_saved_and_recorded_with_its_server(admin):
    before = await admin.shown()

    answer = await admin.save(_RENEWED)

    assert answer.status_code == 200, answer.text
    after = await admin.shown()
    [document] = answer.json()["documents"]
    place = (document["document"], document["allocation_id"], document["host"])
    assert place == ("lease", admin.allocation_id, None)
    assert document["revision"] == before["policy_revision"] + 1
    assert after["policy_revision"] == before["policy_revision"] + 1
    # What was read before the save is also stale for a release of the server.
    assert after["revision"] == before["revision"] + 1
    assert after["policy"] == {**before["policy"], **_RENEWED}
    assert after["management_mode"] == "manage"
    history = (await admin.client.get(f"{_URL}/history?{admin.of_it}")).json()
    changes = history["changes"]
    told = {one["key"]: {field: one[field] for field in document["changes"][0]} for one in changes}
    # The lease had no saved values: the answer names none, the record the defaults in use.
    assert {one["previous"] for one in document["changes"]} == {None}
    assert {key: {**one, "previous": None} for key, one in told.items()} == {
        one["key"]: one for one in document["changes"]
    }
    fields = ("allocation_id", "host", "revision")
    assert {tuple(one[field] for field in fields) for one in changes} == {
        (admin.allocation_id, "cedar", after["policy_revision"])
    }
    assert {one["by"]["actor_id"] for one in changes} == {"admin:ada"}
    assert {one["key"]: (one["previous"], one["value"]) for one in changes} == {
        "enabled": (False, True),
        "reason": ("", "A long evaluation"),
        "extend_to_horizon_seconds": (14400, 28800),
    }
    assert (await admin.client.get(f"{_URL}/history")).json()["changes"] == changes


async def test_a_save_without_a_change_and_a_return_to_the_default(admin):
    await admin.save(_RENEWED)
    revision = (await admin.shown())["policy_revision"]
    assert (await admin.save({"reason": "A long evaluation"})).status_code == 200
    assert (await admin.shown())["policy_revision"] == revision
    assert (await admin.save({"extend_to_horizon_seconds": None})).status_code == 200
    shown = await admin.shown()
    assert shown["policy"]["extend_to_horizon_seconds"] == 14400
    assert shown["policy_revision"] == revision + 1


@pytest.mark.parametrize(
    ("changes", "at"),
    [
        ({"enabled": True}, "reason"),
        ({"renew_before_seconds": 14400}, "renew_before_seconds"),
        ({"renew_before_seconds": 1}, "renew_before_seconds"),
        ({"rotation_enabled": True}, "rotation_enabled"),
        ({**_RENEWED, "rotation_enabled": True, "node_types": "r650"}, "rotation_enabled"),
        ({"node_types": "r650, a b"}, "node_types"),
        ({"node_types": "r650, r650"}, "node_types"),
        ({"management_mode": "own"}, "management_mode"),
        ({**_RENEWED, "management_mode": "observe"}, "enabled"),
        ({"duration": 4}, "duration"),
    ],
)
async def test_what_does_not_fit_is_refused_at_its_setting(admin, changes, at):
    before = await admin.shown()
    assert set(await admin.refused(changes)) == {at}
    assert await admin.shown() == before


async def test_a_lease_that_was_not_read_completely_is_not_managed(admin):
    await admin.db.execute(
        "UPDATE agent_compute_allocations SET scope_complete=FALSE, management_mode='observe'"
    )
    assert set(await admin.refused({"management_mode": "manage"})) == {"management_mode"}
    # One that was managed before is not renewed either.
    await admin.db.execute("UPDATE agent_compute_allocations SET management_mode='manage'")
    assert await admin.refused(_RENEWED) == {
        "enabled": "Only a lease this deployment manages, and has read completely, is renewed."
    }


async def test_a_lease_is_renewed_only_where_the_deployment_can(admin):
    """Its provider has to extend leases, and the credentials for that have to be readable."""
    cannot = {"enabled": "This lease cannot be renewed from here."}
    readable = admin.commands.secrets
    admin.commands.secrets = ComputeSecretStore(admin.store.compute_resources, key="")
    assert await admin.refused(_RENEWED) == cannot
    admin.commands.secrets = readable
    await admin.db.execute("UPDATE agent_compute_allocations SET provider_id='existing_ssh'")
    assert await admin.refused(_RENEWED) == cannot


async def test_a_server_auto_scaling_owns_is_refused(admin):
    await admin.db.execute(
        """INSERT INTO agent_cloudlab_autoscaling_members
               (allocation_id, deployment_profile, state)
           VALUES ($1, 'route-a', 'active')""",
        admin.allocation_id,
    )
    refused = await admin.refused({"reason": "Mine"})
    assert refused == {"reason": "Auto-scaling sets the lease of this server."}


async def test_an_allocation_that_is_released_or_not_there_is_refused(admin):
    assert await admin.refused({"reason": "x"}, reviewed=0, allocation="gone") == {
        "reason": "The allocation does not exist."
    }
    unknown = await admin.client.get(f"{_URL}/history?document=lease&allocation_id=gone")
    assert (unknown.status_code, unknown.json()["detail"]["error"]["type"]) == (
        404,
        "allocation_not_found",
    )
    await admin.db.execute("UPDATE agent_compute_allocations SET release_committed_at=NOW()")
    assert await admin.refused({"reason": "x"}) == {"reason": "This server is being released."}


async def test_only_a_change_of_the_same_setting_is_a_conflict(admin):
    reviewed = (await admin.shown())["policy_revision"]
    await admin.save({"reason": "Theirs"})
    # The allocation has a new revision, but nothing of its lease settings changed.
    await admin.db.execute("UPDATE agent_compute_allocations SET revision=revision+1")

    assert (await admin.save({"stop_claims_before_seconds": 60}, reviewed)).status_code == 200
    answer = await admin.save({"reason": "Mine"}, reviewed)

    assert answer.status_code == 409
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (conflict["allocation_id"], "host" in conflict) == (admin.allocation_id, False)
    assert (conflict["key"], conflict["value"], conflict["by"]) == ("reason", "Theirs", "admin:ada")


async def test_a_lease_goes_along_when_its_server_moves(admin):
    """The node that has the server is the one to change, before and after the move."""
    assert (await admin.save({"reason": "On the old node"})).status_code == 200
    new, _, _ = await resource(admin.store, name="next")
    await admin.db.execute(
        "UPDATE agent_compute_allocations SET predecessor_id=$1 WHERE id=$2",
        admin.allocation_id,
        new,
    )
    other_node = {"reason": LEASE_IS_ON_THE_OTHER_NODE}
    assert await admin.refused({"reason": "Mine"}, allocation=new) == other_node

    await admin.db.execute(
        """UPDATE agent_runner_hosts SET compute_node_id=
               (SELECT id FROM agent_compute_nodes WHERE allocation_id=$1) WHERE host='cedar'""",
        new,
    )
    assert await admin.refused({"reason": "Mine"}) == other_node
    assert (await admin.save({"reason": "On the new node"}, allocation=new)).status_code == 200

    # The records of the old allocation are removed soon after the move.
    await admin.db.execute("UPDATE agent_compute_allocations SET predecessor_id=NULL")
    before = ("cedar", "reason", "", "On the old node", None)
    after = ("cedar", "reason", "", "On the new node", None)
    assert await _history(admin, f"document=lease&allocation_id={new}") == [after, before]
    assert await _history(admin, admin.of_it) == [before]


async def test_a_lease_of_two_servers_is_saved_once(admin):
    await enrol(admin.store, "elm", admin.hosts)
    await admin.db.execute(
        """UPDATE agent_runner_hosts SET compute_node_id=
               (SELECT id FROM agent_compute_nodes WHERE allocation_id=$1) WHERE host='elm'""",
        admin.allocation_id,
    )
    assert (await admin.save({"reason": "Both"})).status_code == 200
    assert await _history(admin, admin.of_it) == [("cedar", "reason", "", "Both", None)]


async def test_the_form_of_an_allocation_records_what_it_replaced(admin):
    before = await admin.shown()
    body = {
        "expected_revision": before["revision"],
        "policy": {**before["policy"], "reason": "From its form"},
    }
    path = f"/admin/agent/compute-allocations/{admin.allocation_id}/policy"
    answer = await admin.client.patch(path, json=body)
    assert answer.status_code == 200, answer.text
    assert answer.json()["allocation"]["revision"] == before["revision"] + 1
    assert (await admin.client.patch(path, json=body)).status_code == 409
    # Nor does it change a lease that is being released.
    await admin.db.execute("UPDATE agent_compute_allocations SET release_committed_at=NOW()")
    body = {
        "expected_revision": before["revision"] + 1,
        "policy": {**before["policy"], "reason": "Too late"},
    }
    assert (await admin.client.patch(path, json=body)).status_code == 409
    assert await _history(admin, admin.of_it) == [("cedar", "reason", "", "From its form", None)]


async def test_the_lease_of_an_allocation_without_a_server(admin):
    """One that was imported, or that is being set up."""
    allocation_id, _, _ = await resource(admin.store, name="oak")

    answer = await admin.save({"reason": "Not a server yet"}, allocation=allocation_id)

    assert answer.status_code == 200, answer.text
    assert (await admin.shown(allocation_id))["policy"]["reason"] == "Not a server yet"
    saved = (None, "reason", "", "Not a server yet", None)
    assert await _history(admin) == [saved]
    of_it = f"document=lease&allocation_id={allocation_id}"
    assert await _history(admin, of_it) == [saved]
    [details] = await admin.db.fetch("SELECT target_id, details FROM agent_admin_audit_log")
    assert details["target_id"] == allocation_id
    assert "host" not in json.loads(details["details"])

    # Its server takes the lease over, and with it who set it.
    await enrol(admin.store, "oak", admin.hosts)
    await admin.db.execute(
        """UPDATE agent_runner_hosts SET compute_node_id=(
               SELECT id FROM agent_compute_nodes WHERE allocation_id=$1) WHERE host='oak'""",
        allocation_id,
    )
    assert await _history(admin, f"{of_it}&key=reason") == [(*saved[:-1], True)]
    assert await _history(admin, admin.of_it) == []


async def test_a_server_of_the_same_name_does_not_have_the_history_of_the_first(admin):
    await admin.save({"reason": "Of the first"})
    other, _, _ = await resource(admin.store, name="next")
    await admin.db.execute(
        """UPDATE agent_runner_hosts SET first_seen_at=NOW(), compute_node_id=
               (SELECT id FROM agent_compute_nodes WHERE allocation_id=$1) WHERE host='cedar'""",
        other,
    )
    assert await _history(admin, f"document=lease&allocation_id={other}") == []


async def test_the_history_of_a_lease_setting_marks_the_value_in_use(admin):
    before = (await admin.shown())["policy"]
    await admin.save({"node_types": "c220g5, m510", "extend_to_horizon_seconds": 28800})
    await admin.save({"node_types": "m510", "extend_to_horizon_seconds": None})
    of_it = f"{admin.of_it}&key="
    assert before["node_types"] == []
    assert await _history(admin, f"{of_it}node_types") == [
        ("cedar", "node_types", "c220g5, m510", "m510", True),
        ("cedar", "node_types", "", "c220g5, m510", False),
    ]
    assert await _history(admin, f"{of_it}extend_to_horizon_seconds") == [
        ("cedar", "extend_to_horizon_seconds", 28800, 14400, True),
        ("cedar", "extend_to_horizon_seconds", 14400, 28800, False),
    ]
    assert await _history(admin, f"{of_it}stop_claims_before_seconds") == []


async def test_a_lease_changes_only_between_two_claims(admin):
    """A claim reads the lease under the shared fence, so one that is under way is waited for."""
    async with admin.db.acquire() as claim, claim.transaction():
        await lock_compute_entry(claim)
        saving = asyncio.create_task(admin.save(_RENEWED))
        try:
            await wait_for_lock_wait(admin.db, "pg_advisory_xact_lock")
            assert not saving.done()
            assert (await admin.shown())["policy"]["reason"] == ""
        except BaseException:
            saving.cancel()
            raise
    assert (await saving).status_code == 200


async def test_the_revisions_start_above_every_record(admin):
    await admin.save(_RENEWED)
    first = (await admin.shown())["policy_revision"]
    assert first % 1_000_000 == 1
    downgrade_to(db_config(), "0207_given_up_indexes")
    apply_migrations(db_config())
    assert await admin.db.fetchval(
        "SELECT min(policy_revision) > $1 FROM agent_compute_allocations", first
    )

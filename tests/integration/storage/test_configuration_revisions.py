"""Every change of a saved value raises its document's revision by one, and its record says so."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.support.audit import BY_ADMIN
from tests.support.configuration import save_settings
from tests.support.host_pool import enrol
from tests.support.storage import partial_storage

from cloud_agent.application.host_pool_view import pool_snapshot
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent_shared.host_settings import default_values

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SETUP = {
    "request": {
        "request_id": "first",
        "control": {"connection_id": "key-a", "address": "control.example", "port": 22},
        "dns_server": "192.0.2.53",
        "slots": 2,
    },
    "source_commit": "a" * 40,
}


async def _recorded(db, *actions: str) -> list[dict[str, Any]]:
    async with db.acquire() as conn:
        rows = await conn.fetch(
            "SELECT actor_id, actor_type, details::text FROM agent_admin_audit_log "
            "WHERE action = ANY($1::text[]) ORDER BY id",
            list(actions),
        )
    return [{**dict(row), "details": json.loads(row["details"])} for row in rows]


async def _from_zero(db) -> None:
    """A new server starts at a number of its own (``0201_settings_revision_start``)."""
    await db.execute("UPDATE agent_runner_hosts SET settings_revision = 0")


async def _key(store, name: str) -> None:
    await store.compute_resources.save_connection(
        connection_id=name,
        name=name,
        provider_id="existing_ssh",
        configuration={},
        secret_ciphertext="ciphertext",
        masked_summary="configured",
        status="verified",
    )


async def test_settings_for_every_server_and_the_server_for_new_sandboxes_share_a_revision(
    host_pool_db, host_pool_store, hosts
):
    await enrol(host_pool_store, "runner-a", hosts, slots_total=2)

    longer = {"agent_timeout_s": 9000}
    assert await save_settings(host_pool_store, "servers", longer, reviewed=0) == 1
    await hosts.set_active_runner_host(host="runner-a", **BY_ADMIN)
    await hosts.set_active_runner_host(host="runner-a", **BY_ADMIN)
    assert await save_settings(host_pool_store, "servers", longer, reviewed=2) == 2
    assert await save_settings(host_pool_store, "servers", dict.fromkeys(longer), reviewed=2) == 3
    await hosts.set_active_runner_host(host=None, **BY_ADMIN)

    records = await _recorded(
        host_pool_db, "agent.host_settings.set", "agent.runner_host.set_active"
    )
    assert [(row["details"]["revision"], row["details"]["changes"]) for row in records] == [
        (1, {"agent_timeout_s": {"previous": None, "value": 9000}}),
        (2, {"active_host": {"previous": None, "value": "runner-a"}}),
        (3, {"agent_timeout_s": {"previous": 9000, "value": None}}),
        (4, {"active_host": {"previous": "runner-a", "value": None}}),
    ]
    pool = await pool_snapshot(partial_storage(host_pool=hosts))
    assert (pool.host_settings_revision, pool.host_settings, pool.active_host) == (4, {}, None)


async def test_a_servers_settings_and_its_turns_at_once_share_a_revision(
    host_pool_db, host_pool_store, hosts
):
    for name in ("runner-a", "runner-b"):
        await enrol(host_pool_store, name, hosts, slots_total=2)
    await _from_zero(host_pool_db)

    await hosts.set_runner_host_settings(
        host="runner-a", changes={"agent_timeout_s": 7200}, **BY_ADMIN
    )
    await hosts.set_host_slots_desired(host="runner-a", slots=4, **BY_ADMIN)
    await hosts.set_host_slots_desired(host="runner-a", slots=4, **BY_ADMIN)
    await hosts.set_host_slots_desired(host="runner-a", slots=None, **BY_ADMIN)

    records = await _recorded(
        host_pool_db, "agent.runner_host.set_settings", "agent.runner_host.set_slots"
    )
    assert [(row["details"]["revision"], row["details"]["changes"]) for row in records] == [
        (1, {"agent_timeout_s": {"previous": None, "value": 7200}}),
        (2, {"slots": {"previous": None, "value": 4}}),
        (3, {"slots": {"previous": 4, "value": None}}),
    ]
    pool = await pool_snapshot(partial_storage(host_pool=hosts))
    assert {host.host: host.settings_revision for host in pool.hosts} == {
        "runner-a": 3,
        "runner-b": 0,
    }


async def test_clearing_a_setting_nobody_saved_changes_nothing(
    host_pool_db, host_pool_store, hosts
):
    await enrol(host_pool_store, "runner-a", hosts, slots_total=2)
    saved = (
        "SELECT to_jsonb(p)::text || to_jsonb(h)::text "
        "FROM agent_runner_policy p, agent_runner_hosts h"
    )
    before = await host_pool_db.fetchval(saved)

    await save_settings(host_pool_store, "servers", {"agent_timeout_s": None}, reviewed=0)
    assert await hosts.set_runner_host_settings(
        host="runner-a", changes={"agent_timeout_s": None}, **BY_ADMIN
    )

    assert await host_pool_db.fetchval(saved) == before
    assert (
        await _recorded(host_pool_db, "agent.host_settings.set", "agent.runner_host.set_settings")
        == []
    )


async def test_values_imported_from_a_server_are_recorded_as_the_services_own_change(
    host_pool_db, hosts
):
    credential = hash_secret("legacy")
    for name in ("runner-a", "runner-b"):
        await hosts.register_host(host=name, credential_hash=credential)
    await _from_zero(host_pool_db)
    local = {**default_values(), "agent_timeout_s": 10800}

    for name, values in (("runner-a", local), ("runner-b", default_values()), ("runner-a", local)):
        await hosts.record_host_heartbeat(
            host=name, credential_hash=credential, settings_local=values
        )

    [record] = await _recorded(host_pool_db, "agent.runner_host.set_settings")
    assert record == {
        "actor_id": "service:host-settings-import",
        "actor_type": "service",
        "details": {
            "host": "runner-a",
            "revision": 1,
            "changes": {"agent_timeout_s": {"previous": None, "value": 10800}},
        },
    }
    revisions = {row["host"]: row["settings_revision"] for row in await hosts.list_runner_hosts()}
    assert revisions == {"runner-a": 1, "runner-b": 0}


async def test_enrolling_a_server_again_keeps_its_values_and_their_revision(
    host_pool_db, host_pool_store, hosts
):
    await enrol(host_pool_store, "runner-a", hosts, slots_total=2)
    await _from_zero(host_pool_db)
    await hosts.set_host_slots_desired(host="runner-a", slots=4, **BY_ADMIN)

    await enrol(host_pool_store, "runner-a", hosts, slots_total=2)

    row = await hosts.get_host(host="runner-a")
    assert (row["slots_desired"], row["settings_revision"]) == (4, 1)


async def test_the_compute_defaults_share_a_revision(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    for name in ("key-a", "key-b"):
        await _key(host_pool_store, name)
    again = {**_SETUP, "request": {**_SETUP["request"], "request_id": "second"}}
    changed = {**again, "request": {**again["request"], "slots": 3}}

    assert await repo.set_sign_in_key("key-a", **BY_ADMIN) == 1
    assert await repo.set_provider_defaults("cloudlab", {"project": "lab"}, **BY_ADMIN) == 2
    await repo.save_setup_request(_SETUP, **BY_ADMIN)
    # A run with the same values names itself in the saved request, and changes none of them.
    await repo.save_setup_request(again, **BY_ADMIN)
    assert (await repo.provider_defaults("automatic_setup"))["request"]["request_id"] == "second"
    await repo.save_setup_request(changed, **BY_ADMIN)
    assert await repo.set_sign_in_key("key-a", **BY_ADMIN) == 4
    assert await repo.compute_defaults_revision() == 4

    records = await _recorded(
        host_pool_db,
        "agent.compute.ssh_key.set",
        "agent.compute.cloudlab_defaults.set",
        "agent.compute.server_setup.set",
    )
    assert [(row["details"]["revision"], row["details"]["changes"]) for row in records] == [
        (1, {"ssh_connection_id": {"previous": None, "value": "key-a"}}),
        (2, {"cloudlab.project": {"previous": "", "value": "lab"}}),
        (
            3,
            {
                "server_setup.control.address": {"previous": None, "value": "control.example"},
                "server_setup.control.connection_id": {"previous": None, "value": "key-a"},
                "server_setup.dns_server": {"previous": None, "value": "192.0.2.53"},
            },
        ),
        (4, {"server_setup.slots": {"previous": 2, "value": 3}}),
    ]


async def test_a_finished_setup_changes_no_value(host_pool_store):
    repo = host_pool_store.compute_resources
    await _key(host_pool_store, "key-a")
    await repo.save_setup_request(_SETUP, **BY_ADMIN)

    await repo.activate_automatic_profiles(
        profile_ids=[], request_id="first", request_fingerprint="fingerprint"
    )

    assert (await repo.provider_defaults("automatic_setup"))["completed"] is True
    assert await repo.compute_defaults_revision() == 1


async def test_provider_defaults_reviewed_before_another_change_do_not_undo_it(host_pool_store):
    repo = host_pool_store.compute_resources
    read = {"project": "research", "duration": 12}
    reviewed = await repo.set_provider_defaults("cloudlab", read, **BY_ADMIN)
    theirs = {**read, "project": "teaching"}
    await repo.set_provider_defaults("cloudlab", theirs, expected_revision=reviewed, **BY_ADMIN)

    mine = {**read, "duration": 24}
    with pytest.raises(StorageConflict) as conflict:
        await repo.set_provider_defaults("cloudlab", mine, expected_revision=reviewed, **BY_ADMIN)

    assert conflict.value.code is ConflictCode.REVISION_CONFLICT
    assert await repo.provider_defaults("cloudlab") == theirs
    # The other provider's form is no part of it, although they share the revision.
    other = {"network": "test"}
    await repo.set_provider_defaults("chameleon", other, expected_revision=reviewed, **BY_ADMIN)
    # A client that names no revision replaces them whatever they are.
    await repo.set_provider_defaults("cloudlab", mine, **BY_ADMIN)
    assert await repo.provider_defaults("cloudlab") == mine

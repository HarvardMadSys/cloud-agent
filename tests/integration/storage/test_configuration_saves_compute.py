"""The compute defaults in one save with the rest of the configuration."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.audit import BY_ADMIN
from tests.support.db import wait_for_lock_wait
from tests.support.storage import partial_storage

from cloud_agent.application.compute.compute_setup import AutomaticComputeSetup
from cloud_agent.application.configuration import checked_edits
from cloud_agent.application.configuration_view import setting_history, value_now
from cloud_agent.domain.configuration import ConfigurationChanged, Edit, SettingsRefused
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.settings_pages import settings_of
from cloud_agent.storage._sql.compute_document import ComputeDocument
from cloud_agent.storage._sql.configuration import save_documents

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEN = {"actor_id": "admin:ben", "admin_ip": "192.0.2.7"}
_SETUP = {
    "control": {
        "connection_id": "key-a",
        "address": "control.example",
        "port": 22,
        "username": "deploy",
    },
    "chat_network_pool": "10.200.0.0/16",
    "dns_server": "192.0.2.53",
    "protected_cidrs": ["192.0.2.0/24"],
    "slots": 2,
}


def _setup(compute) -> AutomaticComputeSetup:
    return AutomaticComputeSetup(
        store=partial_storage(compute_resources=compute.repo),
        secrets=SimpleNamespace(configured=False),
        resolver=None,
        tunnels=None,
        release_directory=Path("/nonexistent"),
    )


@pytest.fixture(name="compute")
async def _compute(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    await host_pool_store.settings.seed_settings({})
    for name, status in (("key-a", "verified"), ("key-b", "unverified")):
        await repo.save_connection(
            connection_id=name,
            name=name,
            provider_id="existing_ssh",
            configuration={},
            secret_ciphertext="ciphertext",
            masked_summary="configured",
            status=status,
        )

    async def save(reviewed: int | None, changes: dict[str, Any], *others: Edit, by=BY_ADMIN):
        edits, refused = checked_edits([Edit("compute", changes, None, reviewed), *others])
        saved = await host_pool_store.configuration.save(edits, refused=refused, **by)
        return saved[0].revision

    async def refused(reviewed: int | None, changes: dict[str, Any], *others: Edit):
        with pytest.raises(SettingsRefused) as raised:
            await save(reviewed, changes, *others)
        return {one.key: one.message for one in raised.value.refusals}

    async def stored() -> dict[str, Any]:
        return json.loads(
            await host_pool_db.fetchval("SELECT compute_defaults FROM agent_runner_policy")
        )

    async def recorded() -> list[tuple[str, dict[str, Any]]]:
        rows = await host_pool_db.fetch(
            "SELECT action, details::text FROM agent_admin_audit_log ORDER BY id"
        )
        return [(row["action"], json.loads(row["details"])) for row in rows]

    yield SimpleNamespace(
        db=host_pool_db,
        store=host_pool_store,
        repo=repo,
        save=save,
        refused=refused,
        stored=stored,
        recorded=recorded,
    )


async def test_one_part_keeps_its_action_and_several_have_one_record(compute):
    assert await compute.save(0, {"cloudlab.project": "lab"}) == 1
    changes = {"cloudlab.duration": 16, "chameleon.duration": 48, "ssh_connection_id": "key-a"}
    assert await compute.save(1, changes) == 2

    assert await compute.stored() == {
        "cloudlab": {"project": "lab", "duration": 16},
        "chameleon": {"duration": 48},
        "ssh_connection_id": "key-a",
    }
    assert await compute.recorded() == [
        (
            "agent.compute.cloudlab_defaults.set",
            {"revision": 1, "changes": {"cloudlab.project": {"previous": "", "value": "lab"}}},
        ),
        (
            "agent.compute.defaults.set",
            {
                "revision": 2,
                "changes": {
                    "chameleon.duration": {"previous": 24, "value": 48},
                    "cloudlab.duration": {"previous": 4, "value": 16},
                    "ssh_connection_id": {"previous": None, "value": "key-a"},
                },
            },
        ),
    ]


async def test_what_does_not_go_together_is_refused_with_every_other_mistake(compute):
    await compute.save(0, {"server_setup.chat_network_pool": "10.200.0.0/16"})
    values = {f"server_setup.{path}": _SETUP[path] for path in ("slots",)}
    values |= {
        "server_setup.control.address": "control.example",
        "server_setup.control.username": "deploy",
        "server_setup.protected_cidrs": "192.0.2.0/24",
        "server_setup.dns_server": "10.200.0.1",
    }
    # The pool was saved before, and the other half of the pair is named.
    assert await compute.refused(1, values) == {
        "server_setup.dns_server": "The DNS server must be outside the sandbox networks."
    }
    both = await compute.refused(
        1,
        {"chameleon.image": "a b\\n", "ssh_connection_id": "gone"},
        Edit("servers", {"sandbox_memory_mib": 1}, None, 0),
    )
    assert set(both) == {"chameleon.image", "ssh_connection_id", "sandbox_memory_mib"}
    assert (await compute.repo.compute_defaults_revision()) == 1


async def test_only_a_change_of_the_same_setting_is_a_conflict(compute):
    await compute.save(0, {"cloudlab.duration": 16})
    await compute.repo.set_provider_defaults(
        "cloudlab", {"project": "theirs", "duration": 16}, **_BEN
    )
    assert await compute.save(1, {"cloudlab.duration": 20, "chameleon.flavor": "vm"}) == 3
    with pytest.raises(ConfigurationChanged) as raised:
        await compute.save(1, {"cloudlab.project": "mine", "cloudlab.duration": 20})
    [conflict] = raised.value.conflicts
    assert (conflict.key, conflict.value, conflict.by) == (
        "cloudlab.project",
        "theirs",
        "admin:ben",
    )
    # A list is told as it is entered.
    await compute.save(3, {"chameleon.node_types": "a, b"})
    with pytest.raises(ConfigurationChanged) as raised:
        await compute.save(3, {"chameleon.node_types": "c"})
    assert [one.value for one in raised.value.conflicts] == ["a, b"]


async def test_the_ssh_key_is_not_cleared_while_auto_scaling_is_on(compute):
    revision = await compute.save(0, {"ssh_connection_id": "key-a"})
    await compute.db.execute("UPDATE agent_cloudlab_autoscaling_policy SET enabled=TRUE")

    assert await compute.refused(revision, {"ssh_connection_id": None}) == {
        "ssh_connection_id": "Auto-scaling is on and signs in with this SSH key. Choose another "
        "or turn auto-scaling off first."
    }

    assert (await compute.stored())["ssh_connection_id"] == "key-a"
    await compute.db.execute("UPDATE agent_cloudlab_autoscaling_policy SET enabled=FALSE")
    assert await compute.save(revision, {"ssh_connection_id": None}) == revision + 1


@pytest.mark.parametrize(
    ("changes", "back"),
    [
        ({"slots": 4}, {"slots": 2}),
        ({"dns_server": None}, {"dns_server": "192.0.2.53"}),
        # The run had what is the default too.
        ({"slots": 4}, {"slots": None}),
        ({"control.port": 2222}, {"control.port": None}),
    ],
)
async def test_an_interrupted_run_is_offered_again_once_its_values_are_back(compute, changes, back):
    run = {"request": {"request_id": "first", **_SETUP}, "source_commit": None}
    await compute.repo.save_setup_request(run, **BY_ADMIN)
    setup = _setup(compute)
    assert (await setup.read_status())["pending_request_id"] == "first"

    revision = await compute.save(None, {f"server_setup.{key}": to for key, to in changes.items()})
    status = await setup.read_status()
    assert (status["values_changed"], status["pending_request_id"]) == (True, None)
    # The next run names its own key.
    assert "connection_id" not in status["defaults"]["control"]

    await compute.save(revision, {f"server_setup.{key}": to for key, to in back.items()})
    status = await setup.read_status()
    assert (status["values_changed"], status["pending_request_id"]) == (False, "first")


async def test_setup_values_start_nothing_and_a_run_replaces_them(compute):
    run = {"request": {"request_id": "first", **_SETUP}, "source_commit": "a" * 40}
    await compute.repo.save_setup_request(run, **BY_ADMIN)
    before = await compute.repo.compute_defaults_revision()

    await compute.save(before, {"server_setup.slots": 4})

    setup = await compute.repo.provider_defaults("automatic_setup")
    # What the run was given stays, since the run is recognised by it.
    assert setup["request"] == run["request"]
    assert setup["values"]["slots"] == 4
    [current] = [
        one for one in (await compute.store.configuration.read())[0] if one.document == "compute"
    ]
    assert current.values["server_setup.slots"] == 4
    assert current.values["server_setup.dns_server"] == "192.0.2.53"

    again = {**run, "request": {**run["request"], "request_id": "second", "slots": 4}}
    await compute.repo.save_setup_request(again, **BY_ADMIN)
    assert await compute.repo.provider_defaults("automatic_setup") == again
    # The run changed no value.
    assert await compute.repo.compute_defaults_revision() == before + 1


async def test_a_run_does_not_replace_what_was_saved_since_its_form_opened(compute):
    run = {"request": {"request_id": "first", **_SETUP}, "source_commit": None}
    await compute.repo.save_setup_request(run, reviewed_revision=0, **BY_ADMIN)
    opened = await compute.repo.compute_defaults_revision()
    theirs = {
        "server_setup.slots": 4,
        "server_setup.protected_cidrs": "192.0.2.0/24, 198.51.100.0/24",
    }
    await compute.save(opened, {**theirs, "cloudlab.project": "lab"}, by=_BEN)
    before = await compute.stored()

    mine = {
        **run,
        "request": {
            **run["request"],
            "request_id": "second",
            "slots": 3,
            # The run names another key than the last one, which nobody reviews.
            "control": {**_SETUP["control"], "connection_id": "key-b"},
        },
    }
    # The run asks before it signs in to a machine, and is asked again where it saves.
    asked = {"saved": mine, "reviewed_revision": opened}
    for refused in (
        compute.repo.compare_setup_request(**asked),
        compute.repo.save_setup_request(**asked, **BY_ADMIN),
    ):
        with pytest.raises(ConfigurationChanged) as raised:
            await refused
        # Each value that somebody else changed, as it is now. Nothing was saved.
        told = {one.key: (one.value, one.revision, one.by) for one in raised.value.conflicts}
        assert told == {key: (value, opened + 1, "admin:ben") for key, value in theirs.items()}
        assert await compute.stored() == before
    await compute.repo.compare_setup_request(mine, reviewed_revision=opened + 1)
    assert await compute.stored() == before

    await compute.repo.save_setup_request(mine, reviewed_revision=opened + 1, **BY_ADMIN)
    assert (await compute.stored())["automatic_setup"] == mine


async def test_a_run_is_not_asked_about_the_ssh_key_of_another_run(compute):
    """No page shows which key is saved, so nobody can answer for it."""

    def named(key: str) -> dict:
        control = {**_SETUP["control"], "connection_id": key}
        request = {"request_id": key, **_SETUP, "control": control}
        return {"request": request, "source_commit": None}

    opened = await compute.repo.compute_defaults_revision()
    await compute.repo.save_setup_request(named("key-a"), reviewed_revision=opened, **_BEN)
    await compute.repo.save_setup_request(named("key-b"), reviewed_revision=opened, **BY_ADMIN)
    assert (await compute.stored())["automatic_setup"] == named("key-b")


async def test_a_run_waits_for_a_save_and_then_sees_it(compute):
    run = {"request": {"request_id": "first", **_SETUP}, "source_commit": None}
    await compute.repo.save_setup_request(run, **BY_ADMIN)
    opened = await compute.repo.compute_defaults_revision()
    edit = Edit("compute", {"server_setup.slots": 4}, None, opened)
    async with compute.db.acquire() as other, other.transaction():
        await save_documents(other, [ComputeDocument(edit)], **_BEN)
        mine = {**run, "request": {**run["request"], "request_id": "second", "slots": 3}}
        started = asyncio.create_task(
            compute.repo.save_setup_request(mine, reviewed_revision=opened, **BY_ADMIN)
        )
        await wait_for_lock_wait(compute.db, "pg_advisory_xact_lock")
        assert not started.done()
    with pytest.raises(ConfigurationChanged) as raised:
        await asyncio.wait_for(started, 10)
    assert [(one.key, one.value) for one in raised.value.conflicts] == [("server_setup.slots", 4)]
    setup = await compute.repo.provider_defaults("automatic_setup")
    assert (setup["request"]["request_id"], setup["values"]["slots"]) == ("first", 4)


async def test_a_cleared_value_does_not_come_back_from_the_last_run(compute):
    run = {"request": {"request_id": "first", **_SETUP}, "source_commit": None}
    await compute.repo.save_setup_request(run, **BY_ADMIN)
    cleared = {"server_setup.dns_server": None, "server_setup.control.address": None}
    await compute.save(None, cleared)

    status = await _setup(compute).read_status()

    kept = {key: value for key, value in _SETUP.items() if key != "dns_server"}
    # An open page of the release before reads the address as a text.
    control = {"address": "", "port": 22, "username": "deploy"}
    assert status["defaults"] == {**kept, "control": control}


async def test_a_value_is_stored_also_when_it_is_the_default(compute):
    """Null returns to the default, and then nothing is stored."""
    assert await compute.save(0, {"cloudlab.duration": 4}) == 0
    assert (await compute.stored())["cloudlab"] == {"duration": 4}
    assert await compute.save(0, {"cloudlab.duration": None, "chameleon.duration": 24}) == 0
    assert await compute.stored() == {"cloudlab": {}, "chameleon": {"duration": 24}}
    assert await compute.recorded() == []


async def test_values_saved_before_the_first_run_are_what_it_starts_from(compute, monkeypatch):
    monkeypatch.setenv("AGENT_CONTROL_PLANE_SSH_HOST", "service-node.example.org")
    setup = _setup(compute)

    await compute.save(0, {"server_setup.slots": 5, "server_setup.dns_server": "192.0.2.53"})

    status = await setup.read_status()
    assert status["machine_defaults"] == {
        "control": {"address": "service-node.example.org"},
        "slots": 5,
        "dns_server": "192.0.2.53",
    }
    assert "defaults" not in status
    machine = {
        "server_setup.control.address": "control.example",
        "server_setup.control.username": "deploy",
    }
    await compute.save(1, machine)
    assert (await setup.read_status())["machine_defaults"]["control"] == {
        "address": "control.example",
        "username": "deploy",
    }


async def test_a_stored_value_a_model_refuses_is_named_and_replaced(compute):
    await compute.db.execute(
        """UPDATE agent_runner_policy
           SET compute_defaults = '{"cloudlab": {"duration": 900, "project": "lab"}}'"""
    )
    [current] = [
        one for one in (await compute.store.configuration.read())[0] if one.document == "compute"
    ]
    assert set(current.problems) == {"cloudlab.duration"}
    assert set(await compute.refused(0, {"cloudlab.project": "new"})) == {"cloudlab.duration"}
    assert await compute.save(0, {"chameleon.flavor": "vm"}) == 1
    assert await compute.save(1, {"cloudlab.duration": 24}) == 2


async def test_records_of_an_earlier_release_are_read_by_the_present_names(compute):
    for action, target, changes in (
        ("cloudlab_defaults", "cloudlab_defaults", {"duration": {"previous": 4, "value": 16}}),
        ("server_setup", "server_setup", {"control.port": {"previous": 22, "value": 2222}}),
    ):
        await compute.db.execute(
            """INSERT INTO agent_admin_audit_log
                   (action, actor_id, admin_ip, target_type, target_id, details, success, outcome)
               VALUES ($1, 'admin:ada', '192.0.2.1', 'setting', $2, $3::jsonb, TRUE, 'applied')""",
            f"agent.compute.{action}.set",
            target,
            json.dumps({"changes": changes}),
        )
    await compute.save(0, {"chameleon.duration": 48})
    read = compute.store.configuration.history

    async def keys(key: str | None) -> list[str]:
        _, saves = await read(place=("compute", None), key=key, before_id=None, limit=10)
        return [change.key for save in saves for change in save.changes]

    assert await keys(None) == [
        "chameleon.duration",
        "server_setup.control.port",
        "cloudlab.duration",
    ]
    assert await keys("cloudlab.duration") == ["cloudlab.duration"]
    assert await keys("chameleon.duration") == ["chameleon.duration"]


async def test_the_history_of_a_list_tells_it_as_it_is_entered(compute):
    key, place = "chameleon.node_types", ("compute", None)
    await compute.save(0, {key: "a, b"})
    await compute.save(1, {key: "c"})
    current, saves = await compute.store.configuration.history(
        place=place, key=key, before_id=None, limit=10
    )
    changes = setting_history(place, key, value_now(current, key), saves, newest=True, oldest=True)
    assert [(one.previous, one.value, one.in_use) for one in changes] == [
        ("a, b", "c", True),
        (settings_of("compute")[key].default, "a, b", False),
    ]


async def test_auto_scaling_keeps_a_checked_key(compute):
    await compute.save(0, {"ssh_connection_id": "key-a"})
    await compute.db.execute(
        "INSERT INTO agent_cloudlab_autoscaling_policy (id, enabled) VALUES (TRUE, TRUE) "
        "ON CONFLICT (id) DO UPDATE SET enabled = TRUE"
    )
    assert set(await compute.refused(1, {"ssh_connection_id": "key-b"})) == {"ssh_connection_id"}
    with pytest.raises(StorageConflict) as raised:
        await compute.repo.set_sign_in_key("key-b", **BY_ADMIN)
    assert raised.value.code is ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED

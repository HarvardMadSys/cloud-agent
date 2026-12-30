"""Many editors over several documents, beside heartbeats, claims and autoscaling."""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
from collections import defaultdict
from typing import Any

import asyncpg
import pytest
from tests.support.audit import BY_ADMIN
from tests.support.compute_resources import SLOT_CAPACITY, autoscaling_slot_member
from tests.support.db import wait_for_lock_wait
from tests.support.host_pool import claim_job, create_job, enrol

from cloud_agent.domain.audit import SENSITIVE_ACTIONS
from cloud_agent.domain.configuration import ConfigurationChanged, Edit
from cloud_agent.storage._sql.runner_policy import lock_runner_policy

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_EDITORS, _SAVES = 6, 15

#: Whose records each action is, but for those of one server.
_PLACE_OF = {
    "agent.settings.update": ("application", None),
    "agent.host_settings.set": ("servers", None),
    "agent.runner_host.set_active": ("servers", None),
    "agent.sandbox_archive_settings.set": ("sandbox-archive", None),
    "agent.compute.cloudlab_defaults.set": ("compute", None),
}

#: The setting everybody edits in each document, with the server, and the values it can have.
_PLACES = {
    ("application", None): "accounts.signup_per_hour",
    ("servers", None): "sandbox_memory_mib",
    ("sandbox-archive", None): "max_archive_bytes",
    ("compute", None): "cloudlab.duration",
    ("server", "cedar"): "agent_timeout_s",
    ("server", "birch"): "slots",
    # Autoscaling sets this one's turns at once meanwhile.
    ("server", "pooled"): "agent_timeout_s",
}
_RANGES = {
    "accounts.signup_per_hour": (1, 1000),
    "slots": (2, 128),
    "cloudlab.duration": (1, 168),
    "max_archive_bytes": (8 * 1024**2, 4 * 1024**3),
}

_SEEN_SQL = {
    "application": 'SELECT revision, "values" ->> $1 AS value FROM agent_settings',
    "servers": "SELECT host_settings_revision AS revision, host_settings ->> $1 AS value "
    "FROM agent_runner_policy",
    "sandbox-archive": "SELECT sandbox_archive_revision AS revision, "
    "COALESCE(sandbox_archive_settings ->> $1, '2147483648') AS value FROM agent_runner_policy",
    "compute": "SELECT compute_defaults_revision AS revision, "
    "COALESCE(compute_defaults #>> string_to_array($1, '.'), '4') AS value "
    "FROM agent_runner_policy",
    "server": "SELECT settings_revision AS revision, CASE $1 WHEN 'slots' THEN slots_desired::text "
    "ELSE settings_desired ->> $1 END AS value FROM agent_runner_hosts WHERE host = $2",
}


async def _seen(db, place) -> tuple[int, int | None]:
    """What a page reads of one setting: the document's revision and the value, without a lock."""
    document, host = place
    row = await db.fetchrow(_SEEN_SQL[document], _PLACES[place], *([host] if host else []))
    return row["revision"], None if row["value"] is None else int(row["value"])


async def test_no_change_is_lost_and_nobody_waits_for_ever(host_pool_db, host_pool_store, hosts):
    db, store = host_pool_db, host_pool_store
    allocation, sampled_at = await autoscaling_slot_member(db, store, hosts, name="pooled")
    for name in ("cedar", "birch"):
        await enrol(store, name, hosts, slots_total=4)
    await store.settings.seed_settings({"accounts.signup_per_hour": 1})
    first = {place: await _seen(db, place) for place in _PLACES}
    done = asyncio.Event()
    claimed = scaled = conflicts = 0
    #: The editor of each save, the value it had seen and its own, by place and the new revision.
    saves: dict[Any, list[tuple[str, int | None, int]]] = defaultdict(list)

    async def editor(number: int) -> None:
        nonlocal conflicts
        chance, who = random.Random(number), f"admin:{number}"
        for _ in range(_SAVES):
            chosen = chance.sample(list(_PLACES), chance.randint(1, 4))
            while True:
                seen = {place: await _seen(db, place) for place in chosen}
                wanted = {
                    place: chance.randint(*_RANGES.get(_PLACES[place], (600, 9000)))
                    for place in chosen
                }
                edits = [
                    Edit(place[0], {_PLACES[place]: wanted[place]}, place[1], seen[place][0])
                    for place in chosen
                ]
                try:
                    saved = await store.configuration.save(
                        edits, actor_id=who, admin_ip="192.0.2.1"
                    )
                except ConfigurationChanged:
                    conflicts += 1
                    continue
                break
            for one in saved:
                place = (one.document, one.host)
                saves[place, one.revision].append((who, seen[place][1], wanted[place]))

    async def repeat(action) -> None:
        while not done.is_set():
            await action()
            await asyncio.sleep(0.002)

    async def beat() -> None:
        for host in ("cedar", "birch", "pooled"):
            await hosts.record_host_heartbeat(host=host, settings_applied={"agent_timeout_s": 600})

    async def claim() -> None:
        nonlocal claimed
        await create_job(store)
        for host in ("cedar", "birch"):
            job = await claim_job(store, worker_id=f"w-{host}", lease_ttl_seconds=60, host=host)
            claimed += job is not None

    async def scale() -> None:
        nonlocal scaled
        # A look at the pool that meets a change of the policy fails, and the next pass repeats it.
        with contextlib.suppress(asyncpg.SerializationError):
            await hosts.autoscaling_observation(expected_deployment_sha="")
        result = await store.compute_resources.apply_cloudlab_autoscaling_slot_target(
            expected_revision=0,
            expected_generation=0,
            allocation_id=allocation,
            host="pooled",
            target_slots=6,
            capacity_sampled_at=sampled_at,
            capacity_snapshot=SLOT_CAPACITY,
        )
        # Not while a command has chosen one server for new sandboxes.
        assert result["blocker_code"] in (None, "autoscaling_placement_pinned")
        scaled += result["outcome"] == "ready"

    async def command() -> None:
        await hosts.set_active_runner_host(host="cedar", **BY_ADMIN)
        await hosts.set_active_runner_host(host=None, **BY_ADMIN)
        await hosts.set_host_slots_desired(host="cedar", slots=4, **BY_ADMIN)
        await hosts.set_host_slots_desired(host="cedar", slots=None, **BY_ADMIN)
        await store.compute_resources.set_provider_defaults(
            "cloudlab", {"project": f"p{random.randint(1, 9)}"}, **BY_ADMIN
        )

    # A deadlock is an error of one of them.
    async with asyncio.timeout(120), asyncio.TaskGroup() as others:
        for action in (beat, claim, scale, command):
            others.create_task(repeat(action))
        async with asyncio.TaskGroup() as editors:
            for number in range(_EDITORS):
                editors.create_task(editor(number))
        done.set()

    assert claimed
    assert scaled
    assert conflicts, "the editors never met"
    records = defaultdict(list)
    for row in await db.fetch(
        """SELECT action, target_id, actor_id, details::text
           FROM agent_admin_audit_log ORDER BY id"""
    ):
        place = _PLACE_OF.get(row["action"], ("server", row["target_id"]))
        if place in _PLACES:
            details = json.loads(row["details"])
            change = details["changes"].get(_PLACES[place])
            records[place].append((details["revision"], row["actor_id"], change))
    written = 0
    for place, (revision, value) in first.items():
        for number, actor, change in records[place]:
            revision += 1
            assert number == revision, "a revision without a record"
            if change is not None:
                assert change["previous"] == value, "a value nobody recorded was replaced"
                if actor != BY_ADMIN["actor_id"]:
                    # What the editor had seen is what it replaced.
                    assert (actor, value, change["value"]) in saves[place, revision]
                    written += 1
                value = change["value"]
            # A save that wrote nothing found its own value there.
            assert {wanted for _, _, wanted in saves[place, revision]} <= {value}
        assert await _seen(db, place) == (revision, value)
    assert written > _EDITORS * _SAVES


async def test_a_directory_scan_keeps_no_claim_waiting_behind_a_save(
    host_pool_db, host_pool_store, hosts
):
    """The scan holds the application settings while it writes, and a save waits for it."""
    await host_pool_store.settings.seed_settings({"accounts.signup_per_hour": 1})
    async with host_pool_db.acquire() as scan, scan.transaction():
        await scan.fetchrow("SELECT 1 FROM agent_settings WHERE id FOR SHARE")
        save = asyncio.create_task(
            host_pool_store.configuration.save(
                [
                    Edit("servers", {"sandbox_memory_mib": 1024}, None, 0),
                    Edit("application", {"accounts.signup_per_hour": 2}, None, 1),
                ],
                **BY_ADMIN,
            )
        )
        await wait_for_lock_wait(host_pool_db, "agent_settings")
        async with host_pool_db.acquire() as claim, claim.transaction():
            await asyncio.wait_for(lock_runner_policy(claim), timeout=5)
        assert not save.done()
    assert [one.revision for one in await asyncio.wait_for(save, 10)] == [1, 2]


async def test_servers_are_locked_by_name_whatever_the_request_says(
    host_pool_db, host_pool_store, hosts
):
    for name in ("cedar", "birch"):
        await enrol(host_pool_store, name, hosts, slots_total=4)
    hold = "SELECT 1 FROM agent_runner_hosts WHERE host = $1 FOR UPDATE NOWAIT"
    async with host_pool_db.acquire() as other, other.transaction():
        await other.fetchrow(hold, "birch")
        save = asyncio.create_task(
            host_pool_store.configuration.save(
                [Edit("server", {"slots": 8}, name) for name in ("cedar", "birch")], **BY_ADMIN
            )
        )
        await wait_for_lock_wait(host_pool_db, "agent_runner_hosts")
        await other.fetchrow(hold, "cedar")
    assert [one.host for one in await asyncio.wait_for(save, 10)] == ["cedar", "birch"]


@pytest.mark.parametrize(
    "edit",
    [
        Edit("application", {"site.app_name": "Example"}),
        Edit("servers", {"sandbox_memory_mib": 8192}),
        Edit("servers", {"active_host": "birch"}),
        Edit("server", {"agent_timeout_s": 600}, "birch"),
        Edit("server", {"slots": 3}, "birch"),
        Edit("sandbox-archive", {"max_archive_bytes": 4 * 1024**3}),
    ],
    ids=lambda edit: f"{edit.document}: {', '.join(edit.changes)}",
)
async def test_the_overview_lists_each_save_of_one_setting_by_a_person(
    host_pool_db, host_pool_store, hosts, edit
):
    """A save of one setting alone can be recorded under an action of its own."""
    await enrol(host_pool_store, "birch", hosts, slots_total=4)
    await host_pool_store.settings.seed_settings({"site.app_name": "Before"})
    await host_pool_store.configuration.save([edit], **BY_ADMIN)

    action = await host_pool_db.fetchval(
        "SELECT action FROM agent_admin_audit_log ORDER BY id DESC LIMIT 1"
    )
    assert action in SENSITIVE_ACTIONS

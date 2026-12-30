"""Auto-scaling in one save with the rest of the configuration."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.db import wait_for_lock_wait
from tests.support.host_pool import enrol
from tests.support.services import use_services

from cloud_agent import settings
from cloud_agent.api import admin_compute, admin_configuration
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.application.compute.autoscaling_save import with_prepared_pool
from cloud_agent.application.compute.compute_resources import ComputeCommands
from cloud_agent.domain.configuration import Edit
from cloud_agent.ports.external.host_bootstrap import DeploymentProfile
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore
from cloud_agent.storage._sql.autoscaling_document import AutoscalingDocument
from cloud_agent.storage._sql.configuration import save_documents

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_URL = "/admin/agent/configuration"
_FORM = "/admin/agent/compute-autoscaling/cloudlab"
_PARAMETERS = "cloudlab.bindings"
_POOL = {
    "enabled": True,
    "connection_id": "lab",
    "max_hosts": 1,
    "deployment_profiles": "route-a",
    "cloudlab.project": "research",
    "cloudlab.profile_project": "research",
    "cloudlab.profile_name": "one-node",
    "cloudlab.ssh_username": "deploy",
    "cloudlab.node_types": "c6525-25g, r650",
}
#: The same pool with its hardware and template from the defaults of new CloudLab servers.
_FROM_THE_DEFAULTS = {
    "enabled": True,
    "connection_id": "lab",
    "max_hosts": 1,
    "deployment_profiles": "route-a",
}
_ADDRESS = "https://portal.example"
_CLOUDLAB_DEFAULTS = {
    "cloudlab.project": "newproj",
    "cloudlab.duration": 8,
    "cloudlab.profile_project": "newproj",
    "cloudlab.profile_name": "one-node",
    "cloudlab.ssh_username": "deploy",
}


@pytest.fixture(name="admin")
async def _admin(host_pool_db, host_pool_store, hosts, monkeypatch):
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-pool-tests-00001")
    store = host_pool_store
    await enrol(store, "cedar", hosts, slots_total=2)
    revision, encoded = await store.settings.seed_settings(
        settings.encode_changes({"compute.cloudlab_api_url": _ADDRESS})
    )
    settings.apply_settings(revision, encoded)
    for name, provider, status in (
        ("key-a", "existing_ssh", "verified"),
        ("key-b", "existing_ssh", "unverified"),
        ("lab", "cloudlab", "verified"),
        ("chi", "chameleon", "verified"),
    ):
        await store.compute_resources.save_connection(
            connection_id=name,
            name=name,
            provider_id=provider,
            configuration={},
            secret_ciphertext="ciphertext",
            masked_summary="configured",
            status=status,
        )
    await host_pool_db.execute(
        """UPDATE agent_runner_policy SET compute_defaults='{"ssh_connection_id": "key-a"}'"""
    )
    secrets = ComputeSecretStore(store.compute_resources, key="compute-key-for-pool-tests" * 2)
    commands = ComputeCommands(
        store=store,
        registry=build_registry(resolver=secrets, transport=SimpleNamespace()),
        secrets=secrets,
    )
    commands.deployment_profiles = AsyncMock(
        return_value={
            name: DeploymentProfile(
                id=name,
                label=name,
                source_bundle="/test/source.tar",
                source_sha256="a" * 64,
                deployment_sha="b" * 40,
                environment_ref="stored-profile:test:environment",
            )
            for name in ("route-a", "route-b")
        }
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

        async def save(defaults: int | None = None, **documents: tuple[int, dict[str, Any]]):
            """Save, with the defaults of new servers reviewed as they are now, or at ``defaults``."""
            body = [
                {"document": name, "reviewed_revision": reviewed, "changes": changes}
                for name, (reviewed, changes) in documents.items()
            ]
            now = await store.compute_resources.compute_defaults_revision()
            for one in body:
                if one["document"] == "autoscaling":
                    one["defaults_revision"] = now if defaults is None else defaults
            return await client.put(_URL, json={"documents": body})

        async def refused(**documents: tuple[int, dict[str, Any]]) -> dict[str, str]:
            answer = await save(**documents)
            assert answer.status_code == 422, answer.text
            told = answer.json()["detail"]["error"]["settings"]
            assert len({(one["document"], one["key"]) for one in told}) == len(told), told
            return {one["key"]: one["message"] for one in told}

        async def shown() -> dict[str, Any]:
            document = (await client.get(_URL)).json()["documents"]["autoscaling"]
            return {
                "revision": document["revision"],
                **{key: one.get("value") for key, one in document["settings"].items()},
            }

        yield SimpleNamespace(
            client=client,
            db=host_pool_db,
            store=store,
            commands=commands,
            save=save,
            refused=refused,
            shown=shown,
        )
    settings.reset_settings()


async def test_start_on_is_cleared_and_auto_scaling_turned_on_in_one_review(admin):
    await admin.db.execute(
        "UPDATE agent_runner_policy SET active_host='cedar', host_settings_revision=1"
    )
    assert set(await admin.refused(autoscaling=(0, _POOL))) == {"enabled"}

    answer = await admin.save(servers=(1, {"active_host": None}), autoscaling=(0, _POOL))

    assert answer.status_code == 200, answer.text
    assert [one["revision"] for one in answer.json()["documents"]] == [2, 1]
    shown = await admin.shown()
    assert {key: shown[key] for key in _POOL} == _POOL
    # From the defaults of new servers, which the pool keeps from now on.
    assert (shown["revision"], shown["cloudlab.duration"]) == (1, 4)
    form = (await admin.client.get(_FORM)).json()["policy"]
    assert form["configuration"]["node_types"] == ["c6525-25g", "r650"]
    # That a server of the pool registers its own host keys is no setting, so it is not stored.
    assert "host_key_source" not in form["configuration"]
    reserved = await admin.store.compute_resources.list_reserved_deployment_profiles()
    assert reserved == ["route-a"]
    details = json.loads(
        await admin.db.fetchval(
            "SELECT details::text FROM agent_admin_audit_log WHERE action=$1",
            "agent.compute.cloudlab_autoscaling.set",
        )
    )
    assert details["changes"]["cloudlab.project"] == {"previous": None, "value": "research"}


async def test_the_server_for_new_sandboxes_and_auto_scaling_exclude_each_other(admin):
    refused = await admin.refused(servers=(0, {"active_host": "cedar"}), autoscaling=(0, _POOL))
    assert set(refused) == {"enabled"}
    assert (await admin.shown())["revision"] == 0


async def test_a_key_of_the_same_review_is_the_one_that_must_be_checked(admin):
    compute = (0, {"ssh_connection_id": "key-b"})
    refused = await admin.refused(compute=compute, autoscaling=(0, _POOL))
    assert set(refused) == {"ssh_connection_id"}
    await admin.db.execute("UPDATE agent_runner_policy SET compute_defaults='{}'")
    compute = (0, {"ssh_connection_id": "key-a"})
    assert (await admin.save(compute=compute, autoscaling=(0, _POOL))).status_code == 200


@pytest.mark.parametrize(
    ("changes", "at"),
    [
        ({"min_hosts": 2}, "min_hosts"),
        ({"max_hosts": 2}, "deployment_profiles"),
        ({"max_hosts": 9}, "max_hosts"),
        ({"connection_id": None}, "connection_id"),
        ({"connection_id": "chi"}, "connection_id"),
        ({"deployment_profiles": "route-a, gone"}, "deployment_profiles"),
        ({"deployment_profiles": "route-a, route-a"}, "deployment_profiles"),
        ({"renewal_policy.enabled": True}, "renewal_policy.reason"),
        (
            {"renewal_policy.renew_before_seconds": 60},
            "renewal_policy.renew_before_seconds",
        ),
        ({"cloudlab.node_types": "r650, a b"}, "cloudlab.node_types"),
        ({"cloudlab.node_types": "r650, r650"}, "cloudlab.node_types"),
        ({"cloudlab.ssh_username": "a b"}, "cloudlab.ssh_username"),
        ({"cloudlab.node_type_binding": "1st"}, "cloudlab.node_type_binding"),
        ({"cloudlab.bindings": "[1]"}, "cloudlab.bindings"),
        ({"sandbox_storage_path": "relative"}, "sandbox_storage_path"),
        ({"provider_id": "aws"}, "provider_id"),
    ],
)
async def test_what_does_not_fit_is_refused_at_its_setting(admin, changes, at):
    refused = await admin.refused(autoscaling=(0, {**_POOL, **changes}))
    assert set(refused) == {at}
    assert (await admin.shown())["revision"] == 0


async def test_only_a_change_of_the_same_setting_is_a_conflict_while_the_pool_is_off(admin):
    await admin.save(autoscaling=(0, {**_POOL, "enabled": False}))
    form = (await admin.client.get(_FORM)).json()["policy"]
    revision = form.pop("revision")
    theirs = {**form, "cooldown_seconds": 900}
    saved = await admin.client.put(_FORM, json={"expected_revision": revision, "policy": theirs})
    assert saved.status_code == 200, saved.text

    answer = await admin.save(autoscaling=(1, {"scale_down_idle_seconds": 7200}))
    assert answer.status_code == 200, answer.text
    shown = await admin.shown()
    assert (shown["cooldown_seconds"], shown["scale_down_idle_seconds"]) == (900, 7200)

    answer = await admin.save(autoscaling=(1, {"cooldown_seconds": 60}))
    assert answer.status_code == 409
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (conflict["key"], conflict["value"], conflict["by"]) == (
        "cooldown_seconds",
        900,
        "admin:ada",
    )
    # The form replaces the whole policy, so any save in between refuses it.
    stale = await admin.client.put(_FORM, json={"expected_revision": 2, "policy": theirs})
    assert stale.status_code == 409


def _during_the_preparation(admin, act):
    """Do ``act`` once while a save is prepared; how often it was prepared."""
    setups = admin.commands.deployment_profiles.return_value
    calls = 0

    async def slow():
        nonlocal calls
        calls += 1
        if calls == 1:
            await act(setups)
        return setups

    admin.commands.deployment_profiles = slow
    return lambda: calls


@pytest.mark.parametrize(
    ("on", "mine"),
    [
        (False, {"cooldown_seconds": 60, "deployment_profiles": "route-b"}),
        (True, {"cooldown_seconds": 60}),
    ],
)
async def test_a_policy_saved_during_the_preparation_is_prepared_again(admin, on, mine):
    await admin.save(autoscaling=(0, {**_POOL, "enabled": on}))
    policy = (await admin.client.get(_FORM)).json()["policy"]
    policy.pop("revision")

    async def somebody_saves(setups):
        await admin.store.compute_resources.update_cloudlab_autoscaling(
            expected_revision=1,
            policy={**policy, "min_hosts": 1},
            profile_snapshots={"route-a": setups["route-a"].model_dump(mode="json")},
            actor_id="admin:ben",
            admin_ip="192.0.2.7",
        )

    calls = _during_the_preparation(admin, somebody_saves)
    answer = await admin.save(autoscaling=(1, mine))
    shown = await admin.shown()
    assert (calls(), shown["min_hosts"]) == (2, 1)
    if on:
        # It is compared with what was saved in between, too.
        assert _besides(answer) == ("cooldown_seconds", [("min_hosts", 0, 1, "admin:ben")])
    else:
        assert (answer.status_code, shown["cooldown_seconds"]) == (200, 60), answer.text


async def test_defaults_saved_during_the_preparation_are_compared_as_well(admin):
    assert (await admin.save(compute=(0, _CLOUDLAB_DEFAULTS))).status_code == 200

    async def somebody_saves(_setups):
        answer = await admin.save(compute=(1, {"cloudlab.project": "theirs"}))
        assert answer.status_code == 200, answer.text

    calls = _during_the_preparation(admin, somebody_saves)
    answer = await admin.save(autoscaling=(0, _FROM_THE_DEFAULTS))
    assert (answer.status_code, calls()) == (409, 2), answer.text
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert [(one["key"], one["value"]) for one in conflict["also_changed"]] == [
        ("cloudlab.project", "theirs")
    ]
    assert (await admin.save(autoscaling=(0, _FROM_THE_DEFAULTS))).status_code == 200
    assert (await _configuration(admin))["project"] == "theirs"


async def test_the_pool_is_not_turned_on_with_a_token_for_another_address(admin):
    moved = {"compute.cloudlab_api_url": "https://other.example"}
    await admin.save(application=(1, moved))
    refused = await admin.refused(autoscaling=(0, _POOL))
    assert set(refused) == {"connection_id"}
    assert refused["connection_id"].startswith("Enter the token of this account again first")
    # The way back in the same save counts, and so does a change of the address.
    back = {"compute.cloudlab_api_url": _ADDRESS}
    saved = await admin.save(application=(2, back), autoscaling=(0, _POOL))
    assert saved.status_code == 200
    await admin.save(autoscaling=(1, {"enabled": False}))
    refused = await admin.refused(application=(3, moved), autoscaling=(2, {"enabled": True}))
    assert set(refused) == {"connection_id"}


async def test_pausing_asks_nothing_of_the_account(admin):
    await admin.save(autoscaling=(0, _POOL))
    await admin.db.execute(
        "UPDATE agent_compute_connections SET status='unverified' WHERE id='lab'"
    )
    assert set(await admin.refused(autoscaling=(1, {"cooldown_seconds": 60}))) == {"connection_id"}
    assert (await admin.save(autoscaling=(1, {"enabled": False}))).status_code == 200


@pytest.mark.parametrize(
    "broken",
    [
        "UPDATE agent_compute_connections SET status='unverified' WHERE id='lab'",
        "UPDATE agent_compute_connections SET status='rejected' WHERE id='key-a'",
        "UPDATE agent_runner_policy SET compute_defaults='{}'",
        None,
    ],
)
async def test_the_pool_is_turned_off_and_stays_off_whatever_is_unusable(admin, broken):
    await admin.save(autoscaling=(0, _POOL))
    if broken is None:
        admin.commands.deployment_profiles.return_value = {}
    else:
        await admin.db.execute(broken)

    # The answer of a pause was lost, so it is sent again; then other values follow.
    for changes in (
        {"enabled": False},
        {"enabled": False},
        {"enabled": False, "cooldown_seconds": 60, "min_hosts": 1},
        {"scale_down_idle_seconds": 7200, "renewal_policy.enabled": False},
    ):
        revision = (await admin.shown())["revision"]
        answer = await admin.save(autoscaling=(revision, changes))
        assert answer.status_code == 200, answer.text

    policy = (await admin.client.get(_FORM)).json()["policy"]
    for _ in range(2):
        revision = policy.pop("revision")
        answer = await admin.client.put(
            _FORM, json={"expected_revision": revision, "policy": policy}
        )
        assert answer.status_code == 200, answer.text
        policy = answer.json()["policy"]
    assert policy["enabled"] is False
    assert await admin.store.compute_resources.list_reserved_deployment_profiles() == ["route-a"]

    # On again, everything is asked for.
    assert await admin.refused(autoscaling=(policy["revision"], {"enabled": True}))


async def test_off_with_other_values_in_one_save_while_the_account_is_unusable(admin):
    await admin.save(autoscaling=(0, _POOL))
    await admin.db.execute("UPDATE agent_compute_connections SET status='unverified'")
    answer = await admin.save(autoscaling=(1, {"enabled": False, "cooldown_seconds": 60}))
    assert answer.status_code == 200, answer.text
    # What a save newly chooses is checked, also while the pool is off.
    refused = await admin.refused(autoscaling=(2, {"deployment_profiles": "route-a, gone"}))
    assert set(refused) == {"deployment_profiles"}
    answer = await admin.save(autoscaling=(2, {"deployment_profiles": "route-a, route-b"}))
    assert answer.status_code == 200, answer.text


async def test_the_key_and_the_account_stay_while_the_pool_is_on(admin):
    compute = (0, {"ssh_connection_id": None})
    # Turned on by the same save.
    refused = await admin.refused(compute=compute, autoscaling=(0, _POOL))
    assert "ssh_connection_id" in refused
    await admin.save(autoscaling=(0, _POOL))
    assert set(await admin.refused(compute=compute)) == {"ssh_connection_id"}
    assert set(await admin.refused(autoscaling=(1, {"connection_id": None}))) == {"connection_id"}
    refused = await admin.refused(autoscaling=(1, {"deployment_profiles": None}))
    assert set(refused) == {"deployment_profiles"}
    for path in (
        "/admin/agent/compute-connections/lab",
        "/admin/agent/compute-connections/key-a",
    ):
        answer = await admin.client.request("DELETE", path, json={"expected_revision": 1})
        assert answer.status_code == 409, answer.text

    off = (1, {"enabled": False})
    assert (await admin.save(compute=compute, autoscaling=off)).status_code == 200


async def test_another_provider_starts_with_its_own_fields(admin):
    await admin.save(autoscaling=(0, _POOL))
    changes = {
        "provider_id": "chameleon",
        "connection_id": "chi",
        "cloudlab.node_types": None,
        "cloudlab.ssh_username": None,
    }
    answer = await admin.save(autoscaling=(1, changes))
    assert answer.status_code == 200, answer.text
    form = (await admin.client.get(_FORM)).json()["policy"]["configuration"]
    assert "project" not in form and form["ssh_username"] == "cc"


async def test_a_provider_this_deployment_does_not_have_is_refused(admin):
    settings.apply_settings(9, settings.encode_changes({"compute.cloudlab_api_url": ""}))
    await admin.db.execute("UPDATE agent_cloudlab_autoscaling_policy SET provider_id='chameleon'")
    changes = {"provider_id": "cloudlab", "max_hosts": 0}
    assert set(await admin.refused(autoscaling=(0, changes))) == {"provider_id"}


async def test_the_parameters_of_a_template_are_not_recorded(admin):
    await admin.save(autoscaling=(0, {**_POOL, "cloudlab.bindings": '{"token": "hidden"}'}))
    assert json.loads((await admin.shown())["cloudlab.bindings"]) == {"token": "hidden"}
    everything = (await admin.client.get(f"{_URL}/history?document=autoscaling")).json()
    of_it = f"{_URL}/history?document=autoscaling&key=cloudlab.bindings"
    [change] = (await admin.client.get(of_it)).json()["changes"]
    assert (change["secret"], change["previous"], change["value"]) == (True, False, True)
    assert (change["origin"], change["in_use"]) == ("save", True)
    assert {**change, "in_use": None} in everything["changes"]
    assert "hidden" not in json.dumps([change, everything])


async def _configuration(admin) -> dict[str, Any]:
    return (await admin.client.get(_FORM)).json()["policy"]["configuration"]


async def test_the_pool_starts_from_the_defaults_of_the_same_save(admin):
    old = {**_CLOUDLAB_DEFAULTS, "cloudlab.project": "oldproj", "cloudlab.duration": 4}
    assert (await admin.save(compute=(0, old))).status_code == 200

    changed = {"cloudlab.project": "newproj", "cloudlab.duration": 8}
    answer = await admin.save(compute=(1, changed), autoscaling=(0, _FROM_THE_DEFAULTS))

    assert answer.status_code == 200, answer.text
    configuration = await _configuration(admin)
    assert (configuration["project"], configuration["duration"]) == ("newproj", 8)


async def test_the_pool_starts_from_defaults_that_the_same_save_sets_first(admin):
    answer = await admin.save(compute=(0, _CLOUDLAB_DEFAULTS), autoscaling=(0, _FROM_THE_DEFAULTS))
    assert answer.status_code == 200, answer.text
    assert (await _configuration(admin))["project"] == "newproj"


_CHANGED_DEFAULTS = {"cloudlab.duration": 168, "cloudlab.project": "theirs"}


async def _by_the_new_save(admin) -> None:
    answer = await admin.save(compute=(1, _CHANGED_DEFAULTS))
    assert answer.status_code == 200, answer.text


async def _by_the_old_form(admin) -> None:
    form = "/admin/agent/compute-defaults/cloudlab"
    defaults = (await admin.client.get(form)).json()["defaults"]
    changed = {key.partition(".")[2]: value for key, value in _CHANGED_DEFAULTS.items()}
    answer = await admin.client.put(form, json={**defaults, **changed})
    assert answer.status_code == 200, answer.text


@pytest.mark.parametrize("change_defaults", [_by_the_new_save, _by_the_old_form])
@pytest.mark.parametrize("saved_before", [False, True])
async def test_turning_on_with_defaults_that_changed_is_a_conflict(
    admin, change_defaults, saved_before
):
    """Nobody saw the values that the pool would store."""
    await admin.save(compute=(0, {**_CLOUDLAB_DEFAULTS, "cloudlab.duration": 4}))
    turned_on, revision = _FROM_THE_DEFAULTS, 0
    if saved_before:
        # A pool that was never on has no values of its own yet.
        await admin.save(autoscaling=(0, {**_FROM_THE_DEFAULTS, "enabled": False}))
        turned_on, revision = {"enabled": True}, 1
    await change_defaults(admin)

    answer = await admin.save(autoscaling=(revision, turned_on), defaults=1)

    assert answer.status_code == 409, answer.text
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (conflict["key"], conflict["value"]) == ("enabled", False)
    assert [
        (one["document"], one["key"], one["value"], one["by"]) for one in conflict["also_changed"]
    ] == [
        ("compute", "cloudlab.project", "theirs", "admin:ada"),
        ("compute", "cloudlab.duration", 168, "admin:ada"),
    ]
    assert (await admin.shown())["enabled"] is False

    # Reviewed with the values of now.
    again = conflict["defaults_revision"]
    answer = await admin.save(autoscaling=(revision, turned_on), defaults=again)
    assert answer.status_code == 200, answer.text
    configuration = await _configuration(admin)
    assert (configuration["duration"], configuration["project"]) == (168, "theirs")


async def test_a_default_that_is_not_stored_is_no_conflict(admin):
    """The pool has a value of its own, the save sends or sets one, or it is again what it was."""
    await admin.save(compute=(0, {**_CLOUDLAB_DEFAULTS, "cloudlab.duration": 4}))
    # A pool that was on keeps its values while it is off.
    await admin.save(autoscaling=(0, {**_FROM_THE_DEFAULTS, "cloudlab.project": "ours"}))
    await admin.save(autoscaling=(1, {"enabled": False}))
    await admin.save(compute=(1, {**_CHANGED_DEFAULTS, "cloudlab.node_types": ""}))
    answer = await admin.save(autoscaling=(2, {"enabled": True}), defaults=1)
    assert answer.status_code == 200, answer.text
    configuration = await _configuration(admin)
    assert (configuration["duration"], configuration["project"]) == (4, "ours")

    # The other provider has none of its own yet.
    changes = {"provider_id": "chameleon", "connection_id": "chi", "chameleon.duration": 24}
    await admin.save(compute=(2, {"chameleon.duration": 30, "chameleon.ssh_username": "root"}))
    await admin.save(compute=(3, {"chameleon.ssh_username": None}))
    answer = await admin.save(autoscaling=(3, changes), defaults=2)
    assert answer.status_code == 200, answer.text
    assert (await _configuration(admin))["duration"] == 24

    # A change of something else, and turning it off, store none.
    await admin.save(compute=(4, {"chameleon.duration": 60}))
    for revision, change in ((4, {"cooldown_seconds": 90}), (5, {"enabled": False})):
        answer = await admin.save(autoscaling=(revision, change), defaults=0)
        assert answer.status_code == 200, answer.text


async def test_a_default_that_the_same_save_sets_is_no_conflict(admin):
    await admin.save(compute=(0, {**_CLOUDLAB_DEFAULTS, "cloudlab.duration": 4}))
    await admin.save(compute=(1, {"cloudlab.node_types": "r650"}))
    # Nobody else changed the duration, and the review of the node types is behind.
    answer = await admin.save(
        compute=(1, {"cloudlab.duration": 8}), autoscaling=(0, _FROM_THE_DEFAULTS), defaults=1
    )
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert [(one["key"], one["value"]) for one in conflict["also_changed"]] == [
        ("cloudlab.node_types", "r650")
    ]
    answer = await admin.save(
        compute=(1, {"cloudlab.duration": 8, "cloudlab.node_types": "r650"}),
        autoscaling=(0, _FROM_THE_DEFAULTS),
        defaults=1,
    )
    assert answer.status_code == 200, answer.text
    assert (await _configuration(admin))["duration"] == 8


async def test_another_provider_and_use_default_store_defaults_as_well(admin):
    await admin.save(autoscaling=(0, {**_POOL, "cloudlab.duration": 100}))
    await admin.save(compute=(0, {"cloudlab.duration": 168, "chameleon.duration": 30}))

    # Of the provider in use alone, and at the setting itself.
    answer = await admin.save(
        autoscaling=(1, {"cloudlab.duration": None, "cooldown_seconds": 90}), defaults=0
    )
    assert answer.status_code == 409, answer.text
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (conflict["key"], conflict["value"]) == ("cloudlab.duration", 100)
    assert "by" not in conflict
    [changed] = conflict["also_changed"]
    assert (changed["document"], changed["key"], changed["value"]) == (
        "compute",
        "cloudlab.duration",
        168,
    )
    assert conflict["defaults_revision"] == 1

    changes = {"connection_id": "chi", "provider_id": "chameleon"}
    answer = await admin.save(autoscaling=(1, changes), defaults=0)
    assert answer.status_code == 409, answer.text
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert conflict["key"] == "provider_id"
    assert [(one["key"], one["value"]) for one in conflict["also_changed"]] == [
        ("chameleon.duration", 30)
    ]


@pytest.mark.parametrize("reviewed", [None, 9])
async def test_defaults_that_nobody_can_compare_are_a_conflict(admin, reviewed):
    """The save does not say which defaults it was reviewed with, or names later ones."""
    await admin.save(compute=(0, _CLOUDLAB_DEFAULTS))
    body = {
        "document": "autoscaling",
        "reviewed_revision": 0,
        "defaults_revision": reviewed,
        "changes": _FROM_THE_DEFAULTS,
    }
    answer = await admin.client.put(_URL, json={"documents": [body]})
    assert answer.status_code == 409, answer.text
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (conflict["key"], conflict["defaults_revision"]) == ("enabled", 1)
    assert not {"by", "also_changed"} & conflict.keys()
    # What stores none of them needs no such revision.
    body["changes"] = {**_FROM_THE_DEFAULTS, "enabled": False}
    answer = await admin.client.put(_URL, json={"documents": [body]})
    assert answer.status_code == 200, answer.text


async def test_an_empty_default_is_not_stored(admin):
    """So a save that takes no other needs no revision of the defaults."""
    await admin.save(compute=(0, {**_CLOUDLAB_DEFAULTS, "cloudlab.node_types": "r650"}))
    await admin.save(compute=(1, {"cloudlab.node_types": ""}))
    of_its_own = {key: value for key, value in _POOL.items() if key != "cloudlab.node_types"}
    body = {
        "document": "autoscaling",
        "reviewed_revision": 0,
        "defaults_revision": 1,
        "changes": {**of_its_own, "cloudlab.duration": 4, "cloudlab.node_type_binding": "phystype"},
    }
    # Reviewed with node types that somebody took away since.
    answer = await admin.client.put(_URL, json={"documents": [body]})
    assert answer.status_code == 409, answer.text
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert [(one["key"], one["value"]) for one in conflict["also_changed"]] == [
        ("cloudlab.node_types", "")
    ]
    del body["defaults_revision"]
    answer = await admin.client.put(_URL, json={"documents": [body]})
    assert answer.status_code == 200, answer.text
    assert not (await _configuration(admin)).get("node_types")


async def test_an_empty_default_that_replaces_a_value_needs_the_revision(admin):
    """Somebody emptied it since, and the pool would lose the value it has."""
    await admin.save(compute=(0, {**_CLOUDLAB_DEFAULTS, "cloudlab.node_types": "c6525-25g"}))
    await admin.save(autoscaling=(0, {**_FROM_THE_DEFAULTS, "cloudlab.node_types": "r650"}))
    await admin.save(compute=(1, {"cloudlab.node_types": ""}))
    body = {
        "document": "autoscaling",
        "reviewed_revision": 1,
        "changes": {"cloudlab.node_types": None},
    }
    answer = await admin.client.put(_URL, json={"documents": [body]})
    assert answer.status_code == 409, answer.text
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (conflict["key"], conflict["defaults_revision"]) == ("cloudlab.node_types", 2)
    assert (await _configuration(admin))["node_types"] == ["r650"]

    # With the number it is what was reviewed.
    answer = await admin.client.put(_URL, json={"documents": [{**body, "defaults_revision": 2}]})
    assert answer.status_code == 200, answer.text
    assert (await _configuration(admin))["node_types"] == []


async def test_a_default_whose_record_is_missing_is_a_conflict(admin):
    """The save of the defaults stands when its record could not be written."""
    await admin.save(compute=(0, _CLOUDLAB_DEFAULTS))
    await admin.save(compute=(1, {"cloudlab.project": "theirs"}))
    await admin.db.execute(
        "DELETE FROM agent_admin_audit_log WHERE (details->>'revision')::int = 2"
    )
    answer = await admin.save(autoscaling=(0, _FROM_THE_DEFAULTS), defaults=1)
    assert answer.status_code == 409, answer.text
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (conflict["key"], conflict["defaults_revision"]) == ("enabled", 2)
    assert "also_changed" not in conflict


async def test_a_value_that_does_not_fit_is_not_taken_for_the_default(admin):
    await admin.save(compute=(0, {**_CLOUDLAB_DEFAULTS, "cloudlab.duration": 4}))
    await admin.save(compute=(1, {"cloudlab.duration": 168}))
    answer = await admin.save(
        autoscaling=(0, {**_FROM_THE_DEFAULTS, "cloudlab.duration": 0}), defaults=1
    )
    assert answer.status_code == 422, answer.text
    assert [one["key"] for one in answer.json()["detail"]["error"]["settings"]] == [
        "cloudlab.duration"
    ]


async def test_a_record_of_an_earlier_release_is_compared_by_the_present_names(admin):
    """It named the project without its provider. The duration may be of either one."""
    await admin.save(autoscaling=(0, {**_POOL, "enabled": False}))
    await admin.save(autoscaling=(1, {"cloudlab.project": "theirs"}))
    await admin.save(autoscaling=(2, {"cooldown_seconds": 90}))
    renamed = """UPDATE agent_admin_audit_log SET details =
        replace(details::text, $1, $2)::jsonb WHERE action = 'agent.compute.cloudlab_autoscaling.set'"""
    await admin.db.execute(renamed, '"cloudlab.project"', '"configuration.project"')

    assert (await admin.save(autoscaling=(1, {"min_hosts": 1}))).status_code == 200
    answer = await admin.save(autoscaling=(1, {"cloudlab.project": "ours"}))
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (answer.status_code, conflict["value"], conflict["by"]) == (409, "theirs", "admin:ada")

    await admin.save(autoscaling=(4, {"cloudlab.duration": 24}))
    await admin.db.execute(renamed, '"cloudlab.duration"', '"configuration.duration"')
    assert (await admin.save(autoscaling=(4, {"min_hosts": 0}))).status_code == 409


async def test_turning_on_again_after_somebody_turned_it_off_is_a_conflict(admin):
    """The answer to the first request was lost, and the client sends it again."""
    assert (await admin.save(autoscaling=(0, _POOL))).status_code == 200
    # The value is as asked, so nothing is wrong.
    assert (await admin.save(autoscaling=(0, _POOL))).status_code == 200
    assert (await admin.save(autoscaling=(1, {"enabled": False}))).status_code == 200

    answer = await admin.save(autoscaling=(0, _POOL))

    assert answer.status_code == 409, answer.text
    assert "enabled" in {one["key"] for one in answer.json()["detail"]["error"]["settings"]}
    assert (await admin.shown())["enabled"] is False


async def test_turning_on_is_compared_with_every_setting_of_the_pool(admin):
    await admin.save(autoscaling=(0, {**_POOL, "enabled": False}))
    await admin.save(autoscaling=(1, {"max_hosts": 2, "deployment_profiles": "route-a, route-b"}))

    answer = await admin.save(autoscaling=(1, {"enabled": True}))

    assert answer.status_code == 409, answer.text
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (conflict["key"], conflict["value"], conflict["revision"]) == ("enabled", False, 2)
    assert [(one["key"], one["value"], one["by"]) for one in conflict["also_changed"]] == [
        ("max_hosts", 2, "admin:ada"),
        ("deployment_profiles", "route-a, route-b", "admin:ada"),
    ]
    # Reviewed with those.
    body = {
        "document": "autoscaling",
        "reviewed_revision": 1,
        "reviewed": {"enabled": 2, "cooldown_seconds": 2},
        "defaults_revision": 0,
    }
    changes = {"enabled": True, "cooldown_seconds": 60}
    answer = await admin.client.put(_URL, json={"documents": [{**body, "changes": changes}]})
    assert answer.status_code == 200, answer.text


_MORE = {"max_hosts": 2, "deployment_profiles": "route-a, route-b"}


def _besides(answer) -> tuple[str, list[tuple]]:
    """The one setting of the save that asks, and what else it says was changed, from and to."""
    assert answer.status_code == 409, answer.text
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert "by" not in conflict
    besides = conflict["also_changed"]
    assert {one["document"] for one in besides} == {"autoscaling"}
    assert all(one["at"] for one in besides)
    return conflict["key"], [
        (one["key"], one["previous"], one["value"], one["by"]) for one in besides
    ]


async def test_a_change_of_a_pool_that_was_turned_on_meanwhile_is_a_conflict(admin):
    """It would let a pool rent more that was off when the change was reviewed."""
    await admin.save(autoscaling=(0, {**_POOL, "enabled": False}))
    on = Edit("autoscaling", {"enabled": True}, reviewed_revision=1, defaults_revision=0)
    [edit], _ = await with_prepared_pool([on], [], admin.commands)
    async with admin.db.acquire() as saving, saving.transaction():
        await save_documents(
            saving, [AutoscalingDocument(edit)], actor_id="admin:ben", admin_ip="192.0.2.7"
        )
        mine = asyncio.create_task(admin.save(autoscaling=(1, _MORE)))
        await wait_for_lock_wait(admin.db, "")
        assert not mine.done()
    answer = await asyncio.wait_for(mine, 10)
    assert _besides(answer) == ("max_hosts", [("enabled", False, True, "admin:ben")])
    assert (await admin.shown())["max_hosts"] == 1

    # Every setting of the save was compared up to the revision of the answer.
    [conflict] = answer.json()["detail"]["error"]["settings"]
    answer = await admin.save(autoscaling=(conflict["revision"], _MORE))
    assert answer.status_code == 200, answer.text


async def test_defaults_that_were_changed_and_then_stored_meanwhile_are_told(admin):
    """The review showed them as the defaults of then, and the pool has those of later."""
    await admin.save(compute=(0, _CLOUDLAB_DEFAULTS))
    await admin.save(autoscaling=(0, {**_FROM_THE_DEFAULTS, "enabled": False}))
    await admin.save(compute=(1, {"cloudlab.duration": 24}))
    await admin.save(autoscaling=(1, {"enabled": True}))
    _, besides = _besides(await admin.save(autoscaling=(1, {"min_hosts": 1}), defaults=1))
    assert besides[0] == ("enabled", False, True, "admin:ada")
    assert ("cloudlab.duration", None, 24, "admin:ada") in besides
    # Reviewed with the defaults that were stored, only the pool itself is news.
    _, besides = _besides(await admin.save(autoscaling=(1, {"min_hosts": 1}), defaults=2))
    assert besides == [("enabled", False, True, "admin:ada")]


async def test_a_change_of_a_pool_that_is_on_is_compared_with_every_setting_of_it(admin):
    await admin.save(autoscaling=(0, _POOL))
    await admin.save(autoscaling=(1, {"cooldown_seconds": 900, "cloudlab.duration": 24}))
    answer = await admin.save(autoscaling=(1, {"scale_down_idle_seconds": 7200}))
    assert _besides(answer) == (
        "scale_down_idle_seconds",
        [
            ("cooldown_seconds", 600, 900, "admin:ada"),
            ("cloudlab.duration", 4, 24, "admin:ada"),
        ],
    )
    # One that is again as it was is no news.
    await admin.save(autoscaling=(2, {"cooldown_seconds": 600}))
    answer = await admin.save(autoscaling=(1, {"scale_down_idle_seconds": 7200}))
    assert [one[0] for one in _besides(answer)[1]] == ["cloudlab.duration"]
    await admin.save(autoscaling=(3, {"cooldown_seconds": 900}))
    # What the save sets itself has a question of its own, or none where it is the same.
    answer = await admin.save(
        autoscaling=(1, {"cloudlab.duration": 24, "cooldown_seconds": 60, "min_hosts": 1})
    )
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (conflict["key"], conflict["value"]) == ("cooldown_seconds", 900)
    assert "also_changed" not in conflict


async def _save_as_reviewed(admin, changes: dict[str, Any], reviewed: dict[str, int]):
    """Save ``changes``, each entered at a revision of its own, as a page with drafts sends them."""
    body = {"document": "autoscaling", "defaults_revision": 0, "changes": changes}
    body |= {"reviewed_revision": min(reviewed.values()), "reviewed": reviewed}
    return await admin.client.put(_URL, json={"documents": [body]})


@pytest.mark.parametrize("last", ["cooldown_seconds", "max_hosts"])
async def test_the_pool_is_compared_from_the_oldest_view_of_the_save(admin, last):
    """One setting was entered before the pool was on, and the other when that was on the page."""
    changes = {"max_hosts": 2, "cooldown_seconds": 60, "deployment_profiles": "route-a, route-b"}
    changes[last] = changes.pop(last)
    await admin.save(autoscaling=(0, {**_POOL, "enabled": False}))
    await admin.save(autoscaling=(1, {"enabled": True}))
    answer = await _save_as_reviewed(
        admin, changes, {"max_hosts": 1, "cooldown_seconds": 2, "deployment_profiles": 2}
    )
    assert _besides(answer) == ("max_hosts", [("enabled", False, True, "admin:ada")])
    assert (await admin.shown())["max_hosts"] == 1
    answer = await _save_as_reviewed(admin, changes, dict.fromkeys(changes, 2))
    assert answer.status_code == 200, answer.text


async def test_each_view_of_the_save_is_as_old_as_its_revision(admin):
    changes = {"min_hosts": 1, "scale_down_idle_seconds": 7200, "sandbox_storage_path": "/srv/a"}
    await admin.save(autoscaling=(0, {**_POOL, "enabled": False}))
    await admin.save(autoscaling=(1, {"cooldown_seconds": 900}))
    await admin.save(autoscaling=(2, {"enabled": True}))
    reviewed = {"min_hosts": 3, "scale_down_idle_seconds": 1, "sandbox_storage_path": 2}
    on, waits = (
        ("enabled", False, True, "admin:ada"),
        ("cooldown_seconds", 600, 900, "admin:ada"),
    )
    # The oldest asks, about everything since then. Answered for it alone, the next one asks.
    answer = await _save_as_reviewed(admin, changes, reviewed)
    assert _besides(answer) == ("scale_down_idle_seconds", [on, waits])
    reviewed["scale_down_idle_seconds"] = 3
    answer = await _save_as_reviewed(admin, changes, reviewed)
    assert _besides(answer) == ("sandbox_storage_path", [on])
    reviewed["sandbox_storage_path"] = 3
    answer = await _save_as_reviewed(admin, changes, reviewed)
    assert answer.status_code == 200, answer.text


async def test_the_pool_is_turned_off_whatever_was_saved_since(admin):
    off = {"enabled": False}
    await admin.save(autoscaling=(0, {**_POOL, **off}))
    await admin.save(autoscaling=(1, {"enabled": True}))
    # Reviewed while it was off, by a script that makes sure of it.
    assert (await admin.save(autoscaling=(1, off))).status_code == 200
    assert (await admin.shown())["enabled"] is False
    # Reviewed while it was on, and turned off and on again since.
    for revision, on in ((3, True), (4, False), (5, True)):
        await admin.save(autoscaling=(revision, {"enabled": on}))
    assert (await admin.save(autoscaling=(4, off))).status_code == 200
    assert (await admin.shown())["enabled"] is False
    # From a page that the database was put back behind.
    await admin.save(autoscaling=(7, {"enabled": True}))
    assert (await admin.save(autoscaling=(99, off))).status_code == 200

    await admin.save(autoscaling=(9, {"enabled": True, "cooldown_seconds": 900}))
    answer = await admin.save(autoscaling=(9, {**off, "cooldown_seconds": 60}))
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (answer.status_code, conflict["key"]) == (409, "cooldown_seconds")


async def test_only_the_parameters_ask_what_else_was_changed(admin):
    """A secret, which is sent nowhere."""
    await admin.save(autoscaling=(0, _POOL))
    await admin.save(autoscaling=(1, {"cooldown_seconds": 900}))
    answer = await admin.save(autoscaling=(1, {_PARAMETERS: '{"nodes": 2}'}))
    assert _besides(answer)[0] == _PARAMETERS
    assert "destinations" not in answer.json()["detail"]["error"]["settings"][0]


async def test_turning_the_pool_off_asks_only_about_what_the_save_sets(admin):
    await admin.save(autoscaling=(0, _POOL))
    await admin.save(autoscaling=(1, {**_MORE, "cooldown_seconds": 900}))
    answer = await admin.save(autoscaling=(1, {"enabled": False, "scale_down_idle_seconds": 7200}))
    assert answer.status_code == 200, answer.text


async def test_a_pool_that_is_off_and_stays_off_is_compared_setting_by_setting(admin):
    await admin.save(autoscaling=(0, _POOL))
    # Somebody else turned it off and changed another setting.
    await admin.save(autoscaling=(1, {"enabled": False, "cooldown_seconds": 900}))
    answer = await admin.save(autoscaling=(1, {"scale_down_idle_seconds": 7200}))
    assert answer.status_code == 200, answer.text
    answer = await admin.save(autoscaling=(1, {"cooldown_seconds": 60}))
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (answer.status_code, conflict["key"]) == (409, "cooldown_seconds")


async def test_turning_on_with_what_somebody_else_changed_is_about_that_setting(admin):
    await admin.save(autoscaling=(0, {**_POOL, "enabled": False}))
    await admin.save(autoscaling=(1, {"cooldown_seconds": 900}))
    answer = await admin.save(autoscaling=(1, {"enabled": True, "cooldown_seconds": 60}))
    [conflict] = answer.json()["detail"]["error"]["settings"]
    assert (answer.status_code, conflict["key"]) == (409, "cooldown_seconds")
    # Off is never held up by the others.
    await admin.save(autoscaling=(2, {"enabled": True}))
    await admin.save(autoscaling=(3, {"cooldown_seconds": 60}))
    assert (await admin.save(autoscaling=(3, {"enabled": False}))).status_code == 200


_UNSTORABLE = [
    {"token": "a\x00b"},
    {"a\x00b": 1},
    {"list": [{"deep": "\x00"}]},
    {"token": "\ud800"},
    {"number": float("nan")},
]


@pytest.mark.parametrize("parameters", _UNSTORABLE)
async def test_parameters_that_cannot_be_stored_are_refused(admin, parameters):
    assert (await admin.save(autoscaling=(0, _POOL))).status_code == 200
    refused = await admin.refused(autoscaling=(1, {_PARAMETERS: json.dumps(parameters)}))
    assert set(refused) == {_PARAMETERS}

    policy = (await admin.client.get(_FORM)).json()["policy"]
    policy["configuration"]["bindings"] = parameters
    body = {"expected_revision": policy.pop("revision"), "policy": policy}
    # As a client writes it: httpx refuses to encode some of these.
    answer = await admin.client.put(
        _FORM, content=json.dumps(body), headers={"content-type": "application/json"}
    )
    assert answer.status_code == 422, answer.text


async def test_the_first_turning_on_can_be_undone(admin):
    """All that it stored besides can be saved again, also the defaults of new servers."""
    assert (await admin.save(compute=(0, _CLOUDLAB_DEFAULTS))).status_code == 200
    before = await admin.shown()
    answer = await admin.save(autoscaling=(0, _FROM_THE_DEFAULTS))
    assert answer.status_code == 200, answer.text
    [saved] = answer.json()["documents"]
    assert _CLOUDLAB_DEFAULTS.keys() < {one["key"] for one in saved["changes"]}
    assert [one["key"] for one in saved["changes"] if one.get("final")] == []

    back = {one["key"]: one.get("previous") for one in saved["changes"]}
    answer = await admin.save(autoscaling=(1, back))

    assert answer.status_code == 200, answer.text
    assert {**await admin.shown(), "revision": 0} == before
    assert await _configuration(admin) == {}


async def test_what_an_earlier_release_stored_besides_is_no_change(admin):
    await admin.save(autoscaling=(0, _POOL))
    await admin.db.execute(
        """UPDATE agent_cloudlab_autoscaling_policy
           SET configuration=configuration||'{"host_key_source": "registration"}'"""
    )
    # Turned off, the pool asks nothing of its account.
    await admin.db.execute("UPDATE agent_compute_connections SET status='unverified'")
    answer = await admin.save(autoscaling=(1, {"enabled": False}))
    assert answer.status_code == 200, answer.text
    [saved] = answer.json()["documents"]
    assert [one["key"] for one in saved["changes"]] == ["enabled"]
    assert "host_key_source" not in await _configuration(admin)


async def test_a_save_keeps_what_is_no_setting_and_the_parameters(admin):
    await admin.save(autoscaling=(0, {**_POOL, _PARAMETERS: '{"nodes": 1}'}))
    policy = (await admin.client.get(_FORM)).json()["policy"]
    policy["renewal_policy"]["max_node_age_seconds"] = 7200
    body = {"expected_revision": policy.pop("revision"), "policy": policy}
    assert (await admin.client.put(_FORM, json=body)).status_code == 200

    answer = await admin.save(autoscaling=(2, {"cooldown_seconds": 60}))

    assert answer.status_code == 200, answer.text
    policy = (await admin.client.get(_FORM)).json()["policy"]
    assert policy["configuration"]["bindings"] == {"nodes": 1}
    assert policy["renewal_policy"]["max_node_age_seconds"] == 7200


async def _server(admin, name: str, setup: str) -> str:
    """A server that has the setup, added by hand."""
    return await admin.db.fetchval(
        """INSERT INTO agent_compute_allocations
           (id,name,provider_id,mode,management_mode,configuration,policy,observed_state,
            deployment_profile)
           VALUES ($1,$1,'cloudlab','provision','manage','{}','{}','ready',
                   jsonb_build_object('id',$2::text))
           RETURNING id""",
        name,
        setup,
    )


async def test_a_setup_of_a_server_added_by_hand_is_not_the_pools(admin):
    await _server(admin, "alloc-hand", "route-a")
    refused = await admin.refused(autoscaling=(0, _POOL))
    assert refused == {"deployment_profiles": "A server you added uses the setup route-a."}


async def test_the_setup_of_a_running_server_keeps_its_reservation(admin):
    """Its server is described by the setup as it was when the server was added."""
    await admin.save(autoscaling=(0, {**_POOL, "deployment_profiles": "route-a, route-b"}))
    allocation = await _server(admin, "alloc-pool", "route-a")
    await admin.db.execute(
        "INSERT INTO agent_cloudlab_autoscaling_members (allocation_id,deployment_profile) "
        "VALUES ($1,'route-a')",
        allocation,
    )
    await admin.db.execute(
        """UPDATE agent_cloudlab_autoscaling_profile_reservations
           SET allocation_id=$1, profile_snapshot='{"id": "as it was"}'
           WHERE deployment_profile='route-a'""",
        allocation,
    )

    async def reservations() -> dict[str, str]:
        rows = await admin.db.fetch(
            "SELECT deployment_profile, profile_snapshot ->> 'id' AS snapshot "
            "FROM agent_cloudlab_autoscaling_profile_reservations"
        )
        return {row["deployment_profile"]: row["snapshot"] for row in rows}

    await admin.save(autoscaling=(1, {"cooldown_seconds": 60}))
    assert await reservations() == {"route-a": "as it was", "route-b": "route-b"}
    await admin.save(autoscaling=(2, {"deployment_profiles": "route-b"}))
    assert await reservations() == {"route-a": "as it was", "route-b": "route-b"}
    await admin.save(autoscaling=(3, {"deployment_profiles": "route-a"}))
    assert await reservations() == {"route-a": "as it was"}


async def test_all_that_is_missing_is_told_at_once_each_at_its_setting(admin):
    await admin.db.execute("UPDATE agent_runner_policy SET compute_defaults='{}'")

    refused = await admin.refused(autoscaling=(0, {"enabled": True}))

    assert set(refused) == {
        "connection_id",
        "max_hosts",
        "deployment_profiles",
        "ssh_connection_id",
        "cloudlab.project",
        "cloudlab.profile_project",
        "cloudlab.profile_name",
        "cloudlab.ssh_username",
    }
    assert refused["connection_id"] == "Choose the account that auto-scaling uses."
    assert refused["cloudlab.project"] == "Project: auto-scaling needs a value."
    assert refused["ssh_connection_id"] == (
        "Choose the SSH key of new servers. Auto-scaling signs in with it."
    )
    # A value that does not fit is told beside what is missing.
    refused = await admin.refused(autoscaling=(0, {"enabled": True, "cloudlab.duration": 999}))
    assert {"cloudlab.duration", "connection_id", "ssh_connection_id"} <= set(refused)


@pytest.mark.parametrize(
    ("changes", "at"),
    [
        ({"enabled": True, "max_hosts": 9, "deployment_profiles": "route-a"}, "max_hosts"),
        ({"max_hosts": 9, "min_hosts": 2}, "max_hosts"),
        ({"max_hosts": 9, "deployment_profiles": ""}, "max_hosts"),
        ({"deployment_profiles": "Route A", "max_hosts": 2}, "deployment_profiles"),
        ({"connection_id": "l" * 129}, "connection_id"),
        ({"cloudlab.project": "p" * 129}, "cloudlab.project"),
        ({"renewal_policy.reason": "r" * 2001}, "renewal_policy.reason"),
        (
            {
                "renewal_policy.extend_to_horizon_seconds": 9_999_999,
                "renewal_policy.renew_before_seconds": 20_000,
            },
            "renewal_policy.extend_to_horizon_seconds",
        ),
    ],
)
async def test_a_refused_value_is_refused_once_and_nothing_is_told_of_it(admin, changes, at):
    """The checks of several values together do not know it, so they would be about another one."""
    await admin.save(autoscaling=(0, _POOL))
    alone = {key: value for key, value in _POOL.items() if key not in changes}
    refused = await admin.refused(autoscaling=(1, {**alone, **changes}))
    assert set(refused) == {at}


async def test_an_account_that_is_refused_is_not_told_to_be_checked(admin):
    await admin.save(autoscaling=(0, {**_POOL, "enabled": False}))
    await admin.db.execute(
        "UPDATE agent_compute_connections SET status='unverified' WHERE id='lab'"
    )
    refused = await admin.refused(autoscaling=(1, {"enabled": True, "connection_id": "l" * 129}))
    assert refused.keys() == {"connection_id"} and "Check" not in refused["connection_id"]


async def test_an_ssh_key_that_is_not_checked_is_told_at_the_key(admin):
    await admin.db.execute(
        """UPDATE agent_runner_policy SET compute_defaults='{"ssh_connection_id": "key-b"}'"""
    )
    answer = await admin.save(autoscaling=(0, _POOL))
    [refusal] = answer.json()["detail"]["error"]["settings"]
    assert (refusal["document"], refusal["key"]) == ("compute", "ssh_connection_id")


@pytest.mark.parametrize("provider", ["cloudlab", "chameleon"])
async def test_the_default_that_is_shown_is_the_one_that_is_used(admin, provider):
    """Also for a provider that is only chosen in the save, so for both at any time."""
    defaults = {
        "cloudlab": {**_CLOUDLAB_DEFAULTS, "cloudlab.duration": 168},
        "chameleon": {"chameleon.duration": 30, "chameleon.ssh_username": "cc-user"},
    }
    saved = {**defaults["cloudlab"], **defaults["chameleon"]}
    assert (await admin.save(compute=(0, saved))).status_code == 200
    answer = (await admin.client.get(_URL)).json()
    declared = {
        setting["key"]: setting
        for page in answer["pages"]
        for group in page["groups"]
        for setting in group["settings"]
        if setting["document"] == "autoscaling" and setting["key"].startswith(f"{provider}.")
    }
    values = answer["documents"]["autoscaling"]["settings"]
    shown = {key: one["default"] for key, one in declared.items() if one.get("default_from")}
    assert defaults[provider].items() <= shown.items()
    assert {key: values[key]["value"] for key in shown} == shown
    assert {key for key, one in values.items() if one.get("follows_default")} >= shown.keys()

    account = {"cloudlab": "lab", "chameleon": "chi"}[provider]
    pool = {**_FROM_THE_DEFAULTS, "provider_id": provider, "connection_id": account}
    answer = await admin.save(autoscaling=(0, pool))

    assert answer.status_code == 200, answer.text
    used = await admin.shown()
    assert {key: used[key] for key in shown} == shown
    values = (await admin.client.get(_URL)).json()["documents"]["autoscaling"]["settings"]
    # An empty default is not stored.
    assert {key for key in shown if values[key].get("follows_default")} == {
        key for key, value in shown.items() if value == ""
    }

    # What was reviewed stays, and null takes the default of the time.
    changes = {f"{provider}.duration": 24, f"{provider}.ssh_username": "other"}
    assert (await admin.save(compute=(1, changes))).status_code == 200
    assert (await admin.shown())[f"{provider}.duration"] == shown[f"{provider}.duration"]
    answer = await admin.save(autoscaling=(1, {f"{provider}.duration": None}))
    assert answer.status_code == 200, answer.text
    used = await admin.shown()
    assert used[f"{provider}.duration"] == 24
    assert used[f"{provider}.ssh_username"] == shown[f"{provider}.ssh_username"]


async def test_the_other_provider_takes_nothing_from_the_one_before(admin):
    ours = {**_POOL, "cloudlab.duration": 100, "cloudlab.node_types": "c6525-25g"}
    assert (await admin.save(autoscaling=(0, ours))).status_code == 200
    shown = await admin.shown()

    answer = await admin.save(autoscaling=(1, {"provider_id": "chameleon", "connection_id": "chi"}))

    assert answer.status_code == 200, answer.text
    configuration = await _configuration(admin)
    assert configuration["duration"] == shown["chameleon.duration"] != 100
    assert configuration["node_types"] == shown["chameleon.node_types"].split(", ")
    assert configuration["ssh_username"] == shown["chameleon.ssh_username"] != "deploy"
    # And back: nothing is left of what CloudLab was asked for before.
    answer = await admin.save(
        autoscaling=(
            2,
            {"provider_id": "cloudlab", "connection_id": "lab", "cloudlab.duration": 5},
        )
    )
    assert {one["key"] for one in answer.json()["detail"]["error"]["settings"]} == {
        "cloudlab.project",
        "cloudlab.profile_project",
        "cloudlab.profile_name",
        "cloudlab.ssh_username",
    }


async def test_a_value_for_the_provider_that_is_not_used_is_refused(admin):
    refused = await admin.refused(autoscaling=(0, {**_POOL, "chameleon.duration": 5}))
    assert refused == {"chameleon.duration": "Only a pool of Chameleon servers has this setting."}
    answer = await admin.save(autoscaling=(0, {**_POOL, "chameleon.duration": None}))
    assert answer.status_code == 200, answer.text


async def test_turned_on_with_an_empty_list_of_node_types(admin):
    """Empty lets the template choose. The default is a list."""
    answer = await admin.save(autoscaling=(0, {**_POOL, "cloudlab.node_types": ""}))
    assert answer.status_code == 200, answer.text
    assert (await _configuration(admin))["node_types"] == []


_RETRY = "/admin/agent/compute-autoscaling/retry"


async def _failed(admin, **more: Any) -> None:
    failures = {"count": 3, "unplaced": 0, "reason": "It did not boot.", "failed_at": None, **more}
    await admin.db.execute(
        """UPDATE agent_cloudlab_autoscaling_runtime
           SET last_decision=$1::jsonb,blocker_code='failed_servers',blocker_message='Stopped.',
               cooldown_until=NOW()+INTERVAL '1 hour'""",
        json.dumps({"action": "blocked", "failed_servers": failures}),
    )


async def test_the_pool_tries_again_what_it_gave_up_on(admin):
    await admin.save(autoscaling=(0, _POOL))
    before = (await admin.client.get(_FORM)).json()
    await _failed(admin)

    answer = await admin.client.post(_RETRY)

    assert answer.status_code == 200, answer.text
    runtime = answer.json()["runtime"]
    assert runtime["generation"] == before["runtime"]["generation"] + 1
    assert (runtime["blocker_code"], runtime["cooldown_until"]) == (None, None)
    assert runtime["last_decision"]["failed_servers"]["count"] == 0
    # The settings are as they were.
    assert answer.json()["policy"] == before["policy"]
    row = await admin.db.fetchrow(
        "SELECT actor_id, details::text AS details FROM agent_admin_audit_log WHERE action=$1",
        "agent.compute.autoscaling.retry",
    )
    assert (row["actor_id"], json.loads(row["details"])) == ("admin:ada", {"failed_servers": 3})

    again = await admin.client.post(_RETRY)
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "autoscaling_nothing_to_retry"


async def test_a_change_of_the_settings_lets_the_pool_try_again(admin):
    await admin.save(autoscaling=(0, _POOL))
    await _failed(admin)
    assert (await admin.save(autoscaling=(1, {"cooldown_seconds": 60}))).status_code == 200
    runtime = (await admin.client.get(_FORM)).json()["runtime"]
    assert (runtime["blocker_code"], runtime["cooldown_until"]) == (None, None)
    assert runtime["last_decision"]["failed_servers"]["count"] == 0


async def test_the_wait_after_a_failure_ends_too(admin):
    await admin.save(autoscaling=(0, _POOL))
    await _failed(admin, count=0, unplaced=4, failed_at="2026-12-29T10:00:00+00:00")
    assert (await admin.client.post(_RETRY)).status_code == 200


async def test_a_retry_waits_for_the_save_that_turns_the_pool_off(admin):
    """It would let a pool rent again that is off by the time it answers."""
    await admin.save(autoscaling=(0, _POOL))
    await _failed(admin)
    off = Edit("autoscaling", {"enabled": False}, reviewed_revision=1)
    [edit], _ = await with_prepared_pool([off], [], admin.commands)
    async with admin.db.acquire() as saving, saving.transaction():
        await save_documents(
            saving, [AutoscalingDocument(edit)], actor_id="admin:ben", admin_ip="192.0.2.7"
        )
        retry = asyncio.create_task(admin.client.post(_RETRY))
        # Whichever of the pool's two rows it waits for.
        await wait_for_lock_wait(admin.db, "agent_cloudlab_autoscaling")
        assert not retry.done()
    answer = await asyncio.wait_for(retry, 10)
    assert (answer.status_code, answer.json()["detail"]["code"]) == (409, "autoscaling_disabled")


async def test_a_pool_that_is_off_tries_nothing_again(admin):
    answer = await admin.client.post(_RETRY)
    assert (answer.status_code, answer.json()["detail"]["code"]) == (409, "autoscaling_disabled")

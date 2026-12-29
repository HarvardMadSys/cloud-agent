"""Auto-scaling in one save with the rest of the configuration."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.host_pool import enrol
from tests.support.services import use_services

from cloud_agent import settings
from cloud_agent.api import admin_compute, admin_configuration
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.application.compute_resources import ComputeCommands
from cloud_agent.ports.external.host_bootstrap import DeploymentProfile
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_URL = "/admin/agent/configuration"
_FORM = "/admin/agent/compute-autoscaling/cloudlab"
_POOL = {
    "enabled": True,
    "connection_id": "lab",
    "max_hosts": 1,
    "deployment_profiles": "route-a",
    "configuration.project": "research",
    "configuration.profile_project": "research",
    "configuration.profile_name": "one-node",
    "configuration.ssh_username": "deploy",
    "configuration.node_types": "c6525-25g, r650",
}


@pytest.fixture(name="admin")
async def _admin(host_pool_db, host_pool_store, hosts, monkeypatch):
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-pool-tests-00001")
    store = host_pool_store
    await enrol(store, "cedar", hosts, slots_total=2)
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
    revision, encoded = await store.settings.seed_settings(
        settings.encode_changes({"compute.cloudlab_api_url": "https://portal.example"})
    )
    settings.apply_settings(revision, encoded)
    secrets = ComputeSecretStore(store.compute_resources, key="compute-key-for-pool-tests" * 2)
    commands = ComputeCommands(
        repository=store.compute_resources,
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

        async def save(**documents: tuple[int, dict[str, Any]]):
            body = [
                {"document": name, "reviewed_revision": reviewed, "changes": changes}
                for name, (reviewed, changes) in documents.items()
            ]
            return await client.put(_URL, json={"documents": body})

        async def refused(**documents: tuple[int, dict[str, Any]]) -> dict[str, str]:
            answer = await save(**documents)
            assert answer.status_code == 422, answer.text
            return {
                one["key"]: one["message"] for one in answer.json()["detail"]["error"]["settings"]
            }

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
    assert (shown["revision"], shown["configuration.duration"]) == (1, 4)
    form = (await admin.client.get(_FORM)).json()["policy"]
    assert form["configuration"]["node_types"] == ["c6525-25g", "r650"]
    reserved = await admin.store.compute_resources.list_reserved_deployment_profiles()
    assert reserved == ["route-a"]
    details = json.loads(
        await admin.db.fetchval(
            "SELECT details::text FROM agent_admin_audit_log WHERE action=$1",
            "agent.compute.cloudlab_autoscaling.set",
        )
    )
    assert details["changes"]["configuration.project"] == {"previous": None, "value": "research"}


async def test_the_server_for_new_sandboxes_and_auto_scaling_exclude_each_other(admin):
    refused = await admin.refused(servers=(0, {"active_host": "cedar"}), autoscaling=(0, _POOL))
    assert set(refused) == {"enabled"}
    assert (await admin.shown())["revision"] == 0


async def test_a_key_of_the_same_review_is_the_one_that_must_be_checked(admin):
    compute = (0, {"ssh_connection_id": "key-b"})
    refused = await admin.refused(compute=compute, autoscaling=(0, _POOL))
    assert set(refused) == {"connection_id", "ssh_connection_id"}
    await admin.db.execute("UPDATE agent_runner_policy SET compute_defaults='{}'")
    compute = (0, {"ssh_connection_id": "key-a"})
    assert (await admin.save(compute=compute, autoscaling=(0, _POOL))).status_code == 200


@pytest.mark.parametrize(
    ("changes", "at"),
    [
        ({"min_hosts": 2}, "min_hosts"),
        ({"max_hosts": 2}, "deployment_profiles"),
        ({"max_hosts": 9}, "max_hosts"),
        ({"connection_id": None}, "enabled"),
        ({"connection_id": "chi"}, "connection_id"),
        ({"deployment_profiles": "route-a, gone"}, "deployment_profiles"),
        ({"deployment_profiles": "route-a, route-a"}, "deployment_profiles"),
        ({"renewal_policy.enabled": True}, "renewal_policy.reason"),
        (
            {"renewal_policy.renew_before_seconds": 60},
            "renewal_policy.renew_before_seconds",
        ),
        ({"configuration.node_types": "r650, a b"}, "configuration.node_types"),
        ({"configuration.bindings": "[1]"}, "configuration.bindings"),
        ({"sandbox_storage_path": "relative"}, "sandbox_storage_path"),
        ({"provider_id": "aws"}, "provider_id"),
    ],
)
async def test_what_does_not_fit_is_refused_at_its_setting(admin, changes, at):
    refused = await admin.refused(autoscaling=(0, {**_POOL, **changes}))
    assert set(refused) == {at}
    assert (await admin.shown())["revision"] == 0


async def test_only_a_change_of_the_same_setting_is_a_conflict(admin):
    await admin.save(autoscaling=(0, _POOL))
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


async def test_a_policy_saved_during_the_preparation_is_prepared_again(admin):
    await admin.save(autoscaling=(0, _POOL))
    prepared = admin.commands.prepared_pool
    calls = 0

    async def slow(policy, **more):
        nonlocal calls
        calls += 1
        pool = await prepared(policy, **more)
        if calls == 1:
            other = {**pool.policy, "min_hosts": 1, "cooldown_seconds": 600}
            await admin.store.compute_resources.update_cloudlab_autoscaling(
                expected_revision=1,
                policy=other,
                profile_snapshots=pool.setups,
                actor_id="admin:ben",
                admin_ip="192.0.2.7",
            )
        return pool

    admin.commands.prepared_pool = slow
    answer = await admin.save(autoscaling=(1, {"cooldown_seconds": 60}))
    assert answer.status_code == 200, answer.text
    shown = await admin.shown()
    assert (calls, shown["min_hosts"], shown["cooldown_seconds"]) == (2, 1, 60)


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
    assert set(await admin.refused(autoscaling=(1, {"connection_id": None}))) == {"enabled"}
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
        "configuration.node_types": None,
        "configuration.ssh_username": None,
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
    await admin.save(autoscaling=(0, {**_POOL, "configuration.bindings": '{"token": "hidden"}'}))
    assert json.loads((await admin.shown())["configuration.bindings"]) == {"token": "hidden"}
    everything = (await admin.client.get(f"{_URL}/history?document=autoscaling")).json()
    of_it = f"{_URL}/history?document=autoscaling&key=configuration.bindings"
    [change] = (await admin.client.get(of_it)).json()["changes"]
    assert (change["secret"], change["previous"], change["value"]) == (True, False, True)
    assert (change["origin"], change["in_use"]) == ("save", True)
    assert {**change, "in_use": None} in everything["changes"]
    assert "hidden" not in json.dumps([change, everything])

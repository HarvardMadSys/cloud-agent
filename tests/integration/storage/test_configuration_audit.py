"""A configuration change and its audit record are one transaction, with the values it replaced."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.db import wait_for_lock_wait as _wait_for_lock_wait
from tests.support.host_pool import archive_settings as _archive, enrol as _enrol
from tests.support.services import use_services

from cloud_agent import settings
from cloud_agent.api import admin_compute, admin_configuration, admin_hosts, admin_settings
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.application.compute.compute_resources import ComputeCommands
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore
from cloud_agent.storage._sql.runner_policy import lock_runner_policy
from cloud_agent_shared.sandbox_archive_settings import SANDBOX_ARCHIVE_BUCKET

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ACTOR = "admin:lead"
_CONFIGURATION = "/admin/agent/configuration"


def _reviewed(document: str, revision: int, changes: dict[str, Any], **more: Any) -> dict[str, Any]:
    """A save of one document of the configuration."""
    edit = {"document": document, "reviewed_revision": revision, "changes": changes, **more}
    return {"documents": [edit]}


#: Each configuration route with a change to it, and what the change is recorded as.
_CHANGES: dict[str, tuple[str, dict[str, Any], str, dict[str, Any]]] = {
    "application settings": (
        "/admin/agent/settings",
        {"settings": {"site.org_name": "Example Lab"}},
        "agent.settings.update",
        {
            "revision": 2,
            "changes": {"site.org_name": {"previous": "", "value": "Example Lab"}},
        },
    ),
    "settings for every server": (
        _CONFIGURATION,
        _reviewed("servers", 0, {"agent_timeout_s": 7200, "lease_ttl_s": None}),
        "agent.host_settings.set",
        {"revision": 1, "changes": {"agent_timeout_s": {"previous": 3600, "value": 7200}}},
    ),
    "settings for one server": (
        _CONFIGURATION,
        _reviewed("server", 0, {"agent_timeout_s": None}, host="runner-a"),
        "agent.runner_host.set_settings",
        {
            "host": "runner-a",
            "revision": 1,
            "changes": {"agent_timeout_s": {"previous": 1800, "value": None}},
        },
    ),
    "sandbox archive": (
        _CONFIGURATION,
        _reviewed(
            "sandbox-archive",
            1,
            _archive(enabled=False, max_archive_bytes=4 * 1024**3, bucket="example-archives"),
        ),
        "agent.sandbox_archive_settings.set",
        {
            "revision": 2,
            "changes": {
                "bucket": {"previous": SANDBOX_ARCHIVE_BUCKET, "value": "example-archives"},
                "enabled": {"previous": True, "value": False},
                "max_archive_bytes": {"previous": 2 * 1024**3, "value": 4 * 1024**3},
            },
        },
    ),
    "CloudLab defaults": (
        _CONFIGURATION,
        _reviewed("compute", 0, {"cloudlab.project": "research", "cloudlab.duration": 12}),
        "agent.compute.cloudlab_defaults.set",
        {
            "revision": 1,
            "changes": {
                "cloudlab.duration": {"previous": 4, "value": 12},
                "cloudlab.project": {"previous": "", "value": "research"},
            },
        },
    ),
    "Chameleon defaults": (
        _CONFIGURATION,
        _reviewed("compute", 0, {"chameleon.ssh_username": "ubuntu"}),
        "agent.compute.chameleon_defaults.set",
        {
            "revision": 1,
            "changes": {"chameleon.ssh_username": {"previous": "cc", "value": "ubuntu"}},
        },
    ),
    "SSH key": (
        _CONFIGURATION,
        _reviewed("compute", 0, {"ssh_connection_id": "key-b"}),
        "agent.compute.ssh_key.set",
        {
            "revision": 1,
            "changes": {"ssh_connection_id": {"previous": "key-a", "value": "key-b"}},
        },
    ),
    "autoscaling": (
        _CONFIGURATION,
        _reviewed("autoscaling", 0, {"scale_down_idle_seconds": 7200}, defaults_revision=0),
        "agent.compute.cloudlab_autoscaling.set",
        {
            "revision": 1,
            "changes": {"scale_down_idle_seconds": {"previous": 3600, "value": 7200}},
        },
    ),
    "server for new sandboxes": (
        "/admin/agent/runner-hosts/active",
        {"host": "runner-a"},
        "agent.runner_host.set_active",
        {
            "new_host": "runner-a",
            "revision": 1,
            "changes": {"active_host": {"previous": None, "value": "runner-a"}},
        },
    ),
    "agent version": (
        "/admin/agent/runtime-versions",
        {"runtime": "claude-code", "version": "2.1.220"},
        "agent.runtime_version.set",
        {"runtime": "claude-code", "old_version": None, "new_version": "2.1.220"},
    ),
    "turns at once": (
        "/admin/agent/runner-hosts/runner-a/slots",
        {"slots": 3},
        "agent.runner_host.set_slots",
        {
            "host": "runner-a",
            "revision": 1,
            "changes": {"slots": {"previous": None, "value": 3}},
            "reported": 2,
        },
    ),
}
_EACH_CHANGE = pytest.mark.parametrize("change", _CHANGES.values(), ids=_CHANGES)

_SAVED_SQL = """
SELECT jsonb_build_object(
    'settings', (SELECT jsonb_agg(to_jsonb(s)) FROM agent_settings s),
    'policy', (SELECT jsonb_agg(to_jsonb(p)) FROM agent_runner_policy p),
    'autoscaling', (SELECT jsonb_agg(to_jsonb(a)) FROM agent_cloudlab_autoscaling_policy a),
    'hosts', (SELECT jsonb_agg(to_jsonb(h) ORDER BY h.host) FROM agent_runner_hosts h)
)::text
"""


@pytest_asyncio.fixture(name="admin")
async def _admin(host_pool_db, host_pool_store, hosts, monkeypatch):
    """The configuration routes over the real store, with something saved in each place."""
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-audit-tests-0001")
    store = host_pool_store
    for host in ("runner-a", "runner-b"):
        await _enrol(store, host, hosts, slots_total=2)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_runner_hosts SET settings_desired='{"agent_timeout_s": 1800}',
                   settings_revision=0,
                   runtime_versions_available='{"claude-code": ["2.1.220", "2.1.300"]}'"""
        )
        await conn.execute(
            """UPDATE agent_runner_policy SET host_settings='{"agent_timeout_s": 3600}',
                   compute_defaults='{"ssh_connection_id": "key-a"}',
                   sandbox_archive_settings=$1::jsonb, sandbox_archive_revision=1""",
            json.dumps(_archive()),
        )
    for key in ("key-a", "key-b"):
        await store.compute_resources.save_connection(
            connection_id=key,
            name=key,
            provider_id="existing_ssh",
            configuration={},
            secret_ciphertext="ciphertext",
            masked_summary="configured",
            status="verified",
        )
    revision, encoded = await store.settings.seed_settings(
        settings.encode_changes(
            {
                "site.org_name": "",
                "serper_api_key": "first-password",
                "compute.cloudlab_api_url": "https://portal.example",
            }
        )
    )
    settings.apply_settings(revision, encoded)

    app = FastAPI()
    for module in (admin_settings, admin_configuration, admin_hosts, admin_compute):
        app.include_router(module.router)
    secrets = ComputeSecretStore(store.compute_resources, key="compute-key-for-audit-tests" * 2)
    commands = ComputeCommands(
        store=store,
        registry=build_registry(resolver=secrets, transport=SimpleNamespace()),
        secrets=secrets,
    )
    use_services(app, storage=store, compute_commands=commands)
    app.dependency_overrides[verify_admin_access] = lambda: _ACTOR
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
    ) as client:
        yield SimpleNamespace(client=client, db=host_pool_db, store=store)
    settings.reset_settings()


async def _saved(admin) -> str:
    async with admin.db.acquire() as conn:
        return await conn.fetchval(_SAVED_SQL)


async def _records(admin) -> list[dict[str, Any]]:
    async with admin.db.acquire() as conn:
        rows = await conn.fetch(
            "SELECT action, actor_id, admin_ip, details::text FROM agent_admin_audit_log "
            "WHERE action <> 'agent.compute.connection.create' ORDER BY id"
        )
    return [{**dict(row), "details": json.loads(row["details"])} for row in rows]


@_EACH_CHANGE
async def test_a_change_is_recorded_with_the_values_it_replaced(admin, change) -> None:
    path, body, action, details = change

    response = await admin.client.put(path, json=body)

    assert response.status_code == 200, response.text
    assert await _records(admin) == [
        {"action": action, "actor_id": _ACTOR, "admin_ip": "127.0.0.1", "details": details}
    ]


@_EACH_CHANGE
async def test_a_change_never_stands_without_its_record(admin, change) -> None:
    """The record is refused at the commit, as when the process ends there."""
    path, body, _action, _details = change
    before = await _saved(admin)
    async with admin.db.acquire() as conn:
        await conn.execute(
            """CREATE FUNCTION refuse_record() RETURNS trigger LANGUAGE plpgsql AS
               $$ BEGIN RAISE EXCEPTION 'the record is lost'; END $$;
               CREATE CONSTRAINT TRIGGER refuse_record AFTER INSERT ON agent_admin_audit_log
               DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION refuse_record()"""
        )
    try:
        await admin.client.put(path, json=body)
    finally:
        async with admin.db.acquire() as conn:
            await conn.execute("DROP FUNCTION refuse_record CASCADE")

    assert await _records(admin) == []
    assert await _saved(admin) == before


@_EACH_CHANGE
async def test_a_record_that_cannot_be_written_is_counted_and_the_change_kept(
    admin, change
) -> None:
    path, body, action, _details = change
    before = await _saved(admin)
    async with admin.db.acquire() as conn:
        await conn.execute(
            "ALTER TABLE agent_admin_audit_log ADD CONSTRAINT reject_audit_test "
            "CHECK (action = '') NOT VALID"
        )
    try:
        response = await admin.client.put(path, json=body)
    finally:
        async with admin.db.acquire() as conn:
            await conn.execute(
                "ALTER TABLE agent_admin_audit_log DROP CONSTRAINT reject_audit_test"
            )
            failures = await conn.fetch("SELECT action FROM agent_admin_audit_write_failures")

    assert response.status_code == 200, response.text
    assert await _saved(admin) != before
    assert await _records(admin) == []
    assert [row["action"] for row in failures] == [action]


@pytest.mark.parametrize(
    ("change", "first", "old"),
    [
        pytest.param(name, first, old, id=name)
        for name, first, old in (
            (
                "server for new sandboxes",
                "UPDATE agent_runner_policy SET active_host='runner-b'",
                {"changes": {"active_host": {"previous": "runner-b", "value": "runner-a"}}},
            ),
            (
                "agent version",
                """UPDATE agent_runner_policy SET runtime_versions='{"claude-code": "2.1.300"}'""",
                {"old_version": "2.1.300"},
            ),
            (
                "turns at once",
                "UPDATE agent_runner_hosts SET slots_desired=5, slots_total=5",
                {"changes": {"slots": {"previous": 5, "value": 3}}, "reported": 5},
            ),
        )
    ],
)
async def test_the_recorded_previous_value_is_the_one_the_change_replaced(
    admin, change, first, old
) -> None:
    """Another administrator's change commits while this one waits for the lock."""
    path, body, _action, details = _CHANGES[change]
    async with admin.db.acquire() as other, other.transaction():
        await lock_runner_policy(other, exclusive=True)
        saving = asyncio.create_task(admin.client.put(path, json=body))
        await _wait_for_lock_wait(admin.db, "pg_advisory_xact_lock")
        await other.execute(first)
    response = await asyncio.wait_for(saving, timeout=20)

    assert response.status_code == 200, response.text
    assert [row["details"] for row in await _records(admin)] == [{**details, **old}]


@pytest.mark.parametrize(
    "change",
    [
        "application settings",
        "settings for every server",
        "settings for one server",
        "sandbox archive",
        "CloudLab defaults",
        "Chameleon defaults",
        "SSH key",
        "autoscaling",
        "server for new sandboxes",
        "turns at once",
    ],
)
async def test_saving_the_saved_values_again_records_nothing(admin, change) -> None:
    path, body, _action, _details = _CHANGES[change]
    assert (await admin.client.put(path, json=body)).status_code == 200
    saved = await _saved(admin)

    again = await admin.client.put(path, json=body)

    assert again.status_code == 200, again.text
    assert len(await _records(admin)) == 1
    assert await _saved(admin) == saved


async def test_a_first_save_of_the_defaults_records_nothing(admin) -> None:
    """No value an administrator sees changes, so no revision is raised either."""
    await admin.db.execute("""UPDATE agent_settings SET "values" = "values" - 'max_attempts'""")
    await admin.db.execute("UPDATE agent_runner_policy SET compute_defaults = '{}'::jsonb")
    read = (await admin.client.get("/admin/agent/settings")).json()
    form = (await admin.client.get(_CONFIGURATION)).json()["documents"]["compute"]
    shown = {key: one["value"] for key, one in form["settings"].items() if "cloudlab." in key}

    for path, body in (
        ("/admin/agent/settings", {"settings": {"max_attempts": read["values"]["max_attempts"]}}),
        (_CONFIGURATION, _reviewed("compute", form["revision"], shown)),
    ):
        saved = await admin.client.put(path, json=body)
        assert saved.status_code == 200, saved.text

    assert await _records(admin) == []
    assert await admin.db.fetchval(
        "SELECT compute_defaults -> 'cloudlab' IS NOT NULL FROM agent_runner_policy"
    )
    after = (await admin.client.get("/admin/agent/settings")).json()
    assert after["revision"] == read["revision"]
    configuration = (await admin.client.get(_CONFIGURATION)).json()
    assert configuration["documents"]["compute"]["revision"] == form["revision"]


async def test_a_secret_is_recorded_as_set_replaced_or_cleared(admin) -> None:
    for value in ("second-password", "second-password", None, "third-password"):
        response = await admin.client.put(
            "/admin/agent/settings", json={"settings": {"serper_api_key": value}}
        )
        assert response.status_code == 200, response.text

    records = await _records(admin)
    assert [row["details"]["changes"]["serper_api_key"] for row in records] == [
        {"secret": True, "previous": True, "value": True},
        {"secret": True, "previous": True, "value": False},
        {"secret": True, "previous": False, "value": True},
    ]
    assert "-password" not in json.dumps(records)
    assert "ciphertext" not in json.dumps(records)


async def test_an_archive_key_is_recorded_without_its_secret(admin) -> None:
    first, second = "archiveSecret1".ljust(40, "x"), "archiveSecret2".ljust(40, "x")
    keyed = {"aws_access_key_id": "AKIAIOSFODNN7EXAMPLE", "aws_secret_access_key": first}
    for revision, changes in enumerate(
        (keyed, {"aws_secret_access_key": second}, dict.fromkeys(keyed)), start=1
    ):
        response = await admin.client.put(
            _CONFIGURATION, json=_reviewed("sandbox-archive", revision, changes)
        )
        assert response.status_code == 200, response.text

    records = await _records(admin)
    assert [row["details"]["changes"] for row in records] == [
        {
            "aws_access_key_id": {"previous": "", "value": "AKIAIOSFODNN7EXAMPLE"},
            "aws_secret_access_key": {"secret": True, "previous": False, "value": True},
        },
        {"aws_secret_access_key": {"secret": True, "previous": True, "value": True}},
        {
            "aws_access_key_id": {"previous": "AKIAIOSFODNN7EXAMPLE", "value": ""},
            "aws_secret_access_key": {"secret": True, "previous": True, "value": False},
        },
    ]
    assert "archiveSecret" not in json.dumps(records)


async def test_a_long_text_is_recorded_shortened(admin) -> None:
    text = "x" * 5000
    response = await admin.client.put(
        "/admin/agent/settings", json={"settings": {"accounts.terms_text": text}}
    )
    assert response.status_code == 200, response.text

    [record] = await _records(admin)
    recorded = record["details"]["changes"]["accounts.terms_text"]
    assert recorded["previous"] == ""
    assert recorded["value"].startswith("x" * 4096 + "… (5,000 characters, SHA-256 ")


async def test_an_autoscaling_change_names_the_fields_and_never_a_template_parameter(admin) -> None:
    await admin.store.compute_resources.save_connection(
        connection_id="lab-account",
        name="lab-account",
        provider_id="cloudlab",
        configuration={},
        secret_ciphertext="ciphertext",
        masked_summary="configured",
        status="verified",
    )
    first = {
        "connection_id": "lab-account",
        "cloudlab.project": "research",
        "cloudlab.bindings": '{"password": "template-canary"}',
    }
    second = {"renewal_policy.enabled": True, "renewal_policy.reason": "For the course"}
    third = {**dict.fromkeys(second), "cloudlab.project": "teaching", "cloudlab.bindings": None}
    for revision, changes in enumerate((first, second, third)):
        edit = _reviewed("autoscaling", revision, changes, defaults_revision=0)
        response = await admin.client.put(_CONFIGURATION, json=edit)
        assert response.status_code == 200, response.text

    records = await _records(admin)
    assert [row["details"] for row in records] == [
        {
            "revision": 1,
            "changes": {
                "cloudlab.bindings": {"secret": True, "previous": False, "value": True},
                "cloudlab.project": {"previous": None, "value": "research"},
                "connection_id": {"previous": None, "value": "lab-account"},
            },
        },
        {
            "revision": 2,
            "changes": {
                "renewal_policy.enabled": {"previous": False, "value": True},
                "renewal_policy.reason": {"previous": "", "value": "For the course"},
            },
        },
        {
            "revision": 3,
            "changes": {
                "cloudlab.bindings": {"secret": True, "previous": True, "value": False},
                "cloudlab.project": {"previous": "research", "value": "teaching"},
                "renewal_policy.enabled": {"previous": True, "value": False},
                "renewal_policy.reason": {"previous": "For the course", "value": ""},
            },
        },
    ]
    assert "canary" not in json.dumps(records)


async def test_the_application_settings_refuse_what_somebody_changed_and_what_does_not_fit(
    admin,
) -> None:
    settings_route = "/admin/agent/settings"
    theirs = {"settings": {"site.org_name": "Theirs"}, "expected_revision": 1}
    assert (await admin.client.put(settings_route, json=theirs)).status_code == 200
    same = {"settings": {"site.org_name": "Mine"}, "expected_revision": 1}
    assert (await admin.client.put(settings_route, json=same)).status_code == 409
    other = {"settings": {"max_attempts": 7}, "expected_revision": 1}
    assert (await admin.client.put(settings_route, json=other)).status_code == 200
    crossed = {"goals.arm_after_seconds": 3600.0, "goals.stalled_after_seconds": 60.0}
    refused = await admin.client.put(settings_route, json={"settings": crossed})
    assert refused.status_code == 422
    assert refused.json()["detail"]["error"]["setting"] in crossed
    assert len(await _records(admin)) == 2

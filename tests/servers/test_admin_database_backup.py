"""Admin → Database downloads a full backup only when the setting allows it."""

from __future__ import annotations

import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services

from cloud_agent import settings
from cloud_agent.api import admin_database_backup
from cloud_agent.api.admin_database_backup import dump_connection
from cloud_agent.app import install_admin_no_store

ADMIN = {"Authorization": "Bearer test-backup-admin"}
ROUTE = "/admin/agent/database-backup"
DSN = "postgresql://cloud%40agent:p%40ss:word@postgres:5432/cloudagent?sslmode=prefer"


def _allow(allowed: bool = True) -> None:
    settings.apply_settings(1, settings.encode_changes({"database_backup_download": allowed}))


def _script(tmp_path, body: str) -> str:
    path = Path(tmp_path) / "pg_dump"
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


@pytest.fixture
async def backup_api(monkeypatch, tmp_path):
    settings.reset_settings()
    monkeypatch.setenv("ADMIN_TOKEN", "test-backup-admin")
    monkeypatch.setenv("AGENT_DATABASE_URL", DSN)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "not-for-pg-dump")
    monkeypatch.delenv("PGPASSWORD", raising=False)
    monkeypatch.setattr(admin_database_backup, "_running", False)
    dump = {"path": _script(tmp_path, 'printf "PGDMP:%s|%s|%s" "$*" "$PGPASSWORD" "$PGAPPNAME"')}
    monkeypatch.setattr(admin_database_backup, "pg_dump_path", lambda: dump["path"])
    app = FastAPI()
    audit = AsyncMock()
    use_services(app, storage=SimpleNamespace(audit=audit))
    app.include_router(admin_database_backup.router)
    install_admin_no_store(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        yield client, audit, dump
    settings.reset_settings()


def _audited(audit: AsyncMock) -> list[dict]:
    return [call.kwargs for call in audit.record_admin_action.await_args_list]


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_both_routes_require_an_administrator(backup_api, method):
    client, audit, _ = backup_api
    _allow()
    response = await client.request(method, ROUTE)
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
    assert audit.record_admin_action.await_count == 0


async def test_the_status_reports_the_setting_and_pg_dump(backup_api, monkeypatch):
    client, _, _ = backup_api
    response = await client.get(ROUTE, headers=ADMIN)
    assert response.json() == {"enabled": False, "available": True}
    assert response.headers["cache-control"] == "no-store"
    _allow()
    monkeypatch.setattr(admin_database_backup, "pg_dump_path", lambda: None)
    assert (await client.get(ROUTE, headers=ADMIN)).json() == {"enabled": True, "available": False}


async def test_the_download_is_refused_while_the_setting_is_off(backup_api):
    client, audit, _ = backup_api
    response = await client.post(ROUTE, headers=ADMIN)
    assert response.status_code == 409
    assert "Turn on Backup download" in response.json()["detail"]
    assert audit.record_admin_action.await_count == 0


async def test_the_download_streams_pg_dump_with_the_password_kept_off_its_command_line(
    backup_api,
):
    client, audit, _ = backup_api
    _allow()
    response = await client.post(ROUTE, headers=ADMIN)
    assert response.status_code == 200
    arguments, password, application = response.text.removeprefix("PGDMP:").split("|")
    assert arguments == (
        "--format=custom --no-password "
        "--dbname=postgresql://cloud%40agent@postgres:5432/cloudagent?sslmode=prefer"
    )
    assert password == "p@ss:word"
    assert application == "cloud-agent-backup"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="cloud-agent-cloudagent-')
    assert disposition.endswith('.dump"')
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["cache-control"] == "no-store"
    [entry] = _audited(audit)
    assert entry["action"] == "agent.database.backup.download"
    assert entry["success"] is True
    assert entry["details"] == {"bytes": len(response.content)}
    assert admin_database_backup._running is False


async def test_pg_dump_gets_none_of_the_control_planes_secrets(backup_api):
    client, _, dump = backup_api
    _allow()
    dump["path"] = _script(dump["path"].rpartition("/")[0], "env")
    response = await client.post(ROUTE, headers=ADMIN)
    names = {line.partition("=")[0] for line in response.text.splitlines()}
    assert "AGENT_SETTINGS_ENCRYPTION_KEY" not in names
    assert "AGENT_DATABASE_URL" not in names
    assert "ADMIN_TOKEN" not in names
    assert {"PATH", "PGPASSWORD", "PGCONNECT_TIMEOUT"} <= names


async def test_a_dump_that_fails_before_writing_is_a_503_without_its_error(backup_api, caplog):
    client, audit, dump = backup_api
    _allow()
    dump["path"] = _script(
        dump["path"].rpartition("/")[0], "echo 'connection to postgres failed' >&2; exit 1"
    )
    response = await client.post(ROUTE, headers=ADMIN)
    assert response.status_code == 503
    assert "connection to postgres failed" not in response.text
    assert "connection to postgres failed" in caplog.text
    [entry] = _audited(audit)
    assert entry["success"] is False
    assert admin_database_backup._running is False


async def test_a_dump_that_fails_part_way_aborts_the_download(backup_api):
    client, audit, dump = backup_api
    _allow()
    dump["path"] = _script(dump["path"].rpartition("/")[0], "printf PGDMP-partial; exit 2")
    with pytest.raises(RuntimeError, match="status 2"):
        await client.post(ROUTE, headers=ADMIN)
    [entry] = _audited(audit)
    assert entry["success"] is False
    assert entry["details"] == {"bytes": len("PGDMP-partial")}
    assert admin_database_backup._running is False


async def test_one_backup_runs_at_a_time(backup_api, monkeypatch):
    client, audit, _ = backup_api
    _allow()
    monkeypatch.setattr(admin_database_backup, "_running", True)
    response = await client.post(ROUTE, headers=ADMIN)
    assert response.status_code == 409
    assert audit.record_admin_action.await_count == 0


async def test_without_pg_dump_or_a_database_url_nothing_runs(backup_api, monkeypatch):
    client, _, _ = backup_api
    _allow()
    monkeypatch.setenv("AGENT_DATABASE_URL", "sqlite:///agent.db")
    response = await client.post(ROUTE, headers=ADMIN)
    assert response.status_code == 503
    assert "agent.db" not in response.text
    monkeypatch.setattr(admin_database_backup, "pg_dump_path", lambda: None)
    assert (await client.post(ROUTE, headers=ADMIN)).status_code == 503


@pytest.mark.parametrize(
    ("dsn", "uri", "password"),
    [
        ("postgresql://u:pw@db/agent", "postgresql://u@db/agent", "pw"),
        ("postgres+asyncpg://u@db:6543/agent", "postgresql://u@db:6543/agent", None),
        (
            "postgresql://u:a%2Fb@db/agent?host=/run/pg",
            "postgresql://u@db/agent?host=/run/pg",
            "a/b",
        ),
        (
            "postgresql://u@db/agent?sslmode=prefer&password=a%2Fb+c&options=-c%20x%3D1",
            "postgresql://u@db/agent?sslmode=prefer&options=-c%20x%3D1",
            "a/b c",
        ),
        ("postgresql://u@db/agent?p%61ssword=pw", "postgresql://u@db/agent", "pw"),
        ("postgresql://u:@db/agent?password=pw", "postgresql://u@db/agent", "pw"),
        # asyncpg takes the user part's first.
        ("postgresql://u:pw@db/agent?password=other", "postgresql://u@db/agent", "pw"),
    ],
)
def test_the_connection_drops_only_the_password(dsn, uri, password):
    assert dump_connection(dsn) == (uri, password)


@pytest.mark.parametrize("dsn", ["mysql://u:pw@db/agent", "postgresql:///agent"])
def test_a_url_that_is_not_postgres_is_refused_without_repeating_it(dsn):
    with pytest.raises(ValueError, match="not a postgresql:// URL") as refused:
        dump_connection(dsn)
    assert "pw" not in str(refused.value)


@pytest.mark.parametrize("key", ["sslpassword", "sslp%61ssword"])
async def test_a_passphrase_that_pg_dump_takes_only_on_its_command_line_is_refused(
    backup_api, monkeypatch, key
):
    client, _, _ = backup_api
    _allow()
    monkeypatch.setenv("AGENT_DATABASE_URL", f"postgresql://u:pw@db/agent?{key}=phrase")
    response = await client.post(ROUTE, headers=ADMIN)
    assert response.status_code == 503
    assert "sslpassword" in response.json()["detail"]
    assert "phrase" not in response.text.replace("passphrase", "")

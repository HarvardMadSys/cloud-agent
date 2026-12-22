"""A connection's keys survive an edit of its launch and go with a disconnect.

Through the real routes and PostgreSQL.

A program's keys are stored sealed inside its ``launch_spec`` column, which an
edit of the launch replaces whole. The route tests pin what the code hands the
store; this pins the row the database is left with, read back the way a claim
reads it.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent.api import mcp_connections as api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.mcp import sandbox_servers
from cloud_agent.mcp.registry import connection_from_row

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-mcp-keys"
_PATH = "/v1/agent/mcp/connections"
_KEY = "search-key-0001"
_LAUNCH = {
    "command": "npx",
    "args": ["-y", "@scope/search-mcp@1.0.0"],
    "env": {"API_KEY": "secret://API_KEY"},
}


@pytest.fixture(autouse=True)
def _deployment(monkeypatch):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "mcp-key-edit-test-key-0123456789")


def _client(store) -> AsyncClient:
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": _OWNER}
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _opened_keys(store, connection_id: int) -> dict[str, str] | None:
    """The keys a claim would hand the sandbox, or ``None`` if it would refuse the program."""
    row = await store.mcp.get_mcp_connection(connection_id=connection_id, user_id=_OWNER)
    server = sandbox_servers.sandbox_mcp_server(connection_from_row(row), "search")
    return None if server is None else dict(server.secret_env)


async def _create(client: AsyncClient) -> dict[str, Any]:
    created = await client.post(
        _PATH,
        json={
            "label": "Search",
            "transport": "stdio",
            "location": "sandbox",
            "auth_kind": "none",
            "launch": _LAUNCH,
            "env_secrets": {"API_KEY": _KEY},
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


async def test_editing_the_launch_keeps_the_stored_key(job_store) -> None:
    async with _client(job_store) as client:
        connection = await _create(client)
        edited = await client.patch(
            f"{_PATH}/{connection['id']}",
            json={
                "expected_config_revision": connection["config_revision"],
                "launch": {**_LAUNCH, "args": ["-y", "@scope/search-mcp@1.1.0"]},
            },
        )

    assert edited.status_code == 200, edited.text
    assert _KEY not in edited.text
    assert edited.json()["argv"] == ["npx", "-y", "@scope/search-mcp@1.1.0"]
    assert await _opened_keys(job_store, connection["id"]) == {"API_KEY": _KEY}


async def test_an_edit_that_sets_the_key_replaces_it(job_store) -> None:
    async with _client(job_store) as client:
        connection = await _create(client)
        edited = await client.patch(
            f"{_PATH}/{connection['id']}",
            json={
                "expected_config_revision": connection["config_revision"],
                "env_secrets": {"API_KEY": "search-key-0002"},
            },
        )

    assert edited.status_code == 200, edited.text
    assert "search-key-0002" not in edited.text
    assert await _opened_keys(job_store, connection["id"]) == {"API_KEY": "search-key-0002"}


async def test_a_launch_without_the_reference_removes_the_key(job_store) -> None:
    async with _client(job_store) as client:
        connection = await _create(client)
        edited = await client.patch(
            f"{_PATH}/{connection['id']}",
            json={
                "expected_config_revision": connection["config_revision"],
                "launch": {**_LAUNCH, "env": {}},
            },
        )

    assert edited.status_code == 200, edited.text
    row = await job_store.mcp.get_mcp_connection(connection_id=connection["id"], user_id=_OWNER)
    assert "env_secrets" not in row["launch_spec"]
    assert await _opened_keys(job_store, connection["id"]) == {}


async def test_disconnecting_a_program_removes_its_stored_keys(job_store) -> None:
    """The row stays, with the command it ran, and no sealed value anywhere in it."""
    async with _client(job_store) as client:
        connection = await _create(client)
        before = await job_store.mcp.get_mcp_connection(
            connection_id=connection["id"], user_id=_OWNER
        )
        sealed = before["launch_spec"]["env_secrets"]["API_KEY"]
        gone = await client.delete(f"{_PATH}/{connection['id']}")
        shown = await client.get(f"{_PATH}/{connection['id']}")

    assert gone.status_code == 204, gone.text
    row = await job_store.mcp.get_mcp_connection(connection_id=connection["id"], user_id=_OWNER)
    assert row["deleted_at"] is not None
    # Compared outside the assertion, so a failure does not print the value.
    still_stored = sealed in repr(row)
    assert not still_stored
    # What names the program is kept, and is not secret: the reference is a name.
    launch = {key: value for key, value in before["launch_spec"].items() if key != "env_secrets"}
    kept = {key: value for key, value in row["launch_spec"].items() if key != "env_secrets"}
    assert kept == launch
    assert set(row["launch_spec"]) == set(launch)
    # A disconnected program still reads, and a claim would refuse to start it.
    assert shown.status_code == 200, shown.text
    assert shown.json()["argv"] == ["npx", "-y", "@scope/search-mcp@1.0.0"]
    assert await _opened_keys(job_store, connection["id"]) is None


async def test_disconnecting_removes_the_hint_of_a_static_key(job_store) -> None:
    """The four characters kept to recognise a key go with it; the header settings stay."""
    async with _client(job_store) as client:
        created = await client.post(
            _PATH,
            json={
                "label": "Remote",
                "transport": "streamable-http",
                "location": "remote",
                "url": "https://93.184.216.34/mcp",
                "auth_kind": "static",
                "secret": "static-key-0001",
            },
        )
        assert created.status_code == 201, created.text
        connection_id = created.json()["id"]
        before = await job_store.mcp.get_mcp_connection(connection_id=connection_id)
        gone = await client.delete(f"{_PATH}/{connection_id}")
        shown = await client.get(f"{_PATH}/{connection_id}")

    assert gone.status_code == 204, gone.text
    assert before["auth_config"].pop("hint")
    row = await job_store.mcp.get_mcp_connection(connection_id=connection_id)
    assert row["auth_config"] == before["auth_config"]
    assert row["access_token_ciphertext"] is None
    # The disconnected connection still reads, without a hint.
    assert shown.status_code == 200, shown.text
    assert shown.json()["secret_hint"] is None

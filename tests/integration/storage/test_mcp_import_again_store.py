"""A corrected configuration pasted again adds the servers that are missing and no other."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent.api import mcp_connections as api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.mcp import package_pins
from cloud_agent.mcp.registry import mcp_cipher

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-mcp-import-again"
_IMPORT = "/v1/agent/mcp/connections/import"
_ADDED = "already added; to add it a second time, give this entry another name"
_KEPT = (
    "already added, and it keeps the key stored with it; to use another key, "
    "disconnect it first or give this entry another name"
)


@pytest.fixture(autouse=True)
def releases(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The release the registry names for every package: the last one listed."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "mcp-import-again-key-0123456789")
    current = ["1.0.0"]
    answer = httpx.MockTransport(lambda _: httpx.Response(200, json={"version": current[-1]}))
    monkeypatch.setattr(package_pins, "releases", package_pins.Releases(transport=answer))
    return current


async def _paste(store: Any, servers: dict[str, Any], *, save: bool) -> dict[str, Any]:
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": _OWNER}
    text = json.dumps({"mcpServers": servers})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(_IMPORT, json={"text": text, "save": save})
    assert response.status_code == 200, response.text
    return response.json()


def _servers(token: str) -> dict[str, Any]:
    program = {"command": "npx", "args": ["-y", "@scope/files"]}
    return {
        "files": {**program, "env": {"MODE": "fast", "API_KEY": token}},
        "browser": program,
        "docs": {
            "url": "https://docs.example.com/mcp",
            "headers": {"Authorization": f"Bearer {token}"},
        },
    }


async def test_a_paste_saved_in_part_can_be_corrected_and_pasted_again(
    job_store, monkeypatch, releases
) -> None:
    broken = {"command": "docker", "args": ["run", "mcp/fetch"]}
    first = await _paste(job_store, {**_servers("first-token"), "fetch": broken}, save=True)
    assert [row["label"] for row in first["saved"]] == ["files", "browser", "docs"]
    assert [entry["name"] for entry in first["rejected"]] == ["fetch"]

    releases.append("1.1.0")
    monkeypatch.setattr(package_pins, "CACHE_S", 0.0)
    corrected = {**_servers("second-token"), "fetch": {"command": "uvx", "args": ["fetch==1.0.0"]}}
    for save in (False, True):
        again = await _paste(job_store, corrected, save=save)
        assert [draft["label"] for draft in again["drafts"]] == ["fetch"]
        assert {entry["name"]: entry["reason"] for entry in again["rejected"]} == {
            "files": _KEPT,
            "browser": _ADDED,
            "docs": _KEPT,
        }

    rows = {row["label"]: row for row in await job_store.mcp.list_mcp_connections(user_id=_OWNER)}
    assert sorted(rows) == ["browser", "docs", "fetch", "files"]
    assert rows["files"]["launch_spec"]["args"] == ["-y", "@scope/files@1.0.0"]
    sealed = rows["files"]["launch_spec"]["env_secrets"]["API_KEY"]
    assert mcp_cipher().decrypt(sealed) == "first-token"
    assert mcp_cipher().decrypt(rows["docs"]["access_token_ciphertext"]) == "first-token"

    await job_store.mcp.disconnect_mcp_connection(connection_id=rows["docs"]["id"], user_id=_OWNER)
    docs = {"docs": corrected["docs"]}
    assert (await _paste(job_store, docs, save=True))["rejected"] == []


async def test_a_sign_in_never_finished_is_resumed_and_a_working_server_is_not_added_again(
    job_store,
) -> None:
    entry = {"wiki": {"url": "https://wiki.example.com/mcp"}}
    (row,) = (await _paste(job_store, entry, save=True))["saved"]
    resumed = await _paste(job_store, entry, save=True)
    assert [saved["id"] for saved in resumed["saved"]] == [row["id"]]

    assert await job_store.mcp.set_mcp_connection_status(connection_id=row["id"], status="active")
    assert (await _paste(job_store, entry, save=False))["rejected"] == [
        {"name": "wiki", "reason": _ADDED}
    ]

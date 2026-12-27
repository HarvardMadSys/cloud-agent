"""Named projects take any name a person writes, whatever its lower case is."""

from __future__ import annotations

from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.owners import FakeOwners

from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api.deps import get_agent_app_credentials, get_owner_directory, get_storage
from cloud_agent.app import create_app
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_PATH = "/v1/agent/named-projects"
_REPOSITORIES = [{"repo": "owner/name"}]


@pytest_asyncio.fixture
async def client(pool: Any, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name")
    app = create_app()
    app.dependency_overrides[get_storage] = lambda: Storage(pool)
    app.dependency_overrides[get_owner_directory] = lambda: FakeOwners()
    app.dependency_overrides[get_agent_app_credentials] = lambda: None
    app.dependency_overrides[authenticate_agent_owner] = lambda: {
        "user_id": "user-1",
        "role": "free",
        "authenticated": True,
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


# Python writes these in lower case with a final sigma, and with two characters for one.
@pytest.mark.parametrize("name", ["ΟΔΟΣ", "İstanbul"])
async def test_a_name_whose_lower_case_python_and_postgres_write_differently(
    client: AsyncClient, name: str
) -> None:
    created = await client.post(_PATH, json={"name": f" {name} ", "repositories": _REPOSITORIES})
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["name"] == name

    taken = await client.post(_PATH, json={"name": name, "repositories": _REPOSITORIES})
    assert taken.status_code == 409, taken.text

    renamed = await client.patch(
        f"{_PATH}/{project['id']}",
        json={"revision": 1, "name": f"{name} 2", "repositories": _REPOSITORIES},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == f"{name} 2"

"""A pasted configuration PostgreSQL cannot store is refused before it reaches the database.

The route tests pin the refusal of every field against an in-memory store. This
saves a paste of each kind through the real routes into PostgreSQL -- one in a
plain column, which failed the insert as a 500, and one in a secret, which was
sealed, stored and could never be sent -- and checks that a clean paste still saves.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from tests.unit.test_mcp_import_unstorable_text import (
    CHARACTERS,
    FIELDS,
    TOML_NUL,
    TOML_NUL_REFUSAL,
)

from cloud_agent.api import mcp_connections as api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._parameters import refuse_unstorable_parameters
from cloud_agent.api.deps import get_storage
from cloud_agent.app import install_admin_no_store

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-mcp-import-text"
_IMPORT = "/v1/agent/mcp/connections/import"
#: A plain column and a sealed secret: the two ways PostgreSQL failed such a paste.
_STORED_AS = [field for field in FIELDS if field.id in {"label", "secret-env-value"}]


@pytest.fixture(autouse=True)
def _deployment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "mcp-import-text-test-key-0123456789")


async def _save(store: Any, text: str) -> Any:
    """Save ``text`` as the application would, behind the check every person's body gets."""
    app = FastAPI(dependencies=[Depends(refuse_unstorable_parameters)])
    install_admin_no_store(app)
    app.include_router(api.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": _OWNER}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(
            _IMPORT,
            content=json.dumps({"text": text, "save": True}).encode(),
            headers={"Content-Type": "application/json"},
        )


async def _labels(store: Any) -> list[str]:
    rows = await store.mcp.list_mcp_connections(user_id=_OWNER, include_deleted=True)
    return sorted(row["label"] for row in rows)


@pytest.mark.parametrize(("character", "what"), CHARACTERS)
@pytest.mark.parametrize(("document", "where"), _STORED_AS)
async def test_a_paste_postgres_cannot_store_saves_nothing(
    job_store, document: Any, where: str, character: str, what: str
) -> None:
    response = await _save(job_store, json.dumps(document(character)))

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["error"]["message"] == (
        f"{where} holds {what}, which cannot be saved"
    )
    assert await _labels(job_store) == []


async def test_a_nul_escaped_in_toml_saves_nothing(job_store) -> None:
    response = await _save(job_store, TOML_NUL)

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["error"]["message"] == TOML_NUL_REFUSAL
    assert await _labels(job_store) == []


async def test_a_clean_paste_is_saved(job_store) -> None:
    """Its label, address, headers, command and environment all reach their columns."""
    text = json.dumps(
        {
            "mcpServers": {
                "docs \U0001f4da": {
                    "url": "https://docs.example.com/mcp",
                    "headers": {"Authorization": "Bearer abcdefghij"},
                },
                "wiki": {
                    "command": "npx",
                    "args": ["-y", "@scope/wiki@1.0.0", "--mode=fast"],
                    "env": {"MODE": "fast", "API_KEY": "abcdefghij"},
                },
            }
        }
    )

    response = await _save(job_store, text)

    assert response.status_code == 200, response.text
    assert sorted(row["label"] for row in response.json()["saved"]) == ["docs \U0001f4da", "wiki"]
    assert await _labels(job_store) == ["docs \U0001f4da", "wiki"]

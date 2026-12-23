"""A value nested deeper than a response can carry fails no list that holds it."""

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _claim_body,
    _create_job,
    client,
    store,
)
from tests.support.owners import on_connection
from tests.unit.test_mcp_connections_api import FakeStore, _client as mcp_client, _seed

from cloud_agent.schemas.jobs import MAX_JOB_METADATA_DEPTH
from cloud_agent_shared.event_payloads import FLATTENING_NOTICE

if TYPE_CHECKING:
    from httpx import AsyncClient
    from tests.support.fake_storage import FakeStorage

pytestmark = pytest.mark.asyncio

#: Past the 255 levels pydantic writes.
_TOO_DEEP = 300


def _nested(levels: int) -> dict[str, Any]:
    """An object holding a list in a list, ``levels`` objects and arrays deep in all."""
    value: Any = "bottom"
    for _ in range(levels - 1):
        value = [value]
    return {"value": value}


@pytest.mark.parametrize("levels", [MAX_JOB_METADATA_DEPTH + 1, _TOO_DEEP, 5_000])
async def test_metadata_nested_past_its_limit_stores_no_task(
    client: AsyncClient, store: FakeStorage, levels: int
) -> None:
    body = {"repo": "owner/name", "task_prompt": "fix it", "model": "glm-5.1"}
    refused = await client.post(
        "/v1/agent/jobs", json=on_connection({**body, "metadata": _nested(levels)})
    )
    assert refused.status_code == 422, refused.text
    assert [error["loc"] for error in refused.json()["detail"]] == [["body", "metadata"]]
    assert store.jobs == {}


async def test_metadata_at_its_limit_is_kept_as_it_was_sent(client: AsyncClient) -> None:
    metadata = _nested(MAX_JOB_METADATA_DEPTH)
    created = await client.post(
        "/v1/agent/jobs",
        json=on_connection(
            {
                "repo": "owner/name",
                "task_prompt": "fix it",
                "model": "glm-5.1",
                "metadata": metadata,
            }
        ),
    )
    assert created.status_code == 201, created.text
    assert created.json()["metadata"] == metadata


async def test_a_stored_task_with_deeper_metadata_is_listed_and_claimed(
    client: AsyncClient, store: FakeStorage
) -> None:
    job_id = await _create_job(client)
    store.jobs[job_id]["metadata"] = {"origin": "script", **_nested(_TOO_DEEP)}

    listed = await client.get("/v1/agent/jobs")
    assert listed.status_code == 200, listed.text
    [shown] = listed.json()["jobs"]
    assert shown["metadata"]["origin"] == "script"
    assert FLATTENING_NOTICE.strip() in str(shown["metadata"]["value"])

    claimed = await client.post("/v1/agent/worker/claim", json=_claim_body())
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["job_id"] == job_id
    assert claimed.json()["metadata"]["origin"] == "script"


async def test_a_tool_with_a_deep_schema_is_shown_beside_the_others() -> None:
    fake = FakeStore()
    connection_id = _seed(fake)
    fake.capabilities[connection_id] = {
        "tools": [
            {"name": "deep_schema", "input_schema": {"type": "object", **_nested(_TOO_DEEP)}},
            {"name": "deep_annotations", "annotations": _nested(_TOO_DEEP)},
            {"name": "plain"},
        ]
    }
    with mcp_client(fake) as http:
        tools_shown = http.get(f"/v1/agent/mcp/connections/{connection_id}/capabilities")
    assert tools_shown.status_code == 200, tools_shown.text
    shown = tools_shown.json()
    assert [tool["name"] for tool in shown] == ["deep_schema", "deep_annotations", "plain"]
    assert shown[0]["input_schema"]["type"] == "object"
    assert FLATTENING_NOTICE.strip() in str(shown[1]["annotations"]["value"])

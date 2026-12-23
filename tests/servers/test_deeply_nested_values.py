"""A value nested deeper than a response can carry fails no list that holds it."""

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from tests.servers.test_environment_snapshots_api import _app as environments_app, _snapshots
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _create_job,
    client,
    store,
)
from tests.support.owners import on_connection
from tests.unit.test_mcp_connections_api import FakeStore, _client as mcp_client, _seed
from tests.unit.test_mcp_invocation_history_reads import _PAGE, _history

from cloud_agent.mcp.host import encode_arguments
from cloud_agent.mcp.registry import invocation_cipher
from cloud_agent.schemas.jobs import MAX_JOB_METADATA_DEPTH
from cloud_agent_shared.event_payloads import FLATTENING_NOTICE, nested_past

if TYPE_CHECKING:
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

    claimed = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["job_id"] == job_id
    assert claimed.json()["metadata"]["origin"] == "script"


async def test_a_waiting_mcp_call_with_deep_arguments_is_shown_beside_the_others() -> None:
    fake = FakeStore()
    _history(fake, [_seed(fake)], rows=2)
    fake.invocations[1]["arguments_ciphertext"] = invocation_cipher().encrypt(
        encode_arguments({"title": "Fix", **_nested(_TOO_DEEP)})
    )
    with mcp_client(fake) as http:
        answer = http.get("/v1/agent/mcp/invocations", params=_PAGE)
    assert answer.status_code == 200, answer.text
    views = {view["id"]: view for view in answer.json()["invocations"]}
    assert set(views) == {1, 2}
    assert views[1]["arguments"]["title"] == "Fix"
    assert FLATTENING_NOTICE.strip() in str(views[1]["arguments"]["value"])


async def test_a_tool_with_a_deep_schema_is_shown_beside_the_others() -> None:
    fake = FakeStore()
    connection_id = _seed(fake)
    _history(fake, [connection_id], rows=1)
    tools = fake.capabilities[connection_id]["tools"]
    tools[0]["input_schema"] = {"type": "object", **_nested(_TOO_DEEP)}
    tools[1]["annotations"] = _nested(_TOO_DEEP)
    with mcp_client(fake) as http:
        tools_shown = http.get(f"/v1/agent/mcp/connections/{connection_id}/capabilities")
        calls = http.get("/v1/agent/mcp/invocations", params=_PAGE)
    assert tools_shown.status_code == 200, tools_shown.text
    shown = tools_shown.json()
    assert [tool["name"] for tool in shown] == [f"tool_{index}" for index in range(5)]
    assert shown[0]["input_schema"]["type"] == "object"
    # The waiting call is one of ``tool_1``, whose annotations it repeats.
    assert calls.status_code == 200, calls.text
    [call] = calls.json()["invocations"]
    assert call["capability_name"] == "tool_1"


async def test_a_step_of_an_environment_test_is_stored_no_deeper_than_its_owner_can_read() -> None:
    repository = SimpleNamespace(update_environment_run=AsyncMock(return_value=True))
    app = environments_app(
        SimpleNamespace(environments=repository, environment_snapshots=_snapshots())
    )
    step = {"phase": "install", "state": "running", "output": "ok"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        reported = await http.post(
            "/v1/agent/worker/environment-runs/run",
            json={"generation": 2, "steps": [step, {**step, **_nested(_TOO_DEEP)}]},
        )
    assert reported.status_code == 200, reported.text
    stored = repository.update_environment_run.await_args.args[3]["steps"]
    assert stored[0] == step
    assert stored[1]["output"] == "ok"
    assert not nested_past(stored, 100)

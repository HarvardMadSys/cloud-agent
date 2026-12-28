"""A project's conversation asks for access to each of its repositories, as one repository's does."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from tests.integration.servers.test_pending_message_queue import api as api

from cloud_agent.api import environments
from cloud_agent_shared.shared_protocol import CLOSED_REPOSITORIES_CAPABILITY as _CLOSES

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_FIRST, _SECOND = "owner/name", "owner/second"


@pytest_asyncio.fixture
async def chat(api: Api, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A conversation in a project of two repositories, the second since withdrawn."""
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", f"{_FIRST},{_SECOND}")
    api.app.include_router(environments.router)
    project = await api.client.post(
        "/v1/agent/named-projects",
        json={"name": "Checkout", "repositories": [{"repo": _FIRST}, {"repo": _SECOND}]},
    )
    assert project.status_code == 201, project.text
    job = await api.create(repo=None, project_id=project.json()["id"], base_sha=None)
    await api.finish({**await api.start(job), "base_sha": "a" * 40})
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", _FIRST)
    return job


async def test_a_message_is_refused_before_it_is_accepted(api: Api, chat: dict[str, Any]) -> None:
    refused = await api.send(chat["thread_id"], "go on")

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["error"]["type"] == "repo_not_allowed"
    assert len(await api.turns(chat["thread_id"])) == 1


@pytest.mark.parametrize(
    ("action", "body"),
    [("retry", None), ("runtime", {"runtime_revision": 0}), ("skip-start", None)],
)
async def test_the_environment_of_the_workspace_is_not_touched(
    api: Api, chat: dict[str, Any], action: str, body: dict[str, int] | None
) -> None:
    refused = await api.client.post(
        f"/v1/agent/jobs/{chat['id']}/thread/environment/{action}", json=body
    )

    assert refused.status_code == 403, refused.text


async def test_a_host_closes_folders_once_it_says_that_it_can(
    api: Api, chat: dict[str, Any]
) -> None:
    host = await api.pool.fetchval("SELECT host FROM agent_runner_hosts LIMIT 1")

    async def can() -> bool:
        return await api.store.sandbox.host_advertises(host=host, capability=_CLOSES)

    await api.pool.execute(
        "UPDATE agent_runner_hosts SET capabilities = capabilities - $1", _CLOSES
    )
    assert not await can()
    await api.pool.execute(
        "UPDATE agent_runner_hosts SET capabilities = capabilities || to_jsonb($1::text)", _CLOSES
    )
    assert await can()
    assert not await api.store.sandbox.host_advertises(host="gone", capability=_CLOSES)

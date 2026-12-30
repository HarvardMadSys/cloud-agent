"""What hosts call answers under ``/v1/host/`` as under the former prefixes."""

from __future__ import annotations

import httpx
import pytest

from cloud_agent.app import create_app
from cloud_agent.metrics.http import HTTP_REQUESTS, UNMATCHED, HttpMetrics

pytestmark = pytest.mark.asyncio


#: These have no route at either path.
_NO_ROUTE = {"/v1/host/jobs/a%2Fb/release", "/v1/host/nothing", "/v1/host/", "/v1/host"}


@pytest.mark.parametrize(
    ("method", "path", "former"),
    [
        ("POST", "/v1/host/register", "/v1/agent/host/register"),
        ("POST", "/v1/host/heartbeat", "/v1/agent/host/heartbeat"),
        ("POST", "/v1/host/profiling-policy", "/v1/agent/hosts/profiling-policy"),
        ("POST", "/v1/host/claim", "/v1/agent/worker/claim"),
        ("POST", "/v1/host/jobs/ajob_1/release", "/v1/agent/worker/jobs/ajob_1/release"),
        ("POST", "/v1/host/jobs/a%2Fb/release", "/v1/agent/worker/jobs/a%2Fb/release"),
        ("GET", "/v1/host/nothing", "/v1/agent/worker/nothing"),
        ("GET", "/v1/host/", "/v1/agent/worker/"),
        ("GET", "/v1/host", "/v1/agent/worker"),
    ],
)
async def test_a_host_gets_the_same_answer_at_both_paths(
    method: str, path: str, former: str
) -> None:
    transport = httpx.ASGITransport(app=create_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        answers = [await client.request(method, each) for each in (path, former)]
    now, before = [(answer.status_code, answer.content) for answer in answers]
    assert now == before
    assert (now[0] == 404) == (path in _NO_ROUTE), now


async def test_the_metrics_name_the_route_of_a_call_under_the_one_prefix() -> None:
    """The alerts tell hosts' calls from people's by the route's name."""

    def counted(route: str) -> float:
        samples = HTTP_REQUESTS.collect()[0].samples
        return sum(each.value for each in samples if each.labels.get("route") == route)

    route = "/v1/agent/worker/jobs/{job_id}/release"
    before = counted(route), counted(UNMATCHED)
    app = HttpMetrics(create_app())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post("/v1/host/jobs/ajob_1/release")
    assert counted(route) > before[0]
    assert counted(UNMATCHED) == before[1]

"""A forced removal of a host names its reason, and is refused by name when that has passed."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response

from cloud_agent.api import admin_hosts
from cloud_agent.api.deps import get_storage, verify_admin_access


async def _force(remove_host: AsyncMock, reason: str) -> Response:
    app = FastAPI()
    app.include_router(admin_hosts.router)
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        host_pool=SimpleNamespace(remove_host=remove_host)
    )
    app.dependency_overrides[verify_admin_access] = lambda: "admin@test"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(
            "/admin/agent/runner-hosts/runner-a/remove",
            params={"force": "true", "reason": reason},
        )


@pytest.mark.parametrize(
    ("reason", "outcome", "code"),
    [
        ("gone", "still_reporting", "host_still_reporting"),
        ("now", "not_removing", "removal_not_pending"),
        ("deployment", "not_held", "deployment_drain_ended"),
    ],
)
async def test_a_reason_that_no_longer_holds_is_refused_by_name(
    reason: str, outcome: str, code: str
):
    remove_host = AsyncMock(return_value=outcome)

    response = await _force(remove_host, reason)

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == code
    remove_host.assert_awaited_once_with(
        host="runner-a", force=True, reason=reason, allow_unmoved=False
    )


async def test_an_unknown_reason_is_refused_before_the_host_is_touched():
    remove_host = AsyncMock()

    response = await _force(remove_host, "because")

    assert response.status_code == 422
    remove_host.assert_not_awaited()

"""The absolute expiration an administrator asks a lease to be extended to."""

from __future__ import annotations

import pytest
from tests.servers.test_admin_compute import ADMIN, allocation, compute_api as compute_api

pytestmark = pytest.mark.asyncio


async def _extend(client, target: str):
    _body, operation = await allocation(client)
    return await client.post(
        f"/admin/agent/compute-allocations/{operation['allocation_id']}/extend",
        headers=ADMIN,
        json={
            "request_id": "extend-once",
            "target_expires_at": target,
            "reason": "Keep the sandboxes",
        },
    )


@pytest.mark.parametrize(
    "target",
    [
        # After the year 9999, once converted to UTC as every provider converts it.
        "9999-12-31T23:00:00-05:00",
        "2099-01-01T00:00:00",
    ],
)
async def test_an_expiration_no_provider_can_be_sent_is_refused(compute_api, target):
    client, repo, _app = compute_api

    refused = await _extend(client, target)

    assert refused.status_code == 422, refused.text
    assert {row["kind"] for row in repo.operations.values()} == {"acquire"}


async def test_an_expiration_is_kept_as_one_instant_in_utc(compute_api):
    client, repo, _app = compute_api

    accepted = await _extend(client, "2099-01-01T00:00:00+05:00")

    assert accepted.status_code == 202, accepted.text
    [queued] = [row for row in repo.operations.values() if row["kind"] == "extend"]
    assert queued["parameters"]["target_expires_at"] == "2098-12-31T19:00:00Z"

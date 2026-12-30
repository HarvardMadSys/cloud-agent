"""The capacity history the admin page reads: a whole window, or what is new in it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.unit.test_host_pool_api import (  # noqa: F401 - the shared pytest fixture
    ADMIN,
    _enroll,
    client,
)


def _row(bucket_at: datetime) -> dict[str, Any]:
    return {
        "bucket_at": bucket_at,
        "sampled_at": bucket_at + timedelta(seconds=20),
        "linux_boot_id": "00000000-0000-4000-8000-000000000002",
        "cpu_percent": 37.2,
        "cpu_logical_count": 32,
        "cpu_window_seconds": 30.0,
        "cpu_missing_reason": None,
        "memory_total_bytes": 128 * 1024**3,
        "memory_available_bytes": 86 * 1024**3,
        "memory_missing_reason": None,
    }


async def test_capacity_history_of_an_unknown_host_is_not_found(client):
    async_client, _store = client
    response = await async_client.get(
        "/admin/agent/runner-hosts/nobody/capacity-history", headers=ADMIN
    )
    assert response.status_code == 404


async def test_capacity_history_refuses_a_range_it_does_not_serve(client):
    """A substituted default would draw a window the label does not name."""
    async_client, store = client
    await _enroll(async_client, store)

    response = await async_client.get(
        "/admin/agent/runner-hosts/runner-a/capacity-history?range=7d", headers=ADMIN
    )

    assert response.status_code == 422
    assert "1h" in response.text


async def test_capacity_history_returns_an_explicit_gap_per_missing_minute(client):
    async_client, store = client
    await _enroll(async_client, store)

    until = datetime.now(UTC).replace(second=0, microsecond=0)
    store.history["runner-a"] = [_row(until - timedelta(minutes=3))]

    response = await async_client.get(
        "/admin/agent/runner-hosts/runner-a/capacity-history?range=1h", headers=ADMIN
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["resolution_seconds"] == 60
    assert body["semantics"] == "sampled_observation"
    assert body["capacity_epoch"]
    assert len(body["points"]) == 61
    observed = [point for point in body["points"] if point["sampled_at"] is not None]
    assert len(observed) == 1
    assert observed[0]["cpu_percent"] == pytest.approx(37.2)
    assert observed[0]["memory_used_percent"] == pytest.approx(32.8125)
    # Everything else is a hole, and a hole is null rather than zero.
    assert all(
        point["cpu_percent"] is None for point in body["points"] if point["sampled_at"] is None
    )


async def test_capacity_history_answers_only_the_points_a_client_lacks(client):
    """A day is 1,441 points and gains one a minute, so a poll does not read it all again."""
    async_client, store = client
    await _enroll(async_client, store)
    until = datetime.now(UTC).replace(second=0, microsecond=0)
    store.history["runner-a"] = [_row(until - timedelta(minutes=ago)) for ago in range(1441)]
    path = "/admin/agent/runner-hosts/runner-a/capacity-history"

    async def read(**params: str):
        response = await async_client.get(path, params={"range": "24h", **params}, headers=ADMIN)
        assert response.status_code == 200
        return response

    whole = await read()
    later = await read(points_since=(until - timedelta(minutes=5)).isoformat())

    assert len(whole.json()["points"]) == 1441
    # The window is the range's own: only its points are fewer, and they are the same ones. The
    # clock may pass a minute before each read.
    assert len(later.json()["points"]) <= 8
    known = [point for point in later.json()["points"] if point in whole.json()["points"]]
    assert len(known) >= 5
    window = datetime.fromisoformat(later.json()["until"]) - datetime.fromisoformat(
        later.json()["since"]
    )
    assert window == timedelta(hours=24)
    assert len(later.content) < len(whole.content) / 100


async def test_capacity_history_refuses_a_time_without_its_zone(client):
    async_client, store = client
    await _enroll(async_client, store)

    response = await async_client.get(
        "/admin/agent/runner-hosts/runner-a/capacity-history?points_since=2026-09-11T12:00:00",
        headers=ADMIN,
    )

    assert response.status_code == 422

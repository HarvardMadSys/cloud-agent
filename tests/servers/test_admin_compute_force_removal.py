"""Forcing out a server its provider cannot confirm gone, through the admin API."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from tests.servers.test_admin_compute import ADMIN, compute_api as compute_api

from cloud_agent.domain.compute import RECLAIMED_QUIET_SECONDS
from cloud_agent.ports.errors import ConflictCode, StorageConflict

pytestmark = pytest.mark.asyncio


def _store(monkeypatch, repo, *, stated: int | None = 5, removal: Exception | None = None):
    """The three store steps a forced removal takes, each answering as given."""
    calls = {
        "record_allocation_gone": AsyncMock(return_value=stated),
        "lose_reclaimed_groups": AsyncMock(return_value=[]),
        "remove_allocation": AsyncMock(side_effect=removal),
    }
    for name, mock in calls.items():
        monkeypatch.setattr(repo, name, mock, raising=False)
    return calls


async def _force(client, revision: int = 4):
    return await client.request(
        "DELETE",
        "/admin/agent/servers/allocation-a?force=true",
        headers=ADMIN,
        json={"expected_revision": revision},
    )


def _actions(repo) -> list[str]:
    return [row["action"] for row in repo.audit_rows]


async def test_force_states_the_machine_gone_then_removes_at_the_new_revision(
    compute_api, monkeypatch
):
    client, repo, _ = compute_api
    calls = _store(monkeypatch, repo, stated=5)

    response = await _force(client)

    assert response.status_code == 200, response.text
    assert response.json() == {"removed": True}
    assert response.headers["cache-control"] == "no-store"
    calls["record_allocation_gone"].assert_awaited_once_with(
        allocation_id="allocation-a", expected_revision=4, quiet_seconds=RECLAIMED_QUIET_SECONDS
    )
    calls["lose_reclaimed_groups"].assert_awaited_once_with(
        allocation_id="allocation-a", quiet_seconds=RECLAIMED_QUIET_SECONDS
    )
    calls["remove_allocation"].assert_awaited_once_with(
        allocation_id="allocation-a", expected_revision=5
    )
    assert _actions(repo) == ["agent.compute.server.force_remove", "agent.compute.server.remove"]
    assert [row["details"] for row in repo.audit_rows] == [{"allocation_id": "allocation-a"}] * 2


async def test_force_on_a_server_that_already_ended_only_removes_it(compute_api, monkeypatch):
    """Its provider confirmed the machine gone first: nobody stated anything."""
    client, repo, _ = compute_api
    calls = _store(monkeypatch, repo, stated=None)

    response = await _force(client)

    assert response.status_code == 200, response.text
    calls["remove_allocation"].assert_awaited_once_with(
        allocation_id="allocation-a", expected_revision=4
    )
    assert _actions(repo) == ["agent.compute.server.remove"]


async def test_records_kept_after_the_statement_answer_with_why(compute_api, monkeypatch):
    client, repo, _ = compute_api
    _store(
        monkeypatch,
        repo,
        stated=5,
        removal=StorageConflict(ConflictCode.RETAINED_GROUPS_PRESENT),
    )

    response = await _force(client)

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "server_ended_records_kept"
    assert detail["message"].startswith("The server is now recorded as gone")
    assert "retained sandboxes" in detail["message"]
    # The statement stands and is audited; the removal did not happen.
    assert _actions(repo) == ["agent.compute.server.force_remove"]


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("host_still_reporting", 409),
        ("operation_in_flight", 409),
        ("rotation_in_progress", 409),
        ("placement_pinned", 409),
        ("revision_conflict", 409),
        ("allocation_not_found", 404),
    ],
)
async def test_a_refused_statement_changes_nothing_and_is_not_audited(
    compute_api, monkeypatch, code, status
):
    client, repo, _ = compute_api
    calls = _store(monkeypatch, repo)
    calls["record_allocation_gone"].side_effect = StorageConflict(ConflictCode(code))

    response = await _force(client)

    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    calls["lose_reclaimed_groups"].assert_not_awaited()
    calls["remove_allocation"].assert_not_awaited()
    assert repo.audit_rows == []


async def test_an_ended_servers_refused_removal_answers_as_an_ordinary_one(
    compute_api, monkeypatch
):
    client, repo, _ = compute_api
    _store(
        monkeypatch,
        repo,
        stated=None,
        removal=StorageConflict(ConflictCode.RETAINED_GROUPS_PRESENT),
    )

    response = await _force(client)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "retained_groups_present"
    assert repo.audit_rows == []


async def test_an_ordinary_removal_never_states_anything(compute_api, monkeypatch):
    client, repo, _ = compute_api
    calls = _store(monkeypatch, repo)

    response = await client.request(
        "DELETE", "/admin/agent/servers/allocation-a", headers=ADMIN, json={"expected_revision": 4}
    )

    assert response.status_code == 200, response.text
    calls["record_allocation_gone"].assert_not_awaited()
    calls["lose_reclaimed_groups"].assert_not_awaited()
    assert _actions(repo) == ["agent.compute.server.remove"]
    assert repo.audit_rows[0]["details"] == {"allocation_id": "allocation-a"}

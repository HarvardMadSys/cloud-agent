"""The operation list reads every allocation once, however many operations it holds."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from tests.servers.test_admin_compute import MemoryResources
from tests.support.saved_settings import adopt_settings
from tests.support.storage import partial_storage

from cloud_agent.application.compute.compute_resources import ComputeCommands
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore


def _operation(index: int, allocation_id: str | None, **changes: Any) -> dict[str, Any]:
    return {
        "id": f"op-{index}",
        "request_id": f"request-{index}",
        "allocation_id": allocation_id,
        "kind": "inspect",
        "state": "succeeded",
        "step": "inspect",
        "message": "",
        "result": {},
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
        **changes,
    }


@pytest.mark.asyncio
async def test_the_list_reads_allocations_once_and_shows_what_each_operation_does(
    monkeypatch,
) -> None:
    repo = MemoryResources()
    adopt_settings(monkeypatch, {"compute.observation_seconds": 75})
    commands = ComputeCommands(
        store=partial_storage(compute_resources=repo),
        registry=build_registry(resolver=AsyncMock(), transport=AsyncMock()),
        secrets=ComputeSecretStore(repo, key="test-compute-key-material" * 2),
    )
    repo.allocations = {
        "kept": {"id": "kept", "external_id": None},
        "released": {"id": "released", "release_committed_at": datetime.now(UTC)},
    }
    operations = [
        # Unknown without a resource: it can be resolved, which only its allocation tells.
        _operation(0, "kept", kind="acquire", state="unknown"),
        # Failed after the release was committed: nothing can be done with it.
        _operation(1, "released", kind="extend", state="failed"),
        _operation(2, None, kind="import", state="failed"),
        _operation(3, "forgotten", state="failed"),
        *(_operation(index, "kept") for index in range(4, 30)),
    ]
    repo.operations = {operation["id"]: operation for operation in operations}
    one_by_one = [await commands.operation_view(operation) for operation in operations]
    assert "resolve" in one_by_one[0]["allowed_actions"]
    assert one_by_one[1]["allowed_actions"] == []
    assert one_by_one[2]["allowed_actions"]

    listed = AsyncMock(side_effect=repo.list_allocations)
    read = AsyncMock(side_effect=repo.get_allocation)
    repo.list_allocations = listed  # type: ignore[method-assign]
    repo.get_allocation = read  # type: ignore[method-assign]

    assert (await commands.operations())["operations"] == one_by_one
    assert listed.await_count == 1
    assert read.await_count == 0

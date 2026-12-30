"""An administrator lets a lost sandbox be restored from its checkpoint again."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from tests.servers.test_admin_runs import ADMIN, setup as run_setup  # noqa: F401
from tests.servers.test_admin_sandboxes import PREFIX, sandbox_detail, setup  # noqa: F401
from tests.support.owners import SESSIONS
from tests.support.usage import END

from cloud_agent.api import admin_sandboxes
from cloud_agent.api.deps import get_storage
from cloud_agent.domain.sandbox_group import LostRestorePoint
from cloud_agent.sandbox_archive.sandbox_archive import (
    SandboxArchiveError,
    SandboxArchiveMissing,
    SandboxArchiveVerificationError,
)

_POINT = LostRestorePoint("c" * 32, "cloud-agent/sandbox/v2/checkpoint.oci.tar", "version-1", 4096)
_REVIEWED = {"generation": 5, "container_id": None, "last_activity_at": END.isoformat()}


async def _ask(
    page: Any,
    *,
    result: str = "accepted",
    point: LostRestorePoint | None = _POINT,
    available: bool = True,
    s3: Exception | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[Any, SimpleNamespace, SimpleNamespace]:
    app, queries, _ = page
    queries.detail = AsyncMock(return_value=sandbox_detail(state="cold", container_id=None))
    commands = SimpleNamespace(
        lost_restore_point=AsyncMock(return_value=point),
        return_lost_to_checkpoint=AsyncMock(return_value=result),
    )
    archives = SimpleNamespace(available=available, verify_checkpoint=AsyncMock(side_effect=s3))
    app.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=SESSIONS, sandbox=commands, admin_sandboxes=queries
    )
    app.dependency_overrides[admin_sandboxes.get_checkpoint_archives] = lambda: archives
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            f"{PREFIX}/asbx_other/restore-checkpoint",
            headers=ADMIN if headers is None else headers,
            json=_REVIEWED,
        )
    return response, commands, archives


async def test_the_checkpoint_is_looked_up_before_the_sandbox_waits_in_it(setup):  # noqa: F811
    response, commands, archives = await _ask(setup)
    assert response.status_code == 200
    assert response.json()["sandbox"]["state"] == "cold"
    assert "PRIVATE" not in response.text
    archives.verify_checkpoint.assert_awaited_once_with(
        _POINT.object_key, _POINT.version_id, _POINT.size_bytes
    )
    commands.return_lost_to_checkpoint.assert_awaited_once_with(
        sandbox_id="asbx_other",
        checkpoint_id=_POINT.checkpoint_id,
        generation=5,
        container_id=None,
        last_activity_at=END,
        actor_id="admin-token",
        admin_ip="127.0.0.1",
    )


@pytest.mark.parametrize(
    ("s3", "status", "says"),
    [
        (SandboxArchiveMissing("gone"), 409, "no longer in the archive bucket"),
        (SandboxArchiveVerificationError("size"), 409, "not the one that was reported"),
        (SandboxArchiveError("refused"), 503, "S3 did not say whether"),
    ],
)
async def test_a_checkpoint_that_s3_does_not_confirm_changes_nothing(
    setup,  # noqa: F811
    s3: Exception,
    status: int,
    says: str,
):
    response, commands, _ = await _ask(setup, s3=s3)
    assert response.status_code == status
    assert says in response.json()["detail"]
    commands.return_lost_to_checkpoint.assert_not_awaited()


async def test_a_deployment_without_archives_restores_nothing(setup):  # noqa: F811
    response, commands, archives = await _ask(setup, available=False)
    assert response.status_code == 409
    archives.verify_checkpoint.assert_not_awaited()
    commands.return_lost_to_checkpoint.assert_not_awaited()


@pytest.mark.parametrize(
    ("result", "status"),
    [
        ("not_found", 404),
        ("stale", 409),
        ("not_lost", 409),
        ("deletion", 409),
        ("no_checkpoint", 409),
        ("no_session", 409),
    ],
)
async def test_a_refusal_says_why_also_without_a_checkpoint_to_look_up(
    setup,  # noqa: F811
    result: str,
    status: int,
):
    response, commands, archives = await _ask(setup, result=result, point=None)
    assert response.status_code == status
    assert response.json()["detail"]
    archives.verify_checkpoint.assert_not_awaited()
    assert commands.return_lost_to_checkpoint.await_args.kwargs["checkpoint_id"] == ""


async def test_only_an_administrator_may_ask(setup):  # noqa: F811
    response, commands, _ = await _ask(setup, headers={})
    assert response.status_code in {401, 403}
    commands.lost_restore_point.assert_not_awaited()

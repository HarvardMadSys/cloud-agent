"""Fork in a sandbox whose image holds an older fork helper than the reviewed one."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import SHARED_HOST_CAPABILITIES, reserve_shared_chat

from cloud_agent_shared.shared_protocol import (
    FORK_HELPER_CAPABILITY,
    SHARED_SANDBOX_RUNTIME_PINS,
)

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_CLI = SHARED_SANDBOX_RUNTIME_PINS["claude-code"]


@pytest.mark.parametrize("helper", ["1", None], ids=["older", "unknown"])
@pytest.mark.parametrize(
    ("installs", "versions", "capable"),
    [
        ([FORK_HELPER_CAPABILITY], [_CLI], True),
        ([], [_CLI], False),
        ([FORK_HELPER_CAPABILITY], ["0.0.0-elsewhere"], False),
    ],
    ids=["host-installs-its-own", "host-does-not", "host-lacks-the-cli"],
)
async def test_a_host_that_installs_its_own_helper_forks_in_any_sandbox(
    job_store: Storage, helper: str | None, installs: list[str], versions: list[str], capable: bool
) -> None:
    job, _claim, _sandbox = await reserve_shared_chat(job_store, fork_helper_version=helper)
    await job_store.host_pool.record_host_heartbeat(
        host="shared-runner",
        capabilities=[*SHARED_HOST_CAPABILITIES, *installs],
        sandbox_image_digest="sha256:next-release",
        runtime_versions_available={"claude-code": versions},
    )

    sandbox = await job_store.sandbox.thread_sandbox(thread_id=job["thread_id"])

    assert sandbox is not None
    assert sandbox["native_fork_capable"] is capable

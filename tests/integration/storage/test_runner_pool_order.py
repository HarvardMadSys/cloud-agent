"""The pool that pages list keeps its order while its hosts report."""

from __future__ import annotations

import pytest
from tests.support.queue_health import enrol_host

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_the_pool_is_by_name_whichever_host_was_heard_from_last(job_store):
    for name in ("runner-b", "runner-c", "runner-a"):
        await enrol_host(job_store, host=name)
    for last in ("runner-a", "runner-b", "runner-c"):
        await job_store.host_pool.record_host_heartbeat(host=last)
        hosts, *_ = await job_store.host_pool.runner_pool()
        assert max(hosts, key=lambda host: host["last_seen_at"])["host"] == last
        assert [host["host"] for host in hosts] == ["runner-a", "runner-b", "runner-c"]

"""A worker's sandbox write finds its chat without reading the whole job."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException
from tests.support.storage import partial_storage

from cloud_agent.api import worker

pytestmark = pytest.mark.asyncio


class _Jobs:
    async def job_thread_id(self, job_id: str) -> str | None:
        return {"ajob_1": "athr_1"}.get(job_id)

    async def get_job(self, _job_id: str) -> dict[str, Any]:
        raise AssertionError("the whole job was read for its chat")


_STORE = partial_storage(conversation_queries=_Jobs())


async def test_a_jobs_chat_is_one_narrow_read():
    assert await worker._worker_thread_id(_STORE, "ajob_1") == "athr_1"


async def test_a_missing_job_is_a_conflict():
    with pytest.raises(HTTPException) as refused:
        await worker._worker_thread_id(_STORE, "ajob_missing")
    assert refused.value.status_code == 409

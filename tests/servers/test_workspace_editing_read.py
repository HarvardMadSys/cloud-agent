"""An editor opens the files that a save accepts, from the owner's request to the host's read."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.support.fake_storage import FakeStorage
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _attach_shared_workspace,
    _build_app,
    _create_job,
)
from tests.support.sandbox_manager_stand_ins import SharedSupervisor, manager_app

from cloud_agent.application.workspace import chat_workspace
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient


@pytest.mark.asyncio
async def test_a_read_for_editing_reaches_the_host_with_a_saves_bound(monkeypatch):
    bounds: list[int] = []

    def read(_backend: Any, relative: str, *, max_preview_bytes: int, **_kwargs: Any) -> dict:
        bounds.append(max_preview_bytes)
        return {"path": relative, "kind": "file", "content": "text", "size": 4, "writable": True}

    monkeypatch.setattr("cloud_agent_host.manager_api.workspaces.read_retained_file", read)
    host = httpx.ASGITransport(app=manager_app(SharedSupervisor()))
    store = FakeStorage()
    async with (
        httpx.AsyncClient(transport=host) as to_host,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_build_app(store)), base_url="http://test"
        ) as owner,
    ):
        manager = SandboxManagerClient("http://host", "sandbox-manager-secret", client=to_host)
        monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: manager)
        # The stand-in host has this workspace already.
        monkeypatch.setattr(sandbox_manager_routing, "register_group", AsyncMock())
        monkeypatch.setattr(chat_workspace, "chat_workspace_id", lambda _job: "athr_source")
        job_id = await _create_job(owner)
        _attach_shared_workspace(store, job_id)
        url = f"/v1/agent/jobs/{job_id}/files"
        answers = [
            await owner.get(url, params={"path": "a.txt", **more})
            for more in ({}, {"editing": "true"})
        ]

    assert [answer.status_code for answer in answers] == [200, 200], answers[1].text
    assert bounds == [512 * 1024, 2 * 1024 * 1024]

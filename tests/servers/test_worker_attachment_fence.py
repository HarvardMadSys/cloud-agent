"""Worker uploads require the current runner's live capability fence."""

from __future__ import annotations

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent.api.deps import get_storage
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.api.worker import router
from cloud_agent.attachments.models import AttachmentLeaseLost
from cloud_agent.tokens import mint_worker_token

pytestmark = pytest.mark.asyncio


@pytest.fixture
def attachments():
    """Expose only the atomic worker reads, never unfenced thread reads."""
    return SimpleNamespace(
        list_worker_attachments=AsyncMock(return_value=[]),
        read_worker_attachment=AsyncMock(return_value=None),
    )


@pytest.fixture
async def client(monkeypatch, attachments):
    """Use the real worker auth and routing with a narrow storage boundary."""
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "worker-attachment-test-secret")
    app = FastAPI()
    app.include_router(router)
    install_domain_errors(app)

    async def storage():
        return SimpleNamespace(attachments=attachments)

    app.dependency_overrides[get_storage] = storage
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


def authorization(**overrides):
    """Mint a synthetic token whose entire fence must reach storage."""
    token = mint_worker_token(
        **{"job_id": "job-current", "attempt_id": 23, "lease_generation": 7, **overrides}
    )
    return {"Authorization": f"Bearer {token}"}


def retired_mcp_authorization():
    """A correctly signed token of the per-attempt ``mcp`` scope claims used to carry."""
    import hashlib
    import hmac
    import json

    from cloud_agent.tokens import _TOKEN_PREFIX, _b64encode, _signing_key

    payload = json.dumps(
        {"j": "job-current", "a": 23, "g": 7, "s": "mcp"}, separators=(",", ":"), sort_keys=True
    ).encode()
    signature = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    return {
        "Authorization": f"Bearer {_TOKEN_PREFIX}.{_b64encode(payload)}.{_b64encode(signature)}"
    }


async def test_current_worker_restores_manifest_and_bytes(client, attachments):
    """A valid current runner still restores every upload in its conversation."""
    attachments.list_worker_attachments.return_value = [
        {"id": 11, "path": "earlier.txt", "size_bytes": 7, "content_type": "text/plain"}
    ]
    attachments.read_worker_attachment.return_value = ("earlier.txt", b"payload", "text/plain")
    listed = await client.get(
        "/v1/agent/worker/jobs/job-current/attachments", headers=authorization()
    )
    assert listed.status_code == 200
    assert listed.json()["attachments"][0]["path"] == "earlier.txt"
    content = await client.get(
        "/v1/agent/worker/jobs/job-current/attachments/11", headers=authorization()
    )
    assert content.status_code == 200
    assert content.json() == {
        "id": 11,
        "path": "earlier.txt",
        "content_type": "text/plain",
        "content_base64": base64.b64encode(b"payload").decode("ascii"),
    }
    fence = {"job_id": "job-current", "attempt_id": 23, "lease_generation": 7}
    attachments.list_worker_attachments.assert_awaited_once_with(**fence)
    attachments.read_worker_attachment.assert_awaited_once_with(**fence, attachment_id=11)


@pytest.mark.parametrize("suffix", ["", "/11"])
async def test_a_lost_storage_fence_stops_both_reads(client, attachments, suffix):
    """The runner's GET path recognizes the same lease_lost response as writes."""
    attachments.list_worker_attachments.side_effect = AttachmentLeaseLost
    attachments.read_worker_attachment.side_effect = AttachmentLeaseLost
    response = await client.get(
        f"/v1/agent/worker/jobs/job-current/attachments{suffix}", headers=authorization()
    )
    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "lease_lost"


async def test_empty_manifest_and_missing_upload_keep_distinct_results(client):
    """No uploads is a valid listing; a missing id is still a 404."""
    listed = await client.get(
        "/v1/agent/worker/jobs/job-current/attachments", headers=authorization()
    )
    assert listed.status_code == 200
    assert listed.json() == {"attachments": []}
    missing = await client.get(
        "/v1/agent/worker/jobs/job-current/attachments/11", headers=authorization()
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["error"]["type"] == "upload_not_found"


@pytest.mark.parametrize("suffix", ["", "/11"])
@pytest.mark.parametrize(
    ("headers", "status"),
    [
        (lambda: authorization(job_id="job-other"), 409),
        # The sandbox's old ``mcp`` scope got a 403 here. It no longer parses,
        # so a correctly signed token of it is refused before any scope check.
        (retired_mcp_authorization, 401),
    ],
    ids=["another-job", "retired-mcp-scope"],
)
async def test_another_job_or_sandbox_scope_never_reaches_uploads(
    client, attachments, suffix, headers, status
):
    """Signed capabilities retain their job restriction, and no sandbox scope gets in."""
    response = await client.get(
        f"/v1/agent/worker/jobs/job-current/attachments{suffix}", headers=headers()
    )
    assert response.status_code == status
    attachments.list_worker_attachments.assert_not_awaited()
    attachments.read_worker_attachment.assert_not_awaited()


@pytest.mark.parametrize("suffix", ["", "/11"])
@pytest.mark.parametrize("token", [None, "invalid"])
async def test_unsigned_requests_never_reach_uploads(client, attachments, suffix, token):
    """Neither metadata nor bytes are exposed before authenticating the caller."""
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    response = await client.get(
        f"/v1/agent/worker/jobs/job-current/attachments{suffix}", headers=headers
    )
    assert response.status_code == 401
    attachments.list_worker_attachments.assert_not_awaited()
    attachments.read_worker_attachment.assert_not_awaited()

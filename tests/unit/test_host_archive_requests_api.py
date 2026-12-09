"""The archive-request route over HTTP: who gets a signed request, and who is refused.

The route is served as :mod:`tests.support.archive_requests` sets it up: a
store answering the host credential and the entitlement questions as each test
sets them, and the real signer, whose requests are sent to
:class:`tests.support.fake_s3.FakeS3`, which checks the signature as S3 does.
"""

from __future__ import annotations

import base64
import hashlib
import logging

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.archive_requests import (
    POLICY,
    ArchiveHostStore,
    StubVersioning,
    archive_request_app,
)
from tests.support.fake_s3 import FakeS3

from cloud_agent.domain.host_pool import hash_secret
from cloud_agent_shared.sandbox_archive_settings import (
    SandboxArchivePolicy,
    SandboxArchivePolicyError,
)

KEY = "cloud-agent/sandbox/v2/" + hashlib.sha256(b"asbx_one").hexdigest() + "/g1/" + "c" * 32
KEY += ".oci.tar"
BODY = b"checkpoint bytes"
PUT = {
    "action": "put_object",
    "key": KEY,
    "content_length": len(BODY),
    "content_type": "application/x-tar",
    "metadata": {
        "archive-phase": "checkpoint",
        "archive-format": "oci-layer-archive-v1",
        "archive-size-bytes": str(len(BODY)),
        "archive-sha256": hashlib.sha256(BODY).hexdigest(),
    },
    "checksum_sha256": base64.b64encode(hashlib.sha256(BODY).digest()).decode(),
    "if_none_match": True,
}
HEAD = {"action": "head_object", "key": KEY}


@pytest_asyncio.fixture()
async def host_api(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "unit-test-control-secret")
    from cloud_agent.tokens import mint_host_token

    credential = mint_host_token(host="runner-a")
    store = ArchiveHostStore(credential)
    signer = StubVersioning()
    app = archive_request_app(store, signer)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, store, signer, {"Authorization": f"Bearer {credential}"}


async def _ask(
    client: AsyncClient, headers: dict[str, str], *operations, bucket: str = "archive-bucket"
):
    return await client.post(
        "/v1/agent/host/archive-requests",
        json={"bucket": bucket, "operations": list(operations)},
        headers=headers,
    )


def _error(response: httpx.Response) -> str:
    return response.json()["detail"]["error"]["type"]


async def test_a_host_gets_one_signed_request_per_operation_in_order(host_api) -> None:
    client, store, signer, headers = host_api

    response = await _ask(client, headers, HEAD, PUT)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    head, put = response.json()["requests"]
    assert (head["method"], put["method"]) == ("HEAD", "PUT")
    assert head["headers"] == {}
    assert put["headers"]["if-none-match"] == "*"
    assert put["expires_in"] == 300
    # The batch's one object is checked once, and versioning before the write.
    assert store.asked == [f"holds_sandbox runner-a {KEY.split('/')[3][:8]} g1"]
    assert signer.asked == 1
    s3 = FakeS3(bucket="archive-bucket", region="us-west-2")
    with httpx.Client(transport=httpx.MockTransport(s3.handle)) as s3_client:
        assert s3_client.head(head["url"]).status_code == 404
        sent = s3_client.put(put["url"], headers=put["headers"], content=BODY)
    assert sent.status_code == 200
    assert s3.current(KEY) is not None


async def test_without_a_live_host_credential_nothing_is_signed(host_api) -> None:
    client, store, signer, headers = host_api

    assert (await _ask(client, {}, PUT)).status_code == 401
    assert (await _ask(client, {"Authorization": "Bearer pool-wide-token"}, PUT)).status_code == 401
    store.row["credential_hash"] = hash_secret("a credential issued since")
    assert (await _ask(client, headers, PUT)).status_code == 401
    store.row = None
    assert (await _ask(client, headers, PUT)).status_code == 401
    assert store.asked == []
    assert signer.asked == 0


async def test_a_refused_operation_refuses_the_whole_batch_and_is_logged(host_api, caplog) -> None:
    client, store, _signer, headers = host_api
    caplog.set_level(logging.WARNING, logger="cloud_agent.api.host_archive_requests")
    stray = {"action": "head_object", "key": "cloud-agent/sandbox/deletion/v1/x.tar.gz"}

    response = await _ask(client, headers, HEAD, stray)

    assert response.status_code == 403
    assert _error(response) == "archive_request_refused"
    assert "Operation 1" in response.json()["detail"]["error"]["message"]
    assert store.asked == []
    refusal = caplog.records[-1]
    assert (refusal.event, refusal.host, refusal.action, refusal.key) == (
        "archive_request_refused",
        "runner-a",
        "head_object",
        stray["key"],
    )


async def test_an_object_the_host_does_not_hold_is_refused_and_logged(host_api, caplog) -> None:
    client, store, signer, headers = host_api
    caplog.set_level(logging.WARNING, logger="cloud_agent.api.host_archive_requests")
    store.holds = False

    response = await _ask(client, headers, PUT)

    assert response.status_code == 403
    assert "does not hold that sandbox" in response.json()["detail"]["error"]["message"]
    assert signer.asked == 0
    refusal = caplog.records[-1]
    assert (refusal.event, refusal.key, refusal.reason) == (
        "archive_request_refused",
        KEY,
        "this host does not hold that sandbox at that generation",
    )


@pytest.mark.parametrize(
    ("policy", "bucket", "status", "error"),
    [
        (POLICY, "earlier-bucket", 409, "archive_policy_changed"),
        (
            SandboxArchivePolicy(enabled=False, revision=4),
            "archive-bucket",
            409,
            "archives_disabled",
        ),
        (SandboxArchivePolicyError("bad row"), "archive-bucket", 503, "archive_policy_unreadable"),
    ],
)
async def test_nothing_is_signed_outside_the_current_enabled_policy(
    host_api, policy, bucket: str, status: int, error: str
) -> None:
    client, store, signer, headers = host_api
    store.policy = policy

    response = await _ask(client, headers, PUT, bucket=bucket)

    assert (response.status_code, _error(response)) == (status, error)
    assert store.asked == []
    assert signer.asked == 0


async def test_writes_need_bucket_versioning_and_reads_do_not(host_api) -> None:
    client, _store, signer, headers = host_api
    signer.answer = "Suspended"
    read = {"action": "get_object", "key": KEY, "version_id": "version-1"}

    refused = await _ask(client, headers, PUT)
    assert (refused.status_code, _error(refused)) == (409, "archive_versioning_disabled")
    signed = await _ask(client, headers, read)
    assert signed.status_code == 200
    assert signer.asked == 1

    signer.answer = "unreachable"
    unavailable = await _ask(client, headers, PUT)
    assert (unavailable.status_code, _error(unavailable)) == (503, "archive_storage_unavailable")

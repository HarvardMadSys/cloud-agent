"""Verify archive-first deletion ordering and failure/retry boundaries."""

from __future__ import annotations

import asyncio
import base64
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from tests.support.deletions import OwningHost
from tests.support.host_calls import UNREADABLE, Asked, member_state

from cloud_agent.domain.sandbox_deletion import DELETION_RETRY_MAX_ATTEMPTS, DeletionFailureDecision
from cloud_agent.logging_utils import JsonLogFormatter
from cloud_agent.sandbox_archive.sandbox_archive import (
    ArchiveParts,
    ArchiveReceipt,
    SandboxArchiveMissing,
    SandboxArchiveVerificationError,
)
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent.tokens import ENV_SIGNING_SECRET
from cloud_agent.workers import sandbox_deletion as worker
from cloud_agent_shared.contract.manager_deletion import SandboxArchiveDiscardRequest

SHA256 = "a" * 64
PART_SHA256 = base64.b64encode(b"p" * 32).decode()
COMPOSITE = ArchiveParts(SHA256, 1024, 1024, (PART_SHA256,)).composite_sha256
KEY = "sandbox-archives/group/request/archive.tar"
URI = f"s3://test-archive-bucket/{KEY}"


def setup(monkeypatch, *, state="pending", attempt=1):
    """Build strict port-shaped fakes and track destructive ordering."""
    events = []
    claim = {
        "id": "group",
        "origin_thread_id": "origin",
        "host": "host-one",
        "generation": 4,
        "container_id": "container-one",
        "deletion_request_id": "request",
        "deletion_claim_token": "claim-token",
        "deletion_attempt_correlation_id": "00000000-0000-0000-0000-000000000001",
        "deletion_attempt_number": attempt,
        "deletion_retry_count": attempt,
        "deletion_retry_started_at": datetime.now(UTC),
        "deletion_state": state,
        "deletion_archive_key": URI if state == "archived" else None,
        "deletion_sha256": SHA256 if state == "archived" else None,
        "deletion_composite_sha256": COMPOSITE if state == "archived" else None,
        "deletion_size_bytes": 1024 if state == "archived" else None,
        "deletion_cleanup_required": False,
        "deletion_cleanup_archive_key": None,
    }
    receipt = {
        "request_id": "request",
        "container_id": "container-one",
        "archive_key": KEY,
        "sha256": SHA256,
        "size_bytes": 1024,
    }

    def event(name, result):
        async def call(*_, **__):
            events.append(name)
            return result

        return call

    port = SimpleNamespace(
        claim_due_admin_sandbox_deletion=AsyncMock(return_value=claim),
        recover_reclaimed_admin_sandbox_discard=AsyncMock(return_value=False),
        record_admin_sandbox_archive=AsyncMock(side_effect=event("record", True)),
        complete_admin_sandbox_deletion=AsyncMock(side_effect=event("complete", True)),
        fail_admin_sandbox_deletion=AsyncMock(
            return_value=DeletionFailureDecision(
                recorded=True,
                retry_scheduled=True,
                retry_at=None,
                terminal_reason=None,
            )
        ),
        renew_admin_sandbox_deletion_claim=AsyncMock(return_value=True),
        update_admin_sandbox_deletion_attempt_stage=AsyncMock(return_value=True),
        finish_admin_sandbox_deletion_attempt=AsyncMock(return_value=True),
    )
    sandbox_manager = OwningHost(
        state=AsyncMock(
            side_effect=event(
                "status",
                member_state(
                    thread_id="origin", origin_thread_id="origin", sandbox_id="group", generation=4
                ),
            )
        ),
        prepare=AsyncMock(
            side_effect=event(
                "prepare",
                {**receipt, "part_bytes": 1024, "part_sha256s": [PART_SHA256], "upload_ids": []},
            )
        ),
        send_archive=AsyncMock(
            side_effect=event("upload", {**receipt, "parts": [{"number": 1, "etag": "etag-1"}]})
        ),
        delete=AsyncMock(side_effect=event("delete", {**receipt, "deleted": True})),
        abort=AsyncMock(
            return_value={
                "request_id": "request",
                "container_id": "container-one",
                "archive_key": KEY,
                "aborted": True,
                "upload_ids": [],
            }
        ),
    )

    async def verify(*_):
        if state == "pending" and "complete_upload" not in events:
            raise SandboxArchiveMissing("no object is stored yet")
        events.append("verify")
        return ArchiveReceipt(URI, "version")

    archives = SimpleNamespace(
        available=True,
        key_for=lambda *_: KEY,
        start_upload=AsyncMock(return_value="upload-id"),
        sign_parts=AsyncMock(return_value=[{"number": 1, "url": "https://s3.invalid/signed"}]),
        complete_upload=AsyncMock(side_effect=event("complete_upload", None)),
        abort_upload=AsyncMock(),
        verify_archive=AsyncMock(side_effect=verify),
    )
    store = SimpleNamespace(
        sandbox=port,
        host_pool=SimpleNamespace(get_host=AsyncMock(return_value={"host": "host-one"})),
    )
    monkeypatch.setattr(worker, "sandbox_manager_for_host", lambda _: sandbox_manager)
    return store, sandbox_manager, archives, events


async def run(store, archives):
    with patch.object(
        worker.S3SandboxArchiveStore, "for_deployment", AsyncMock(return_value=archives)
    ):
        return await worker.delete_one_archived_sandbox(store)


@pytest.mark.asyncio
async def test_discard_removes_the_container_without_an_archive(monkeypatch):
    store, sandbox_manager, archives, events = setup(monkeypatch)
    claim = store.sandbox.claim_due_admin_sandbox_deletion.return_value
    claim["deletion_discard"] = True
    sandbox_manager.discard = AsyncMock(
        return_value={
            "request_id": "request",
            "container_id": "container-one",
            "deleted": True,
        }
    )
    store.sandbox.complete_admin_sandbox_discard = AsyncMock(return_value=True)
    assert await run(store, archives)
    assert events == []
    sandbox_manager.prepare.assert_not_awaited()
    sandbox_manager.send_archive.assert_not_awaited()
    sandbox_manager.delete.assert_not_awaited()
    sandbox_manager.abort.assert_not_awaited()
    archives.start_upload.assert_not_awaited()
    archives.verify_archive.assert_not_awaited()
    store.sandbox.record_admin_sandbox_archive.assert_not_awaited()
    store.sandbox.complete_admin_sandbox_deletion.assert_not_awaited()
    store.sandbox.complete_admin_sandbox_discard.assert_awaited_once()
    sandbox_manager.discard.assert_awaited_once_with(
        Asked(
            "",
            SandboxArchiveDiscardRequest(
                request_id="request",
                generation=4,
                expected_container_id="container-one",
                sandbox_id="group",
            ),
            path={"thread_id": "origin"},
        )
    )


@pytest.mark.asyncio
async def test_attempt_stage_telemetry_failure_does_not_block_deletion(monkeypatch, caplog):
    store, sandbox_manager, archives, events = setup(monkeypatch)
    store.sandbox.update_admin_sandbox_deletion_attempt_stage = AsyncMock(
        side_effect=RuntimeError("ledger unavailable")
    )

    assert await run(store, archives)

    assert "delete" in events
    store.sandbox.complete_admin_sandbox_deletion.assert_awaited_once()
    store.sandbox.fail_admin_sandbox_deletion.assert_not_awaited()
    assert any(
        record.message == "Sandbox deletion attempt telemetry update failed"
        for record in caplog.records
    )
    sandbox_manager.delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_discard_on_a_reclaimed_machine_finishes_without_its_host(monkeypatch):
    """The container went with the machine; its host would never answer the request."""
    store, sandbox_manager, archives, _ = setup(monkeypatch)
    store.sandbox.claim_due_admin_sandbox_deletion.return_value["deletion_discard"] = True
    store.host_pool.get_host.return_value = {"host": "host-one", "compute_node_id": "node-one"}
    sandbox_manager.discard = AsyncMock()
    store.sandbox.complete_admin_sandbox_discard = AsyncMock(return_value=True)

    assert await run(store, archives)

    store.sandbox.complete_admin_sandbox_discard.assert_awaited_once_with(
        sandbox_id="group",
        request_id="request",
        claim_token="claim-token",
        generation=4,
        container_id="container-one",
        attempt_correlation_id="00000000-0000-0000-0000-000000000001",
        reclaimed_quiet_seconds=600,
    )
    sandbox_manager.discard.assert_not_awaited()
    store.sandbox.fail_admin_sandbox_deletion.assert_not_awaited()


@pytest.mark.asyncio
async def test_discard_on_a_provider_machine_still_asks_its_host_until_it_is_reclaimed(
    monkeypatch,
):
    store, sandbox_manager, archives, _ = setup(monkeypatch)
    store.sandbox.claim_due_admin_sandbox_deletion.return_value["deletion_discard"] = True
    store.host_pool.get_host.return_value = {"host": "host-one", "compute_node_id": "node-one"}
    sandbox_manager.discard = AsyncMock(
        return_value={"request_id": "request", "container_id": "container-one", "deleted": True}
    )
    store.sandbox.complete_admin_sandbox_discard = AsyncMock(
        side_effect=lambda **kwargs: "reclaimed_quiet_seconds" not in kwargs
    )

    assert await run(store, archives)

    sandbox_manager.discard.assert_awaited_once()
    calls = store.sandbox.complete_admin_sandbox_discard.await_args_list
    assert [call.kwargs.get("reclaimed_quiet_seconds") for call in calls] == [600, None]
    assert all(
        call.kwargs["attempt_correlation_id"] == "00000000-0000-0000-0000-000000000001"
        for call in calls
    )
    store.sandbox.fail_admin_sandbox_deletion.assert_not_awaited()


@pytest.mark.asyncio
async def test_reclaimed_recovery_runs_before_claiming_external_attempt(monkeypatch):
    store, sandbox_manager, archives, _events = setup(monkeypatch)
    store.sandbox.recover_reclaimed_admin_sandbox_discard.return_value = True
    sandbox_manager.discard = AsyncMock()

    assert await run(store, archives)

    store.sandbox.recover_reclaimed_admin_sandbox_discard.assert_awaited_once_with(
        reclaimed_quiet_seconds=600
    )
    store.sandbox.claim_due_admin_sandbox_deletion.assert_not_awaited()
    store.host_pool.get_host.assert_not_awaited()
    sandbox_manager.discard.assert_not_awaited()


@pytest.mark.asyncio
async def test_unconfirmed_discard_retries_without_aborting_or_uploading(monkeypatch):
    store, sandbox_manager, archives, _events = setup(monkeypatch)
    claim = store.sandbox.claim_due_admin_sandbox_deletion.return_value
    claim["deletion_discard"] = True
    sandbox_manager.discard = AsyncMock(side_effect=RuntimeError("lost acknowledgement"))
    assert await run(store, archives)
    sandbox_manager.prepare.assert_not_awaited()
    sandbox_manager.abort.assert_not_awaited()
    archives.start_upload.assert_not_awaited()
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert failure["retain_pending"] is True
    assert "without an archive" in failure["error"]
    assert "lost acknowledgement" not in failure["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (401, "its update has finished"),
        (404, "container inventory and sandbox manager version"),
        (409, "exact container is stopped and idle"),
        (410, "reviewed container on that host"),
        (422, "sandbox manager is up to date"),
        (429, "sandbox manager is busy"),
        (503, "Check its sandbox manager logs"),
    ],
)
async def test_discard_reports_safe_sandbox_manager_status_without_exposing_details(
    monkeypatch, caplog, status, reason
):
    store, broker, archives, _ = setup(monkeypatch)
    claim = store.sandbox.claim_due_admin_sandbox_deletion.return_value
    claim["deletion_discard"] = True
    broker.discard = AsyncMock(
        side_effect=SandboxManagerError(
            status, "PRIVATE credential at https://private.invalid/?token=PRIVATE"
        )
    )
    store.sandbox.complete_admin_sandbox_discard = AsyncMock(return_value=True)
    assert await run(store, archives)
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert reason in failure["error"]
    assert failure["retain_pending"] is True
    assert failure["request_id"] == "request"
    assert failure["container_id"] == "container-one"
    store.sandbox.complete_admin_sandbox_discard.assert_not_awaited()
    broker.abort.assert_not_awaited()
    archives.start_upload.assert_not_awaited()
    record = caplog.records[-1]
    assert record.sandbox_manager_status == status
    assert record.request_phase == "discard"
    output = failure["error"] + JsonLogFormatter().format(record)
    assert "PRIVATE" not in output
    assert "private.invalid" not in output
    assert "claim-token" not in output


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("transport_error", "reason"),
    [
        (httpx.ReadTimeout, "timed out before confirming removal"),
        (httpx.ConnectError, "could not be reached"),
    ],
)
async def test_discard_distinguishes_timeout_from_connection_failure(
    monkeypatch, caplog, transport_error, reason
):
    store, broker, archives, _ = setup(monkeypatch)
    store.sandbox.claim_due_admin_sandbox_deletion.return_value["deletion_discard"] = True
    failure_cause = SandboxManagerError(503, "PRIVATE broker credential")
    failure_cause.__cause__ = transport_error("https://private.invalid/?token=PRIVATE")
    broker.discard = AsyncMock(side_effect=failure_cause)
    assert await run(store, archives)
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert reason in failure["error"]
    assert failure["retain_pending"] is True
    output = failure["error"] + JsonLogFormatter().format(caplog.records[-1])
    assert "PRIVATE" not in output
    assert "private.invalid" not in output


_SILENT = datetime.now(UTC) - timedelta(hours=3)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("host", "waits_for"),
    [
        (
            {
                "host": "host-one",
                "enrolled": True,
                "status": "offline",
                "last_heartbeat_at": _SILENT,
            },
            "The owning host is offline, and only it can remove the container: "
            "deletion finishes when the host reconnects.",
        ),
        (
            {
                "host": "host-one",
                "enrolled": True,
                "status": "offline",
                "last_heartbeat_at": _SILENT,
                "compute_node_id": "node-one",
            },
            "The owning host is offline, and only it can remove the container: "
            "deletion finishes when the host reconnects, "
            "or without it once its provider confirms the machine is gone.",
        ),
        (
            {
                "host": "host-one",
                "enrolled": False,
                "status": "disabled",
                "last_heartbeat_at": _SILENT,
            },
            "The owning host was removed from the pool, and only it can remove the container: "
            "deletion finishes if that host is enrolled again.",
        ),
        (
            # Still reporting: the sandbox manager's own connection is the problem.
            {
                "host": "host-one",
                "enrolled": True,
                "status": "online",
                "last_heartbeat_at": datetime.now(UTC) + timedelta(hours=1),
                "compute_node_id": "node-one",
            },
            "The owning host's sandbox manager could not be reached. Check its connectivity.",
        ),
    ],
)
async def test_discard_says_which_host_it_waits_for_and_what_ends_the_wait(
    monkeypatch, host, waits_for
):
    store, broker, archives, _ = setup(monkeypatch)
    store.sandbox.claim_due_admin_sandbox_deletion.return_value["deletion_discard"] = True
    store.host_pool.get_host.return_value = host
    store.sandbox.complete_admin_sandbox_discard = AsyncMock(return_value=False)
    failure_cause = SandboxManagerError(503, "PRIVATE broker credential")
    failure_cause.__cause__ = httpx.ConnectError("https://private.invalid/?token=PRIVATE")
    broker.discard = AsyncMock(side_effect=failure_cause)

    assert await run(store, archives)

    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert failure["retain_pending"] is True
    assert failure["error"] == (
        f"Container removal without an archive could not be confirmed. {waits_for} "
        "Deletion will be retried."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("host", "credential", "reason"),
    [
        (None, "PRIVATE", "host is no longer registered"),
        ({"host": "host-one"}, "PRIVATE", "has not advertised a sandbox manager URL"),
        (
            {"host": "host-one", "sandbox_manager_url": "ftp://PRIVATE@private.invalid"},
            "PRIVATE",
            "URL is invalid or refused",
        ),
        (
            {"host": "host-one", "sandbox_manager_url": "https://private.invalid"},
            "",
            "control plane has no server signing key",
        ),
    ],
)
async def test_discard_reports_safe_sandbox_manager_configuration_errors(
    monkeypatch, caplog, host, credential, reason
):
    store, broker, archives, _ = setup(monkeypatch)
    store.sandbox.claim_due_admin_sandbox_deletion.return_value["deletion_discard"] = True
    store.host_pool.get_host.return_value = host
    monkeypatch.setattr(worker, "sandbox_manager_for_host", lambda _: None)
    monkeypatch.setenv(ENV_SIGNING_SECRET, credential)
    assert await run(store, archives)
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert reason in failure["error"]
    assert failure["retain_pending"] is True
    assert failure["failure_code"] == "sandbox_manager_resolution_rejected"
    assert failure["retry_class"] == "operator_action"
    record = caplog.records[-1]
    assert record.request_phase == "resolve_sandbox_manager"
    assert record.sandbox_manager_status is None
    output = failure["error"] + JsonLogFormatter().format(record)
    assert "PRIVATE" not in output
    assert "private.invalid" not in output
    broker.prepare.assert_not_awaited()
    archives.start_upload.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "receipt_change",
    [{"request_id": "another-request"}, {"container_id": "another-container"}, {"deleted": False}],
)
async def test_discard_receipt_failure_keeps_exact_request_pending(
    monkeypatch, caplog, receipt_change
):
    store, broker, archives, _ = setup(monkeypatch)
    store.sandbox.claim_due_admin_sandbox_deletion.return_value["deletion_discard"] = True
    broker.discard = AsyncMock(
        return_value={
            "request_id": "request",
            "container_id": "container-one",
            "deleted": True,
            **receipt_change,
        }
    )
    store.sandbox.complete_admin_sandbox_discard = AsyncMock(return_value=True)
    assert await run(store, archives)
    store.sandbox.complete_admin_sandbox_discard.assert_not_awaited()
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert failure["retain_pending"] is True
    assert failure["request_id"] == "request"
    assert failure["container_id"] == "container-one"
    assert caplog.records[-1].request_phase == "validate_discard_receipt"


@pytest.mark.asyncio
async def test_archive_broker_failures_keep_generic_private_diagnostics(monkeypatch, caplog):
    store, broker, archives, _ = setup(monkeypatch)
    broker.send_archive.side_effect = SandboxManagerError(
        401, "PRIVATE https://private.invalid/?token=PRIVATE"
    )
    assert await run(store, archives)
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert failure["error"] == (
        "S3 archive or sandbox deletion could not complete. "
        "The container has not been deleted. Refresh details before retrying."
    )
    record = caplog.records[-1]
    assert record.request_phase == "archive_delete"
    assert record.sandbox_manager_status == 401
    output = failure["error"] + JsonLogFormatter().format(record)
    assert "PRIVATE" not in output
    assert "private.invalid" not in output


@pytest.mark.asyncio
async def test_deletion_waits_for_verified_s3_object_and_committed_receipt(monkeypatch):
    store, sandbox_manager, archives, events = setup(monkeypatch)
    assert await run(store, archives)
    assert events == [
        "status",
        "prepare",
        "upload",
        "complete_upload",
        "verify",
        "record",
        "delete",
        "complete",
    ]
    archives.complete_upload.assert_awaited_once_with(
        KEY, "upload-id", ArchiveParts(SHA256, 1024, 1024, (PART_SHA256,)), {1: "etag-1"}
    )
    archives.verify_archive.assert_awaited_with(KEY, SHA256, 1024, COMPOSITE)
    archives.abort_upload.assert_not_awaited()
    store.sandbox.record_admin_sandbox_archive.assert_awaited_once_with(
        sandbox_id="group",
        request_id="request",
        claim_token="claim-token",
        generation=4,
        container_id="container-one",
        archive_key=URI,
        sha256=SHA256,
        size_bytes=1024,
        archive_version_id="version",
        composite_sha256=COMPOSITE,
    )
    sandbox_manager.abort.assert_not_awaited()
    stages = [
        call.kwargs["stage"]
        for call in store.sandbox.update_admin_sandbox_deletion_attempt_stage.await_args_list
    ]
    assert stages == [
        "sandbox_manager_resolution",
        "stop_verification",
        "archive_prepare",
        "upload_authorization",
        "archive_upload",
        "archive_verification",
        "durable_receipt",
        "container_removal",
        "database_finalization",
    ]
    store.sandbox.complete_admin_sandbox_deletion.assert_awaited_once_with(
        sandbox_id="group",
        request_id="request",
        claim_token="claim-token",
        generation=4,
        container_id="container-one",
        attempt_correlation_id="00000000-0000-0000-0000-000000000001",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "retain_pending", "outcome", "failure_code", "retry_class"),
    [
        (410, False, "failed", "sandbox_manager_precondition", "operator_action"),
        (503, True, "retrying", "sandbox_manager_unavailable", "transient"),
        (422, False, "failed", "sandbox_manager_rejected", "permanent"),
    ],
)
async def test_preflight_failure_never_starts_archive_preparation(
    monkeypatch, status_code, retain_pending, outcome, failure_code, retry_class
):
    store, sandbox_manager, archives, _events = setup(monkeypatch)
    sandbox_manager.state.side_effect = SandboxManagerError(status_code, "private host response")

    assert await run(store, archives)

    sandbox_manager.prepare.assert_not_awaited()
    sandbox_manager.delete.assert_not_awaited()
    sandbox_manager.abort.assert_not_awaited()
    store.sandbox.complete_admin_sandbox_deletion.assert_not_awaited()
    archives.start_upload.assert_not_awaited()
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert failure["retain_pending"] is retain_pending
    assert failure["failure_code"] == failure_code
    assert failure["sandbox_manager_status"] == status_code
    assert failure["retry_class"] == retry_class
    assert failure["cleanup_outcome"] == "not_required"
    stages = [
        call.kwargs["stage"]
        for call in store.sandbox.update_admin_sandbox_deletion_attempt_stage.await_args_list
    ]
    assert stages[-1] == "stop_verification"
    assert "private host response" not in failure["error"]


@pytest.mark.asyncio
async def test_a_dead_container_is_archived_and_deleted(monkeypatch):
    """Force deletion accepts a dead container, and so does the host's export."""
    store, sandbox_manager, archives, events = setup(monkeypatch)
    status = await sandbox_manager.state()
    events.clear()
    sandbox_manager.state.side_effect = None
    sandbox_manager.state.return_value = {**status, "docker_status": "dead"}

    assert await run(store, archives)

    assert events == [
        "prepare",
        "upload",
        "complete_upload",
        "verify",
        "record",
        "delete",
        "complete",
    ]
    store.sandbox.fail_admin_sandbox_deletion.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("docker_status", ["running", None])
async def test_a_container_neither_stopped_nor_dead_is_never_prepared(monkeypatch, docker_status):
    store, sandbox_manager, archives, _events = setup(monkeypatch)
    status = await sandbox_manager.state()
    sandbox_manager.state.side_effect = None
    sandbox_manager.state.return_value = {
        **status,
        "docker_status": docker_status,
    }

    assert await run(store, archives)

    sandbox_manager.prepare.assert_not_awaited()
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert failure["failure_code"] == "stop_verification_rejected"


@pytest.mark.asyncio
async def test_busy_host_preflight_never_starts_archive_preparation(monkeypatch):
    store, sandbox_manager, archives, _events = setup(monkeypatch)
    status = await sandbox_manager.state()
    sandbox_manager.state.side_effect = None
    sandbox_manager.state.return_value = {**status, "operation_count": 1}

    assert await run(store, archives)

    sandbox_manager.prepare.assert_not_awaited()
    sandbox_manager.abort.assert_not_awaited()
    archives.start_upload.assert_not_awaited()
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert failure["retain_pending"] is False
    assert failure["failure_code"] == "stop_verification_rejected"
    assert failure["retry_class"] == "operator_action"


@pytest.mark.asyncio
async def test_stalled_telemetry_is_bounded_and_does_not_gate_deletion(monkeypatch):
    store, sandbox_manager, archives, _events = setup(monkeypatch)
    monkeypatch.setattr(worker, "ATTEMPT_TELEMETRY_TIMEOUT_SECONDS", 0.01)
    stalled_stage = False

    async def update_stage(**_kwargs):
        nonlocal stalled_stage
        if not stalled_stage:
            stalled_stage = True
            await asyncio.get_running_loop().create_future()
        return True

    store.sandbox.update_admin_sandbox_deletion_attempt_stage.side_effect = update_stage

    assert await asyncio.wait_for(run(store, archives), timeout=1.5)
    sandbox_manager.delete.assert_awaited_once()
    store.sandbox.complete_admin_sandbox_deletion.assert_awaited_once()


@pytest.mark.asyncio
async def test_failure_diagnostics_do_not_change_retry_or_cleanup_policy(monkeypatch, caplog):
    store, sandbox_manager, archives, _events = setup(
        monkeypatch, attempt=DELETION_RETRY_MAX_ATTEMPTS
    )
    sandbox_manager.send_archive.side_effect = SandboxManagerError(
        500, "private https://signed.invalid/token"
    )
    store.sandbox.fail_admin_sandbox_deletion.return_value = DeletionFailureDecision(
        recorded=True,
        retry_scheduled=False,
        retry_at=None,
        terminal_reason="retry_budget_exhausted",
    )
    assert await run(store, archives)
    result = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert result["retain_pending"] is False
    assert result["failure_code"] == "sandbox_manager_unavailable"
    assert result["sandbox_manager_status"] == 500
    assert result["retry_class"] == "transient"
    assert result["cleanup_outcome"] == "acknowledged"
    assert result["attempt_correlation_id"] == "00000000-0000-0000-0000-000000000001"
    assert "signed.invalid" not in caplog.text
    # The log reports the database's retry decision, not the transient class.
    warning = next(
        record
        for record in caplog.records
        if record.getMessage() == "Sandbox archive/delete request did not complete"
    )
    assert warning.retry_scheduled is False
    assert warning.retry_at is None
    assert warning.terminal_reason == "retry_budget_exhausted"
    assert warning.failure_transition_recorded is True


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "answered"), [(503, False), (502, True), (504, True)])
async def test_the_last_attempt_asks_no_absent_host_to_drop_its_archive(
    monkeypatch, status, answered
):
    """An abort it never got would still be the first thing a resumed request asks for."""
    monkeypatch.setattr(worker, "RETRY_PAUSES_SECONDS", (0, 0, 0))
    store, sandbox_manager, archives, _events = setup(
        monkeypatch, attempt=DELETION_RETRY_MAX_ATTEMPTS
    )
    sandbox_manager.send_archive.side_effect = SandboxManagerError(
        status, "away", answered=answered
    )
    assert await run(store, archives)
    sandbox_manager.abort.assert_not_awaited()
    store.sandbox.renew_admin_sandbox_deletion_claim.assert_not_awaited()
    result = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert (result["retain_pending"], result["cleanup_outcome"]) == (True, "not_required")


@pytest.mark.asyncio
async def test_a_host_that_keeps_failing_releases_the_sandbox_after_the_last_attempt(monkeypatch):
    """Its chats would otherwise stay blocked, with no way out but to delete the container."""
    store, sandbox_manager, archives, _events = setup(
        monkeypatch, attempt=DELETION_RETRY_MAX_ATTEMPTS
    )
    sandbox_manager.prepare.side_effect = SandboxManagerError(
        503, "sandbox archive filesystem export failed"
    )
    assert await run(store, archives)
    sandbox_manager.abort.assert_awaited_once()
    result = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert (result["retain_pending"], result["cleanup_outcome"]) == (False, "acknowledged")


@pytest.mark.asyncio
@pytest.mark.parametrize("attempt", [1, DELETION_RETRY_MAX_ATTEMPTS])
async def test_a_host_too_old_to_describe_the_parts_is_told_to_let_the_sandbox_go(
    monkeypatch, attempt
):
    """It answers, so it is not away: the archive that it packed would hold the sandbox for good."""
    store, stand_in, archives, _events = setup(monkeypatch, attempt=attempt)
    state = await stand_in.state()
    receipt = {"request_id": "request", "container_id": "container-one", "archive_key": KEY}
    answers = {
        "origin": state,
        "prepare": {**receipt, "sha256": SHA256, "size_bytes": 1024},
        "abort": {**receipt, "aborted": True},
    }
    asked = []

    def host(request: httpx.Request) -> httpx.Response:
        step = request.url.path.rpartition("/")[2]
        asked.append(step)
        return httpx.Response(200, json=answers[step])

    async with httpx.AsyncClient(transport=httpx.MockTransport(host)) as http:
        client = SandboxManagerClient("http://manager", "token", client=http)
        monkeypatch.setattr(worker, "sandbox_manager_for_host", lambda _: client)
        assert await run(store, archives)

    assert asked == ["origin", "prepare", "abort"]
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert (failure["retain_pending"], failure["cleanup_outcome"]) == (False, "acknowledged")
    assert (failure["failure_code"], failure["sandbox_manager_status"]) == (
        "archive_prepare_rejected",
        None,
    )
    assert failure["retry_class"] == "operator_action"


@pytest.mark.asyncio
@pytest.mark.parametrize(("step", "aborts"), [("prepare", 1), ("send_archive", 1), ("delete", 0)])
async def test_an_answer_that_cannot_be_read_waits_for_an_administrator(monkeypatch, step, aborts):
    """Its host would answer the same again."""
    store, sandbox_manager, archives, _events = setup(monkeypatch)
    getattr(sandbox_manager, step).side_effect = UNREADABLE
    assert await run(store, archives)
    assert sandbox_manager.abort.await_count == aborts
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert failure["failure_code"].endswith("_rejected")
    assert (failure["sandbox_manager_status"], failure["retry_class"]) == (None, "operator_action")


@pytest.mark.asyncio
async def test_unknown_failure_state_write_does_not_claim_lease_expired(monkeypatch):
    store, sandbox_manager, archives, _events = setup(monkeypatch)
    sandbox_manager.send_archive.side_effect = SandboxManagerError(
        503, "sandbox manager unavailable"
    )
    store.sandbox.fail_admin_sandbox_deletion.side_effect = RuntimeError("database unavailable")

    assert await run(store, archives)

    store.sandbox.fail_admin_sandbox_deletion.assert_awaited_once()
    store.sandbox.finish_admin_sandbox_deletion_attempt.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("attempt", [1, DELETION_RETRY_MAX_ATTEMPTS])
async def test_upload_failure_preserves_container_and_releases_only_accepted_claim(
    monkeypatch, attempt
):
    """The host drops the archive it packed only once no attempt follows."""
    store, sandbox_manager, archives, _ = setup(monkeypatch, attempt=attempt)
    last = attempt == DELETION_RETRY_MAX_ATTEMPTS
    sandbox_manager.send_archive.side_effect = RuntimeError("private signed URL")
    assert await run(store, archives)
    sandbox_manager.delete.assert_not_awaited()
    archives.complete_upload.assert_not_awaited()
    archives.abort_upload.assert_awaited_once_with(KEY, "upload-id")
    store.sandbox.record_admin_sandbox_archive.assert_not_awaited()
    assert sandbox_manager.abort.await_count == last
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert failure["retain_pending"] is not last
    assert "private signed URL" not in failure["error"]


@pytest.mark.asyncio
async def test_expired_claim_cannot_abort_a_newer_workers_host_barrier(monkeypatch):
    store, sandbox_manager, archives, _ = setup(monkeypatch, attempt=DELETION_RETRY_MAX_ATTEMPTS)
    sandbox_manager.send_archive.side_effect = RuntimeError("upload failed")
    store.sandbox.renew_admin_sandbox_deletion_claim.return_value = False
    assert await run(store, archives)
    sandbox_manager.abort.assert_not_awaited()
    sandbox_manager.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_abort_keeps_request_retryable_and_admission_closed(monkeypatch):
    store, sandbox_manager, archives, _ = setup(monkeypatch, attempt=DELETION_RETRY_MAX_ATTEMPTS)
    sandbox_manager.send_archive.side_effect = RuntimeError("upload failed")
    sandbox_manager.abort.side_effect = RuntimeError("host unreachable")
    assert await run(store, archives)
    sandbox_manager.delete.assert_not_awaited()
    assert store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs["retain_pending"] is True
    renewal = store.sandbox.renew_admin_sandbox_deletion_claim.call_args.kwargs
    assert renewal["for_cleanup"] is True
    assert renewal["cleanup_archive_key"] == KEY


@pytest.mark.asyncio
async def test_uncertain_abort_retry_only_cleans_up_original_request(monkeypatch):
    store, sandbox_manager, archives, _ = setup(monkeypatch)
    claim = store.sandbox.claim_due_admin_sandbox_deletion.return_value
    claim["deletion_cleanup_required"] = True
    claim["deletion_cleanup_archive_key"] = "original-prefix/group/request/archive.tar"
    archives.available = False
    sandbox_manager.abort.return_value = {
        "request_id": "request",
        "container_id": "container-one",
        "archive_key": claim["deletion_cleanup_archive_key"],
        "aborted": True,
        "upload_ids": [],
    }
    assert await run(store, archives)
    sandbox_manager.prepare.assert_not_awaited()
    sandbox_manager.send_archive.assert_not_awaited()
    sandbox_manager.delete.assert_not_awaited()
    archives.verify_archive.assert_not_awaited()
    sandbox_manager.abort.assert_awaited_once()
    assert store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs["retain_pending"] is False


@pytest.mark.asyncio
async def test_wrong_container_receipt_never_uploads_or_deletes(monkeypatch):
    store, sandbox_manager, archives, _ = setup(monkeypatch)
    sandbox_manager.prepare.side_effect = None
    sandbox_manager.prepare.return_value = {
        "request_id": "request",
        "container_id": "another-container",
        "archive_key": KEY,
        "sha256": SHA256,
        "size_bytes": 1024,
        "part_bytes": 1024,
        "part_sha256s": [PART_SHA256],
        "upload_ids": [],
    }
    assert await run(store, archives)
    archives.start_upload.assert_not_awaited()
    sandbox_manager.send_archive.assert_not_awaited()
    sandbox_manager.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_s3_verification_failure_never_permits_deletion(monkeypatch):
    store, sandbox_manager, archives, _ = setup(monkeypatch)
    archives.verify_archive.side_effect = [
        SandboxArchiveMissing("no object is stored yet"),
        SandboxArchiveVerificationError("wrong checksum"),
    ]
    assert await run(store, archives)
    archives.complete_upload.assert_awaited_once()
    sandbox_manager.delete.assert_not_awaited()
    store.sandbox.record_admin_sandbox_archive.assert_not_awaited()


@pytest.mark.asyncio
async def test_ambiguous_database_checkpoint_keeps_admission_and_host_barrier_closed(monkeypatch):
    store, sandbox_manager, archives, _ = setup(monkeypatch)
    store.sandbox.record_admin_sandbox_archive.side_effect = RuntimeError("connection lost")
    assert await run(store, archives)
    sandbox_manager.delete.assert_not_awaited()
    sandbox_manager.abort.assert_not_awaited()
    assert store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs["retain_pending"] is True


@pytest.mark.asyncio
async def test_durable_archive_retry_checks_original_object_without_overwriting_it(monkeypatch):
    store, sandbox_manager, archives, events = setup(monkeypatch, state="archived")
    assert await run(store, archives)
    assert events == ["verify", "delete", "complete"]
    archives.verify_archive.assert_awaited_once_with(URI, SHA256, 1024, COMPOSITE)
    sandbox_manager.prepare.assert_not_awaited()
    sandbox_manager.send_archive.assert_not_awaited()
    store.sandbox.record_admin_sandbox_archive.assert_not_awaited()


@pytest.mark.asyncio
async def test_ambiguous_delete_response_retains_archive_and_retries_without_reopening(monkeypatch):
    store, sandbox_manager, archives, _ = setup(monkeypatch, state="archived")
    sandbox_manager.delete.side_effect = RuntimeError("lost acknowledgement")
    assert await run(store, archives)
    sandbox_manager.abort.assert_not_awaited()
    store.sandbox.complete_admin_sandbox_deletion.assert_not_awaited()
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert failure["retain_pending"] is True
    assert "verified archive is retained" in failure["error"]


@pytest.mark.asyncio
async def test_unconfigured_s3_refuses_all_host_actions(monkeypatch):
    store, sandbox_manager, archives, _ = setup(monkeypatch)
    archives.available = False
    assert await run(store, archives)
    sandbox_manager.prepare.assert_not_awaited()
    sandbox_manager.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancellation_preserves_checkpoint_for_restart(monkeypatch):
    store, sandbox_manager, archives, _ = setup(monkeypatch, state="archived")
    sandbox_manager.delete.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await run(store, archives)
    sandbox_manager.abort.assert_not_awaited()
    assert store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs["retain_pending"] is True


@pytest.mark.asyncio
async def test_requests_that_stay_due_do_not_stop_the_deleted_session_sweep(monkeypatch):
    swept_again = asyncio.Event()
    sweeps = 0

    async def sweep(_store):
        nonlocal sweeps
        sweeps += 1
        if sweeps > 1:
            swept_again.set()
        return 0

    async def always_due(_store, *, packing, claimed):
        # Failing requests retried a minute later can leave one due at every pass.
        await asyncio.sleep(0)
        return True

    monkeypatch.setattr(worker, "retire_deleted_session_sandboxes", sweep)
    monkeypatch.setattr(worker, "delete_one_archived_sandbox", always_due)
    task = asyncio.create_task(
        worker.coordinate_sandbox_deletions(
            SimpleNamespace(),  # type: ignore[arg-type]
            interval_seconds=0.01,
            deleted_sessions_interval_seconds=0.01,
        )
    )
    try:
        await asyncio.wait_for(swept_again.wait(), timeout=2)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_a_packing_that_takes_hours_holds_up_no_discard_and_no_sweep(monkeypatch):
    passes = {"sweep": 0, "quick": 0, "packing": 0}
    ahead = asyncio.Event()

    def passed(name):
        passes[name] += 1
        if min(passes["sweep"], passes["quick"]) > 2:
            ahead.set()

    async def sweep(_store):
        passed("sweep")
        return 0

    async def delete(_store, *, packing, claimed):
        passed("packing" if packing else "quick")
        if packing:
            await asyncio.Event().wait()
        return False

    monkeypatch.setattr(worker, "retire_deleted_session_sandboxes", sweep)
    monkeypatch.setattr(worker, "delete_one_archived_sandbox", delete)
    task = asyncio.create_task(
        worker.coordinate_sandbox_deletions(
            SimpleNamespace(),  # type: ignore[arg-type]
            interval_seconds=0.01,
            deleted_sessions_interval_seconds=0.01,
        )
    )
    try:
        await asyncio.wait_for(ahead.wait(), timeout=2)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    # One archive waits behind another.
    assert passes["packing"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("renewal", ["raises", "hangs"])
async def test_work_ends_before_a_claim_that_cannot_be_renewed_expires(monkeypatch, renewal):
    store, sandbox_manager, archives, _ = setup(monkeypatch)
    monkeypatch.setattr(worker, "CLAIM_TTL_SECONDS", 1.0)
    monkeypatch.setattr(worker, "CLAIM_MARGIN_SECONDS", 0.5)
    monkeypatch.setattr(worker, "CLAIM_RENEWAL_SECONDS", 0.05)
    renewed = [True, True]

    async def renew(**_fence):
        if renewed:
            return renewed.pop()
        if renewal == "hangs":
            await asyncio.Event().wait()
        raise OSError("the database is away")

    async def hours(*_args):
        await asyncio.Event().wait()

    store.sandbox.renew_admin_sandbox_deletion_claim = AsyncMock(side_effect=renew)
    sandbox_manager.send_archive.side_effect = hours
    loop = asyncio.get_running_loop()
    started = loop.time()
    assert await asyncio.wait_for(run(store, archives), timeout=5)
    # Two renewals extended the claim; the work ended before it could have expired.
    assert 0.55 < loop.time() - started < 1.1
    archives.abort_upload.assert_awaited_once_with(KEY, "upload-id")
    # Another worker may have the request soon, so the host keeps what it packed for it.
    sandbox_manager.abort.assert_not_awaited()
    failure = store.sandbox.fail_admin_sandbox_deletion.call_args.kwargs
    assert (failure["retry_class"], failure["retain_pending"]) == ("transient", True)


def _sweep_store(policy):
    """One stopped sandbox whose chats were all deleted, and an archive policy."""
    row = {
        "sandbox_id": "group",
        "state": "stopped",
        "generation": 4,
        "container_id": "container-one",
        "last_activity_at": datetime(2026, 1, 1, tzinfo=UTC),
    }
    return SimpleNamespace(
        host_pool=SimpleNamespace(sandbox_archive_policy=policy),
        sandbox=SimpleNamespace(
            sandboxes_of_deleted_sessions=AsyncMock(return_value=[row]),
            request_admin_delete=AsyncMock(return_value="accepted"),
            request_deleted_sessions_stop=AsyncMock(return_value="accepted"),
        ),
    )


@pytest.mark.asyncio
async def test_sweep_discards_nothing_while_the_archive_policy_cannot_be_read():
    from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicyError

    store = _sweep_store(
        AsyncMock(side_effect=SandboxArchivePolicyError("secret could not be decrypted"))
    )
    with pytest.raises(SandboxArchivePolicyError):
        await worker.retire_deleted_session_sandboxes(store)  # type: ignore[arg-type]
    store.sandbox.request_admin_delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_sweep_asks_for_an_archive_when_the_archive_policy_is_enabled():
    """The worker then archives and deletes it as an administrator's request."""
    from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

    policy = SandboxArchivePolicy(enabled=True, region="us-west-2", access_key_auth=True)
    store = _sweep_store(AsyncMock(return_value=policy))
    assert await worker.retire_deleted_session_sandboxes(store) == 1  # type: ignore[arg-type]
    assert store.sandbox.request_admin_delete.await_args.kwargs["discard"] is False
    assert store.sandbox.sandboxes_of_deleted_sessions.await_args.kwargs["archives_enabled"]


@pytest.mark.asyncio
async def test_sweep_discards_when_the_archive_policy_is_disabled():
    store = _sweep_store(AsyncMock(return_value=SimpleNamespace(enabled=False)))
    assert await worker.retire_deleted_session_sandboxes(store) == 1  # type: ignore[arg-type]
    assert store.sandbox.request_admin_delete.await_args.kwargs["discard"] is True
    # So it lists no sandbox that only has to be archived.
    assert not store.sandbox.sandboxes_of_deleted_sessions.await_args.kwargs["archives_enabled"]

"""What each caller of a host that may delete something does when one field of the answer is wrong.

As :mod:`tests.unit.test_wrong_answers`. A wrong field that the caller uses never proves that a
sandbox is stopped, that it is gone, or that a host holds none.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from tests.support.host_calls import listed_sandbox, member_state
from tests.support.wrong_answers import (
    Answers,
    Caller,
    Host,
    assert_only_a_used_field_matters,
    assert_whole,
    each,
    fields,
    named,
)
from tests.unit import test_sandbox_deletion_worker as deletions

from cloud_agent.api import admin_sandboxes
from cloud_agent.application.accounts import account_erasure
from cloud_agent.application.compute import compute_retirement
from cloud_agent.domain.accounts import SandboxCopiesHeld
from cloud_agent.domain.sandbox_deletion import DELETION_RETRY_MAX_ATTEMPTS
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.sandbox_archive.sandbox_archive import ArchiveParts, SandboxArchiveError
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.workers import sandbox_deletion
from cloud_agent_shared.contract.manager_deletion import (
    ABORT_DELETION,
    DELETE_ARCHIVED,
    DISCARD_ABSENT,
    DISCARD_SANDBOX,
    PREPARE_ARCHIVE,
    READ_SANDBOX,
    SEND_ARCHIVE,
    SandboxArchivePartRequest,
    SandboxArchivePrepareRequest,
)
from cloud_agent_shared.contract.manager_host import READ_INVENTORY

pytestmark = pytest.mark.asyncio

_NAMED = {"request_id": "request", "container_id": "container-one"}
_PACKED = {**_NAMED, "archive_key": deletions.KEY, "sha256": deletions.SHA256, "size_bytes": 1024}
_STATE = {"thread_id": "origin", "origin_thread_id": "origin", "sandbox_id": "group"}

GOOD: Answers = {
    READ_INVENTORY: {
        "sandboxes": [
            listed_sandbox(**_STATE, generation=4),
            listed_sandbox(sandbox_id="running", running=True, container_id="container-two"),
        ],
        "unreadable": [],
        "aside": [
            {
                "sandbox_id": "aside",
                "origin_thread_id": "athr_2",
                "generation": 1,
                "container_id": "container-three",
                "running": False,
            }
        ],
        "loops": {},
    },
    READ_SANDBOX: member_state(**_STATE, generation=4),
    PREPARE_ARCHIVE: {
        **_PACKED,
        "part_bytes": 1024,
        "part_sha256s": [deletions.PART_SHA256],
        "upload_ids": [],
    },
    SEND_ARCHIVE: {**_PACKED, "parts": [{"number": 1, "etag": "etag-1"}]},
    DELETE_ARCHIVED: {**_PACKED, "deleted": True},
    ABORT_DELETION: {
        **_NAMED,
        "archive_key": deletions.KEY,
        "aborted": True,
        "upload_ids": [],
    },
    DISCARD_SANDBOX: {**_NAMED, "deleted": True, "upload_ids": []},
    DISCARD_ABSENT: {
        "request_id": "request",
        "sandbox_id": "group",
        "generation": 4,
        "absent": True,
    },
}


# -- the callers ----------------------------------------------------------------------------------


def _detail() -> Any:
    sandbox = SimpleNamespace(
        id="group", host="h", container_id="container-one", generation=4, origin_thread_id="origin"
    )
    return SimpleNamespace(sandbox=sandbox)


def _store(**repositories: Any) -> Any:
    host_pool = SimpleNamespace(get_host=AsyncMock(return_value={"host": "h"}))
    return SimpleNamespace(host_pool=host_pool, **repositories)


async def _count_terminals(host: Host, patched: pytest.MonkeyPatch) -> Any:
    patched.setattr(admin_sandboxes, "sandbox_manager_for_host", lambda _row: host.client())
    record = AsyncMock(return_value=True)
    rows = host.answers[READ_INVENTORY]["sandboxes"]
    if isinstance(rows, list) and rows[0]["running"] is False:
        rows[0]["running"] = True
    said = await admin_sandboxes._refresh_terminal_activity(
        _detail(), _store(sandbox=SimpleNamespace(record_terminal_observation=record))
    )
    return (said or "").partition(".")[0], record.await_count


async def _force_a_deletion(host: Host, patched: pytest.MonkeyPatch) -> Any:
    patched.setattr(admin_sandboxes, "sandbox_manager_for_host", lambda _row: host.client())
    try:
        return await admin_sandboxes._confirm_force_delete_stopped(_detail(), _store())
    except HTTPException as refused:
        return refused.status_code


async def _erase_an_account(host: Host, patched: pytest.MonkeyPatch) -> Any:
    patched.setattr(account_erasure, "sandbox_manager_for_host", lambda _row: host.client())
    gone, removed = AsyncMock(), AsyncMock()

    async def authorize(*, host: str, containers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**item, "request_id": "request"} for item in containers]

    storage = _store(
        compute_resources=SimpleNamespace(
            authorize_erased_removals=authorize, record_superseded_removal=removed
        ),
        local_accounts=SimpleNamespace(record_no_copies=gone),
    )
    asked = SandboxCopiesHeld({"h": ["group", "elsewhere"]}, datetime.now(UTC))
    left = await account_erasure._clear(storage, "account", asked, "h")
    no_copies = [sorted(told.kwargs["sandboxes"]) for told in gone.await_args_list]
    return removed.await_count, no_copies, list(left.running), left.unconfirmed


async def _release_a_server(host: Host, _patched: pytest.MonkeyPatch) -> Any:
    removed = AsyncMock()

    async def authorize(
        *, host: str, containers: list[dict[str, Any]], operation_id: str
    ) -> list[dict[str, Any]]:
        return [
            {**item, "request_id": "request"}
            for item in containers
            if item["container_id"] == "container-one"
        ]

    repository = SimpleNamespace(
        authorize_superseded_removals=authorize, record_superseded_removal=removed
    )
    retirement: Any = SimpleNamespace(repository=repository)
    try:
        held = await compute_retirement.ComputeRetirement.remove_superseded(
            retirement, {"id": "operation"}, {"host": "h"}, host.client()
        )
    except (SandboxManagerError, ProviderError) as failed:
        return type(failed).__name__, removed.await_count
    return len(held), removed.await_count


async def _delete(
    host: Host, patched: pytest.MonkeyPatch, *, s3_fails: bool = False, **claimed: Any
) -> Any:
    """One attempt at a deletion: what the host was asked, and what was recorded."""
    store, _stand_in, archives, _events = deletions.setup(patched)
    store.sandbox.claim_due_admin_sandbox_deletion.return_value.update(claimed)
    discarded = AsyncMock(return_value=True)
    store.sandbox.complete_admin_sandbox_discard = discarded
    patched.setattr(sandbox_deletion, "sandbox_manager_for_host", lambda _row: host.client())
    if s3_fails:
        archives.complete_upload = AsyncMock(side_effect=SandboxArchiveError("S3 is away."))
    assert await deletions.run(store, archives)
    asked = " ".join(name for name in host.named if name != "origin")
    completed = discarded.await_count + store.sandbox.complete_admin_sandbox_deletion.await_count
    failed = store.sandbox.fail_admin_sandbox_deletion.await_args
    if failed is None:
        return asked, completed
    said = failed.kwargs
    return asked, completed, said["retain_pending"], said["cleanup_outcome"], said["retry_class"]


async def _archive_and_delete(host: Host, patched: pytest.MonkeyPatch) -> Any:
    return await _delete(host, patched)


async def _give_an_archive_up(host: Host, patched: pytest.MonkeyPatch) -> Any:
    return await _delete(
        host, patched, deletion_retry_count=DELETION_RETRY_MAX_ATTEMPTS, s3_fails=True
    )


async def _discard(host: Host, patched: pytest.MonkeyPatch) -> Any:
    return await _delete(host, patched, deletion_discard=True)


async def _discard_an_absent_one(host: Host, patched: pytest.MonkeyPatch) -> Any:
    return await _delete(host, patched, deletion_discard=True, container_id=None)


_IDENTITY = "origin_thread_id sandbox_id generation container_id"
_WORK = "group_busy busy terminal_count operation_count snapshotting"
_PROOF = f"thread_id {_IDENTITY} docker_status running {_WORK}"
_RECEIPT = "request_id container_id archive_key"
_OF_THE_ROW = [
    f"sandboxes.{name}" for name in ("origin_thread_id", "generation", "container_id", "running")
]
#: Without these nobody knows what the host holds.
_LISTED = "sandboxes sandboxes.sandbox_id unreadable aside aside.sandbox_id"

CALLERS = [
    Caller(
        _count_terminals,
        READ_INVENTORY,
        {
            **each(_LISTED, ("The host's sandbox manager is unavailable", 0)),
            **dict.fromkeys(_OF_THE_ROW, ("The host's container changed", 0)),
            "sandboxes.terminal_count": (
                "The host's sandbox manager reported no usable terminal count",
                0,
            ),
        },
    ),
    Caller(_force_a_deletion, READ_SANDBOX, each(_PROOF, 409)),
    Caller(
        _erase_an_account,
        READ_INVENTORY,
        {
            **each(_LISTED, (0, [], [], True)),
            **dict.fromkeys(_OF_THE_ROW, (0, [["elsewhere"]], [], True)),
        },
    ),
    Caller(
        _erase_an_account,
        DISCARD_SANDBOX,
        each("request_id container_id deleted", (0, [["elsewhere"]], [], True)),
    ),
    Caller(
        _release_a_server,
        READ_INVENTORY,
        {**each(_LISTED, ("SandboxManagerError", 0)), **dict.fromkeys(_OF_THE_ROW, (3, 0))},
    ),
    Caller(
        _release_a_server,
        DISCARD_SANDBOX,
        each("request_id container_id deleted", ("ProviderError", 0)),
    ),
    Caller(
        _archive_and_delete,
        READ_SANDBOX,
        each(_PROOF, ("", 0, False, "not_required", "operator_action")),
    ),
    # The host lets the sandbox go, and an administrator decides.
    Caller(
        _archive_and_delete,
        PREPARE_ARCHIVE,
        each(
            f"{_RECEIPT} sha256 size_bytes part_bytes part_sha256s",
            ("prepare abort", 0, False, "acknowledged", "operator_action"),
        ),
    ),
    Caller(
        _archive_and_delete,
        SEND_ARCHIVE,
        each(
            f"{_RECEIPT} sha256 size_bytes parts parts.number parts.etag",
            ("prepare upload abort", 0, False, "acknowledged", "operator_action"),
        ),
    ),
    # Perhaps the container is gone. The request stays, and so does its archive.
    Caller(
        _archive_and_delete,
        DELETE_ARCHIVED,
        each(
            f"{_RECEIPT} sha256 size_bytes deleted",
            ("prepare upload commit", 0, True, "not_required", "operator_action"),
        ),
    ),
    Caller(
        _give_an_archive_up,
        ABORT_DELETION,
        each(
            f"{_RECEIPT} aborted",
            ("prepare upload abort", 0, True, "unconfirmed", "transient"),
        ),
    ),
    Caller(
        _discard,
        DISCARD_SANDBOX,
        each(
            "request_id container_id deleted",
            ("discard", 0, True, "not_required", "operator_action"),
        ),
    ),
    Caller(
        _discard_an_absent_one,
        DISCARD_ABSENT,
        each(
            "request_id sandbox_id generation absent",
            ("discard-absent", 0, True, "not_required", "operator_action"),
        ),
    ),
]


@pytest.mark.parametrize("caller", CALLERS, ids=named)
async def test_a_wrong_field_never_proves_anything(caller: Caller) -> None:
    wrong = []
    for field in fields(GOOD[caller.call]):
        try:
            await assert_only_a_used_field_matters(caller, field, GOOD)
        except AssertionError as error:
            wrong.append(f"{field}: {error}")
    assert not wrong, "\n".join(wrong)


async def test_every_field_of_an_answer_is_made_wrong() -> None:
    assert_whole(CALLERS, GOOD)


async def test_a_sandbox_without_a_container_is_not_proved_by_a_host_that_names_none() -> None:
    detail = _detail()
    detail.sandbox.container_id = None
    host = Host(GOOD, READ_SANDBOX, "container_id")
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(admin_sandboxes, "sandbox_manager_for_host", lambda _row: host.client())
        with pytest.raises(HTTPException, match="container changed"):
            await admin_sandboxes._confirm_force_delete_stopped(detail, _store())


@pytest.mark.parametrize(
    ("does", "field"),
    [
        (_archive_and_delete, "deleted"),
        (_give_an_archive_up, "aborted"),
        (_discard, "deleted"),
        (_discard_an_absent_one, "absent"),
    ],
)
async def test_a_host_that_says_no_has_confirmed_nothing(
    does: Any, field: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    (row,) = [caller for caller in CALLERS if caller.does is does and field in caller.uses]
    host = Host(GOOD)
    host.answers[row.call][field] = False
    assert await does(host, monkeypatch) == row.uses[field]


@pytest.mark.parametrize(
    ("does", "call"),
    [
        (_archive_and_delete, PREPARE_ARCHIVE),
        (_give_an_archive_up, ABORT_DELETION),
        (_discard, DISCARD_SANDBOX),
    ],
)
async def test_an_answer_without_the_ids_of_uploads_names_none(
    does: Any, call: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = Host(GOOD)
    del host.answers[call]["upload_ids"]
    assert await does(host, monkeypatch) == await does(Host(GOOD), monkeypatch)


async def test_only_the_parts_that_were_asked_for_are_completed() -> None:
    host = Host(GOOD)
    host.answers[SEND_ARCHIVE]["parts"].append({"number": 5, "etag": "etag-5"})
    archives: Any = SimpleNamespace(sign_parts=AsyncMock(return_value=[]))
    etags = await sandbox_deletion._send_parts(
        host.client(),
        archives,
        ArchiveParts(deletions.SHA256, 1024, 1024, (deletions.PART_SHA256,)),
        thread_id="origin",
        upload_id="upload",
        payload=SandboxArchivePrepareRequest(
            request_id="request",
            generation=4,
            expected_container_id="container-one",
            archive_key=deletions.KEY,
        ),
        expected={},
    )
    assert etags == {1: "etag-1"}


async def test_the_address_that_writes_a_part_is_in_no_text_of_the_request() -> None:
    address = "https://bucket.example/part?signature=secret"
    part = SandboxArchivePartRequest.model_construct(number=1, url=address)
    assert "secret" not in repr(part)


@pytest.mark.parametrize(
    ("said", "dropped"),
    [(["upload-1", 7, None, "upload-2"], ["upload-1", "upload-2"]), ({"wrong": 1}, [])],
)
async def test_an_upload_that_cannot_be_read_keeps_no_other_from_being_dropped(
    said: Any, dropped: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    read = PREPARE_ARCHIVE.answer.model_validate(GOOD[PREPARE_ARCHIVE] | {"upload_ids": said})
    archives: Any = SimpleNamespace(abort_upload=AsyncMock())
    await sandbox_deletion._abort_uploads(archives, deletions.KEY, read.upload_ids)
    assert [call.args for call in archives.abort_upload.await_args_list] == [
        (deletions.KEY, upload_id) for upload_id in dropped
    ]
    assert "agent_sandbox_upload_unreadable" in caplog.text

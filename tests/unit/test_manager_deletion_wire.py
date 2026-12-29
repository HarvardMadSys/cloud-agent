"""What the control plane and a host send each other about a sandbox that is deleted, or listed."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.control_plane_wire import ControlPlaneWire
from tests.support.deletions import ABSENT, DELETION, DISCARD, PACKED, PART, DeletionSteps
from tests.support.manager_members import MemberSupervisor
from tests.support.sandbox_manager_stand_ins import manager_app, session_descriptor

from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.archive.sandbox_archives import ArchiveNoSpace
from cloud_agent_host.container.chat_sandbox_listing import UnreadableSandbox
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge, RetainedChatLost
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import (
    SessionBusy,
    SessionInTransition,
    SessionLeaseLost,
)
from cloud_agent_shared.host_loops import SANDBOX_MANAGER_LOOPS

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.support.workspace_manager import Send

CHAT = "athr_source"
ONE = f"/shared-sandboxes/{CHAT}"
SENT_DELETION = (
    '"request_id":"delete-1","generation":3,"expected_container_id":"container-shared",'
    '"archive_key":"archives/ü.tar"'
)
SENT_PACKED = f'"sha256":"{"a" * 64}","size_bytes":12'
SENT_RECEIPT = (
    '"request_id":"delete-1","container_id":"container-shared","archive_key":"archives/ü.tar",'
    f"{SENT_PACKED}"
)
DISCARDED = '"request_id":"delete-1","container_id":"container-shared","deleted":true'
STATE = (
    '"thread_id":"athr_source","origin_thread_id":"athr_source","sandbox_id":"asbx_shared",'
    '"generation":3,"container_id":"container-shared",'
    f'"container_name":"{session_descriptor().container_name}",'
    '"docker_status":"running","running":true,"group_busy":false,"busy":false,"terminal_count":0,'
    '"operation_count":0,"snapshotting":false,"activation_generation":4,"process_generation":2,'
    '"residency_generation":7,"resident_state":"live","resident_slot_id":0,'
    '"last_settled_job_id":"ajob_source","native_session_id":"native-source",'
    '"idle_deadline_monotonic":1900.0,"context_status":"live","resident_action":"unknown",'
    '"lifecycle_pending":false,"archive_request_id":null'
)


def _member(thread_id: str) -> str:
    return (
        f'{{"thread_id":"{thread_id}","native_session_id":"native-source","context_status":"live",'
        '"activation_generation":4,"process_generation":2,"residency_generation":7,'
        '"resident_state":"live","resident_slot_id":0,"last_settled_job_id":"ajob_source"}'
    )


LISTED = (
    f'{{{STATE},"members":[{_member("athr_source")},{_member("athr_child")}],"incidents":[],'
    '"resource_usage":null,"checkpoint":null}'
)
#: How the manager's own loops do, none of which has run yet.
LOOPS = json.dumps(dict.fromkeys(SANDBOX_MANAGER_LOOPS), separators=(",", ":"))
ASIDE = {
    "sandbox_id": "asbx_moved",
    "origin_thread_id": "athr_moved",
    "generation": 2,
    "container_id": "container-moved",
    "running": False,
}
UNREADABLE = UnreadableSandbox("container-odd", "odd", "", "", "no such label")


class DeletionManager:
    """The app over a supervisor and a deletion service that answer until they have a failure."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.supervisor = MemberSupervisor()
        self.app = manager_app(self.supervisor)
        self.wire = ControlPlaneWire(self.app, monkeypatch)
        self.unreadable: tuple[UnreadableSandbox, ...] = ()
        listing = self.supervisor.inventory
        self.supervisor.inventory = lambda **asked: (  # type: ignore[method-assign]
            self._may() or listing(**asked)[0],
            self.unreadable,
        )
        state = self.supervisor.status
        self.supervisor.status = (  # type: ignore[method-assign]
            lambda thread_id: self._may() or state(thread_id)
        )
        self.steps = DeletionSteps(self._may)
        self.app.state.context.deletion_backup = self.steps

    def _may(self) -> None:
        if self.supervisor.failure is not None:
            raise self.supervisor.failure


type Arranged = Callable[[DeletionManager], object]


@dataclass(frozen=True)
class Asked:
    """One request of the client, and what each side sends for it."""

    send: Send
    method: str
    path: str
    answer: str
    body: str = ""
    timeout_s: float = 120.0
    #: What the host has first.
    arranged: Arranged | None = None


def _json(value: dict[str, Any]) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _uploads(manager: DeletionManager) -> None:
    manager.steps.receipts["discard"]["upload_ids"] = ["upload-0"]


ASKED = {
    "prepare": Asked(
        lambda host: host.prepare_sandbox_deletion(CHAT, DELETION),
        "POST",
        f"{ONE}/admin-delete/prepare",
        f"{{{SENT_RECEIPT},"
        '"part_bytes":8,"part_sha256s":["YWJj","ZGVm"],"upload_ids":["upload-0"]}',
        body=f"{{{SENT_DELETION}}}",
        timeout_s=7200,
    ),
    "upload": Asked(
        lambda host: host.upload_sandbox_deletion_archive(
            CHAT, {**DELETION, **PACKED, "upload_id": "upload-1", "parts": [PART]}
        ),
        "POST",
        f"{ONE}/admin-delete/upload",
        f'{{{SENT_RECEIPT},"parts":[{{"number":1,"etag":"\\"e1\\""}}]}}',
        body=f'{{{SENT_DELETION},{SENT_PACKED},"upload_id":"upload-1","parts":[{_json(PART)}]}}',
        timeout_s=1800,
    ),
    "commit": Asked(
        lambda host: host.commit_sandbox_deletion(CHAT, {**DELETION, **PACKED}),
        "POST",
        f"{ONE}/admin-delete/commit",
        f'{{{SENT_RECEIPT},"deleted":true}}',
        body=f"{{{SENT_DELETION},{SENT_PACKED}}}",
    ),
    "abort": Asked(
        lambda host: host.abort_sandbox_deletion(CHAT, DELETION),
        "POST",
        f"{ONE}/admin-delete/abort",
        '{"request_id":"delete-1","container_id":"container-shared",'
        '"archive_key":"archives/ü.tar","aborted":true,"upload_ids":["upload-0"]}',
        body=f"{{{SENT_DELETION}}}",
    ),
    "discard": Asked(
        lambda host: host.discard_sandbox_deletion(CHAT, DISCARD),
        "POST",
        f"{ONE}/admin-delete/discard",
        f"{{{DISCARDED}}}",
        body=_json(DISCARD),
    ),
    "discard one whose archive was begun": Asked(
        lambda host: host.discard_sandbox_deletion(CHAT, DISCARD),
        "POST",
        f"{ONE}/admin-delete/discard",
        f'{{{DISCARDED},"upload_ids":["upload-0"]}}',
        body=_json(DISCARD),
        arranged=_uploads,
    ),
    "discard one that has no container": Asked(
        lambda host: host.discard_absent_sandbox(CHAT, ABSENT),
        "POST",
        f"{ONE}/admin-delete/discard-absent",
        _json({**ABSENT, "absent": True}),
        body=_json(ABSENT),
    ),
    "the state of one, before a deletion": Asked(
        lambda host: host.shared_chat_sandbox_status(CHAT, timeout=10),
        "GET",
        ONE,
        f"{{{STATE}}}",
        timeout_s=10,
    ),
    "the state of one, asked by a page": Asked(
        lambda host: host.shared_chat_sandbox_status(CHAT, timeout=5),
        "GET",
        ONE,
        f"{{{STATE}}}",
        timeout_s=5,
    ),
    "the sandbox of one chat": Asked(
        lambda host: host.list_sandboxes(thread_id=CHAT, timeout=5),
        "GET",
        f"/sandboxes?thread_id={CHAT}",
        f'{{"sandboxes":[{LISTED}],"unreadable":[],"aside":[],"loops":{LOOPS}}}',
        timeout_s=5,
    ),
    "all sandboxes": Asked(
        lambda host: host.list_sandboxes(),
        "GET",
        "/sandboxes",
        f'{{"sandboxes":[{LISTED}],"unreadable":[],"aside":[{_json(ASIDE)}],"loops":{LOOPS}}}',
        timeout_s=10,
        arranged=lambda manager: manager.steps.set_aside.append(ASIDE),
    ),
}


@pytest.fixture
def manager(monkeypatch: pytest.MonkeyPatch) -> DeletionManager:
    return DeletionManager(monkeypatch)


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", ASKED.values(), ids=ASKED.keys())
async def test_a_request_and_its_answer(manager, asked):
    if asked.arranged is not None:
        asked.arranged(manager)

    returned = await asked.send(manager.wire.client)

    (exchange,) = manager.wire.exchanges
    typed = {"content-type": "application/json"} if asked.body else {}
    assert (exchange.method, exchange.path) == (asked.method, asked.path)
    assert exchange.body.decode() == asked.body
    assert exchange.sent_with == typed
    assert exchange.timeout_s == asked.timeout_s
    assert (exchange.status, exchange.answered_as) == (200, {"content-type": "application/json"})
    assert exchange.answer.decode() == asked.answer
    said = json.loads(exchange.answer)
    # What a move set aside counts as a sandbox that is stopped.
    assert returned == (said["sandboxes"] + said["aside"] if "sandboxes" in said else said)


@pytest.mark.asyncio
async def test_what_the_deletion_service_is_asked(manager):
    for asked in ASKED.values():
        if "/admin-delete/" in asked.path:
            await asked.send(manager.wire.client)

    done = manager.steps.asked
    archived = done[0][1]
    assert (archived.thread_id, archived.request_id, archived.generation) == (CHAT, "delete-1", 3)
    assert (archived.expected_container_id, archived.archive_key) == (
        "container-shared",
        "archives/ü.tar",
    )
    upload = done[1][2]
    signed = upload.pop("parts")[1]
    assert (signed.method, signed.url, signed.headers, signed.expires_in) == (
        "PUT",
        PART["url"],
        PART["headers"],
        300,
    )
    unarchived = done[4][1]
    assert (unarchived.expected_container_id, unarchived.archive_key) == ("container-shared", "")
    named = {"thread_id": CHAT, "sandbox_id": "asbx_shared"}
    assert done == [
        ("prepare", archived, {}),
        ("upload", archived, {**PACKED, "upload_id": "upload-1"}),
        ("commit", archived, PACKED),
        ("abort", archived, {}),
        ("discard", unarchived, {"sandbox_id": "asbx_shared"}),
        ("discard", unarchived, {"sandbox_id": "asbx_shared"}),
        ("discard_absent", "delete-1", {**named, "generation": 3}),
    ]


@dataclass(frozen=True)
class Declined:
    """One request that the host refuses, and what the client's caller learns of it."""

    send: Send
    status: int
    sentence: str
    arranged: Arranged | None = None
    #: What the caller reads in place of the host's sentence and status.
    told: tuple[int, str] | None = None
    #: The headers of the answer besides its type.
    named: dict[str, str] = field(default_factory=dict)


NO_SPACE = "the disk has too little free space to build a sandbox archive"
READABLE = {"x-sandbox-owner-readable": "1"}


def _conflict(kind: str) -> dict[str, str]:
    return {"x-sandbox-conflict": kind, **READABLE}


def _failing(failure: Exception) -> Arranged:
    def arrange(manager: DeletionManager) -> None:
        manager.supervisor.failure = failure

    return arrange


def _prepare(host: Any) -> Any:
    return host.prepare_sandbox_deletion(CHAT, DELETION)


def _discard(host: Any) -> Any:
    return host.discard_sandbox_deletion(CHAT, DISCARD)


def _all(host: Any) -> Any:
    return host.list_sandboxes()


REFUSED = (503, "The sandbox manager refused the inventory request.")
DECLINED = {
    "an archive that is too large": Declined(
        _prepare,
        413,
        "too large to archive",
        _failing(ArchiveExportTooLarge("too large to archive")),
    ),
    "a host without room for it": Declined(
        _prepare, 507, NO_SPACE, _failing(ArchiveNoSpace(1, free_bytes=1))
    ),
    "a disk that filled up meanwhile": Declined(
        _prepare,
        507,
        "the disk was full before the archive was packed",
        _failing(OSError(28, "No space left on device")),
    ),
    "one that is busy": Declined(
        _prepare, 409, "it is busy", _failing(SessionBusy("it is busy")), named=_conflict("busy")
    ),
    "one that is not prepared": Declined(
        lambda host: host.commit_sandbox_deletion(CHAT, {**DELETION, **PACKED}),
        409,
        "sandbox archive has not been uploaded",
        _failing(SessionLeaseLost("sandbox archive has not been uploaded")),
        named=_conflict("lease_lost"),
    ),
    "a container that is another": Declined(
        _discard, 422, "another container", _failing(ValueError("another container"))
    ),
    "a container that is not removed": Declined(
        _discard, 503, "docker no", _failing(SandboxError("docker no"))
    ),
    "a request that breaks its type": Declined(
        lambda host: host.discard_absent_sandbox(CHAT, {**ABSENT, "generation": 0}),
        422,
        "",
        told=(422, "The live workspace request failed."),
    ),
    "the state of one that is lost": Declined(
        lambda host: host.shared_chat_sandbox_status(CHAT),
        410,
        "it is lost",
        _failing(RetainedChatLost("it is lost")),
        named=READABLE,
    ),
    "the state of one that is unknown": Declined(
        lambda host: host.shared_chat_sandbox_status("athr_other"),
        503,
        "unknown member",
    ),
    "a list while one changes": Declined(
        _all,
        409,
        "it is stopping",
        _failing(SessionInTransition("it is stopping")),
        told=REFUSED,
        named={**READABLE, "x-refusal": "transition"},
    ),
    "a list that Docker does not give": Declined(
        _all,
        503,
        "docker no",
        _failing(SandboxError("docker no")),
        told=REFUSED,
        named={"x-refusal": "unavailable"},
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("declined", DECLINED.values(), ids=DECLINED.keys())
async def test_a_request_that_is_refused(manager, declined):
    if declined.arranged is not None:
        declined.arranged(manager)

    with pytest.raises(SandboxManagerError) as refused:
        await declined.send(manager.wire.client)

    (exchange,) = manager.wire.exchanges
    told = declined.told or (declined.status, declined.sentence)
    assert (refused.value.status_code, refused.value.message) == told
    assert exchange.status == declined.status
    if declined.sentence:
        assert json.loads(exchange.answer) == {"detail": declined.sentence}
    assert exchange.answered_as == {"content-type": "application/json", **declined.named}


@pytest.mark.asyncio
async def test_a_list_that_leaves_a_container_out_is_no_answer(manager):
    """A server is released once it says that it holds nothing."""
    manager.unreadable = (UNREADABLE,)

    with pytest.raises(SandboxManagerError) as refused:
        await _all(manager.wire.client)

    assert (refused.value.status_code, refused.value.message) == (
        503,
        "The server holds a sandbox container that Docker cannot read.",
    )
    assert manager.wire.last().status == 200

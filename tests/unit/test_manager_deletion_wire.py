"""What the control plane and a host send each other about a sandbox that is deleted, or listed."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic import ValidationError
from tests.support.control_plane_calls import SENT
from tests.support.control_plane_wire import ControlPlaneWire
from tests.support.deletions import ABSENT, DISCARD, PACKED, PART, RECEIPT, DeletionSteps
from tests.support.manager_members import MemberSupervisor
from tests.support.sandbox_manager_stand_ins import manager_app, session_descriptor
from tests.support.workspace_manager import asks

from cloud_agent.sandbox_manager.sandbox_commands import held_sandboxes
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent_host.archive.sandbox_archives import ArchiveNoSpace
from cloud_agent_host.container.chat_sandbox_listing import UnreadableSandbox
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge, RetainedChatLost
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import (
    SessionBusy,
    SessionInTransition,
    SessionLeaseLost,
)
from cloud_agent_shared.contract.call import NoFields
from cloud_agent_shared.contract.manager_deletion import (
    ABORT_DELETION,
    DELETE_ARCHIVED,
    DISCARD_ABSENT,
    DISCARD_SANDBOX,
    PREPARE_ARCHIVE,
    READ_SANDBOX,
    SEND_ARCHIVE,
    AbortedDeletion,
    AbsentSandbox,
    ArchivedDeletion,
    DiscardedSandbox,
    ProvedState,
    SandboxAbsentDiscardRequest,
)
from cloud_agent_shared.contract.manager_host import HeldSandbox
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
        SENT[PREPARE_ARCHIVE],
        "POST",
        f"{ONE}/admin-delete/prepare",
        f"{{{SENT_RECEIPT},"
        '"part_bytes":8,"part_sha256s":["YWJj","ZGVm"],"upload_ids":["upload-0"]}',
        body=f"{{{SENT_DELETION}}}",
        timeout_s=7200,
    ),
    "upload": Asked(
        SENT[SEND_ARCHIVE],
        "POST",
        f"{ONE}/admin-delete/upload",
        f'{{{SENT_RECEIPT},"parts":[{{"number":1,"etag":"\\"e1\\""}}]}}',
        body=f'{{{SENT_DELETION},{SENT_PACKED},"upload_id":"upload-1","parts":[{_json(PART)}]}}',
        timeout_s=1800,
    ),
    "commit": Asked(
        SENT[DELETE_ARCHIVED],
        "POST",
        f"{ONE}/admin-delete/commit",
        f'{{{SENT_RECEIPT},"deleted":true}}',
        body=f"{{{SENT_DELETION},{SENT_PACKED}}}",
    ),
    "abort": Asked(
        SENT[ABORT_DELETION],
        "POST",
        f"{ONE}/admin-delete/abort",
        '{"request_id":"delete-1","container_id":"container-shared",'
        '"archive_key":"archives/ü.tar","aborted":true,"upload_ids":["upload-0"]}',
        body=f"{{{SENT_DELETION}}}",
    ),
    "discard": Asked(
        SENT[DISCARD_SANDBOX],
        "POST",
        f"{ONE}/admin-delete/discard",
        f"{{{DISCARDED}}}",
        body=_json(DISCARD),
    ),
    "discard one whose archive was begun": Asked(
        SENT[DISCARD_SANDBOX],
        "POST",
        f"{ONE}/admin-delete/discard",
        f'{{{DISCARDED},"upload_ids":["upload-0"]}}',
        body=_json(DISCARD),
        arranged=_uploads,
    ),
    "discard one that has no container": Asked(
        SENT[DISCARD_ABSENT],
        "POST",
        f"{ONE}/admin-delete/discard-absent",
        _json({**ABSENT, "absent": True}),
        body=_json(ABSENT),
    ),
    "the state of one, before a deletion": Asked(
        SENT[READ_SANDBOX],
        "GET",
        ONE,
        f"{{{STATE}}}",
        timeout_s=10,
    ),
    "the state of one, asked by a page": Asked(
        asks(READ_SANDBOX, thread_id=CHAT, timeout=5),
        "GET",
        ONE,
        f"{{{STATE}}}",
        timeout_s=5,
    ),
    "the sandbox of one chat": Asked(
        lambda host: held_sandboxes(host, thread_id=CHAT, timeout=5),
        "GET",
        f"/sandboxes?thread_id={CHAT}",
        f'{{"sandboxes":[{LISTED}],"unreadable":[],"aside":[],"loops":{LOOPS}}}',
        timeout_s=5,
    ),
    "all sandboxes": Asked(
        held_sandboxes,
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
    if "sandboxes" in said:
        # What a move set aside counts as a sandbox that is stopped.
        rows = said["sandboxes"] + said["aside"]
        assert returned == [
            {name: row.get(name) for name in HeldSandbox.model_fields} for row in rows
        ]
    else:
        assert returned.model_dump(exclude_unset=True) == said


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


def _named(code: str) -> dict[str, str]:
    """The headers of a refusal whose sentence an owner may read."""
    return {"x-refusal": code, "x-sandbox-owner-readable": "1"}


def _failing(failure: Exception) -> Arranged:
    def arrange(manager: DeletionManager) -> None:
        manager.supervisor.failure = failure

    return arrange


REFUSED = (503, "The sandbox manager refused the inventory request.")
DECLINED = {
    "an archive that is too large": Declined(
        SENT[PREPARE_ARCHIVE],
        413,
        "too large to archive",
        _failing(ArchiveExportTooLarge("too large to archive")),
        named={"x-refusal": "too_large"},
    ),
    "a host without room for it": Declined(
        SENT[PREPARE_ARCHIVE],
        507,
        NO_SPACE,
        _failing(ArchiveNoSpace(1, free_bytes=1)),
        named={"x-refusal": "no_room"},
    ),
    "a disk that filled up meanwhile": Declined(
        SENT[PREPARE_ARCHIVE],
        507,
        "the disk was full before the archive was packed",
        _failing(OSError(28, "No space left on device")),
        named={"x-refusal": "no_room"},
    ),
    "one that is busy": Declined(
        SENT[PREPARE_ARCHIVE],
        409,
        "it is busy",
        _failing(SessionBusy("it is busy")),
        named=_named("busy"),
    ),
    "one that is not prepared": Declined(
        SENT[DELETE_ARCHIVED],
        409,
        "sandbox archive has not been uploaded",
        _failing(SessionLeaseLost("sandbox archive has not been uploaded")),
        named=_named("lease_lost"),
    ),
    "a container that is another": Declined(
        SENT[DISCARD_SANDBOX],
        422,
        "another container",
        _failing(ValueError("another container")),
        named={"x-refusal": "invalid"},
    ),
    "a container that is not removed": Declined(
        SENT[DISCARD_SANDBOX],
        503,
        "docker no",
        _failing(SandboxError("docker no")),
        named={"x-refusal": "unavailable"},
    ),
    "a request that breaks its type": Declined(
        asks(
            DISCARD_ABSENT,
            SandboxAbsentDiscardRequest.model_construct(**{**ABSENT, "generation": 0}),
            thread_id=CHAT,
        ),
        422,
        "",
        told=(422, "The live workspace request failed."),
    ),
    "the state of one that is lost": Declined(
        SENT[READ_SANDBOX],
        410,
        "it is lost",
        _failing(RetainedChatLost("it is lost")),
        named=_named("gone"),
    ),
    "the state of one that is unknown": Declined(
        asks(READ_SANDBOX, thread_id="athr_other"),
        503,
        "unknown member",
        named={"x-refusal": "unavailable"},
    ),
    "a list while one changes": Declined(
        held_sandboxes,
        409,
        "it is stopping",
        _failing(SessionInTransition("it is stopping")),
        told=REFUSED,
        named=_named("transition"),
    ),
    "a list that Docker does not give": Declined(
        held_sandboxes,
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
        await held_sandboxes(manager.wire.client)

    assert (refused.value.status_code, refused.value.message) == (
        503,
        "The server holds a sandbox container that Docker cannot read.",
    )
    assert manager.wire.last().status == 200


async def _read(state: dict[str, Any]) -> Any:
    """What the control plane reads of a host that says ``state`` of a sandbox."""
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, json=state))
    async with httpx.AsyncClient(transport=transport) as http:
        return await SandboxManagerClient("http://manager", "token", client=http).send(
            READ_SANDBOX, NoFields(), reading=ProvedState, thread_id=CHAT
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [None, False, True, "0"])
@pytest.mark.parametrize("counted", ["terminal_count", "operation_count"])
async def test_a_count_that_is_no_number_proves_nothing(counted, count):
    """A deletion takes a zero for the proof that nothing runs in the sandbox."""
    state = await _read({**json.loads(f"{{{STATE}}}"), counted: count})

    assert getattr(state, counted) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [None, 0, 1, "no", "false"])
@pytest.mark.parametrize("flagged", ["running", "busy", "group_busy", "snapshotting"])
async def test_a_flag_that_is_no_boolean_proves_nothing(flagged, flag):
    state = await _read({**json.loads(f"{{{STATE}}}"), flagged: flag})

    assert getattr(state, flagged) is None


@pytest.mark.parametrize("flag", [None, 1, "yes", "true"])
@pytest.mark.parametrize(
    ("receipt", "flagged"),
    [
        (ArchivedDeletion, "deleted"),
        (DiscardedSandbox, "deleted"),
        (AbortedDeletion, "aborted"),
        (AbsentSandbox, "absent"),
    ],
)
def test_a_receipt_whose_flag_is_no_boolean_confirms_nothing(receipt, flagged, flag):
    said = {**RECEIPT, **ABSENT}
    receipt.model_validate_json(json.dumps({**said, flagged: True}))
    with pytest.raises(ValidationError, match=flagged):
        receipt.model_validate_json(json.dumps({**said, flagged: flag}))


@pytest.mark.parametrize("running", [None, 0, "no"])
def test_a_container_is_stopped_only_if_its_host_says_so(running):
    """It is held all the same."""
    names = {"sandbox_id": "s", "origin_thread_id": "t", "generation": 1, "container_id": "c"}
    held = HeldSandbox.model_validate_json(json.dumps({**names, "running": running}))
    assert held.running is None


@pytest.mark.asyncio
async def test_a_host_that_does_not_say_which_deletion_holds_the_sandbox_is_understood():
    """It is not updated yet: the field is of 23 December 2026."""
    state = json.loads(f"{{{STATE}}}")
    del state["archive_request_id"]

    assert (await _read(state)).archive_request_id is None

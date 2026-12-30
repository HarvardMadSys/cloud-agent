"""What the control plane asks of a chat's session and its turn, and a supervisor that answers it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tests.support.manager_members import MemberSupervisor
from tests.support.sandbox_manager_stand_ins import session_descriptor

from cloud_agent_host.drivers import InputOutcome
from cloud_agent_host.supervisor.native_session_fork import NativeSessionForkResult
from cloud_agent_host.supervisor.workspace_copy import CopyReceipt
from cloud_agent_shared.shared_protocol import INPUT_TURN_ENDED

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_host.supervisor.workspace_copy import CopyRequest

#: The attempt whose turn runs.
RUNNING = "attempt:4"
_MEMBER: dict[str, Any] = {
    **{"thread_id": "athr_source", "native_session_id": "native-source", "context_status": "live"},
    **{"activation_generation": 4, "process_generation": 2, "residency_generation": 7},
    **{"resident_state": "live", "resident_slot_id": 0, "last_settled_job_id": "ajob_source"},
}
#: The members as the request has them.
MEMBERS: list[dict[str, Any]] = [
    _MEMBER,
    {**_MEMBER, "thread_id": "athr_child", "native_session_id": None, "resident_slot_id": 1},
]
#: The row of the group in the control plane, with fields that no host is told.
GROUP: dict[str, Any] = {
    **{"sandbox_id": "asbx_shared", "generation": 3, "origin_thread_id": "athr_source"},
    **{"runtime_id": "codex", "runtime_version": "0.145.0", "container_id": "container-shared"},
    **{"sandbox_image_digest": "sha256:image", "resident_slot_capacity": 8, "host": "host-one"},
    **{"memory_limit": "4g", "cpu_limit": "2", "disk_limit_mib": 16384, "state": "running"},
    **{"stop_timeout_seconds": 10, "start_seq": 27},
    "group_members": [{**member, "title": "Ü"} for member in MEMBERS],
}


def group_row(thread_id: str, **changed: Any) -> dict[str, Any]:
    """The row of a sandbox whose one chat is ``thread_id``, with all that a host is told of it."""
    chat = {"thread_id": thread_id, "origin_thread_id": thread_id}
    return {**GROUP, **chat, "group_members": [{**_MEMBER, "thread_id": thread_id}], **changed}


def fork_receipt(thread_id: str, sent: Mapping[str, Any], **changed: Any) -> dict[str, Any]:
    """The receipt of a host that did what was ``sent`` about the chat ``thread_id``."""
    asked = ("operation_id", "sandbox_id", "runtime_id", "runtime_version")
    chats = ("source_native_session_id", "target_thread_id")
    copy = sent.get("copy_to")
    return {
        **{name: sent[name] for name in (*asked, *chats)},
        "sandbox_generation": sent["generation"],
        "container_id": sent["expected_container_id"],
        "source_thread_id": thread_id,
        "target_native_session_id": "native-session-child",
        "target_resident_slot_id": sent["target_slot_id"],
        "source_process_generation": 2,
        "source_residency_generation": sent["source_launch"]["residency_generation"],
        "target_process_generation": 1,
        "target_residency_generation": sent["target_launch"]["residency_generation"],
        "resident_state": "live",
        "copy": copy
        and {
            "sandbox_id": copy["sandbox_id"],
            "container_id": "container-own",
            "container_name": "own",
            "files": "point" if copy["point"] else "now",
        },
        **changed,
    }


#: What a host answers once it knows the group.
REGISTERED = {"ok": True, "sandbox_id": "asbx_shared", "member_count": 2}
#: What a host is told of the group.
IDENTITY: dict[str, Any] = {
    **{"sandbox_id": "asbx_shared", "generation": 3, "origin_thread_id": "athr_source"},
    **{"runtime_id": "codex", "runtime_version": "0.145.0", "sandbox_image_digest": "sha256:image"},
    **{"expected_container_id": "container-shared", "resident_slot_capacity": 8},
    **{"memory_limit": "4g", "cpu_limit": "2", "disk_limit_mib": 16384, "stop_timeout_s": 10},
    **{"members": MEMBERS, "start_seq": 27},
}
SOURCE_LAUNCH: dict[str, Any] = {
    **{"runtime_id": "codex", "runtime_version": "0.145.0", "model": "gpt-5", "plugins": []},
    **{"reasoning_effort": None, "mcp_server_ids": [], "mcp_base_url": "", "mcp_credential": ""},
    **{"native_session_id": "native-source", "credential": "the-key"},
    **{"inference_base_url": "https://models.example/v1", "inference_protocol": "responses"},
    **{"inference_source": f"mconn_{'a' * 32}@1", "slot_id": 0, "residency_generation": 8},
}
TARGET_LAUNCH: dict[str, Any] = {
    **SOURCE_LAUNCH,
    **{"native_session_id": None, "slot_id": 1, "residency_generation": 1},
}
#: The plainest Fork, as it is sent.
SENT_FORK: dict[str, Any] = {
    **IDENTITY,
    **{"operation_id": "fork-1", "source_native_session_id": "native-source"},
    **{"source_native_turn_no": 2, "latest_native_turn_no": None, "interrupted_to": 0},
    **{"interrupted_after": 0, "prompt": None, "target_thread_id": "athr_child"},
    **{"target_slot_id": 1, "source_launch": SOURCE_LAUNCH, "target_launch": TARGET_LAUNCH},
}
#: What the running turn's agent asks.
QUESTIONS = [
    {
        "request_id": "request-one",
        "questions": [
            {
                **{"id": "approach", "header": "Approach", "question": "Choose an approach"},
                "multiple": False,
                "options": [{"label": "First", "description": "First option"}],
                "allow_custom": True,
            }
        ],
    }
]


def forked_child(**changed: Any) -> NativeSessionForkResult:
    """What a supervisor says of the child ``athr_child`` of ``athr_source``."""
    said: dict[str, Any] = {
        **{"operation_id": "fork-1", "sandbox_id": "asbx_shared", "sandbox_generation": 3},
        **{"container_id": "container-shared", "runtime_id": "codex", "runtime_version": "0.145.0"},
        **{"source_thread_id": "athr_source", "source_native_session_id": "native-source"},
        **{"target_thread_id": "athr_child", "target_native_session_id": "native-child"},
        **{"target_resident_slot_id": 1, "source_process_generation": 3},
        **{"source_residency_generation": 8, "target_process_generation": 1},
        **{"target_residency_generation": 1, "copy": None},
    }
    return NativeSessionForkResult(**{**said, **changed})


class SessionSupervisor(MemberSupervisor):
    """A supervisor whose member runs the turn of :data:`RUNNING`."""

    def register_manifest(self, spec: Any, members: Any, **asked: Any) -> list[Any]:
        """Each member it was given."""
        self._step("register_manifest", spec.thread_id, asked.get("expected_container_id"))
        return [session_descriptor(member.thread_id) for member in members]

    def stop_turn(self, thread_id: str, *, owner: str) -> bool:
        """Only the running attempt's turn is interrupted."""
        self._step("stop_turn", thread_id, owner)
        return owner == RUNNING

    def inject_input(self, thread_id: str, *, owner: str, **message: Any) -> InputOutcome:
        """Only the running attempt's turn takes a message."""
        self._step("inject_input", thread_id, owner, message)
        return InputOutcome(owner == RUNNING, None if owner == RUNNING else INPUT_TURN_ENDED)

    def pending_questions(self, thread_id: str, *, owner: str) -> list[dict[str, Any]]:
        """What the running attempt's agent asks."""
        self._step("pending_questions", thread_id, owner)
        return QUESTIONS

    def answer_question(self, thread_id: str, *, owner: str, **reply: Any) -> InputOutcome:
        """Only the running attempt's agent takes an answer."""
        self._step("answer_question", thread_id, owner, reply)
        return InputOutcome(owner == RUNNING, None if owner == RUNNING else INPUT_TURN_ENDED)

    def end_fork(self, operation_id: str, **chats: str) -> bool:
        """The Fork ``fork-busy`` is one that a request still works on."""
        self._step("end_fork", chats["source_thread_id"], operation_id, chats["target_thread_id"])
        return operation_id != "fork-busy"

    def fork_native(
        self, thread_id: str, *, copy: CopyRequest | None, **asked: Any
    ) -> NativeSessionForkResult:
        """The child's session, and its sandbox if it was to get one."""
        self._step("fork_native", thread_id, copy, asked)
        source, target = asked["source_launch"], asked["target_launch"]
        return forked_child(
            operation_id=asked["operation_id"],
            runtime_id=source.runtime_id,
            runtime_version=source.runtime_version,
            source_thread_id=thread_id,
            source_native_session_id=asked["source_native_session_id"],
            target_thread_id=asked["target_thread_id"],
            target_resident_slot_id=asked["target_slot_id"],
            source_residency_generation=source.residency_generation,
            target_residency_generation=target.residency_generation,
            copy=copy and CopyReceipt(copy.sandbox_id, "container-own", "chat-own", "point"),
        )

"""The host's half of importing the notes an agent's CLI keeps in its sandbox.

The protocol is :mod:`cloud_agent_shared.native_memories`. At a turn's settlement, under the
member's lease, the sandbox manager reads the notes as that member and the runner gives them
to the control plane, which turns each into a durable memory of the chat's repository.
"""

from __future__ import annotations

import base64
import binascii
from typing import TYPE_CHECKING

from pydantic import ValidationError

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR, MEMBER_UID_BASE
from cloud_agent_host.container.chat_sandbox_models import CLAUDE_SHARED_PROJECTS_DIR
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.guest_json import load_guest_json
from cloud_agent_host.launch.facets import launch_secrets
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_shared.native_memories import (
    NATIVE_MEMORY_INDEX,
    NATIVE_MEMORY_MAX_NOTE_BYTES,
    NATIVE_MEMORY_MAX_NOTES,
    NATIVE_MEMORY_MAX_TOTAL_BYTES,
    NATIVE_MEMORY_NAME_PATTERN,
    NativeMemoryNote,
    is_note_name,
    keeps_native_memory,
)
from cloud_agent_shared.secret_redaction import SecretRedactor, merged_secrets

if TYPE_CHECKING:
    from typing import Any

    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.control_plane_client import ControlPlane
    from cloud_agent_host.sandbox_manager_client import SandboxManagerClient

logger = get_logger("cloud_agent_host.runner")

#: How long the read may take; every settled Claude Code turn waits for it.
NATIVE_MEMORY_STEP_TIMEOUT_S = 5.0

#: Where each runtime's CLI keeps its notes. Claude Code names a project's directory after its
#: path, with ``-`` for every character that is not an ASCII letter or digit, and every
#: member's ``projects`` links to the group's shared root.
NATIVE_MEMORY_DIRS = {
    "claude-code": f"{CLAUDE_SHARED_PROJECTS_DIR}/{CHAT_WORKDIR.replace('/', '-')}/memory",
}

# Run as the member with ``python3 -I``. Every directory and note is opened without following
# a link, and a note without blocking (a FIFO is skipped). Prints {"notes": [{"name", "data"}]},
# ``data`` in base64; the newest are chosen, then sent oldest first.
_READ = r"""
import base64, json, os, re, stat, sys
root, index, pattern = sys.argv[1], sys.argv[2], re.compile(sys.argv[3])
max_notes, max_bytes, max_total = (int(value) for value in sys.argv[4:7])
flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC

def answer(notes):
    sys.stdout.write(json.dumps({"notes": notes}))
    sys.exit(0)

try:
    fd = os.open("/", flags | os.O_DIRECTORY)
    for part in root.strip("/").split("/"):
        child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
        os.close(fd)
        fd = child
    names = os.listdir(fd)
except OSError:
    answer([])
found = []
for name in names:
    if name == index or not pattern.fullmatch(name):
        continue
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except OSError:
        continue
    if stat.S_ISREG(info.st_mode) and 0 < info.st_size <= max_bytes:
        found.append((info.st_mtime_ns, name))
found.sort(reverse=True)
notes, total = [], 0
for _, name in found[:max_notes]:
    try:
        note = os.open(name, flags | os.O_NONBLOCK, dir_fd=fd)
    except OSError:
        continue
    data = b""
    try:
        if stat.S_ISREG(os.fstat(note).st_mode):
            while len(data) <= max_bytes:
                chunk = os.read(note, max_bytes + 1 - len(data))
                if not chunk:
                    break
                data += chunk
    except OSError:
        data = b""
    finally:
        os.close(note)
    if not data or len(data) > max_bytes or total + len(data) > max_total:
        continue
    total += len(data)
    notes.append({"name": name, "data": base64.b64encode(data).decode("ascii")})
notes.reverse()
answer(notes)
"""


def _notes(stdout: bytes) -> list[NativeMemoryNote]:
    """The notes the read printed, held to the protocol's bounds again.

    Anything running as the member can write to the step's pipes.
    """
    try:
        body = load_guest_json(stdout)
    except ValueError:
        raise SandboxError("the sandbox's notes could not be read") from None
    raw = body.get("notes") if isinstance(body, dict) else None
    if not isinstance(raw, list):
        raise SandboxError("the sandbox's notes could not be read")
    notes: list[NativeMemoryNote] = []
    total = 0
    for item in raw[:NATIVE_MEMORY_MAX_NOTES]:
        name = item.get("name") if isinstance(item, dict) else None
        data = item.get("data") if isinstance(item, dict) else None
        if not isinstance(name, str) or not is_note_name(name) or not isinstance(data, str):
            continue
        try:
            content = base64.b64decode(data, validate=True)
            text = content.decode("utf-8")
        except (binascii.Error, ValueError):
            continue
        if len(content) > NATIVE_MEMORY_MAX_NOTE_BYTES:
            continue
        if total + len(content) > NATIVE_MEMORY_MAX_TOTAL_BYTES:
            continue
        try:
            notes.append(NativeMemoryNote(name=name, content=text))
        except ValidationError:
            continue
        total += len(content)
    return notes


def read_native_memories(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    *,
    runtime_id: str,
    user_uid: int,
    user_gid: int,
) -> list[NativeMemoryNote]:
    """The notes ``runtime_id``'s CLI keeps in the sandbox, read as the member."""
    directory = NATIVE_MEMORY_DIRS.get(runtime_id)
    if directory is None:
        return []
    result = manager.exec_capture(
        spec,
        [
            "python3",
            "-I",
            "-c",
            _READ,
            directory,
            NATIVE_MEMORY_INDEX,
            NATIVE_MEMORY_NAME_PATTERN,
            str(NATIVE_MEMORY_MAX_NOTES),
            str(NATIVE_MEMORY_MAX_NOTE_BYTES),
            str(NATIVE_MEMORY_MAX_TOTAL_BYTES),
        ],
        workdir="/",
        timeout_s=NATIVE_MEMORY_STEP_TIMEOUT_S,
        user_uid=user_uid,
        user_gid=user_gid,
    )
    if result.returncode != 0:
        raise SandboxError("the sandbox's notes could not be read")
    return _notes(result.stdout)


def leased_member_notes(
    state: Any, manager: ChatSandboxManager, thread_id: str, token: str
) -> list[NativeMemoryNote]:
    """The notes of a leased member's CLI, read as the member between its turns.

    They are read outside the lock: the lease keeps every other turn off the member. The
    directory is the whole group's and the runner masks only its own claim's secrets, so a note
    holding any live member's launch secret is left out here.
    """
    with state.lock:
        group, member = state.leased_member(thread_id, token)
        if member.current_turn is not None:
            raise SessionBusy("cannot read a member's notes while its turn is running")
        transport = member.transport
        if transport is None:
            raise SandboxError("no process of this member is running")
        launch, spec = transport.launch, group.spec
        group_secrets = merged_secrets(
            *(
                launch_secrets(other.transport.launch)
                for other in group.members.values()
                if other.transport is not None
            )
        )
    notes = read_native_memories(
        manager,
        spec,
        runtime_id=launch.runtime_id,
        user_uid=MEMBER_UID_BASE + launch.slot_id,
        user_gid=manager.backend.gid,
    )
    if not group_secrets:
        return notes
    redactor = SecretRedactor(group_secrets)
    kept = [
        note
        for note in notes
        if redactor.text(note.content) == note.content and redactor.text(note.name) == note.name
    ]
    if len(kept) < len(notes):
        logger.info(
            "sandbox notes holding a member's secret were left out",
            extra={
                "event": "native_memories_withheld",
                "thread_id": thread_id,
                "withheld": len(notes) - len(kept),
            },
        )
    return kept


def give_native_memories(
    job: ClaimedJob, supervisor: SandboxManagerClient, control: ControlPlane, token: str
) -> None:
    """Give the control plane the notes the chat's CLI keeps, to import as memory.

    Anything but a lost lease leaves the notes where they are, for the next settled turn; only
    the error's type is logged.
    """
    if not job.native_memory_import or not keeps_native_memory(job.runtime) or not job.repo:
        return
    try:
        answer = supervisor.capture_native_memories(job.thread_id, token=token)
        notes = answer.get("notes")
        if not isinstance(notes, list) or not notes:
            return
        outcome = control.import_native_memories(runtime=job.runtime, notes=notes)
        logger.info(
            "sandbox notes given to the control plane",
            extra={
                "event": "native_memories_given",
                "job_id": job.job_id,
                "notes": len(notes),
                "imported": outcome.get("imported"),
            },
        )
    except LeaseLost:
        raise
    except Exception as exc:
        logger.warning(
            "sandbox notes were not given to the control plane",
            extra={
                "event": "native_memories_not_given",
                "job_id": job.job_id,
                "error_type": type(exc).__name__,
            },
        )

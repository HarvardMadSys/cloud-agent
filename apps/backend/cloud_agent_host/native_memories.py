"""Read the notes an agent's CLI keeps in its sandbox.

The protocol is :mod:`cloud_agent_shared.native_memories`. At a turn's settlement, under the
member's lease, the sandbox manager reads the notes as that member
(``supervisor/member_notes.py``) and the runner gives them to the control plane
(``turn/memory_import.py``), which turns each into a durable memory of the chat's repository.
"""

from __future__ import annotations

import base64
import binascii
from typing import TYPE_CHECKING

from pydantic import ValidationError

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.guest_json import load_guest_json
from cloud_agent_host.runtimes.registry import agent_clis
from cloud_agent_shared.native_memories import (
    NATIVE_MEMORY_INDEX,
    NATIVE_MEMORY_MAX_NOTE_BYTES,
    NATIVE_MEMORY_MAX_NOTES,
    NATIVE_MEMORY_MAX_TOTAL_BYTES,
    NATIVE_MEMORY_NAME_PATTERN,
    NativeMemoryNote,
    is_note_name,
)

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec

#: How long the read may take; every settled Claude Code turn waits for it.
NATIVE_MEMORY_STEP_TIMEOUT_S = 5.0

#: Where each runtime's CLI keeps its notes.
NATIVE_MEMORY_DIRS = {
    runtime_id: entry.notes_dir for runtime_id, entry in agent_clis().items() if entry.notes_dir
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

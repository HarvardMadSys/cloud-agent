"""The workspace history's program, as a sandbox runs it.

The host builds a zipapp of the modules it holds itself and installs it root-owned, so a container
kept from an older image runs exactly this host's code.
"""

from __future__ import annotations

import functools
import hashlib
import io
import json
import logging
import time
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import cloud_agent_host
import cloud_agent_host.workspace_history as workspace_history
from cloud_agent_host.bounded_output import OutputLimitExceeded
from cloud_agent_host.container.chat_sandbox_exec import install_once
from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_WORKDIR,
    MCP_RUNNER_UID_BASE,
    MEMBER_UID_BASE,
)
from cloud_agent_host.container.environment_process import ACTION_UIDS, ENVIRONMENT_UIDS
from cloud_agent_host.container.sandbox import KATA_RUNTIME, SandboxError
from cloud_agent_host.member_setup.trusted_files import install_trusted_file
from cloud_agent_host.workspace_history.guest_files import HistoryError, printable
from cloud_agent_shared.host_settings import MAX_RESIDENT_SLOTS

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec

logger = logging.getLogger("cloud_agent_host.workspace_history")

PROGRAM_DIRECTORY = "/usr/local/lib"
PROGRAM_NAME = "cloud-agent-workspace-history.pyz"
PROGRAM_PATH = f"{PROGRAM_DIRECTORY}/{PROGRAM_NAME}"
#: What the program names a restore point.
RESTORE_POINT = r"^[0-9a-f]{16}$"
#: In the home of the sandbox user, as which no agent runs, and in the container's own layer, so
#: that it moves with the chat.
STORE_PATH = "/home/agent/.workspace-history"

#: Names and metadata wait for the host under Kata, so several requests at once are faster.
_KATA_THREADS = 4
#: What a command may take beyond the time it is given: to start, and to save its database.
_EXTRA_S = 15.0
#: The same for a restore, whose time ends when it begins to replace files. Then it goes on to the
#: end, however large they are, and nothing else may use the workspace before that.
_REPLACING_S = 900.0
#: The same for the owner of folders that opens them.
_OPEN_S = 60.0
#: How long before the host gives up on a command its program ends itself.
_LAST_S = 5.0

#: Whom the host runs programs as that may write to the workspace; never root. A copied workspace
#: may have folders of a member whose slot the copy lacks.
_WORKSPACE_UIDS = frozenset(
    (
        *range(MEMBER_UID_BASE, MEMBER_UID_BASE + MAX_RESIDENT_SLOTS),
        *range(MCP_RUNNER_UID_BASE, MCP_RUNNER_UID_BASE + MAX_RESIDENT_SLOTS),
        *ENVIRONMENT_UIDS,
        *ACTION_UIDS,
    )
)

_MAIN = (
    b"import os, sys\n"
    b"from cloud_agent_host.workspace_history.program import main\n"
    b"os._exit(main(sys.argv[1:]))\n"
)
_EPOCH = (1980, 1, 1, 0, 0, 0)


def _entry(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=_EPOCH)
    info.external_attr = 0o444 << 16
    return info


@functools.cache
def program_archive() -> bytes:
    """The zipapp: the package, which needs nothing but Python itself."""
    package = Path(workspace_history.__file__).resolve().parent
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(_entry("__main__.py"), _MAIN)
        archive.writestr(
            _entry("cloud_agent_host/__init__.py"), Path(cloud_agent_host.__file__).read_bytes()
        )
        for path in sorted(package.glob("*.py")):
            name = f"cloud_agent_host/workspace_history/{path.name}"
            archive.writestr(_entry(name), path.read_bytes())
    return buffer.getvalue()


@functools.cache
def _program_key() -> str:
    return f"{PROGRAM_PATH}@{hashlib.sha256(program_archive()).hexdigest()}"


def run_history(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    command: str,
    *,
    seconds: float,
    expected_container_id: str,
    within: float | None = None,
    **request: Any,
) -> dict[str, Any]:
    """Run one command of the program and return its answer.

    A restore that is refused over folders which only their owners can change has these open them,
    and is tried again: the caller holds every other writer still meanwhile.

    A restore that replaces files already may take much longer than ``seconds``, as stopping would
    leave a mix. ``within`` ends it all the same, for a workspace that is then thrown away.

    Raises :class:`HistoryError` with the program's own code, or ``failed`` when it gave no answer.
    A :class:`SandboxError` means that it never ran.
    """
    install_once(
        manager.commands,
        spec,
        _program_key(),
        lambda: install_trusted_file(
            manager.commands,
            spec,
            directory=PROGRAM_DIRECTORY,
            name=PROGRAM_NAME,
            content=program_archive(),
            mode=0o444,
            what="workspace history program",
        ),
    )
    request |= {
        "command": command,
        "store": STORE_PATH,
        "container_id": expected_container_id,
    }
    timeout_s = seconds + (_REPLACING_S if command == "restore" else _EXTRA_S)
    ask = functools.partial(
        _ask,
        manager,
        spec,
        seconds=seconds,
        ends_at=None if within is None else time.monotonic() + within,
        expected_container_id=expected_container_id,
    )
    opened: set[str] = set()
    while True:
        try:
            return ask(request, timeout_s=timeout_s)
        except HistoryError as refused:
            if refused.code != "not_writable":
                raise
            _open_folders(ask, manager.backend.gid, refused, opened)


def _open_folders(
    ask: Callable[..., dict[str, Any]], gid: int, refused: HistoryError, opened: set[str]
) -> None:
    """Have the owners of the folders that ``refused`` a restore open them to the group.

    Raises ``refused`` where that cannot help: a folder is of root or of nobody the host runs
    programs as, which leaves the others as they are, or was ``opened`` before. Raises ``not_opened``
    where an owner's step failed, which another try may not.
    """
    for owner, folders in refused.closed.items():
        if owner not in _WORKSPACE_UIDS:
            refused.path = printable(folders[0])
            raise refused
    left = {folder for folders in refused.closed.values() for folder in folders}
    if not left - opened:
        raise refused
    opened |= left
    for owner, folders in sorted(refused.closed.items()):
        try:
            ask(
                {"command": "open"},
                timeout_s=_OPEN_S,
                user_uid=owner,
                user_gid=gid,
                # Too many for an argument.
                input_bytes=json.dumps(folders).encode(),
            )
        except HistoryError as exc:
            raise HistoryError(
                "not_opened", "an owner could not open its folders", path=refused.path
            ) from exc


def _ask(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    request: dict[str, Any],
    *,
    seconds: float,
    ends_at: float | None,
    timeout_s: float,
    expected_container_id: str,
    **run_as: Any,
) -> dict[str, Any]:
    """Run the installed program once, as the sandbox user unless ``run_as`` says otherwise.

    It ends by ``ends_at``, whatever ``timeout_s`` allows.
    """
    if ends_at is not None:
        timeout_s = min(timeout_s, max(1.0, ends_at - time.monotonic()))
    request = {
        **request,
        # The end of a timed-out exec leaves its process running in the container.
        "ends_after": max(1, int(timeout_s - _LAST_S)),
        "workspace": CHAT_WORKDIR,
        "threads": _KATA_THREADS if manager.backend.runtime == KATA_RUNTIME else 1,
        "limits": {"seconds": seconds},
    }
    try:
        done = manager.exec_capture(
            spec,
            ["python3", "-I", PROGRAM_PATH, json.dumps(request)],
            workdir="/",
            timeout_s=timeout_s,
            expected_container_id=expected_container_id,
            **run_as,
        )
        answer = json.loads(done.stdout)
    except (SandboxError, OutputLimitExceeded, ValueError) as exc:
        raise HistoryError("failed", "the workspace history gave no answer") from exc
    if not isinstance(answer, dict):
        raise HistoryError("failed", "the workspace history gave no answer")
    if done.returncode or "error" in answer:
        raise HistoryError(
            str(answer.get("error", "failed")),
            str(answer.get("message", "")),
            path=answer.get("path"),
            before=answer.get("before"),
            closed={int(owner): folders for owner, folders in answer.get("closed", {}).items()},
        )
    return answer


def history_answer(command: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """The answer of a command an owner asked for, or its ``error`` and the ``path`` it names.

    The program's message stays here: it is written for this host's log.
    """
    try:
        return command()
    except HistoryError as exc:
        logger.warning("workspace_history_refused: %s: %s", exc.code, exc)
        return {"error": exc.code, "path": exc.path, "before": exc.before}

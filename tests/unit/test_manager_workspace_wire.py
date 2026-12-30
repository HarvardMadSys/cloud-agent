"""What the control plane and a host's Sandbox Manager send each other about a chat's workspace.

Recorded byte for byte from the code before these routes named their refusals. The two are updated
one after the other: a change here is one that a host of the release before, or a control plane of
it, has to do without.
"""

from __future__ import annotations

import io
import json
import re
import tarfile
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic import BaseModel
from tests.support.process_state import forget_profiling
from tests.support.workspace_manager import BASE, CHAT, SHELL, WorkspaceManager, asks, signs_in_as

from cloud_agent.application.workspace.chat_workspace import workspace_missing
from cloud_agent.sandbox_manager.sandbox_commands import (
    open_terminal,
    prepare_environment,
    terminal_output,
)
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent_host.container.chat_sandbox_models import SandboxNotRunning
from cloud_agent_host.manager_api import terminal_manager, workspaces
from cloud_agent_host.workspace import retained_workspace
from cloud_agent_host.workspace_history.guest_files import HistoryError
from cloud_agent_shared.contract.manager_environment import (
    APPLY_SSH_ACCESS,
    READ_PREPARATION,
    EnvironmentStatusRequest,
    SshAccessRequest,
)
from cloud_agent_shared.contract.manager_files import (
    COMPARE_FILES,
    DOWNLOAD_WORKSPACE,
    LIST_IMAGES,
    OPEN_IMAGE,
    OPEN_PATH,
    READ_BASE_FILE,
    READ_BYTES,
    READ_GIT,
    RESTORE_FILES,
    SAVE_FILE,
    ArtifactImagesRequest,
    FileWriteRequest,
    GitFileRequest,
    GitRequest,
    RestoreRequest,
    WorkspaceFileRequest,
    WorkspacePathRequest,
)
from cloud_agent_shared.contract.manager_terminals import (
    CLOSE_TERMINAL,
    FOLLOW_TERMINAL,
    LIST_TERMINALS,
    RESIZE_TERMINAL,
    RESUME_TERMINALS,
    SUSPEND_TERMINALS,
    TYPE_INTO_TERMINAL,
    TerminalCoordinationRequest,
    TerminalFollowRequest,
    TerminalInputRequest,
    TerminalResizeRequest,
)
from cloud_agent_shared.environment import BoundEnvironment, EnvironmentAction, EnvironmentVariable
from cloud_agent_shared.operation_profiling import (
    ENV_PROFILING_MODE,
    MODE_ENVIRONMENT,
    PROFILING_CONTEXT_HEADER,
)
from cloud_agent_shared.profiling.schema import ENV_PROFILING_RUN
from cloud_agent_shared.sandbox_restore import START_FENCE_HEADER
from cloud_agent_shared.ssh_access import SshAccess

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterator

    from tests.support.control_plane_wire import Exchange

    type Send = Callable[[SandboxManagerClient], Awaitable[Any]]
    type Arranged = Callable[[WorkspaceManager], Awaitable[None]]

#: A digest of the workspace's state, which holds the times of its files.
REVISION = "a-digest"
#: The commit that :meth:`WorkspaceManager.add_repository` makes.
FIRST_COMMIT = "c0a8baffff50da00cfc7e1ff4d37481adb343891"
POINT = "0123456789abcdef"
ENVIRONMENT = BoundEnvironment(
    binding_id="bind",
    variables=[EnvironmentVariable(name="TOKEN", value="s3cret", secret=True, phase="both")],
    actions=[
        EnvironmentAction(id="tests", name="Tests", command="make test", cwd="api"),
        EnvironmentAction(id="leaves", name="Leaves", command="ls", cwd="out"),
    ],
)
RUN = "01234567-89ab-4cde-8f01-23456789abcd"
TURN = TerminalCoordinationRequest(job_id="ajob_1")
MOUNTS = (
    f'[{{"repo":"org/api","mount_path":"api","base_sha":"{FIRST_COMMIT}"}},'
    '{"repo":"org/web","mount_path":"web","base_sha":null,"closed":"no_access"}]'
)
SENT_MOUNTS = (
    "%5B%7B%22repo%22%3A%22org%2Fapi%22%2C%22mount_path%22%3A%22api%22%2C"
    f"%22base_sha%22%3A%22{FIRST_COMMIT}%22%7D%2C%7B%22repo%22%3A%22org%2Fweb%22%2C"
    "%22mount_path%22%3A%22web%22%2C%22base_sha%22%3Anull%2C%22closed%22%3A%22no_access%22%7D%5D"
)
MEASURED = {
    "run_id": "run-1",
    "interaction_id": "msm_interaction",
    "measurement_id": "msm_1",
    "operations": ["files.list", "files.open", "terminal.open"],
    "call_id": "c1",
    "expires_at": 2**31,
}
ATTACHED = {
    "profiling_call_id": "c1",
    "profiling_recorded": True,
    "stages": [{"name": "stream_attach", "duration_us": 1, "outcome": "ok"}],
}
SENT_MEASURED = {PROFILING_CONTEXT_HEADER.lower(): json.dumps(MEASURED, separators=(",", ":"))}


@dataclass(frozen=True)
class Asked:
    """One request of the client, and what each side sends for it."""

    send: Send
    method: str
    path: str
    answer: str
    body: str = ""
    timeout_s: float | None = 30
    #: Whether it names the start fence that its caller took.
    fenced: bool = True
    #: The headers of both besides the usual ones.
    sent_with: dict[str, str] = field(default_factory=dict)
    answered_as: dict[str, str] = field(
        default_factory=lambda: {"content-type": "application/json"}
    )
    #: What the sandbox is given first.
    arranged: Arranged | None = None
    #: What the client asks before it.
    asked_first: tuple[str, ...] = ()
    #: The part of the answer that its caller reads, if it does not read all of it.
    reads: tuple[str, ...] = ()
    #: The most of an answer that the client reads.
    most_mib: int = 16


def _shell(**changed: Any) -> str:
    state = {
        "id": SHELL,
        "shell": "sh",
        "state": "running",
        "cwd": "/workspace",
        "rows": 30,
        "cols": 100,
        "last_seq": 0,
    }
    return json.dumps({**state, **changed}, separators=(",", ":"))


async def _open_shell(manager: WorkspaceManager) -> None:
    opened = await open_terminal(manager.wire.client, CHAT, rows=30, cols=100)
    assert opened["id"] == SHELL


async def _action_folder(manager: WorkspaceManager) -> None:
    manager.monkeypatch.setattr(
        terminal_manager._TerminalManager,
        "_action_workdir",
        staticmethod(lambda _backend, action: f"/workspace/{action.cwd}"),
    )


async def _ended_action(manager: WorkspaceManager) -> None:
    """One whose terminal is gone, so that only the host's record of it is left."""
    await _action_folder(manager)
    client = manager.wire.client
    await open_terminal(
        client, CHAT, rows=30, cols=100, environment=ENVIRONMENT, action_id="tests", run_id=RUN
    )
    await manager.shell_ends(f"term_{RUN}")
    await asks(CLOSE_TERMINAL, terminal_id=f"term_{RUN}")(client)


async def _lost_action(manager: WorkspaceManager) -> None:
    """One that was about to begin when the host's Sandbox Manager ended."""
    receipts = manager.context.terminals._action_receipts
    assert receipts.reserve(CHAT, f"term_{RUN}", "bind", "tests") is None


async def _measured_shell(manager: WorkspaceManager) -> None:
    await _ended_shell(manager)
    await _a_measurement(manager)


async def _a_repository_in_a_folder(manager: WorkspaceManager) -> None:
    assert manager.add_repository("org/api", "api") == FIRST_COMMIT


async def _links(manager: WorkspaceManager) -> None:
    (manager.folder / "link").symlink_to("api")


async def _short_previews(manager: WorkspaceManager) -> None:
    settings = manager.context.settings
    settings.workspace = replace(settings.workspace, file_preview_bytes=3)


async def _short_downloads(manager: WorkspaceManager) -> None:
    await _a_repository_in_a_folder(manager)
    manager.monkeypatch.setattr(workspaces, "IMAGE_MAX_BYTES", 3)


async def _a_measurement(manager: WorkspaceManager) -> None:
    run = {**MEASURED, "expires_at": "2099-01-01T00:00:00+00:00", "max_operations": 10}
    manager.monkeypatch.setenv(ENV_PROFILING_MODE, MODE_ENVIRONMENT)
    manager.monkeypatch.setenv(ENV_PROFILING_RUN, json.dumps(run))
    forget_profiling()


async def _ends_after_a_save(manager: WorkspaceManager) -> None:
    def ended(*_args: Any, **_options: Any) -> None:
        raise SandboxNotRunning("gone")

    manager.monkeypatch.setattr(retained_workspace, "read_retained_file", ended)


def _history_refuses(code: str, **named: Any) -> Arranged:
    """The history of the workspace's files refuses, for the reason ``code``."""

    async def arrange(manager: WorkspaceManager) -> None:
        def refuse(*_args: Any, **_options: Any) -> None:
            raise HistoryError(code, "for the host's log", **named)

        manager.supervisor.history = SimpleNamespace(
            compare_with_point=refuse, restore_point=refuse
        )

    return arrange


async def _ended_shell(manager: WorkspaceManager) -> None:
    await _open_shell(manager)
    await manager.shell_ends()


W = f"/workspaces/{CHAT}"
CHANGES = '"branch":"main","changes":[{"code":" M","path":"README.md"}],"change_count":1'
GIT_VIEW = (
    f'{CHANGES},"patch":"diff --git a/README.md b/README.md\\nindex 5626abf..6e62721 100644\\n'
    '--- a/README.md\\n+++ b/README.md\\n@@ -1 +1,2 @@\\n one\\n+two “2”\\n","left_out":[],'
    f'"commits":[{{"sha":"{BASE}","short_sha":"{BASE[:7]}","subject":"First","author":"Alice",'
    '"authored_at":"2026-01-02T03:04:05+00:00"}]}'
)
#: The same of a project's two repositories, one of which is closed.
API, WEB = '"repo":"org/api","mount_path":"api"', '"repo":"org/web","mount_path":"web"'
API_CHANGE = f'{{"code":" M","path":"api/README.md",{API}}}'
WEB_CHANGE = f'{{"code":" M","path":"web/",{WEB}}}'
WEB_LEFT_OUT = f'{{"reason":"no_access","path":"web/",{WEB}}}'
API_PATCH = (
    '"diff --git a/api/README.md b/api/README.md\\nindex 5626abf..f719efd 100644\\n'
    '--- a/api/README.md\\n+++ b/api/README.md\\n@@ -1 +1 @@\\n-one\\n+two\\n"'
)
API_COMMIT = (
    f'{{"sha":"{FIRST_COMMIT}","short_sha":"{FIRST_COMMIT[:7]}","subject":"First","author":"Alice",'
    f'"authored_at":"2026-01-02T03:04:05+00:00",{API}}}'
)
BOTH_VIEWS = (
    f'{{"available":true,"revision":"{REVISION}","branch":"main",'
    f'"changes":[{API_CHANGE},{WEB_CHANGE}],"change_count":2'
)
API_VIEW = (
    f'{{{API},"base_sha":"{FIRST_COMMIT}","revision":"{REVISION}","branch":"main",'
    f'"changes":[{API_CHANGE}],"change_count":1'
)
WEB_VIEW = (
    f'{{{WEB},"base_sha":null,"revision":"{REVISION}","branch":"",'
    f'"changes":[{WEB_CHANGE}],"change_count":1'
)
NO_FILES = '{"count":0,"paths":[]}'
ONE_FILE = '{"count":1,"paths":["Über.txt"]}'
PREPARED = (
    '{"binding_id":"bind","container_id":"container-1","boot_id":"2026-01-02T03:04:05Z","steps":['
    '{"phase":"setup","state":"succeeded","output":"","duration_seconds":0,"ran":false,'
    '"detail":"Installed from a snapshot","snapshot_id":"s"},'
    '{"phase":"start","state":"succeeded","output":"ü\\n","duration_seconds":1.5,"exit_code":0,'
    '"ran":true,"detail":"ran in 1.5s"}]'
)
EACH_RUN = '"finished_restore":null,"interrupted_restore":null,"restarted":false'

_ENDED = ("state", "output", "exit_code")
_STARTED = ("id", *_ENDED)

#: Every request about a workspace, to a Sandbox Manager that does each.
ASKED = {
    "list a folder": Asked(
        asks(OPEN_PATH, WorkspacePathRequest(path="")),
        "GET",
        f"{W}/files?path=",
        '{"path":"","kind":"directory","entries":['
        '{"name":".cloud-agent-artifacts","path":".cloud-agent-artifacts","kind":"directory",'
        '"size":null,"binary":false,"truncated":false,"status":null,"omitted_reason":null},'
        '{"name":"api","path":"api","kind":"directory",'
        '"size":null,"binary":false,"truncated":false,"status":null,"omitted_reason":null},'
        '{"name":"README.md","path":"README.md","kind":"file",'
        '"size":16,"binary":false,"truncated":false,"status":null,"omitted_reason":null}'
        '],"truncated":false,"writable":true,"source":"workspace"}',
        most_mib=32,
    ),
    "open a file": Asked(
        asks(
            OPEN_PATH,
            WorkspacePathRequest(
                path="README.md", editing=True, closed='["web=org/web","+api=org/api"]'
            ),
            profiling={"unknown": "ü"},
        ),
        "GET",
        f"{W}/files?path=README.md&editing=true"
        "&closed=%5B%22web%3Dorg%2Fweb%22%2C%22%2Bapi%3Dorg%2Fapi%22%5D",
        '{"path":"README.md","kind":"file","content":"one\\ntwo “2”\\n","content_base64":null,'
        '"media_type":null,"size":16,"binary":false,"truncated":false,"writable":true,'
        '"source":"workspace","omitted_reason":null}',
        sent_with={PROFILING_CONTEXT_HEADER.lower(): '{"unknown":"\\u00fc"}'},
        most_mib=32,
    ),
    "a file that is too large to show": Asked(
        asks(OPEN_PATH, WorkspacePathRequest(path="README.md")),
        "GET",
        f"{W}/files?path=README.md",
        '{"path":"README.md","kind":"file","content":null,"size":16,"binary":false,'
        '"truncated":true,"writable":false,"source":"workspace","omitted_reason":"too_large"}',
        arranged=_short_previews,
        most_mib=32,
    ),
    "a link": Asked(
        asks(OPEN_PATH, WorkspacePathRequest(path="link")),
        "GET",
        f"{W}/files?path=link",
        '{"path":"link","kind":"symlink","size":3,"writable":false,"source":"workspace",'
        '"omitted_reason":"symlink"}',
        arranged=_links,
        most_mib=32,
    ),
    "a listing that is measured": Asked(
        asks(OPEN_PATH, WorkspacePathRequest(path="api"), profiling=MEASURED),
        "GET",
        f"{W}/files?path=api",
        '{"path":"api","kind":"directory","entries":[],"truncated":false,"writable":true,'
        '"source":"workspace","profiling_call_id":"c1","profiling_recorded":true,'
        '"profiling_operation":"files.list","stages":['
        '{"name":"admission","duration_us":1,"outcome":"ok","operation":"files.list"},'
        '{"name":"exec","duration_us":1,"outcome":"ok","operation":"files.list"}]}',
        sent_with=SENT_MEASURED,
        arranged=_a_measurement,
        most_mib=32,
    ),
    "a picture": Asked(
        asks(OPEN_IMAGE, WorkspaceFileRequest(path=".cloud-agent-artifacts/plot.png")),
        "GET",
        f"{W}/files/image?path=.cloud-agent-artifacts%2Fplot.png",
        '{"path":".cloud-agent-artifacts/plot.png","kind":"file","content":null,'
        '"content_base64":"iVBORw0KGgoAaW1hZ2U=","media_type":"image/png","size":14,"binary":true,'
        '"truncated":false,"writable":false,"source":"workspace","omitted_reason":"binary"}',
        most_mib=32,
    ),
    "a picture that is none": Asked(
        asks(OPEN_IMAGE, WorkspaceFileRequest(path="README.md")),
        "GET",
        f"{W}/files/image?path=README.md",
        '{"path":"README.md","kind":"file","content":null,"size":16,"binary":false,'
        '"truncated":false,"writable":false,"source":"workspace","omitted_reason":"not_an_image"}',
        most_mib=32,
    ),
    "a file's bytes": Asked(
        asks(READ_BYTES, WorkspaceFileRequest(path="README.md", closed='["web=org/web"]')),
        "GET",
        f"{W}/files/bytes?path=README.md&closed=%5B%22web%3Dorg%2Fweb%22%5D",
        '{"path":"README.md","kind":"file","content_base64":"b25lCnR3byDigJwy4oCdCg==","size":16,'
        '"source":"workspace"}',
        most_mib=32,
    ),
    "the screenshots": Asked(
        asks(LIST_IMAGES, ArtifactImagesRequest(since=1_766_999_999)),
        "GET",
        f"{W}/artifacts/images?since=1766999999.0",
        '{"images":[{"path":".cloud-agent-artifacts/plot.png","size":14,'
        '"modified_at":1767000000.0}],"truncated":false}',
    ),
    "save a file": Asked(
        asks(
            SAVE_FILE,
            FileWriteRequest(content="ä\n"),
            in_query=WorkspaceFileRequest(path="new “a”.txt", closed='["web=org/web"]'),
        ),
        "PUT",
        f"{W}/files?path=new+%E2%80%9Ca%E2%80%9D.txt&closed=%5B%22web%3Dorg%2Fweb%22%5D",
        '{"path":"new “a”.txt","kind":"file","content":"ä\\n","content_base64":null,'
        '"media_type":null,"size":3,"binary":false,"truncated":false,"writable":true,'
        '"source":"workspace","omitted_reason":null}',
        body='{"content":"ä\\n"}',
        most_mib=32,
    ),
    "a save after which the sandbox ends": Asked(
        asks(
            SAVE_FILE,
            FileWriteRequest(content="ä"),
            in_query=WorkspaceFileRequest(path="new.txt"),
        ),
        "PUT",
        f"{W}/files?path=new.txt",
        '{"path":"new.txt","kind":"file","content":"ä","size":2,"truncated":false,'
        '"writable":true,"source":"workspace","omitted_reason":null}',
        body='{"content":"ä"}',
        arranged=_ends_after_a_save,
        most_mib=32,
    ),
    "compare with a point": Asked(
        asks(COMPARE_FILES, point=POINT),
        "GET",
        f"{W}/history/{POINT}",
        f'{{"returns":{NO_FILES},"changes":{ONE_FILE},"goes":{NO_FILES},"left_alone":{NO_FILES},'
        f"{EACH_RUN}}}",
        timeout_s=110.0,
    ),
    "compare with a point that is not saved": Asked(
        asks(COMPARE_FILES, point=POINT),
        "GET",
        f"{W}/history/{POINT}",
        '{"error":"unknown_point","path":null,"before":null}',
        timeout_s=110.0,
        arranged=_history_refuses("unknown_point"),
    ),
    "restore a point": Asked(
        asks(RESTORE_FILES, RestoreRequest(request_id="restore-1", asked_at=5), point=POINT),
        "POST",
        f"{W}/history/{POINT}/restore",
        '{"before":"ffffffffffffffff","now":"eeeeeeeeeeeeeeee","repeated":false,'
        f'"unequal":["Über.txt"],"unkept":[],"returns":{NO_FILES},"changes":{ONE_FILE},'
        f'"goes":{NO_FILES},"left_alone":{{"count":1,"paths":["link"]}},'
        f'"ended_restores":[{{"id":"restore-0","before":null,"returns":{NO_FILES},'
        f'"changes":{ONE_FILE},"goes":{NO_FILES},"left_alone":{NO_FILES},"unequal":[]}}],'
        f'"heard":{{"since":1,"until":5}},{EACH_RUN}}}',
        body='{"request_id":"restore-1","asked_at":5}',
        timeout_s=1200.0,
    ),
    "a restore that stops half way": Asked(
        asks(RESTORE_FILES, RestoreRequest(request_id="restore-1", asked_at=5), point=POINT),
        "POST",
        f"{W}/history/{POINT}/restore",
        '{"error":"unfinished_restore","path":"Über.txt","before":"ffffffffffffffff"}',
        body='{"request_id":"restore-1","asked_at":5}',
        timeout_s=1200.0,
        arranged=_history_refuses("unfinished_restore", path="Über.txt", before="f" * 16),
    ),
    "Git's view": Asked(
        asks(READ_GIT, GitRequest(base_sha=BASE)),
        "GET",
        f"{W}/git?base_sha={BASE}",
        f'{{"available":true,"revision":"{REVISION}",{GIT_VIEW}',
        timeout_s=130.0,
        most_mib=32,
    ),
    "Git's view without a commit": Asked(
        asks(READ_GIT, GitRequest()),
        "GET",
        f"{W}/git",
        f'{{"available":true,"revision":"{REVISION}",{GIT_VIEW}',
        timeout_s=130.0,
        most_mib=32,
    ),
    "Git's view of two repositories": Asked(
        asks(READ_GIT, GitRequest(mounts=MOUNTS)),
        "GET",
        f"{W}/git?mounts={SENT_MOUNTS}",
        f'{BOTH_VIEWS},"patch":{API_PATCH},"left_out":[{WEB_LEFT_OUT}],"commits":[{API_COMMIT}],'
        f'"repositories":[{API_VIEW},"patch":{API_PATCH},"left_out":[],"commits":[{API_COMMIT}]}},'
        f'{WEB_VIEW},"patch":"","left_out":[{WEB_LEFT_OUT}],"commits":[]}}]}}',
        timeout_s=130.0,
        arranged=_a_repository_in_a_folder,
        most_mib=32,
    ),
    "Git's summary of two repositories": Asked(
        asks(READ_GIT, GitRequest(metadata=True, mounts=MOUNTS)),
        "GET",
        f"{W}/git?metadata=true&mounts={SENT_MOUNTS}",
        f'{BOTH_VIEWS},"repositories":[{API_VIEW}}},{WEB_VIEW}}}]}}',
        timeout_s=130.0,
        arranged=_a_repository_in_a_folder,
        most_mib=32,
    ),
    "Git's summary": Asked(
        asks(READ_GIT, GitRequest(metadata=True, base_sha=BASE, changes_limit=5)),
        "GET",
        f"{W}/git?metadata=true&base_sha={BASE}&changes_limit=5",
        f'{{"available":true,"revision":"{REVISION}",{CHANGES},'
        '"changes_omitted":false,"too_large":false}',
        timeout_s=130.0,
        most_mib=32,
    ),
    "a file as it was": Asked(
        asks(READ_BASE_FILE, GitFileRequest(path="README.md", base_sha=BASE)),
        "GET",
        f"{W}/git/file?path=README.md&base_sha={BASE}",
        '{"path":"README.md","kind":"file","size":4,"content_base64":"b25lCg=="}',
        timeout_s=130.0,
        most_mib=32,
    ),
    "a file as it was that is too large": Asked(
        asks(READ_BASE_FILE, GitFileRequest(path="api/README.md", mounts=MOUNTS)),
        "GET",
        f"{W}/git/file?path=api%2FREADME.md&mounts={SENT_MOUNTS}",
        '{"path":"api/README.md","kind":"file","size":4,"omitted_reason":"too_large"}',
        timeout_s=130.0,
        arranged=_short_downloads,
        most_mib=32,
    ),
    "prepare the environment": Asked(
        lambda host: prepare_environment(host, CHAT, ENVIRONMENT),
        "POST",
        f"{W}/environment/prepare",
        f"{PREPARED}}}",
        body=f'{{"environment":{ENVIRONMENT.model_dump_json()}}}',
        timeout_s=1050.0,
        asked_first=("/health",),
    ),
    "how the environment is": Asked(
        asks(READ_PREPARATION, EnvironmentStatusRequest(binding_id="bind")),
        "GET",
        f"{W}/environment/status?binding_id=bind",
        f'{PREPARED},"update_pending":false,"setup_done":true,"update_done":true,'
        '"start_done":true,"ready":true}',
        timeout_s=5,
        fenced=False,
    ),
    "SSH access": Asked(
        asks(APPLY_SSH_ACCESS, SshAccessRequest(access=SshAccess(revision=3))),
        "PUT",
        f"{W}/ssh-access",
        '{"newest":false,"running":false}',
        body='{"access":{"revision":3,"members":[]}}',
        timeout_s=120,
        fenced=False,
    ),
    "open a terminal": Asked(
        lambda host: open_terminal(host, CHAT, rows=30, cols=100, profiling={"unknown": 1}),
        "POST",
        f"{W}/terminals",
        _shell(),
        body='{"rows":30,"cols":100}',
        sent_with={PROFILING_CONTEXT_HEADER.lower(): '{"unknown":1}'},
    ),
    "open a terminal, measured": Asked(
        lambda host: open_terminal(host, CHAT, rows=30, cols=100, profiling=MEASURED),
        "POST",
        f"{W}/terminals",
        _shell(
            profiling_call_id="c1",
            profiling_recorded=True,
            stages=[
                {"name": "admission", "duration_us": 1, "outcome": "ok"},
                {"name": "pty_spawn", "duration_us": 1, "outcome": "ok"},
            ],
        ),
        body='{"rows":30,"cols":100}',
        sent_with=SENT_MEASURED,
        arranged=_a_measurement,
    ),
    "run an action": Asked(
        lambda host: open_terminal(
            host, CHAT, rows=30, cols=100, environment=ENVIRONMENT, action_id="tests", run_id=RUN
        ),
        "POST",
        f"{W}/terminals",
        _shell(id=f"term_{RUN}"),
        body=(
            f'{{"rows":30,"cols":100,"environment":{ENVIRONMENT.model_dump_json()},'
            f'"action_id":"tests","run_id":"{RUN}"}}'
        ),
        timeout_s=1050.0,
        arranged=_action_folder,
        asked_first=("/health",),
        reads=_STARTED,
    ),
    "run an action that was run": Asked(
        lambda host: open_terminal(
            host, CHAT, rows=30, cols=100, environment=ENVIRONMENT, action_id="tests", run_id=RUN
        ),
        "POST",
        f"{W}/terminals",
        _shell(id=f"term_{RUN}", state="exited", last_seq=1, output="", exit_code=0),
        body=(
            f'{{"rows":30,"cols":100,"environment":{ENVIRONMENT.model_dump_json()},'
            f'"action_id":"tests","run_id":"{RUN}"}}'
        ),
        timeout_s=1050.0,
        arranged=_ended_action,
        asked_first=("/health",),
        reads=_STARTED,
    ),
    "sign in": Asked(
        lambda host: open_terminal(
            host, CHAT, rows=30, cols=100, sign_in=signs_in_as("claude-code")
        ),
        "POST",
        f"{W}/terminals",
        _shell(),
        body=(
            '{"rows":30,"cols":100,"sign_in":{"runtime_id":"claude-code","runtime_version":null,'
            f'"slot_id":0,"thread_id":"{CHAT}","keep":false}}}}'
        ),
    ),
    "list the terminals": Asked(
        asks(LIST_TERMINALS, profiling={"unknown": 1}),
        "GET",
        f"{W}/terminals",
        f'{{"terminals":[{_shell()}],"max_sessions":4,"max_input_bytes":65536}}',
        fenced=False,
        sent_with={PROFILING_CONTEXT_HEADER.lower(): '{"unknown":1}'},
        arranged=_open_shell,
    ),
    "list the terminals, measured": Asked(
        asks(LIST_TERMINALS, profiling=MEASURED),
        "GET",
        f"{W}/terminals",
        '{"terminals":[],"max_sessions":4,"max_input_bytes":65536,"profiling_call_id":"c1",'
        '"profiling_recorded":true,"stages":[{"name":"list","duration_us":1,"outcome":"ok"}]}',
        fenced=False,
        sent_with=SENT_MEASURED,
        arranged=_a_measurement,
    ),
    "suspend the terminals": Asked(
        asks(SUSPEND_TERMINALS, TURN),
        "POST",
        f"{W}/terminals/suspend",
        '{"ok":true,"suspended":1}',
        body='{"job_id":"ajob_1"}',
        timeout_s=60,
        fenced=False,
        arranged=_open_shell,
    ),
    "resume the terminals": Asked(
        asks(RESUME_TERMINALS, TURN),
        "POST",
        f"{W}/terminals/resume",
        '{"ok":true,"resumed":0}',
        body='{"job_id":"ajob_1"}',
        timeout_s=60,
        fenced=False,
    ),
    "type": Asked(
        asks(TYPE_INTO_TERMINAL, TerminalInputRequest(data="bHM="), terminal_id=SHELL),
        "POST",
        f"{W}/terminals/{SHELL}/input",
        _shell(),
        body='{"data":"bHM="}',
        timeout_s=75,
        fenced=False,
        arranged=_open_shell,
    ),
    "resize a terminal": Asked(
        asks(RESIZE_TERMINAL, TerminalResizeRequest(rows=40, cols=120), terminal_id=SHELL),
        "POST",
        f"{W}/terminals/{SHELL}/resize",
        _shell(rows=40, cols=120),
        body='{"rows":40,"cols":120}',
        fenced=False,
        arranged=_open_shell,
    ),
    "what a terminal wrote": Asked(
        lambda host: terminal_output(host, CHAT, SHELL),
        "GET",
        f"{W}/terminals/{SHELL}/output",
        _shell(output="", exit_code=None),
        fenced=False,
        arranged=_open_shell,
        reads=_ENDED,
    ),
    "what an action wrote": Asked(
        lambda host: terminal_output(host, CHAT, f"term_{RUN}"),
        "GET",
        f"{W}/terminals/term_{RUN}/output",
        _shell(id=f"term_{RUN}", state="exited", last_seq=1, output="", exit_code=0),
        fenced=False,
        arranged=_ended_action,
        reads=_ENDED,
    ),
    "what an action wrote whose end was not seen": Asked(
        lambda host: terminal_output(host, CHAT, f"term_{RUN}"),
        "GET",
        f"{W}/terminals/term_{RUN}/output",
        _shell(
            id=f"term_{RUN}",
            state="unknown",
            rows=24,
            output="Execution result is unavailable. This run will not be replayed.",
            exit_code=None,
        ),
        fenced=False,
        arranged=_lost_action,
        reads=_ENDED,
    ),
    "close a terminal that is gone": Asked(
        asks(CLOSE_TERMINAL, terminal_id=SHELL),
        "DELETE",
        f"{W}/terminals/{SHELL}",
        _shell(state="closed", rows=24, cols=80),
        fenced=False,
    ),
    "close a terminal": Asked(
        asks(CLOSE_TERMINAL, terminal_id=SHELL),
        "DELETE",
        f"{W}/terminals/{SHELL}",
        _shell(state="closed", last_seq=1),
        fenced=False,
        arranged=_open_shell,
    ),
}

#: The same for the two that are answered with a stream.
STREAMED = {
    "download the workspace": Asked(
        asks(DOWNLOAD_WORKSPACE),
        "GET",
        f"{W}/archive",
        "",
        timeout_s=None,
        answered_as={"content-type": "application/gzip", "cache-control": "no-store"},
    ),
    "follow a terminal": Asked(
        asks(
            FOLLOW_TERMINAL,
            TerminalFollowRequest(after=3),
            terminal_id=SHELL,
            profiling={"unknown": 1},
        ),
        "GET",
        f"{W}/terminals/{SHELL}/stream?after=3",
        'event: attached\ndata: {"seq":1}\n\n',
        timeout_s=None,
        fenced=False,
        sent_with={PROFILING_CONTEXT_HEADER.lower(): '{"unknown":1}'},
        answered_as={
            "content-type": "text/event-stream; charset=utf-8",
            "cache-control": "no-cache",
            "x-accel-buffering": "no",
        },
        arranged=_ended_shell,
    ),
    "follow a terminal, measured": Asked(
        asks(
            FOLLOW_TERMINAL, TerminalFollowRequest(after=0), terminal_id=SHELL, profiling=MEASURED
        ),
        "GET",
        f"{W}/terminals/{SHELL}/stream?after=0",
        'event: attached\ndata: {"seq":1}\n\nid: 1\nevent: exit\ndata: {"seq":1,"exit_code":0}\n\n',
        timeout_s=None,
        fenced=False,
        sent_with=SENT_MEASURED,
        answered_as={
            "content-type": "text/event-stream; charset=utf-8",
            "cache-control": "no-cache",
            "x-accel-buffering": "no",
            "x-agent-profiling-call-id": "c1",
            "x-agent-profiling-recorded": "1",
            "x-agent-profiling-stages": json.dumps(ATTACHED["stages"], separators=(",", ":")),
        },
        arranged=_measured_shell,
    ),
}


#: A turn's runner sends this one, and the control plane never does.
_OF_THE_RUNNER = {("POST", "/workspaces/{workspace_id}/environment/cancel")}


@pytest.fixture
def manager(tmp_path, monkeypatch) -> Iterator[WorkspaceManager]:
    yield WorkspaceManager(tmp_path, monkeypatch)
    # A process keeps the first mode that it read.
    forget_profiling()


async def _sent(manager: WorkspaceManager, send: Send) -> Any:
    """What the client makes of the answer to ``send``, whose caller counted its seventh start."""

    async def seventh() -> int:
        return 7

    returned = await send(manager.wire.client.with_start_fence(seventh))
    return returned.model_dump(exclude_unset=True) if isinstance(returned, BaseModel) else returned


def _untimed(measured: str) -> str:
    return re.sub(r'(?<="duration_us":)\d+', "1", measured)


def _assert_asked(exchange: Exchange, asked: Asked) -> None:
    """The request byte for byte, and all that the answer has beside its body."""
    fence = {START_FENCE_HEADER.lower(): "7"} if asked.fenced else {}
    typed = {"content-type": "application/json"} if asked.body else {}
    assert (exchange.method, exchange.path) == (asked.method, asked.path)
    assert exchange.body.decode() == asked.body
    assert exchange.sent_with == {**typed, **fence, **asked.sent_with}
    assert exchange.timeout_s == asked.timeout_s
    assert (exchange.status, exchange.answered_as) == (200, asked.answered_as)


def test_each_route_about_a_workspace_is_recorded(manager):
    served = {
        (method, route.path)
        for route in manager.app.routes
        if route.path.startswith("/workspaces/")
        for method in route.methods
    }
    recorded = {
        (asked.method, route.path)
        for asked in [*ASKED.values(), *STREAMED.values()]
        for route in manager.app.routes
        if asked.method in (route.methods or ())
        and route.path_regex.match(asked.path.partition("?")[0])
    }
    assert recorded == served - _OF_THE_RUNNER


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", ASKED.values(), ids=ASKED.keys())
async def test_a_request_and_its_answer(manager, asked):
    manager.fill()
    if asked.arranged is not None:
        await asked.arranged(manager)

    arranged_with = len(manager.wire.exchanges)

    returned = await _sent(manager, asked.send)

    *first, exchange = manager.wire.exchanges[arranged_with:]
    assert tuple(asked_first.path for asked_first in first) == asked.asked_first
    _assert_asked(exchange, asked)
    answer = re.sub(r'(?<="revision":")[0-9a-f]{64}', REVISION, exchange.answer.decode())
    assert _untimed(answer) == asked.answer
    whole = json.loads(exchange.answer)
    assert returned == {name: whole[name] for name in asked.reads or whole if name in whole}


async def _failure(
    asked: Asked, answer: Callable[[httpx.Request], httpx.Response]
) -> SandboxManagerError:
    """What the client makes of a host that gives ``answer`` to the request."""

    def host(request: httpx.Request) -> httpx.Response:
        if request.url.path in asked.asked_first:
            return httpx.Response(200, json={"ok": True})
        return answer(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(host)) as http:
        with pytest.raises(SandboxManagerError) as failed:
            await asked.send(SandboxManagerClient("http://sandbox_manager", "token", client=http))
    return failed.value


#: One request whose answer may be large and one whose may not, and one that asks for the host's
#: health first. The client reads every answer in the same way.
_a_few = pytest.mark.parametrize(
    "name", ["list a folder", "compare with a point", "prepare the environment"]
)


@pytest.mark.asyncio
@_a_few
async def test_how_much_of_an_answer_is_read(name):
    asked, read = ASKED[name], 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal read
        while True:
            read += 1
            yield b" " * 1024 * 1024

    failure = await _failure(asked, lambda _request: httpx.Response(200, content=endless()))

    assert (failure.status_code, failure.message) == (
        502,
        "The live workspace returned more data than the control plane accepts.",
    )
    # The one that passes the limit is dropped with the rest.
    assert read == asked.most_mib + 1


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [b"", b"[", b"[]"])
async def test_an_answer_that_is_no_object(answer):
    asked = ASKED["list a folder"]
    failure = await _failure(asked, lambda _request: httpx.Response(200, content=answer))

    assert (failure.status_code, failure.message, failure.answered) == (
        502,
        "The live workspace returned an invalid response.",
        True,
    )


@pytest.mark.asyncio
@_a_few
async def test_a_host_that_does_not_answer(name):
    def silent(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("no answer", request=request)

    failure = await _failure(ASKED[name], silent)

    assert (failure.status_code, failure.message, failure.answered, failure.sent) == (
        503,
        "The live workspace is temporarily unavailable.",
        False,
        True,
    )


@pytest.mark.asyncio
async def test_a_download_and_its_answer(manager):
    asked = STREAMED["download the workspace"]

    returned = await _sent(manager, asked.send)
    received = b"".join([chunk async for chunk in returned])
    await returned.aclose()

    exchange = manager.wire.last()
    _assert_asked(exchange, asked)
    assert received == exchange.answer
    assert returned.content_length == len(exchange.answer)
    with tarfile.open(fileobj=io.BytesIO(received), mode="r:gz") as archive:
        assert archive.getnames() == ["workspace/README.md"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "measured"), [("follow a terminal", None), ("follow a terminal, measured", ATTACHED)]
)
async def test_a_terminal_that_is_followed_and_what_it_says(manager, name, measured):
    asked = STREAMED[name]
    assert asked.arranged is not None
    await asked.arranged(manager)

    returned = await _sent(manager, asked.send)
    received = b"".join([chunk async for chunk in returned])
    await returned.aclose()

    exchange = manager.wire.last()
    headers = {name: _untimed(value) for name, value in exchange.answered_as.items()}
    _assert_asked(exchange._replace(answered_as=headers), asked)
    assert received == exchange.answer
    assert received.decode() == asked.answer
    assert returned.content_length is None
    told = returned.profiling_answer
    assert (told and json.loads(_untimed(json.dumps(told, separators=(",", ":"))))) == measured


def _one_for_each_route() -> dict[str, Asked]:
    """The first request of each method and path, whatever it asks for in its query."""
    found: dict[tuple[str, str], str] = {}
    for name, asked in {**ASKED, **STREAMED}.items():
        found.setdefault((asked.method, asked.path.partition("?")[0]), name)
    return {name: {**ASKED, **STREAMED}[name] for name in found.values()}


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", _one_for_each_route().values(), ids=_one_for_each_route().keys())
async def test_every_request_about_a_workspace_that_the_host_does_not_have(manager, asked):
    """The control plane acts on this refusal: it leaves the workspace out, or makes it again."""
    manager.monkeypatch.setattr(manager.supervisor, "owns", lambda _thread_id: False)

    with pytest.raises(SandboxManagerError) as refused:
        await _sent(manager, asked.send)

    sentence = "shared chat workspace is not materialized"
    assert (refused.value.status_code, refused.value.message) == (404, sentence)
    assert workspace_missing(refused.value)
    exchange = manager.wire.last()
    assert exchange.status == 404
    assert exchange.answer.decode() == f'{{"detail":"{sentence}"}}'
    assert exchange.answered_as == {
        "content-type": "application/json",
        "x-refusal": "workspace_missing",
    }

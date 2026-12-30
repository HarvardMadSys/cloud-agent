"""What a host's Sandbox Manager answers when it refuses a request about a chat's workspace.

Recorded beside the requests of ``test_manager_workspace_wire``, before these routes named their
refusals. A control plane from before that reads the status and the sentence, and an owner reads
the sentence, so both stay as they are.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest
from tests.support.workspace_manager import BASE, CHAT, SHELL, WorkspaceManager, asks, signs_in_as

from cloud_agent.sandbox_manager.sandbox_commands import open_terminal, prepare_environment
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.container.chat_sandbox import RetainedChatLost
from cloud_agent_host.container.chat_sandbox_models import (
    ArchiveExportTooLarge,
    SandboxNotRunning,
)
from cloud_agent_host.container.sandbox import SandboxError, TerminalNotSupportedError
from cloud_agent_host.environment.environment_preparation import EnvironmentScriptFailed
from cloud_agent_host.environment.setup import SetupResult
from cloud_agent_host.session_lifecycle import RunsNotEnded, SessionBusy, SessionInTransition
from cloud_agent_host.workspace import retained_workspace
from cloud_agent_shared.contract.manager_files import (
    COMPARE_FILES,
    DOWNLOAD_WORKSPACE,
    LIST_IMAGES,
    OPEN_IMAGE,
    OPEN_PATH,
    READ_BASE_FILE,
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
from cloud_agent_shared.contract.manager_members import (
    BUSY,
    CONFLICTS,
    TRANSITION,
    WORKSPACE_MISSING,
)
from cloud_agent_shared.contract.manager_terminals import (
    CLOSE_TERMINAL,
    FOLLOW_TERMINAL,
    LIST_TERMINALS,
    READ_TERMINAL_OUTPUT,
    RESIZE_TERMINAL,
    RESUME_TERMINALS,
    SUSPEND_TERMINALS,
    TYPE_INTO_TERMINAL,
    TerminalCoordinationRequest,
    TerminalFollowRequest,
    TerminalInputRequest,
    TerminalResizeRequest,
)
from cloud_agent_shared.contract.manager_workspaces import (
    COMMAND_REFUSALS,
    FILE_REFUSALS,
    RESTORE_REFUSALS,
    RUNS_NOT_ENDED,
    TERMINAL_REFUSALS,
    WORKSPACE_REFUSALS,
)
from cloud_agent_shared.environment import BoundEnvironment, EnvironmentAction

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient

    type Send = Callable[[SandboxManagerClient], Awaitable[Any]]
    type Arranged = Callable[[WorkspaceManager], Awaitable[None]]

POINT = "0123456789abcdef"
RUNS = "this waits for the workspace's runs to end"
RUN = "01234567-89ab-4cde-8f01-23456789abcd"
TURN = TerminalCoordinationRequest(job_id="ajob_1")
W = f"/workspaces/{CHAT}"
CLOSED = '["api=org/api"]'
MOUNTS = json.dumps(
    [
        {"repo": "org/api", "mount_path": "api", "base_sha": BASE, "closed": "no_access"},
        {"repo": "org/web", "mount_path": "web", "base_sha": BASE},
    ]
)
ENVIRONMENT = BoundEnvironment(
    binding_id="bind",
    actions=[
        EnvironmentAction(id="top", name="Top", command="ls"),
        EnvironmentAction(id="missing", name="Missing", command="ls", cwd="out"),
    ],
)


class Raw(NamedTuple):
    """A request that the control plane's client never sends."""

    method: str
    path: str
    body: dict[str, Any] | None = None


@dataclass(frozen=True)
class Declined:
    """A request that the host refuses, and its answer."""

    send: Send | Raw
    status: int
    code: str
    sentence: str
    #: What the workspace or the host is given first.
    arranged: Arranged | None = None
    #: The answer's headers besides its type.
    named: dict[str, str] = field(default_factory=dict)


def _files(path: str, **options: Any) -> Send:
    return asks(OPEN_PATH, WorkspacePathRequest(path=path, **options))


def _failing(failure: Exception) -> Arranged:
    """The supervisor lets nobody into the workspace, for ``failure``."""

    async def arrange(manager: WorkspaceManager) -> None:
        manager.supervisor.failure = failure

    return arrange


def _limited(**limits: Any) -> Arranged:
    """The admin's limits on a workspace's requests."""

    async def arrange(manager: WorkspaceManager) -> None:
        settings = manager.context.settings
        settings.workspace = replace(settings.workspace, **limits)

    return arrange


def _program_ends(code: int, said: bytes = b"") -> Arranged:
    """The program that reads and saves files ends with ``code``."""

    async def arrange(manager: WorkspaceManager) -> None:
        manager.monkeypatch.setattr(
            manager.backend.manager.commands,
            "exec_capture",
            lambda *_args, **_options: subprocess.CompletedProcess([], code, said, b""),
        )

    return arrange


def _program_fails(failure: Exception) -> Arranged:
    async def arrange(manager: WorkspaceManager) -> None:
        def fail(*_args: Any, **_options: Any) -> None:
            raise failure

        manager.monkeypatch.setattr(manager.backend.manager.commands, "exec_capture", fail)

    return arrange


async def _no_time_to_save(manager: WorkspaceManager) -> None:
    manager.monkeypatch.setattr(retained_workspace, "_BEGIN_S", 10_000.0)


async def _link(manager: WorkspaceManager) -> None:
    (manager.folder / "link").symlink_to("api")


async def _too_large_to_download(manager: WorkspaceManager) -> None:
    def refuse(*_args: Any, **_options: Any) -> None:
        raise ArchiveExportTooLarge("too large")

    manager.monkeypatch.setattr(manager.backend.manager.files, "export_archive", refuse)


async def _commands_run(manager: WorkspaceManager) -> None:
    slots = manager.context.command_slots
    for _ in range(slots._per_workspace):
        slots.take(CHAT)


async def _open_shell(manager: WorkspaceManager) -> None:
    await open_terminal(manager.wire.client, CHAT, rows=30, cols=100)


async def _ended_shell(manager: WorkspaceManager) -> None:
    await _open_shell(manager)
    await manager.shell_ends()


async def _suspended_shell(manager: WorkspaceManager) -> None:
    await _open_shell(manager)
    await asks(SUSPEND_TERMINALS, TURN)(manager.wire.client)


def _shell_fails(method: str) -> Arranged:
    """An open shell whose ``method`` fails."""

    async def arrange(manager: WorkspaceManager) -> None:
        await (_suspended_shell if method == "resume" else _open_shell)(manager)

        def fail(*_args: Any, **_options: Any) -> None:
            raise SandboxError("the terminal's helper is gone")

        setattr(manager.shells[0], method, fail)

    return arrange


def _no_shell(failure: Exception) -> Arranged:
    async def arrange(manager: WorkspaceManager) -> None:
        def fail(*_args: Any, **_options: Any) -> None:
            raise failure

        manager.monkeypatch.setattr(manager.backend, "spawn_terminal", fail)

    return arrange


def _terminal_limit(name: str) -> Arranged:
    async def arrange(manager: WorkspaceManager) -> None:
        setattr(manager.context.terminals, name, 0)

    return arrange


async def _followed_shell(manager: WorkspaceManager) -> None:
    await _open_shell(manager)
    session = manager.context.terminals.get(CHAT, SHELL)
    session._active_streams = session._limits.streams


def _open(**options: Any) -> Send:
    return lambda host: open_terminal(host, CHAT, rows=30, cols=100, **options)


def _action(action_id: str) -> Send:
    return _open(environment=ENVIRONMENT, action_id=action_id, run_id=RUN)


def _save(content: str = "x") -> Send:
    query = WorkspaceFileRequest(path="README.md")
    return asks(SAVE_FILE, FileWriteRequest(content=content), in_query=query)


_restore = asks(RESTORE_FILES, RestoreRequest(request_id="restore-1", asked_at=5), point=POINT)


def _prepare(host: SandboxManagerClient) -> Awaitable[Any]:
    return prepare_environment(host, CHAT, ENVIRONMENT)


def _type(data: str = "bHM=") -> Send:
    return asks(TYPE_INTO_TERMINAL, TerminalInputRequest(data=data), terminal_id=SHELL)


_resize = asks(RESIZE_TERMINAL, TerminalResizeRequest(rows=40, cols=120), terminal_id=SHELL)
_follow = asks(FOLLOW_TERMINAL, TerminalFollowRequest(), terminal_id=SHELL)


#: An owner may read the sentence.
READABLE = {"x-sandbox-owner-readable": "1"}


DECLINED = {
    # A path, and what the workspace has there.
    "a path outside": Declined(
        _files("../x"),
        400,
        "malformed",
        "path must be a safe repository-relative path",
    ),
    "no such path": Declined(
        _files("missing.txt"),
        404,
        "path_missing",
        "workspace path does not exist",
    ),
    "through a link": Declined(
        _files("link/x"),
        400,
        "malformed",
        "workspace path crosses an invalid directory",
        _link,
    ),
    "a closed repository": Declined(
        _files("api", closed=CLOSED),
        423,
        "repository_closed",
        "workspace path is in a repository that is closed",
    ),
    "no access": Declined(
        _files("README.md"),
        409,
        "conflict",
        "workspace path cannot be accessed",
        _program_ends(49),
    ),
    "a program that fails": Declined(
        _files("README.md"),
        502,
        "failed",
        "retained workspace operation failed",
        _program_ends(1),
    ),
    "a program that says why": Declined(
        _files("README.md"),
        502,
        "failed",
        "a reason",
        _program_ends(1, b'{"error":"a reason"}'),
    ),
    "a program that answers nothing": Declined(
        _files("README.md"),
        502,
        "failed",
        "retained workspace returned invalid data",
        _program_ends(0),
    ),
    "a program that answers no JSON": Declined(
        _files("README.md"),
        502,
        "failed",
        "retained workspace returned invalid data",
        _program_ends(0, b"["),
    ),
    "a picture that is a folder": Declined(
        asks(OPEN_IMAGE, WorkspaceFileRequest(path="api")),
        409,
        "conflict",
        "workspace path is not an image",
    ),
    "screenshots without an answer": Declined(
        asks(LIST_IMAGES, ArtifactImagesRequest(since=0)),
        502,
        "failed",
        "retained workspace returned invalid data",
        _program_ends(0),
    ),
    # A save.
    "a save that is too large": Declined(
        _save("four"),
        413,
        "too_large",
        "file exceeds the workspace write limit",
        _limited(file_write_bytes=3),
    ),
    "a save the program finds too large": Declined(
        _save(),
        413,
        "too_large",
        "file exceeds the workspace write limit",
        _program_ends(43),
    ),
    "a file replaced meanwhile": Declined(
        _save(),
        409,
        "conflict",
        "The file was replaced while it was saved. Open it again and save once more.",
        _program_ends(42),
    ),
    "no room": Declined(
        _save(),
        507,
        "no_room",
        "workspace has no room for this file; it was not changed",
        _program_ends(47),
    ),
    "no room left half way": Declined(
        _save(),
        507,
        "no_room",
        "workspace ran out of room while writing this file; it may be incomplete",
        _program_ends(48),
    ),
    "a save that is not confirmed": Declined(
        _save(),
        503,
        "unavailable",
        "The save was not confirmed. Open the file again to see whether it was saved.",
        _program_fails(SandboxNotRunning("gone")),
    ),
    "a save that did not begin": Declined(
        _save(),
        503,
        "unavailable",
        retained_workspace.NOT_BEGUN,
        _no_time_to_save,
    ),
    # Git.
    "no such commit": Declined(
        asks(READ_GIT, GitRequest(base_sha="0" * 40)),
        502,
        "failed",
        "git workspace inspection failed",
    ),
    "no such file in the commit": Declined(
        asks(READ_BASE_FILE, GitFileRequest(path="missing.txt", base_sha=BASE)),
        404,
        "path_missing",
        "the base commit has no such file",
    ),
    "a file as it was, at no commit": Declined(
        asks(READ_BASE_FILE, GitFileRequest(path="README.md", base_sha="0" * 40)),
        404,
        "path_missing",
        "the base commit has no such file",
    ),
    "a file as it was, in no repository": Declined(
        asks(READ_BASE_FILE, GitFileRequest(path="README.md", mounts=MOUNTS)),
        404,
        "path_missing",
        "the base commit has no such file",
    ),
    "a file as it was, in a closed repository": Declined(
        asks(READ_BASE_FILE, GitFileRequest(path="api/README.md", mounts=MOUNTS)),
        423,
        "repository_closed",
        "workspace path is in a repository that is closed",
    ),
    "a commit that is no hash": Declined(
        asks(READ_GIT, GitRequest(base_sha="main")),
        400,
        "malformed",
        "base SHA is not a commit hash",
    ),
    "a file as it was, at no hash": Declined(
        asks(READ_BASE_FILE, GitFileRequest(path="README.md", base_sha="main")),
        400,
        "malformed",
        "base SHA is not a commit hash",
    ),
    "too much of a change": Declined(
        asks(READ_GIT, GitRequest(base_sha=BASE)),
        413,
        "too_large",
        "workspace command output is too large",
        _limited(command_output_bytes=10),
    ),
    "too slow": Declined(
        asks(READ_GIT, GitRequest(base_sha=BASE)),
        408,
        "timed_out",
        "workspace command timed out",
        _limited(command_timeout_s=-1.0),
    ),
    "too many commands": Declined(
        asks(READ_GIT, GitRequest(base_sha=BASE)),
        429,
        "too_many",
        "too many workspace commands are running; retry when one finishes",
        _commands_run,
    ),
    "a download that is too large": Declined(
        asks(DOWNLOAD_WORKSPACE),
        413,
        "too_large",
        "The workspace, including its Git data and the packages in .cloud-agent-tools, is larger "
        "than this server's 1024 MiB download limit.",
        _too_large_to_download,
    ),
    # Queries that only another program sends.
    "mounts that are no JSON": Declined(
        Raw("GET", f"{W}/git?mounts=["),
        400,
        "malformed",
        "invalid mounts payload",
    ),
    "no mounts": Declined(
        Raw("GET", f"{W}/git?mounts=[]"),
        400,
        "malformed",
        "mounts must name 1..10 repositories",
    ),
    "a mount that is no object": Declined(
        Raw("GET", f"{W}/git?mounts=[1]"),
        400,
        "malformed",
        "invalid mount entry",
    ),
    "a mount outside": Declined(
        Raw("GET", f'{W}/git?mounts=[{{"repo":"o/r","mount_path":".."}}]'),
        400,
        "malformed",
        "invalid repository mount path",
    ),
    "a mount at no hash": Declined(
        Raw("GET", f'{W}/git?mounts=[{{"repo":"o/r","mount_path":"r","base_sha":"main"}}]'),
        400,
        "malformed",
        "base SHA is not a commit hash",
    ),
    "a mount of nothing": Declined(
        Raw("GET", f'{W}/git?mounts=[{{"mount_path":"r"}}]'),
        400,
        "malformed",
        "mount repo is required",
    ),
    "a mount closed for no known reason": Declined(
        Raw("GET", f'{W}/git?mounts=[{{"repo":"o/r","mount_path":"r","closed":"x"}}]'),
        400,
        "malformed",
        "invalid mount entry",
    ),
    "closed folders that are no JSON": Declined(
        Raw("GET", f"{W}/files?closed=["),
        400,
        "malformed",
        "invalid closed payload",
    ),
    "no closed folders": Declined(
        Raw("GET", f"{W}/files?closed=[]"),
        400,
        "malformed",
        "closed must name 1..10 folders",
    ),
    "a closed folder without a name": Declined(
        Raw("GET", f'{W}/files?closed=["r=a=b"]'),
        400,
        "malformed",
        "invalid closed payload",
    ),
    # The supervisor keeps an owner out.
    "a workspace that is gone": Declined(
        _files(""),
        410,
        "gone",
        "it is gone",
        _failing(RetainedChatLost("it is gone")),
        READABLE,
    ),
    "a workspace that cannot be used": Declined(
        _files(""),
        503,
        "unavailable",
        "workspace is unavailable",
        _failing(SandboxError("docker said no")),
    ),
    "a workspace that is busy": Declined(
        asks(READ_GIT, GitRequest(base_sha=BASE)),
        409,
        "busy",
        "it is busy",
        _failing(SessionBusy("it is busy")),
        READABLE,
    ),
    "a workspace that changes": Declined(
        asks(DOWNLOAD_WORKSPACE),
        409,
        "transition",
        "it is stopping",
        _failing(SessionInTransition("it is stopping")),
        READABLE,
    ),
    "a comparison in a workspace that is busy": Declined(
        asks(COMPARE_FILES, point=POINT),
        409,
        "busy",
        "it is busy",
        _failing(SessionBusy("it is busy")),
        READABLE,
    ),
    # A restore of the files.
    "runs that have not ended": Declined(
        _restore,
        409,
        "runs_not_ended",
        RUNS,
        _failing(RunsNotEnded(RUNS)),
        READABLE,
    ),
    "a restore in a workspace that changes": Declined(
        _restore,
        409,
        "transition",
        "it is stopping",
        _failing(SessionInTransition("it is stopping")),
        READABLE,
    ),
    "a restore in a workspace that is gone": Declined(
        _restore,
        410,
        "gone",
        "it is gone",
        _failing(RetainedChatLost("it is gone")),
        READABLE,
    ),
    "a restore that fails": Declined(
        _restore,
        503,
        "unavailable",
        "workspace is unavailable",
        _failing(SandboxError("docker said no")),
    ),
    "a restore that asks wrongly": Declined(
        _restore,
        422,
        "invalid",
        "workspace is unavailable",
        _failing(ValueError("no such thing")),
    ),
    # The environment, which a turn's runner prepares too.
    "a script that fails": Declined(
        _prepare,
        422,
        "invalid",
        "Environment setup failed (3): no such package",
        _failing(
            EnvironmentScriptFailed(
                "setup", SetupResult(ran=True, exit_code=3), timeout_s=60, output="no such package"
            )
        ),
        READABLE,
    ),
    # Opening a terminal.
    "a sign-in with an action": Declined(
        _open(
            environment=ENVIRONMENT, action_id="top", run_id=RUN, sign_in=signs_in_as("claude-code")
        ),
        422,
        "invalid",
        "a sign-in terminal runs no environment and no action",
    ),
    "no such action": Declined(
        _action("none"),
        404,
        "not_found",
        "Action not found in workspace binding",
    ),
    "an action without its folder": Declined(
        _action("missing"),
        422,
        "invalid",
        "The action's folder 'out' cannot be opened in the workspace",
    ),
    "an action outside": Declined(
        _action("top"),
        422,
        "invalid",
        "Action directory escapes workspace",
    ),
    "a terminal in a suspended workspace": Declined(
        _open(),
        409,
        "conflict",
        "terminal workspace is not ready",
        _suspended_shell,
    ),
    "a terminal too many in the workspace": Declined(
        _open(),
        409,
        "conflict",
        "workspace terminal limit reached",
        _terminal_limit("_max_sessions_per_workspace"),
    ),
    "a terminal too many on the server": Declined(
        _open(),
        503,
        "unavailable",
        "sandbox manager terminal limit reached",
        _terminal_limit("_max_sessions"),
    ),
    "a terminal that does not start": Declined(
        _open(),
        502,
        "failed",
        "terminal could not be started",
        _no_shell(SandboxError("no pty")),
    ),
    "a sandbox without terminals": Declined(
        _open(),
        409,
        "conflict",
        "Interactive terminals require the container or kata sandbox backend.",
        _no_shell(TerminalNotSupportedError("no pty")),
    ),
    "a terminal in a workspace that cannot be used": Declined(
        _open(),
        503,
        "unavailable",
        "terminal is unavailable",
        _failing(SandboxError("docker said no")),
    ),
    "a terminal in a workspace that changes": Declined(
        _open(),
        409,
        "transition",
        "it is stopping",
        _failing(SessionInTransition("it is stopping")),
        READABLE,
    ),
    "a terminal in a workspace that is gone": Declined(
        _open(),
        410,
        "gone",
        "it is gone",
        _failing(RetainedChatLost("it is gone")),
        READABLE,
    ),
    # An open terminal, or none.
    "the terminals of a workspace that cannot be used": Declined(
        asks(LIST_TERMINALS),
        503,
        "unavailable",
        "terminal is unavailable",
        _failing(SandboxError("docker said no")),
    ),
    "typing in no terminal": Declined(
        _type(),
        404,
        "terminal_missing",
        "terminal does not exist",
    ),
    "resizing no terminal": Declined(
        _resize,
        404,
        "terminal_missing",
        "terminal does not exist",
    ),
    "the output of no terminal": Declined(
        asks(READ_TERMINAL_OUTPUT, terminal_id=SHELL),
        404,
        "terminal_missing",
        "terminal does not exist",
    ),
    "following no terminal": Declined(
        _follow,
        404,
        "terminal_missing",
        "terminal does not exist",
    ),
    "following a terminal that many follow": Declined(
        _follow,
        429,
        "too_many",
        "terminal stream limit reached",
        _followed_shell,
    ),
    "typing what is not base64": Declined(
        _type("%"),
        400,
        "malformed",
        "terminal input is not valid base64",
        _open_shell,
    ),
    "typing too much": Declined(
        _type("AAAA" * 22_000),
        413,
        "too_large",
        "terminal input is too large",
        _open_shell,
    ),
    "typing in a suspended terminal": Declined(
        _type(),
        409,
        "conflict",
        "terminal workspace is not ready",
        _suspended_shell,
    ),
    "resizing a suspended terminal": Declined(
        _resize,
        409,
        "conflict",
        "terminal workspace is not ready",
        _suspended_shell,
    ),
    "typing in an ended terminal": Declined(
        _type(),
        409,
        "conflict",
        "terminal is not running",
        _ended_shell,
    ),
    "resizing an ended terminal": Declined(
        _resize,
        409,
        "conflict",
        "terminal is not running",
        _ended_shell,
    ),
    "typing that fails": Declined(
        _type(),
        409,
        "conflict",
        "the terminal's helper is gone",
        _shell_fails("write"),
    ),
    "resizing that fails": Declined(
        _resize,
        409,
        "conflict",
        "the terminal's helper is gone",
        _shell_fails("resize"),
    ),
    "a suspension that fails": Declined(
        asks(SUSPEND_TERMINALS, TURN),
        503,
        "unavailable",
        "terminal suspension could not be confirmed; retry suspension",
        _shell_fails("suspend"),
    ),
    "a resumption that fails": Declined(
        asks(RESUME_TERMINALS, TURN),
        503,
        "unavailable",
        "terminal resume could not be confirmed; retry resume",
        _shell_fails("resume"),
    ),
    "a terminal that does not close": Declined(
        asks(CLOSE_TERMINAL, terminal_id=SHELL),
        503,
        "unavailable",
        "terminal cleanup could not be confirmed; retry kill",
        _shell_fails("kill"),
    ),
}


@pytest.fixture
def manager(tmp_path, monkeypatch) -> WorkspaceManager:
    return WorkspaceManager(tmp_path, monkeypatch)


@pytest.mark.asyncio
@pytest.mark.parametrize("declined", DECLINED.values(), ids=DECLINED.keys())
async def test_a_request_that_is_refused(manager, declined):
    manager.fill()
    if declined.arranged is not None:
        await declined.arranged(manager)

    if isinstance(declined.send, Raw):
        await manager.wire.raw(*declined.send)
    else:
        with pytest.raises(SandboxManagerError) as refused:
            await declined.send(manager.wire.client)
        assert (refused.value.status_code, refused.value.message) == (
            declined.status,
            declined.sentence,
        )
        assert refused.value.answered and not refused.value.credential_refused

    exchange = manager.wire.last()
    assert exchange.status == declined.status
    assert exchange.answer.decode() == json.dumps(
        {"detail": declined.sentence}, ensure_ascii=False, separators=(",", ":")
    )
    assert exchange.answered_as == {
        "content-type": "application/json",
        "x-refusal": declined.code,
        **declined.named,
    }


@pytest.mark.asyncio
async def test_a_failure_that_no_route_answers(manager):
    """An owner can do nothing about it, so it has no code: the host's log says what failed."""
    manager.supervisor.failure = SandboxError("docker said no")

    with pytest.raises(SandboxManagerError):
        await _prepare(manager.wire.client)

    exchange = manager.wire.last()
    assert "x-refusal" not in exchange.answered_as
    assert (exchange.status, json.loads(exchange.answer)) == (
        500,
        {
            "detail": "sandbox manager failed unexpectedly (SandboxError in POST "
            "/workspaces/{workspace_id}/environment/prepare)"
        },
    )
    assert exchange.answered_as == {"content-type": "application/json"}


def test_each_refusal_of_these_routes_is_in_the_table():
    told = {(declined.status, declined.code) for declined in DECLINED.values()}
    declared = {
        *FILE_REFUSALS,
        *COMMAND_REFUSALS,
        *RESTORE_REFUSALS,
        *TERMINAL_REFUSALS,
        *WORKSPACE_REFUSALS,
    }
    # A request about a workspace meets no other conflict of a turn's own steps.
    elsewhere = {*CONFLICTS} - {BUSY, TRANSITION}
    assert told == {(refusal.status, refusal.code) for refusal in declared - elsewhere} - {
        # Every route has it: ``test_manager_workspace_wire`` asks each.
        (WORKSPACE_MISSING.status, WORKSPACE_MISSING.code)
    }


@pytest.mark.parametrize("refusal", [WORKSPACE_MISSING, RUNS_NOT_ENDED])
@pytest.mark.parametrize(
    ("change", "known"),
    [
        (lambda headers: headers.pop("x-refusal"), True),
        (lambda headers: headers.update({"x-refusal": "another"}), False),
        (lambda _headers: None, True),
    ],
    ids=["without a code", "with a code of a later build", "of this build"],
)
@pytest.mark.asyncio
async def test_what_the_control_plane_acts_on_is_understood_from_a_host(
    manager, refusal, change, known
):
    if refusal is RUNS_NOT_ENDED:
        manager.supervisor.failure = RunsNotEnded(RUNS)
    else:
        manager.monkeypatch.setattr(manager.supervisor, "owns", lambda _thread_id: False)
    manager.wire.change_answers(change)

    with pytest.raises(SandboxManagerError) as refused:
        await _restore(manager.wire.client)

    assert refused.value.status_code == refusal.status
    assert refused.value.refused_with(refusal) is known

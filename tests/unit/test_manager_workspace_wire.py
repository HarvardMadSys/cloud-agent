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
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.workspace_manager import BASE, CHAT, SHELL, WorkspaceManager, signs_in_as

from cloud_agent.application.chat_workspace import workspace_missing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.manager_api import terminal_manager, workspaces
from cloud_agent_shared.environment import BoundEnvironment, EnvironmentAction, EnvironmentVariable
from cloud_agent_shared.operation_profiling import PROFILING_CONTEXT_HEADER
from cloud_agent_shared.sandbox_restore import START_FENCE_HEADER
from cloud_agent_shared.ssh_access import SshAccess

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from tests.support.control_plane_wire import Exchange

    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient

    type Send = Callable[[SandboxManagerClient], Awaitable[Any]]
    type Arranged = Callable[[WorkspaceManager], Awaitable[None]]

#: A digest of the workspace's state, which holds the times of its files.
REVISION = "a-digest"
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
    opened = await manager.wire.client.create_terminal(CHAT, rows=30, cols=100)
    assert opened["id"] == SHELL


async def _action_folder(manager: WorkspaceManager) -> None:
    manager.monkeypatch.setattr(
        terminal_manager._TerminalManager,
        "_action_workdir",
        staticmethod(lambda _backend, action: f"/workspace/{action.cwd}"),
    )


async def _two_repositories(manager: WorkspaceManager) -> None:
    manager.monkeypatch.setattr(
        workspaces, "run_multi_git", lambda *_args, **_options: {"available": True}
    )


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
NO_FILES = '{"count":0,"paths":[]}'
ONE_FILE = '{"count":1,"paths":["Über.txt"]}'

#: Every request about a workspace, to a Sandbox Manager that does each.
ASKED = {
    "list a folder": Asked(
        lambda host: host.files(CHAT, ""),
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
    ),
    "open a file": Asked(
        lambda host: host.files(
            CHAT,
            "README.md",
            editing=True,
            profiling={"unknown": "ü"},
            closed=["web=org/web", "+api=org/api"],
        ),
        "GET",
        f"{W}/files?path=README.md&editing=true"
        "&closed=%5B%22web%3Dorg%2Fweb%22%2C%22%2Bapi%3Dorg%2Fapi%22%5D",
        '{"path":"README.md","kind":"file","content":"one\\ntwo “2”\\n","content_base64":null,'
        '"media_type":null,"size":16,"binary":false,"truncated":false,"writable":true,'
        '"source":"workspace","omitted_reason":null}',
        sent_with={PROFILING_CONTEXT_HEADER.lower(): '{"unknown":"\\u00fc"}'},
    ),
    "a picture": Asked(
        lambda host: host.file_image(CHAT, ".cloud-agent-artifacts/plot.png"),
        "GET",
        f"{W}/files/image?path=.cloud-agent-artifacts%2Fplot.png",
        '{"path":".cloud-agent-artifacts/plot.png","kind":"file","content":null,'
        '"content_base64":"iVBORw0KGgoAaW1hZ2U=","media_type":"image/png","size":14,"binary":true,'
        '"truncated":false,"writable":false,"source":"workspace","omitted_reason":"binary"}',
    ),
    "a file's bytes": Asked(
        lambda host: host.file_bytes(CHAT, "README.md", closed=["web=org/web"]),
        "GET",
        f"{W}/files/bytes?path=README.md&closed=%5B%22web%3Dorg%2Fweb%22%5D",
        '{"path":"README.md","kind":"file","content_base64":"b25lCnR3byDigJwy4oCdCg==","size":16,'
        '"source":"workspace"}',
    ),
    "the screenshots": Asked(
        lambda host: host.artifact_images(CHAT, 1_766_999_999),
        "GET",
        f"{W}/artifacts/images?since=1766999999.0",
        '{"images":[{"path":".cloud-agent-artifacts/plot.png","size":14,'
        '"modified_at":1767000000.0}],"truncated":false}',
    ),
    "save a file": Asked(
        lambda host: host.write_file(CHAT, "new “a”.txt", "ä\n", closed=["web=org/web"]),
        "PUT",
        f"{W}/files?path=new+%E2%80%9Ca%E2%80%9D.txt&closed=%5B%22web%3Dorg%2Fweb%22%5D",
        '{"path":"new “a”.txt","kind":"file","content":"ä\\n","content_base64":null,'
        '"media_type":null,"size":3,"binary":false,"truncated":false,"writable":true,'
        '"source":"workspace","omitted_reason":null}',
        body='{"content":"ä\\n"}',
    ),
    "compare with a point": Asked(
        lambda host: host.compare_files(CHAT, POINT),
        "GET",
        f"{W}/history/{POINT}",
        f'{{"returns":{NO_FILES},"changes":{ONE_FILE},"goes":{NO_FILES}}}',
        timeout_s=110.0,
    ),
    "restore a point": Asked(
        lambda host: host.restore_files(CHAT, POINT, request_id="restore-1", asked_at=5),
        "POST",
        f"{W}/history/{POINT}/restore",
        f'{{"before":"ffffffffffffffff","returns":{NO_FILES},"changes":{ONE_FILE}}}',
        body='{"request_id":"restore-1","asked_at":5}',
        timeout_s=1200.0,
    ),
    "Git's view": Asked(
        lambda host: host.git(CHAT, BASE),
        "GET",
        f"{W}/git?base_sha={BASE}",
        f'{{"available":true,"revision":"{REVISION}",{GIT_VIEW}',
        timeout_s=130.0,
    ),
    "Git's view without a commit": Asked(
        lambda host: host.git(CHAT),
        "GET",
        f"{W}/git",
        f'{{"available":true,"revision":"{REVISION}",{GIT_VIEW}',
        timeout_s=130.0,
    ),
    "Git's view of two repositories": Asked(
        lambda host: host.git(
            CHAT,
            mounts=[
                {"repo": "org/api", "mount_path": "api", "base_sha": BASE},
                {"repo": "org/web", "mount_path": "web", "closed": "no_access"},
            ],
        ),
        "GET",
        f"{W}/git?mounts=%5B%7B%22repo%22%3A%22org%2Fapi%22%2C%22mount_path%22%3A%22api%22%2C"
        f"%22base_sha%22%3A%22{BASE}%22%7D%2C%7B%22repo%22%3A%22org%2Fweb%22%2C"
        "%22mount_path%22%3A%22web%22%2C%22base_sha%22%3Anull%2C%22closed%22%3A%22no_access%22"
        "%7D%5D",
        '{"available":true}',
        timeout_s=130.0,
        arranged=_two_repositories,
    ),
    "Git's summary": Asked(
        lambda host: host.git_metadata(CHAT, BASE, 5),
        "GET",
        f"{W}/git?metadata=true&base_sha={BASE}&changes_limit=5",
        f'{{"available":true,"revision":"{REVISION}",{CHANGES},'
        '"changes_omitted":false,"too_large":false}',
        timeout_s=130.0,
    ),
    "a file as it was": Asked(
        lambda host: host.git_file(CHAT, "README.md", BASE),
        "GET",
        f"{W}/git/file?path=README.md&base_sha={BASE}",
        '{"path":"README.md","kind":"file","size":4,"content_base64":"b25lCg=="}',
        timeout_s=130.0,
    ),
    "prepare the environment": Asked(
        lambda host: host.prepare_environment(CHAT, ENVIRONMENT),
        "POST",
        f"{W}/environment/prepare",
        '{"binding_id":"bind","ready":true,"steps":[]}',
        body=f'{{"environment":{ENVIRONMENT.model_dump_json()}}}',
        timeout_s=1050.0,
        asked_first=("/health",),
    ),
    "how the environment is": Asked(
        lambda host: host.environment_status(CHAT, "bind"),
        "GET",
        f"{W}/environment/status?binding_id=bind",
        '{"binding_id":"bind","ready":true}',
        timeout_s=5,
        fenced=False,
    ),
    "SSH access": Asked(
        lambda host: host.sync_ssh_access(CHAT, SshAccess(revision=3)),
        "PUT",
        f"{W}/ssh-access",
        '{"newest":false,"running":false}',
        body='{"access":{"revision":3,"members":[]}}',
        timeout_s=120,
        fenced=False,
    ),
    "open a terminal": Asked(
        lambda host: host.create_terminal(CHAT, rows=30, cols=100, profiling={"unknown": 1}),
        "POST",
        f"{W}/terminals",
        _shell(),
        body='{"rows":30,"cols":100}',
        sent_with={PROFILING_CONTEXT_HEADER.lower(): '{"unknown":1}'},
    ),
    "run an action": Asked(
        lambda host: host.create_terminal(
            CHAT, rows=30, cols=100, environment=ENVIRONMENT, action_id="tests", run_id=RUN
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
    ),
    "sign in": Asked(
        lambda host: host.create_terminal(
            CHAT, rows=30, cols=100, sign_in=signs_in_as("claude-code")
        ),
        "POST",
        f"{W}/terminals",
        _shell(),
        body=(
            '{"rows":30,"cols":100,"sign_in":{"runtime_id":"claude-code","slot_id":0,'
            f'"thread_id":"{CHAT}"}}}}'
        ),
    ),
    "list the terminals": Asked(
        lambda host: host.list_terminals(CHAT, profiling={"unknown": 1}),
        "GET",
        f"{W}/terminals",
        f'{{"terminals":[{_shell()}],"max_sessions":4,"max_input_bytes":65536}}',
        fenced=False,
        sent_with={PROFILING_CONTEXT_HEADER.lower(): '{"unknown":1}'},
        arranged=_open_shell,
    ),
    "suspend the terminals": Asked(
        lambda host: host.suspend_terminals(CHAT, job_id="ajob_1"),
        "POST",
        f"{W}/terminals/suspend",
        '{"ok":true,"suspended":1}',
        body='{"job_id":"ajob_1"}',
        timeout_s=60,
        fenced=False,
        arranged=_open_shell,
    ),
    "resume the terminals": Asked(
        lambda host: host.resume_terminals(CHAT, job_id="ajob_1"),
        "POST",
        f"{W}/terminals/resume",
        '{"ok":true,"resumed":0}',
        body='{"job_id":"ajob_1"}',
        timeout_s=60,
        fenced=False,
    ),
    "resume the terminals of a settled turn": Asked(
        lambda host: host.resume_settled_terminals(CHAT, job_id="ajob_1"),
        "POST",
        f"{W}/terminals/resume",
        '{"ok":true,"resumed":0}',
        body='{"job_id":"ajob_1"}',
        timeout_s=60,
        fenced=False,
    ),
    "type": Asked(
        lambda host: host.terminal_input(CHAT, SHELL, data="bHM="),
        "POST",
        f"{W}/terminals/{SHELL}/input",
        _shell(),
        body='{"data":"bHM="}',
        timeout_s=75,
        fenced=False,
        arranged=_open_shell,
    ),
    "resize a terminal": Asked(
        lambda host: host.resize_terminal(CHAT, SHELL, rows=40, cols=120),
        "POST",
        f"{W}/terminals/{SHELL}/resize",
        _shell(rows=40, cols=120),
        body='{"rows":40,"cols":120}',
        fenced=False,
        arranged=_open_shell,
    ),
    "what a terminal wrote": Asked(
        lambda host: host.terminal_output(CHAT, SHELL),
        "GET",
        f"{W}/terminals/{SHELL}/output",
        _shell(output="", exit_code=None),
        fenced=False,
        arranged=_open_shell,
    ),
    "close a terminal": Asked(
        lambda host: host.delete_terminal(CHAT, SHELL),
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
        lambda host: host.workspace_archive(CHAT),
        "GET",
        f"{W}/archive",
        "",
        timeout_s=None,
        answered_as={"content-type": "application/gzip", "cache-control": "no-store"},
    ),
    "follow a terminal": Asked(
        lambda host: host.stream_terminal(CHAT, SHELL, after=3, profiling={"unknown": 1}),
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
}


#: A turn's runner sends this one, and the control plane never does.
_OF_THE_RUNNER = {("POST", "/workspaces/{workspace_id}/environment/cancel")}


@pytest.fixture
def manager(tmp_path, monkeypatch) -> WorkspaceManager:
    return WorkspaceManager(tmp_path, monkeypatch)


async def _sent(manager: WorkspaceManager, send: Send) -> Any:
    """What the client makes of the answer to ``send``, whose caller counted its seventh start."""

    async def seventh() -> int:
        return 7

    return await send(manager.wire.client.with_start_fence(seventh))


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
    assert answer == asked.answer
    assert returned == json.loads(exchange.answer)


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
async def test_a_terminal_that_is_followed_and_what_it_says(manager):
    asked = STREAMED["follow a terminal"]
    assert asked.arranged is not None
    await asked.arranged(manager)

    returned = await _sent(manager, asked.send)
    received = b"".join([chunk async for chunk in returned])
    await returned.aclose()

    exchange = manager.wire.last()
    _assert_asked(exchange, asked)
    assert received == exchange.answer
    assert received.decode() == asked.answer
    assert (returned.content_length, returned.profiling_answer) == (None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", [*ASKED.values(), *STREAMED.values()], ids=[*ASKED, *STREAMED])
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

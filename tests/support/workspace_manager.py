"""A Sandbox Manager whose one chat has a real folder for its workspace.

The programs that read and save its files, and Git, run for real. Its history, its environment's
preparation and its shells are stand-ins.
"""

from __future__ import annotations

import asyncio
import io
import os
import subprocess
import tarfile
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from tests.support.control_plane_wire import ControlPlaneWire
from tests.support.local_sandbox import local_sandbox
from tests.support.sandbox_manager_stand_ins import (
    RunningTerminalProcess,
    manager_app,
)
from tests.support.session_requests import SessionSupervisor
from tests.support.sign_ins import (
    SignInRunner,
    SignInSupervisor,
    first_sign_in_is_named,
    login_ends,
)

from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.manager_api import terminal_manager
from cloud_agent_host.workspace.retained_workspace import ARTIFACTS_RELATIVE
from cloud_agent_shared.contract.call import Bytes, NoFields
from cloud_agent_shared.contract.manager_terminals import TerminalSignIn

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    import pytest
    from pydantic import BaseModel

    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
    from cloud_agent_host.manager_api.context import ManagerContext
    from cloud_agent_shared.contract.call import Call

    type Send = Callable[[SandboxManagerClient], Awaitable[Any]]

CHAT = "athr_source"
#: The first terminal that is opened.
SHELL = "term_" + "a" * 18
#: Every commit is made then, so its id is always the same.
_THEN = "2026-01-02T03:04:05Z"
#: The commit that :meth:`WorkspaceManager.fill` makes.
BASE = "f299748cb47d3eb57aa5cc13edd304de2e3aca08"
PICTURE = b"\x89PNG\r\n\x1a\n\x00image"


def files(*paths: str) -> dict[str, Any]:
    """Files that a restore changes, as the workspace's history names them."""
    return {"count": len(paths), "paths": list(paths)}


#: What the history's program adds to each of its answers.
_OF_EACH_RUN = {"finished_restore": None, "interrupted_restore": None, "restarted": False}


#: What the receipt of a preparation has besides.
_DONE = {"update_pending": False, "setup_done": True, "update_done": True, "start_done": True}


def prepared(binding: str) -> dict[str, Any]:
    """What the preparation of an environment did, whose installation came from a snapshot."""
    installed = {"phase": "setup", "state": "succeeded", "output": "", "duration_seconds": 0}
    started = {"phase": "start", "state": "succeeded", "output": "ü\n", "duration_seconds": 1.5}
    return {
        "binding_id": binding,
        "container_id": "container-1",
        "boot_id": "2026-01-02T03:04:05Z",
        "steps": [
            {**installed, "ran": False, "detail": "Installed from a snapshot", "snapshot_id": "s"},
            {**started, "exit_code": 0, "ran": True, "detail": "ran in 1.5s"},
        ],
    }


def signs_in_as(runtime_id: str) -> TerminalSignIn:
    """The sign-in of the chat's one member to its own CLI, as the control plane names it."""
    return TerminalSignIn(runtime_id=runtime_id, slot_id=0, thread_id=CHAT)


def asks(call: Call[Any, Any], request: BaseModel | None = None, **options: Any) -> Send:
    """The request of ``call``, about the chat unless its path names something else."""
    chat = {name: CHAT for name in ("workspace_id", "thread_id") if f"{{{name}}}" in call.path}

    def send(host: SandboxManagerClient) -> Awaitable[Any]:
        sending = host.open_stream if call.answer is Bytes else host.send
        return sending(call, request or NoFields(), **{**chat, **options})

    return send


class WorkspaceSupervisor(SignInSupervisor, SessionSupervisor):
    """A supervisor whose chat can be used until it is given a ``failure``."""

    def __init__(self) -> None:
        super().__init__()
        self.history = SimpleNamespace(
            compare_with_point=self._compare_with_point, restore_point=self._restore_point
        )

    def _may(self) -> None:
        if self.failure is not None:
            raise self.failure

    def operation_opened(self, thread_id: str, **asked: Any):
        self._may()
        return super().operation_opened(thread_id, **asked)

    def terminal_opened(self, thread_id: str, **asked: Any):
        self._may()
        return super().terminal_opened(thread_id, **asked)

    def status(self, thread_id: str):
        self._may()
        return super().status(thread_id)

    @staticmethod
    def on_sign_in_end(_thread_id: str) -> Callable[[dict[str, Any]], None]:
        """What is told how the member's sign-in ended."""
        return lambda _result: None

    def _compare_with_point(self, thread_id: str, point: str) -> dict[str, Any]:
        self._may()
        self.calls.append(("compare_with_point", thread_id, point))
        changes = {"returns": files(), "changes": files("Über.txt"), "goes": files()}
        return {**changes, "left_alone": files(), **_OF_EACH_RUN}

    def _restore_point(self, thread_id: str, point: str, **asked: Any) -> dict[str, Any]:
        self._may()
        self.calls.append(("restore_point", thread_id, point, asked))
        changes = {"returns": files(), "changes": files("Über.txt"), "goes": files()}
        earlier = {"id": "restore-0", "before": None, **changes, "left_alone": files()}
        return {
            "before": "f" * 16,
            "now": "e" * 16,
            "repeated": False,
            "unequal": ["Über.txt"],
            "unkept": [],
            **changes,
            "left_alone": files("link"),
            "ended_restores": [{**earlier, "unequal": []}],
            "heard": {"since": 1, "until": 5},
            **_OF_EACH_RUN,
        }

    def prepare_environment(
        self, thread_id: str, environment: Any, _preparation: Any, **asked: Any
    ) -> dict[str, Any]:
        self._may()
        self.calls.append(("prepare_environment", thread_id, environment.binding_id, asked))
        return prepared(environment.binding_id)


class WorkspaceManager:
    """The app, the control plane's client in front of it, and what stands behind it."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.folder = tmp_path / "workspace"
        self.folder.mkdir()
        docker, spec, _backend = local_sandbox(tmp_path / "sandbox", self.folder, monkeypatch)
        self.backend = RetainedChatBackend(docker, replace(spec, thread_id=CHAT))
        self.shells: list[RunningTerminalProcess] = []
        monkeypatch.setattr(self.backend, "spawn_terminal", self._spawn_terminal)
        monkeypatch.setattr(self.backend.manager.files, "export_archive", self._export)
        # Docker has no container here, for the pushes that ask it.
        monkeypatch.setattr(self.backend.manager, "inspect", lambda _name: None)
        # A terminal's id is random.
        ids = iter("abcdefgh")
        monkeypatch.setattr(
            terminal_manager,
            "secrets",
            SimpleNamespace(token_urlsafe=lambda size: next(ids) * size),
        )
        # Beside it are the receipts of the actions that were run.
        monkeypatch.setenv("AGENT_HOST_CREDENTIAL_FILE", str(tmp_path / "host" / "credential"))
        self.supervisor = WorkspaceSupervisor()
        self.supervisor.workspace_backend = self.backend
        #: What starts a sandbox for a sign-in that no chat has.
        self.sign_ins = SignInRunner()
        first_sign_in_is_named(monkeypatch)
        self.app = manager_app(self.supervisor, ephemeral_sign_in_runner=self.sign_ins)
        self.context.environment_preparation = SimpleNamespace(  # type: ignore[assignment]
            status=lambda _backend, binding: {**prepared(binding), **_DONE, "ready": True}
        )
        self.wire = ControlPlaneWire(self.app, monkeypatch)

    @property
    def context(self) -> ManagerContext:
        """What the app's routers share."""
        context: ManagerContext = self.app.state.context
        return context

    def git(self, *args: str, folder: str = "") -> str:
        """What Git prints for a command in the workspace, or in one of its folders."""
        return subprocess.run(
            ["git", "-c", "user.name=Alice", "-c", "user.email=alice@example.com", *args],
            cwd=self.folder / folder,
            check=True,
            capture_output=True,
            text=True,
            env={
                "PATH": "/usr/bin:/bin",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_AUTHOR_DATE": _THEN,
                "GIT_COMMITTER_DATE": _THEN,
            },
        ).stdout.strip()

    def fill(self) -> None:
        """Give the workspace :data:`BASE`, which has a text and a picture, and change the text."""
        self.git("init", "-q", "-b", "main")
        text, saved = self.folder / "README.md", self.folder / ARTIFACTS_RELATIVE
        text.write_text("one\n")
        saved.mkdir()
        (saved / "plot.png").write_bytes(PICTURE)
        os.utime(saved / "plot.png", (1_767_000_000, 1_767_000_000))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "First")
        text.write_text("one\ntwo “2”\n")
        (self.folder / "api").mkdir()
        assert self.git("rev-parse", "HEAD") == BASE

    def add_repository(self, repo: str, folder: str) -> str:
        """Give ``folder`` a commit of ``repo``, and change its text; the commit."""
        self.git("init", "-q", "-b", "main", folder=folder)
        # By which the host knows whose folder it is.
        self.git("remote", "add", "origin", f"https://github.com/{repo}.git", folder=folder)
        text = self.folder / folder / "README.md"
        text.write_text("one\n")
        self.git("add", "-A", folder=folder)
        self.git("commit", "-q", "-m", "First", folder=folder)
        text.write_text("two\n")
        return self.git("rev-parse", "HEAD", folder=folder)

    async def shell_ends(self, terminal_id: str = SHELL) -> None:
        """End the program of the first terminal, and wait until the terminal says so."""
        self.shells[0].kill()
        terminal = self.context.terminals.get(CHAT, terminal_id)
        async with asyncio.timeout(10):
            while terminal.descriptor()["state"] == "running":
                await asyncio.sleep(0.01)

    def login_ends(self) -> None:
        """End the CLI of the first sign-in as a finished login does."""
        login_ends(self.sign_ins, self.context.ephemeral_sign_ins)

    def _spawn_terminal(self, _spec: Any, *, rows: int, cols: int) -> RunningTerminalProcess:
        assert rows > 0 and cols > 0
        self.shells.append(RunningTerminalProcess())
        return self.shells[-1]

    @staticmethod
    def _export(_spec: Any, _path: str, destination: Any, *, max_bytes: int) -> int:
        """Docker's copy of a workspace that holds one file."""
        with tarfile.open(fileobj=destination, mode="w") as archive:
            entry = tarfile.TarInfo("workspace/README.md")
            entry.size = 4
            archive.addfile(entry, io.BytesIO(b"one\n"))
        assert max_bytes > 0
        return 4

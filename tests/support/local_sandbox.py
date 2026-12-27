"""A retained sandbox whose container is a folder of this machine, entered through a real process.

Only Docker is replaced: ``docker exec`` becomes a script that runs the command here, in the
directory and with the environment it was given, and fails as Docker does where that directory is
missing. The paths of the container are those of the folder, wherever they are named.
"""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, NamedTuple

from cloud_agent_host.claimed_job import ClaimedRepository
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import ACTIVATION_TMPFS, CHAT_WORKDIR
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.turn import source_preparation
from cloud_agent_host.turn.source_preparation import SourceRequest

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_DOCKER = """#!{python} -I
import os, subprocess, sys

PATHS = {paths!r}

def here(text):
    for inside, outside in PATHS:
        text = text.replace(inside, outside)
    return text

args = sys.argv[1:]
assert args.pop(0) == "exec", args
env, workdir = {{"PATH": "/usr/bin:/bin", "HOME": {home!r}}}, "/"
while args[0].startswith("--"):
    option = args.pop(0)
    if option == "--workdir":
        workdir = args.pop(0)
    elif option == "--env":
        name, given, value = args.pop(0).partition("=")
        env[name] = here(value if given else os.environ[name])
    elif option == "--user":
        args.pop(0)
    else:
        assert option == "--interactive", option
args.pop(0)  # the container
if not os.path.isdir(here(workdir)):
    print(
        "OCI runtime exec failed: exec failed: unable to start container process: chdir to cwd "
        f'("{{workdir}}") set in config.json failed: no such file or directory: unknown',
        file=sys.stderr,
    )
    sys.exit(126)
os.chdir(here(workdir))
os.execvpe(args[0], [here(arg) for arg in args], env)
"""


def local_sandbox(
    root: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[ChatSandboxManager, ChatSandboxSpec, RetainedChatBackend]:
    """A sandbox manager, spec and turn backend whose ``/workspace`` is ``workspace``."""
    root.mkdir()
    tmpfs, home = root / "tmpfs", root / "home"
    tmpfs.mkdir()
    home.mkdir()
    docker = root / "docker"
    docker.write_text(
        _DOCKER.format(
            python=sys.executable,
            home=str(home),
            paths=[(ACTIVATION_TMPFS, str(tmpfs)), (CHAT_WORKDIR, str(workspace))],
        )
    )
    docker.chmod(0o755)
    manager = ChatSandboxManager(ContainerBackend(image="img", docker_binary=str(docker)))
    current: Any = SimpleNamespace(container_id="container-one", running=True)
    monkeypatch.setattr(manager.exact, "require", lambda *_args, **_kwargs: current)
    monkeypatch.setattr(manager, "require_network", lambda *_args, **_kwargs: None)
    spec = ChatSandboxSpec(
        thread_id="athr_01", sandbox_id="asbx_01", generation=1, runtime_id="codex"
    )
    return manager, spec, RetainedChatBackend(manager, spec)


def git(*args: str, cwd: Path) -> str:
    """What Git prints for a command in ``cwd``, run as Alice without this machine's settings."""
    return subprocess.run(
        ["git", "-c", "user.name=Alice", "-c", "user.email=alice@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null"},
    ).stdout.strip()


def _origin(root: Path, repo: str) -> str:
    """Make a repository of two commits, as GitHub has it, and return the newest one."""
    path = root / f"{repo}.git"
    path.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=path)
    for text in ("one", "two"):
        (path / "README.md").write_text(f"{repo} {text}\n")
        git("add", "-A", cwd=path)
        git("commit", "-q", "-m", text, cwd=path)
    return git("rev-parse", "HEAD", cwd=path)


class LocalProject(NamedTuple):
    """A project's sandbox on this machine, as its first turn finds it once it is prepared."""

    workspace: Path
    request: SourceRequest
    manager: ChatSandboxManager
    spec: ChatSandboxSpec
    backend: RetainedChatBackend


def local_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LocalProject:
    """``org/api`` and ``org/web``, checked out by the product in ``api`` and ``web``."""
    origins = tmp_path / "origins"
    url = f"file://{origins}"
    monkeypatch.setattr(source_preparation, "repo_clone_base_url", lambda **_kwargs: url)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    repositories = tuple(
        ClaimedRepository(
            repo=f"org/{name}", mount_path=name, base_sha=_origin(origins, f"org/{name}")
        )
        for name in ("api", "web")
    )
    for entry in repositories:
        folder = str(workspace / entry.mount_path)
        source_preparation.prepare_worktree(
            workdir=folder, repo=entry.repo, base_sha=entry.base_sha, remote_base=url
        )
        source_preparation.checkout_output_branch(folder, "athr_01")
    request = SourceRequest(
        repo=None, base_sha=None, thread_id="athr_01", repositories=repositories
    )
    return LocalProject(
        workspace, request, *local_sandbox(tmp_path / "sandbox", workspace, monkeypatch)
    )

"""What a server cannot read of its own disk is never taken for missing.

The scripts run on the server's own Python, and from 3.14 on ``Path.exists`` and ``Path.is_dir``
answer False for any error. They run here in a process of their own, on this Python with those
answers and, where it is installed, on 3.14 itself.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
from tests.unit.test_compute_host_rotation_scripts import IDENTITY, INTENT, PROFILE, SOURCE

from cloud_agent.application.compute.release_inventory import require_empty
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.providers.compute.host_bootstrap import _STOP, _WIPE, SshHostBootstrap
from cloud_agent.providers.compute.keep_scripts import KEPT
from cloud_agent.providers.compute.release_scripts import _INVENTORY, _QUIESCE
from cloud_agent.providers.compute.transfer_scripts import _AUTHORIZE_TRANSFER, _PUSH

if TYPE_CHECKING:
    from pathlib import Path

HOST = IDENTITY["host"]
SNAPSHOTS = "containerd/io.containerd.snapshotter.v1.overlayfs/snapshots"
ARCHIVES = f"cloud-agent/{HOST}/sandbox-archives"

#: CI has no 3.14 and refuses skipped tests, so the second one is there only where it is installed.
PYTHONS = {"this-python": sys.executable}
if _INSTALLED := shutil.which("python3.14"):
    PYTHONS["python3.14"] = _INSTALLED

#: The disk answers with an error for one path, and for everything below it. With ``listing`` the
#: path itself is still known, and only what it contains cannot be read.
_BROKEN_DISK = """
import errno, os, pathlib
def _broken(real, below):
    def call(path='.', *args, **kwargs):
        if not isinstance(path, int):
            name = os.fspath(path)
            if name == BROKEN and not below or name.startswith(BROKEN + '/'):
                raise OSError(errno.EIO, 'Input/output error', name)
        return real(path, *args, **kwargs)
    return call
os.stat, os.lstat = _broken(os.stat, LISTING), _broken(os.lstat, LISTING)
os.listdir, os.scandir = _broken(os.listdir, False), _broken(os.scandir, False)
for _name, _answer in (('exists', os.path.exists), ('is_dir', os.path.isdir), ('is_file', os.path.isfile), ('is_symlink', os.path.islink)):
    setattr(pathlib.Path, _name, lambda path, *, _answer=_answer, **_: _answer(path))
"""

#: Answers for an empty Docker, and notes what else is called.
_TOOL = '#!/bin/sh\necho "$(basename "$0") $*" >> "$CALLS"\n'
_SUDO = f"#!/bin/sh\n[ \"$2\" = cat ] && echo '{json.dumps(IDENTITY)}'\nexit 0\n"


class Server:
    def __init__(self, root: Path, python: str) -> None:
        self.python, self.root, self.state = python, root / "deployed", root / "state"
        self.home, self.tools, self.calls = root / "home", root / "tools", root / "calls"
        for directory in (self.root, self.state, self.home / ".ssh", self.tools):
            directory.mkdir(parents=True)
        (self.root / ".compute-identity.json").write_text(json.dumps(IDENTITY))
        self.calls.touch()
        for name in ("docker", "find", "rsync"):
            self.tool(name, _TOOL)
        self.tool("systemctl", _TOOL + '[ "$1" != is-active ]\n')
        self.tool("pgrep", "#!/bin/sh\nexit 1\n")
        self.tool("sudo", _SUDO)

    def tool(self, name: str, text: str) -> None:
        (self.tools / name).write_text(text)
        (self.tools / name).chmod(0o700)

    def file(self, name: str, text: str = "the only copy") -> Path:
        path = self.state / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def run(self, script: str, broken: Path, *, listing: bool = False, **params) -> dict | None:
        """What the script answers, or None when it ends with an error."""
        disk = f"BROKEN, LISTING = {str(broken)!r}, {listing}\n{_BROKEN_DISK}"
        sent = {"root": str(self.root), "identity": IDENTITY, "project": "x", **params}
        done = subprocess.run(
            [
                self.python,
                "-c",
                disk + script.replace("/var/lib", str(self.state)),
                json.dumps(sent),
            ],
            input=b"" if script is _PUSH else b"{}",
            env={
                "PATH": f"{self.tools}:/usr/bin:/bin",
                "HOME": str(self.home),
                "CALLS": str(self.calls),
            },
            capture_output=True,
            timeout=60,
        )
        return json.loads(done.stdout) if done.returncode == 0 else None


@pytest.fixture(params=PYTHONS.values(), ids=PYTHONS)
def server(request, tmp_path) -> Server:
    return Server(tmp_path, request.param)


@pytest.mark.parametrize("listing", [False, True], ids=["itself", "its-content"])
@pytest.mark.parametrize(
    "name",
    [
        "cloud-agent",
        ARCHIVES,
        f"{ARCHIVES}/initial-uploads/one",
        f"containerd/{KEPT}",
        "hybridinference",
    ],
)
async def test_a_server_whose_files_cannot_be_read_is_not_released(server, name, listing):
    server.file(f"{name}/file")
    broken = server.state / name

    answer = server.run(_INVENTORY, broken, listing=listing)

    assert answer is not None and answer["complete"] is False
    assert answer["blocked_reasons"] == ["host_state_unreadable"]
    transport = AsyncMock()
    transport.run.return_value = json.dumps(answer)
    bootstrap = SshHostBootstrap(transport=transport, resolver=AsyncMock())
    with pytest.raises(ProviderError) as refused:
        require_empty(await bootstrap.inventory(SOURCE, PROFILE, INTENT))
    assert (refused.value.code, refused.value.retryable) == ("host_state_unreadable", False)
    assert str(broken) in str(refused.value)


def test_a_server_that_reads_everything_and_holds_nothing_is_released(server):
    answer = server.run(_INVENTORY, server.state / "elsewhere")
    assert answer is not None and answer["complete"] is True
    assert answer["orphan_state"] is False and answer["blocked_reasons"] == []


def test_a_server_without_docker_whose_files_cannot_be_read_is_not_released(server):
    server.file("docker/containers/one")
    without = "import shutil\nshutil.which = lambda _name: None\n"
    answer = server.run(without + _INVENTORY, server.state / "docker")
    assert answer is not None and answer["complete"] is False
    assert answer["blocked_reasons"] == ["host_state_unreadable"]
    assert answer["unreadable"] == str(server.state / "docker")


def test_a_deployment_that_cannot_be_read_is_left_alone(server):
    """An empty deployment directory means that no Host was ever set up there."""
    scripts = {"scan": _INVENTORY, "quiesce": _QUIESCE, "stop": _STOP, "wipe": _WIPE}
    reasons = {}
    for name, script in scripts.items():
        for broken in ("", "/.compute-identity.json"):
            answer = server.run(script, server.root.parent / f"deployed{broken}") or {}
            said = answer.get("blocked_reasons") or [answer.get("reason")]
            reasons[name, broken] = (said, server.calls.read_text())
    assert reasons == dict.fromkeys(reasons, (["deployment_identity_unreadable"], ""))


@pytest.mark.parametrize("name", ["docker", "containerd", f"cloud-agent/{HOST}"])
def test_an_old_copy_that_cannot_be_read_is_not_reported_as_wiped(server, name):
    server.file(f"{name}/file")
    answer = server.run(_WIPE, server.state / name)
    assert answer is None or answer["wiped"] is False


def test_a_mark_of_an_unclean_stop_that_cannot_be_read_counts(server):
    mark = server.root.parent / ".deployed.compute-unclean"
    mark.touch()
    answer = server.run(_STOP, mark, sandbox_manager_drain_seconds=1, lock_wait_seconds=1)
    assert answer is not None
    assert (answer["stopped"], answer["clean"]) == (True, False)


@pytest.mark.parametrize(
    "name",
    [SNAPSHOTS, f"{ARCHIVES}/checkpoints", f"{ARCHIVES}/initial-uploads", f"{ARCHIVES}/{'d' * 64}"],
)
def test_a_copy_without_what_cannot_be_read_is_not_complete(server, name):
    """The old server's files are deleted after a complete copy."""
    server.file(f"{name}/upload.json")
    (server.state / "cloud-agent-transfer").mkdir()
    params = {"address": "target", "port": 22, "user": "agent", "streams": 2, "host": HOST}
    answer = server.run(_PUSH, server.state / name, final=True, **params)
    assert answer is None or answer["copied"] is False


def test_keys_that_cannot_be_read_are_not_replaced(server):
    keys = server.home / ".ssh/authorized_keys"
    keys.write_text("ssh-ed25519 KEY the operator\n")
    params = {"source": "192.0.2.10", "key": "ssh-ed25519 NEW ca-transfer", "first": False}
    assert server.run(_AUTHORIZE_TRANSFER, keys, **params) is None
    assert keys.read_text() == "ssh-ed25519 KEY the operator\n"


async def test_a_path_the_server_could_not_have_named_is_not_shown():
    transport = AsyncMock()
    transport.run.return_value = json.dumps(
        {
            "complete": False,
            "blocked_reasons": ["host_state_unreadable"],
            "unreadable": "/var/lib/<!channel>",
        }
    )
    bootstrap = SshHostBootstrap(transport=transport, resolver=AsyncMock())
    assert (await bootstrap.inventory(SOURCE, PROFILE, INTENT)).unreadable == ""


def test_the_broken_disk_is_what_python_3_14_makes_of_it(server, tmp_path):
    """``Path.exists`` says no, although the file is there."""
    there = (
        "import json\nfrom pathlib import Path\nprint(json.dumps({'there': Path(BROKEN).exists()}))"
    )
    assert os.path.exists(tmp_path)
    assert server.run(there, tmp_path) == {"there": False}

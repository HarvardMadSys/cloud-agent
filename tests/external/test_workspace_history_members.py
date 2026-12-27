"""Save and restore a workspace that several members wrote, with real Linux UIDs in a container.

Set AGENT_PERMISSION_TEST_IMAGE to a locally available Python image. The container has no network,
no mounts and no Linux capabilities, like a member's sandbox.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_host.container.chat_sandbox import MEMBER_UID_BASE
from cloud_agent_host.member_setup.history_program import PROGRAM_PATH, STORE_PATH, program_archive

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = [pytest.mark.external, pytest.mark.timeout(120)]

_OWNER = 10001
_FIRST, _SECOND = MEMBER_UID_BASE, MEMBER_UID_BASE + 1

_PREPARE = f"""
mkdir -p /workspace /home/agent
chown {_OWNER}:{_OWNER} /workspace /home/agent
chmod 2770 /workspace
chmod 755 /home/agent
cat > {PROGRAM_PATH}
chmod 444 {PROGRAM_PATH}
"""

#: Every path with its owner's rights and contents, as one who may read them all sees it.
_STATE = r"""
import hashlib, json, os
state = {}
for folder, folders, files in os.walk("/workspace"):
    for name in folders + files:
        path = os.path.join(folder, name)
        if os.path.islink(path):
            state[path] = os.readlink(path)
        elif os.path.isdir(path):
            state[path] = "folder"
        else:
            with open(path, "rb") as handle:
                rights = os.stat(path).st_mode & 0o777
                state[path] = [rights, hashlib.sha256(handle.read()).hexdigest()]
print(json.dumps(state))
"""


class _Container:
    def __init__(self, name: str) -> None:
        self.name = name

    def exec(self, uid: int, *argv: str, stdin: bytes = b"") -> subprocess.CompletedProcess[bytes]:
        gid = 0 if uid == 0 else _OWNER
        return subprocess.run(
            ["docker", "exec", "--interactive", f"--user={uid}:{gid}", self.name, *argv],
            input=stdin,
            capture_output=True,
            timeout=60,
        )

    def shell(self, uid: int, script: str, stdin: bytes = b"") -> str:
        """Run ``script`` as an agent's commands run: what they make, the group may change."""
        done = self.exec(uid, "sh", "-ec", f"umask 002\n{script}", stdin=stdin)
        assert done.returncode == 0, done.stderr.decode()
        return done.stdout.decode()

    def history(self, command: str, **request: Any) -> dict[str, Any]:
        request |= {"command": command, "workspace": "/workspace", "store": STORE_PATH}
        done = self.exec(_OWNER, "python3", "-I", PROGRAM_PATH, json.dumps(request))
        assert done.stdout, done.stderr.decode()
        return json.loads(done.stdout)

    def state(self) -> dict[str, Any]:
        return json.loads(self.shell(_OWNER, f"python3 -I - <<'END'\n{_STATE}\nEND"))


@pytest.fixture
def container() -> Iterator[_Container]:
    image = os.environ.get("AGENT_PERMISSION_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PERMISSION_TEST_IMAGE to a local Python image")
    name = f"workspace-history-test-{uuid.uuid4().hex}"
    subprocess.run(
        [
            *("docker", "run", "--detach", "--rm", "--init", "--pull=never", f"--name={name}"),
            *("--network=none", "--security-opt=no-new-privileges", "--cap-drop=ALL"),
            # Only root's own preparation uses these; an exec as another user has none.
            *("--cap-add=CHOWN", "--cap-add=FOWNER", "--cap-add=DAC_OVERRIDE"),
            *(image, "sleep", "300"),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    try:
        made = _Container(name)
        made.shell(0, _PREPARE, stdin=program_archive())
        yield made
    finally:
        subprocess.run(
            ["docker", "rm", "--force", "--volumes", name], capture_output=True, timeout=30
        )


def test_the_files_of_two_members_come_back(container: _Container) -> None:
    container.shell(
        _FIRST,
        """
        cd /workspace
        mkdir -p src/deep
        echo one > src/a.py
        echo two > src/deep/b.py
        printf '#!/bin/sh\\n' > run.sh; chmod 775 run.sh
        head -c 3000000 /dev/zero > large.bin
        ln -s src/a.py link
        """,
    )
    container.shell(_SECOND, "cd /workspace; echo three > second.txt; echo x > src/second.py")
    before = container.state()
    first = container.history("capture")
    assert first["files"] == 6

    container.shell(
        _SECOND,
        """
        cd /workspace
        echo changed > src/a.py
        rm -r src/deep link
        mkdir link; echo new > link/inside
        head -c 3000000 /dev/zero | tr '\\0' 1 > large.bin
        rm run.sh
        """,
    )
    after = container.state()
    preview = container.history("compare", point=first["point"])
    done = container.history("restore", point=first["point"], id="r1")
    assert done["unequal"] == done["unkept"] == []
    assert {name: preview[name] for name in ("returns", "changes", "goes")} == {
        name: done[name] for name in ("returns", "changes", "goes")
    }
    assert container.state() == before

    # Both members can go on with every file the restore made.
    container.shell(_FIRST, "cd /workspace; echo more >> src/deep/b.py; echo more >> second.txt")
    container.shell(_SECOND, "cd /workspace; rm src/deep/b.py; rmdir src/deep")

    back = container.history("restore", point=done["before"], id="r2")
    assert back["unequal"] == []
    assert container.state() == after


def test_a_folder_only_its_owner_may_change_stops_a_restore_before_it_starts(
    container: _Container,
) -> None:
    container.shell(_FIRST, "cd /workspace; mkdir own; echo 1 > own/a; echo 1 > b; chmod 755 own")
    point = container.history("capture")["point"]
    container.shell(_FIRST, "cd /workspace; echo 2 > own/a; echo 2 > b")
    state = container.state()
    refused = container.history("restore", point=point)
    assert (refused["error"], refused["path"]) == ("not_writable", "own")
    assert container.state() == state


def test_no_member_reads_the_history(container: _Container) -> None:
    container.shell(_FIRST, "echo 1 > /workspace/a")
    container.history("capture")
    assert container.exec(_FIRST, "ls", STORE_PATH).returncode != 0
    assert container.exec(_OWNER, "ls", STORE_PATH).returncode == 0

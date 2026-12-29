"""Save and restore a workspace that several members wrote, with real Linux UIDs in a container.

Set AGENT_PERMISSION_TEST_IMAGE to a locally available Python image. The container has no network,
no mounts and no Linux capabilities, like a member's sandbox.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.member_setup import history_program
from cloud_agent_host.member_setup.history_program import (
    PROGRAM_PATH,
    STORE_PATH,
    history_answer,
    program_archive,
    run_history,
)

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

    def exec_capture(
        self,
        _spec: Any,
        argv: list[str],
        *,
        user_uid: int = _OWNER,
        input_bytes: bytes = b"",
        **_: Any,
    ) -> subprocess.CompletedProcess[bytes]:
        """The manager's part, for the host's own code."""
        return self.exec(user_uid, *argv, stdin=input_bytes)

    def history(self, command: str, **request: Any) -> dict[str, Any]:
        """What the host gets when it runs ``command``."""
        manager: Any = SimpleNamespace(
            backend=SimpleNamespace(runtime=None, gid=_OWNER), exec_capture=self.exec_capture
        )
        manager.commands = manager
        return history_answer(
            lambda: run_history(
                manager,
                None,  # type: ignore[arg-type]
                command,
                seconds=30,
                expected_container_id="",
                **request,
            )
        )

    def rights(self, *folders: str) -> list[str]:
        """What each of ``folders`` lets its owner, its group and the others do."""
        modes = self.shell(0, f"cd /workspace; stat -c %a {' '.join(folders)}").split()
        return [mode[-3:] for mode in modes]

    def state(self) -> dict[str, Any]:
        return json.loads(self.shell(_OWNER, f"python3 -I - <<'END'\n{_STATE}\nEND"))


@pytest.fixture
def container(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Container]:
    image = os.environ.get("AGENT_PERMISSION_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PERMISSION_TEST_IMAGE to a local Python image")
    # The program is put there by _PREPARE.
    monkeypatch.setattr(history_program, "install_once", lambda *_args: None)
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


def _as_owners_see(state: dict[str, Any]) -> dict[str, Any]:
    """``state`` without the group's rights to a file, which a restore makes those of its owner."""
    return {
        path: [found[0] & 0o700, found[1]] if isinstance(found, list) else found
        for path, found in state.items()
    }


def test_folders_only_their_own_member_may_change_come_back_too(container: _Container) -> None:
    container.shell(
        _FIRST,
        """
        mkdir -p /tmp/project/src/deep
        cd /tmp/project; echo one > src/a.py; echo two > src/deep/b.py; echo three > c
        chmod 755 . src src/deep
        tar cf /tmp/project.tar -C /tmp project
        cd /workspace
        umask 022
        tar xf /tmp/project.tar
        mkdir untouched; echo 1 > untouched/a
        """,
    )
    container.shell(
        _SECOND,
        """
        cd /workspace
        cp -r /tmp/project copied; chmod -R g-w copied
        mkdir sticky; echo 1 > sticky/a; chmod 1777 sticky
        odd=$(printf 'odd \\377 name'); mkdir "$odd"; echo 1 > "$odd/a"; chmod 555 "$odd"
        """,
    )
    before = _as_owners_see(container.state())
    point = container.history("capture")["point"]
    container.shell(
        _FIRST, "cd /workspace; echo x > project/src/a.py; rm -r project/src/deep; echo x > new"
    )
    container.shell(
        _SECOND,
        """
        cd /workspace
        echo x > copied/src/deep/b.py; rm copied/c; echo 2 > sticky/a
        odd=$(printf 'odd \\377 name')
        chmod 755 "$odd"; echo 2 > "$odd/a"; chmod 555 "$odd"
        mkdir -p made/by/second; echo x > made/by/second/file; chmod -R g-w made
        """,
    )
    after = _as_owners_see(container.state())

    done = container.history("restore", point=point, id="r1")
    assert (done.get("error"), done["unequal"], done["unkept"]) == (None, [], [])
    assert _as_owners_see(container.state()) == before
    # Only what the restore had to change was opened.
    assert container.rights("project/src", "copied/src/deep", "untouched", "copied/src") == [
        *("775", "775", "755", "755")
    ]

    back = container.history("restore", point=done["before"], id="r2")
    assert (back.get("error"), back["unequal"]) == (None, [])
    assert _as_owners_see(container.state()) == after


def test_a_folder_of_nobody_the_host_runs_stops_a_restore_before_it_starts(
    container: _Container,
) -> None:
    container.shell(_FIRST, "cd /workspace; mkdir own; echo 1 > own/a; echo 1 > b; chmod 755 own")
    container.shell(0, "cd /workspace; umask 022; mkdir root; echo 1 > root/a")
    point = container.history("capture")["point"]
    container.shell(_FIRST, "cd /workspace; echo 2 > own/a; echo 2 > b")
    container.shell(0, "echo 2 > /workspace/root/a")
    state = container.state()
    refused = container.history("restore", point=point)
    assert (refused["error"], refused["path"]) == ("not_writable", "root")
    assert container.state() == state
    assert container.rights("own", "root") == ["755", "755"]


def test_a_member_opens_only_its_own_folders_and_none_through_a_link(container: _Container) -> None:
    container.shell(
        _FIRST,
        """
        mkdir -p /tmp/elsewhere/deep; chmod 755 /tmp/elsewhere /tmp/elsewhere/deep
        cd /workspace
        mkdir -p mine; chmod 755 mine
        # What a folder of the list became meanwhile.
        ln -s /tmp/elsewhere swapped; ln -s mine inside; echo 1 > file; chmod 644 file
        """,
    )
    container.shell(_SECOND, "cd /workspace; mkdir -p theirs; chmod 755 theirs")
    asked = ["mine/../theirs", "theirs", "swapped", "swapped/deep", "file", "gone", "../tmp"]
    request = json.dumps({"command": "open", "workspace": "/workspace"})

    def open_as(uid: int, folders: list[str]) -> Any:
        done = container.exec(
            uid, "python3", "-I", PROGRAM_PATH, request, stdin=json.dumps(folders).encode()
        )
        return json.loads(done.stdout)

    assert open_as(_FIRST, [*asked, "inside"]) == {"opened": 0}
    unchanged = ("mine", "theirs", "/tmp/elsewhere", "/tmp/elsewhere/deep", "file")
    assert container.rights(*unchanged) == ["755", "755", "755", "755", "644"]
    assert open_as(0, ["mine"])["error"] == "unsupported"
    assert open_as(_FIRST, ["mine"]) == {"opened": 1}
    assert container.rights("mine", "theirs") == ["775", "755"]


def test_no_member_reads_the_history(container: _Container) -> None:
    container.shell(_FIRST, "echo 1 > /workspace/a")
    container.history("capture")
    assert container.exec(_FIRST, "ls", STORE_PATH).returncode != 0
    assert container.exec(_OWNER, "ls", STORE_PATH).returncode == 0

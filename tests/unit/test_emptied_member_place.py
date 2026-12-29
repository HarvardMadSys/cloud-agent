"""What a chat finds in the place that a deleted chat had: nothing of that one.

The programs run as they do in a sandbox, on directories of this host.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from cloud_agent_host.member_setup.member_homes import empty_place_steps, member_home
from cloud_agent_host.member_setup.member_preparation import REQUEST_ENV, RUNNER

_SKELETON = {path.name for path in Path("/etc/skel").iterdir()}


class _Place:
    """A member's home and the collections of private agent homes, as an earlier chat left them."""

    def __init__(self, root: Path) -> None:
        self.root, self.home = root, root / "home"
        self.workspace = root / "workspace"
        self.collections = [
            root / f"agent-state/{runtime}-homes" for runtime in ("codex", "opencode", "kilo")
        ]
        for directory in (self.home / ".ssh", self.workspace, *self.collections):
            directory.mkdir(parents=True)
        (self.home / ".gitconfig").touch()
        (self.home / ".ssh/config").touch()
        (self.workspace / "main.py").touch()

    def programs(self, **changes: str) -> list[list[str]]:
        """The programs of both steps, on these directories, with ``changes`` to their text."""
        programs = []
        for step in empty_place_steps(2):
            argv = [
                part.replace(member_home(2), str(self.home)).replace(
                    "/agent-state/", f"{self.root}/agent-state/"
                )
                for part in step.argv
            ]
            for old, new in changes.items():
                argv[3] = argv[3].replace(old, new)
            programs.append([sys.executable, *argv[1:]])
        return programs

    def empty(self, before: str = "", limit: int | None = None) -> list[int | None]:
        """Run the steps as one queue, each after ``before``; their exit statuses."""
        programs = self.programs(
            **{} if limit is None else {"signal.alarm(50)": f"signal.alarm({limit})"}
        )
        queue = [
            {
                "argv": [*argv[:3], before + argv[3], *argv[4:]],
                "input": None,
                "timeout": step.timeout_s,
                "reaps": False,
                "soft": bool(step.soft),
                "retry": None,
            }
            for argv, step in zip(programs, empty_place_steps(2), strict=True)
        ]
        ran = subprocess.run(
            [sys.executable, "-I", "-c", RUNNER],
            env={**os.environ, REQUEST_ENV: json.dumps(queue)},
            capture_output=True,
            timeout=60,
            check=False,
        )
        reports = [json.loads(line) for line in ran.stdout.splitlines()]
        self.said = [base64.b64decode(report["stderr"]).decode() for report in reports]
        return [report["status"] for report in reports]

    def in_home(self) -> set[str]:
        return {path.name for path in self.home.iterdir()}

    def set_aside(self) -> list[Path]:
        return [path for path in self.home.iterdir() if path.name.startswith(".earlier-chat-")]


@pytest.fixture
def place(tmp_path: Path) -> _Place:
    return _Place(tmp_path)


def test_nothing_of_the_earlier_chat_is_left(place: _Place) -> None:
    cache = place.home / "go/pkg/mod"
    cache.mkdir(parents=True)
    for number in range(50):
        (cache / str(number)).mkdir()
        (cache / str(number) / "a.go").touch()
        (cache / str(number)).chmod(0o555)
    cache.chmod(0o555)
    # It may have run any of the CLIs, and named its files as it liked.
    for collection in place.collections:
        (collection / "earlier").mkdir()
        (collection / ".hidden").mkdir()
    for name in ("-rf", "with\na line", "..more", ".earlier-chat-planted"):
        (place.home / name).touch()

    assert place.empty() == [0, 0], place.said

    assert place.in_home() == _SKELETON
    assert place.home.stat().st_mode & 0o777 == 0o700
    assert [list(collection.iterdir()) for collection in place.collections] == [[], [], []]


def test_a_link_goes_and_not_what_it_leads_to(place: _Place) -> None:
    (place.home / "work").symlink_to(place.workspace)
    (place.home / ".earlier-chat-work").symlink_to(place.workspace)
    (place.home / "gone").symlink_to(place.root / "nothing")
    (place.home / ".ssh/work").symlink_to(place.workspace)
    (place.collections[0] / "work").symlink_to(place.workspace)

    assert place.empty() == [0, 0], place.said

    assert place.in_home() == _SKELETON
    assert list(place.collections[0].iterdir()) == []
    assert (place.workspace / "main.py").exists()
    assert (place.workspace.stat().st_mode & 0o777) != 0o700


def test_a_slow_removal_ends_in_time_and_leaves_the_next_chat_alone(place: _Place) -> None:
    """Its rest is out of the way at once, and gone once the place is emptied again."""
    for number in range(100):
        (place.home / ".ssh" / str(number)).touch()
    slow = (
        "import os, time; unlink = os.unlink\n"
        "def slowly(*args, **kwargs): time.sleep(0.1); unlink(*args, **kwargs)\n"
        "os.unlink = slowly\n"
    )

    assert place.empty(slow, limit=1) == [0, -14]

    [aside] = place.set_aside()
    assert place.in_home() == {*_SKELETON, aside.name}
    left = sum(len(files) for _, _, files in os.walk(aside))
    (place.home / ".gitconfig").write_text("the next chat's")
    assert 0 < left < 102
    # No process of it goes on.
    listed = subprocess.run(
        ["pgrep", "-f", str(place.home)], capture_output=True, timeout=30, check=False
    )
    assert listed.stdout == b""

    (place.home / ".gitconfig").unlink()
    assert place.empty() == [0, 0], place.said
    assert place.in_home() == _SKELETON


def test_a_directory_of_an_image_layer_is_removed_where_it_is(place: _Place) -> None:
    (place.home / ".ssh/keys").mkdir()
    (place.home / ".ssh/keys").chmod(0o555)
    overlay = (
        "import errno, os; rename = os.rename\n"
        "def renamed(old, new):\n"
        "    if os.path.isdir(old): raise OSError(errno.EXDEV, 'Invalid cross-device link')\n"
        "    rename(old, new)\n"
        "os.rename = renamed\n"
    )

    assert place.empty(overlay) == [0, 0], place.said

    assert place.in_home() == _SKELETON


def test_a_place_that_keeps_earlier_settings_is_not_given_away(place: _Place) -> None:
    refuses = "import os\ndef rename(*_): raise PermissionError('no')\nos.rename = rename\n"

    assert place.empty(refuses) == [1]

    assert "PermissionError" in place.said[0]


def test_a_home_that_is_a_link_is_refused(place: _Place) -> None:
    place.home.rename(place.root / "elsewhere")
    place.home.symlink_to(place.root / "elsewhere")

    assert place.empty() == [1]

    assert (place.root / "elsewhere/.gitconfig").exists()

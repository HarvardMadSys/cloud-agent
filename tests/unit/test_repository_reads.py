"""The reads plugin records, per test file, what it read of docs/ and the web app.

CI's full runs load it so `scripts/ci_affected.py readers-check` can fail when
a test file reads either directory and a docs- or web-only pull request would
skip it. What it misses, that check misses, so what counts as a read is
pinned here.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.support import repository_reads as reads

ROOT = reads.ROOT
OWNER = "tests/unit/test_example.py"


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, str]]:
    """A fresh record, attributed to one test file, apart from any real session's."""
    found: dict[str, dict[str, str]] = {}
    monkeypatch.setattr(reads, "_reads", found)
    monkeypatch.setattr(reads, "_current", [OWNER])
    return found


@pytest.mark.parametrize(
    "path",
    [
        ROOT / "docs/developer/development.md",
        ROOT / "apps/frontend/src/middleware.ts",
        os.fsencode(ROOT / "docs/index.md"),
        ROOT / "docs",
    ],
)
def test_opening_a_file_there_is_a_read(recorded: dict, path: object) -> None:
    reads._audit("open", (path, "r", 0))
    assert recorded == {OWNER: {"opens": reads._inside(path)}}


@pytest.mark.parametrize(
    "path",
    [
        ROOT / "apps/backend/cloud_agent/__init__.py",
        ROOT / "apps/frontend/node_modules/react/index.js",
        ROOT / "docsite/index.md",
        Path("/etc/hosts"),
        3,
        None,
    ],
)
def test_other_opens_are_not(recorded: dict, path: object) -> None:
    reads._audit("open", (path, "r", 0))
    assert recorded == {}


@pytest.mark.parametrize(
    ("event", "directory"),
    [
        ("os.listdir", ROOT),
        ("os.scandir", ROOT / "apps"),
        ("glob.glob", ROOT / "docs/developer"),
        ("glob.glob/2", ROOT),
    ],
)
def test_listing_them_or_a_directory_above_them_is_a_read(
    recorded: dict, event: str, directory: Path
) -> None:
    reads._audit(event, (str(directory),))
    assert recorded == {OWNER: {"lists": reads._inside(directory)}}


def test_the_import_system_listing_the_root_is_not() -> None:
    """In a process of its own, since an audit hook cannot be removed."""
    script = f"""
import importlib.metadata, os, sys
from importlib.machinery import FileFinder
from tests.support import repository_reads as reads
sys.addaudithook(reads._audit)
reads._current[0] = {OWNER!r}
FileFinder(str(reads.ROOT)).find_spec("absent")
importlib.metadata.MetadataPathFinder.invalidate_caches()
list(importlib.metadata.distributions(name="absent", path=[str(reads.ROOT)]))
assert reads._reads == {{}}, reads._reads
os.listdir(reads.ROOT)
assert reads._reads == {{{OWNER!r}: {{"lists": "."}}}}, reads._reads
"""
    subprocess.run([sys.executable, "-c", script], cwd=ROOT, check=True)


def test_listing_other_directories_is_not(recorded: dict) -> None:
    reads._audit("os.listdir", (str(ROOT / "apps/backend"),))
    reads._audit("os.scandir", (str(ROOT / "tests/unit"),))
    reads._audit("os.listdir", ("/usr",))
    assert recorded == {}


def test_git_in_the_working_tree_is_a_read(recorded: dict) -> None:
    reads._audit("subprocess.Popen", ("git", ["git", "ls-files", "-z"], str(ROOT), None))
    assert recorded == {OWNER: {"runs": "git ls-files -z"}}


@pytest.mark.parametrize(
    ("command", "cwd"),
    [
        (["git", "-C", str(ROOT), "ls-files"], "/elsewhere"),
        (["git", "-C", "/elsewhere", "-C", str(ROOT), "grep", "x"], "/elsewhere"),
        (["git", "-C", "docs", "grep", "x"], str(ROOT)),
        (["git", "-c", "core.quotePath=false", "-C", str(ROOT), "log"], "/elsewhere"),
        (["git", "--git-dir", str(ROOT / ".git"), "show", "HEAD:docs"], "/elsewhere"),
        (["git", f"--work-tree={ROOT}", "status"], "/elsewhere"),
        (["git", "grep", "-C", "3", "x"], str(ROOT)),
        (["/bin/sh", "-c", f"git -C {ROOT} ls-files"], "/elsewhere"),
    ],
)
def test_git_pointed_at_the_working_tree_is_a_read(
    recorded: dict, command: list[str], cwd: str
) -> None:
    reads._audit("subprocess.Popen", (command[0], command, cwd, None))
    assert list(recorded) == [OWNER]
    assert recorded[OWNER]["runs"].startswith("git ")


def test_a_shell_command_running_git_there_is_a_read(
    recorded: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir("/")
    reads._audit("os.system", (f"git -C '{ROOT}' ls-files -z".encode(),))
    assert recorded == {OWNER: {"runs": f"git -C {ROOT} ls-files -z"}}


@pytest.mark.parametrize(
    "command",
    [
        ["bash", str(ROOT / "deploy/host/setup.sh")],
        ["git", "-C", "/elsewhere", "status"],
        ["git", "-c", "user.name=x", "-C", "/elsewhere", "log"],
        ["git", "-C", "/elsewhere", "--git-dir=.git", "--work-tree", ".", "status"],
        ["git", "init", "--quiet", "/elsewhere"],
        ["git", "-C", str(ROOT), "clone", "https://example.org/x.git", "/elsewhere"],
    ],
)
def test_other_processes_are_not(recorded: dict, command: list[str]) -> None:
    reads._audit("subprocess.Popen", (command[0], command, str(ROOT), None))
    assert recorded == {}


def test_a_process_that_names_them_is_a_read(recorded: dict) -> None:
    reads._audit("subprocess.Popen", ("rg", ["rg", "x", "docs/"], "/elsewhere", None))
    reads._audit("os.system", (b"cat apps/frontend/package.json",))
    assert recorded == {OWNER: {"runs": "rg x docs/"}}


def test_a_read_outside_any_test_file_belongs_to_none(monkeypatch: pytest.MonkeyPatch) -> None:
    found: dict = {}
    monkeypatch.setattr(reads, "_reads", found)
    monkeypatch.setattr(reads, "_current", [None])
    reads._audit("open", (ROOT / "docs/index.md", "r", 0))
    assert found == {}


def test_collection_and_each_test_are_attributed_to_their_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current: list[str | None] = [None]
    monkeypatch.setattr(reads, "_current", current)
    reads.pytest_collectstart(SimpleNamespace(path=ROOT / OWNER))  # type: ignore[arg-type]
    assert current == [OWNER]
    reads.pytest_collectreport(SimpleNamespace())  # type: ignore[arg-type]
    assert current == [None]
    reads.pytest_collectstart(SimpleNamespace(path=ROOT / "tests/unit"))  # type: ignore[arg-type]
    assert current == [None], "the walk between modules is nobody's"

    protocol = reads.pytest_runtest_protocol(SimpleNamespace(path=ROOT / OWNER))  # type: ignore[arg-type]
    next(protocol)
    assert current == [OWNER]
    with pytest.raises(StopIteration):
        protocol.send(None)
    assert current == [None]


def test_each_process_writes_its_own_record(
    monkeypatch: pytest.MonkeyPatch, recorded: dict, tmp_path: Path
) -> None:
    reads._audit("open", (ROOT / "docs/index.md", "r", 0))
    monkeypatch.setenv(reads.OUTPUT_ENV, str(tmp_path / "reads"))
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw3")
    reads.pytest_sessionfinish(SimpleNamespace())  # type: ignore[arg-type]
    (written,) = (tmp_path / "reads").iterdir()
    assert written.name == f"reads-gw3-{os.getpid()}.json"
    assert json.loads(written.read_text()) == {OWNER: {"opens": "docs/index.md"}}


def test_without_a_directory_nothing_is_written(
    monkeypatch: pytest.MonkeyPatch, recorded: dict, tmp_path: Path
) -> None:
    monkeypatch.delenv(reads.OUTPUT_ENV, raising=False)
    monkeypatch.chdir(tmp_path)
    reads.pytest_sessionfinish(SimpleNamespace())  # type: ignore[arg-type]
    assert list(tmp_path.iterdir()) == []

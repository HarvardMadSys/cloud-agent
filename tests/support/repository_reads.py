"""Record which test files read the docs or the web app.

A pull request whose changes are all under ``docs/`` or ``apps/frontend/``
runs only the test files listed in ``tests/reads_docs_or_web.txt`` from the
default tier. Every other test file there imports and reads backend code, which
such a change leaves as it was. The list is only right while it names every
test file that reads those directories, so CI's full runs load this plugin:

    uv run pytest -p tests.support.repository_reads ...

and ``scripts/ci_affected.py readers-check`` then fails the job when a test
file that is not listed did one of these, while it was collected or ran:

- opened a file under ``docs/`` or ``apps/frontend/``;
- listed one of those directories, or the repository root or ``apps/``, which
  show their entries as they come and go;
- started git in the repository's working tree, from there or with `-C`,
  `--git-dir` or `--work-tree` naming it, which reads every tracked file; or a
  process whose arguments name one of those directories. The process's own
  reads are not seen here.

A read through a helper, a fixture or backend code counts for the test file
that caused it. Python raises no audit event for a bare ``stat``, so a test
that only checks whether such a path exists is not seen here, and neither is a
child process that reads them without naming them; ``scripts/ci_affected.py``
also selects every test file whose source names one of the two directories.
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import Generator

ROOT = Path(__file__).resolve().parents[2]
#: Where each pytest process writes what it saw, one JSON file per process.
OUTPUT_ENV = "REPOSITORY_READS_DIR"
#: What such a pull request changes, relative to the repository root.
WATCHED = re.compile(r"^(?:docs|apps/frontend)(?:/|$)")
#: Directories whose listing shows what is in those two.
ANCESTORS = frozenset({".", "apps"})
#: Neither the repository's files nor anything a change to it can reach.
UNTRACKED = re.compile(
    r"^(?:\.git|\.venv|apps/frontend/node_modules)(?:/|$)|(?:^|/)__pycache__(?:/|$)"
)

_ROOT = str(ROOT)
_PREFIX = _ROOT + os.sep
_LISTINGS = frozenset({"os.listdir", "os.scandir", "glob.glob", "glob.glob/2"})
#: The import system and `importlib.metadata` list a directory on `sys.path` again
#: whenever an entry in it came or went, inside whichever test imports or looks up
#: a package next. No test asked for that.
_IMPORT_SYSTEM = frozenset(
    {"<frozen importlib._bootstrap_external>", str(importlib.metadata.__file__)}
)
_PROCESSES = frozenset({"subprocess.Popen", "os.posix_spawn", "os.system"})
#: Git's global options that take a path, and the others that take a value.
_GIT_PATH_OPTIONS = frozenset({"-C", "--git-dir", "--work-tree"})
_GIT_VALUE_OPTIONS = frozenset({"-c", "--namespace", "--config-env", "--super-prefix"})

_current: list[str | None] = [None]
_reads: dict[str, dict[str, str]] = {}


def _inside(path: object) -> str | None:
    """The repository-relative form of ``path``, if it is inside the repository."""
    if path is None or isinstance(path, int):
        return None
    try:
        text = os.fsdecode(path)  # type: ignore[arg-type]
    except TypeError:
        return None
    if not os.path.isabs(text):
        text = os.path.join(os.getcwd(), text)
    text = os.path.normpath(text)
    if text == _ROOT:
        return "."
    if not text.startswith(_PREFIX):
        return None
    relative = text[len(_PREFIX) :].replace(os.sep, "/")
    return None if UNTRACKED.search(relative) else relative


def _record(why: str, what: str) -> None:
    owner = _current[0]
    if owner is not None:
        _reads.setdefault(owner, {}).setdefault(why, what)


def _audit(event: str, args: tuple[Any, ...]) -> None:
    # Called for every audit event in the process, imports included: it has to
    # return quickly for everything it does not look at.
    if event == "open":
        relative = _inside(args[0])
        if relative is not None and WATCHED.search(relative):
            _record("opens", relative)
    elif event in _LISTINGS:
        if sys._getframe(1).f_code.co_filename in _IMPORT_SYSTEM:
            return
        relative = _inside(args[0] if args else ".")
        if relative is not None and (relative in ANCESTORS or WATCHED.search(relative)):
            _record("lists", relative)
    elif event in _PROCESSES:
        _process(event, args)


def _git_in_repository(words: list[str], cwd: str) -> bool:
    """Whether a git command line works on this repository's tree.

    Git's options before the subcommand move it: each `-C` to a directory
    relative to the last, `--git-dir` and `--work-tree` to theirs. `init` and
    `clone` make a repository of their own.
    """
    if not words or os.path.basename(words[0]) != "git":
        return False
    directory = cwd
    trees = []
    index = 1
    while index < len(words) and words[index].startswith("-"):
        option, _, value = words[index].partition("=")
        if option in _GIT_PATH_OPTIONS and not value and index + 1 < len(words):
            index += 1
            value = words[index]
        elif option in _GIT_VALUE_OPTIONS and not value:
            index += 1
        if option == "-C":
            directory = os.path.join(directory, value)
        elif option in _GIT_PATH_OPTIONS:
            trees.append(value)
        index += 1
    if index < len(words) and words[index] in {"init", "clone"}:
        return False
    places = [directory, *(os.path.join(directory, tree) for tree in trees)]
    # Its .git directory included: git reads the repository's files from there.
    return any(
        os.path.normpath(place) == _ROOT or os.path.normpath(place).startswith(_PREFIX)
        for place in places
    )


def _words(command: object) -> list[str]:
    """A command line as its words, a shell's `-c` script split as well."""
    if isinstance(command, (list, tuple)):
        words = [os.fsdecode(word) for word in command]
    else:
        words = [os.fsdecode(command) if isinstance(command, bytes) else str(command)]
    if len(words) == 3 and os.path.basename(words[0]) in {"sh", "bash"} and words[1] == "-c":
        words = words[2:]
    if len(words) == 1:
        try:
            return shlex.split(words[0])
        except ValueError:
            return words
    return words


def _process(event: str, args: tuple[Any, ...]) -> None:
    words = _words(args[0] if event == "os.system" else args[1])
    cwd = args[2] if event == "subprocess.Popen" else None
    text = " ".join(words)
    named = "docs/" in text or "apps/frontend" in text
    where = os.fsdecode(cwd) if cwd is not None else os.getcwd()
    if named or _git_in_repository(words, where):
        _record("runs", text[:200])


def pytest_configure(config: pytest.Config) -> None:
    sys.addaudithook(_audit)


def pytest_collectstart(collector: pytest.Collector) -> None:
    # A test module's own code runs while it is collected. pytest's walk of the
    # test directories between modules is nobody's.
    path = getattr(collector, "path", None)
    _current[0] = _inside(path) if path is not None and path.suffix == ".py" else None


def pytest_collectreport(report: pytest.CollectReport) -> None:
    _current[0] = None


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item: pytest.Item) -> Generator[None, object, object]:
    _current[0] = _inside(item.path)
    try:
        return (yield)
    finally:
        _current[0] = None


def pytest_sessionfinish(session: pytest.Session) -> None:
    directory = os.environ.get(OUTPUT_ENV)
    if not directory:
        return
    name = os.environ.get("PYTEST_XDIST_WORKER", "main")
    target = Path(directory) / f"reads-{name}-{os.getpid()}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(_reads, indent=1, sort_keys=True))

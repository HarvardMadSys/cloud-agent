"""The fixed first commit of a temporary workspace, a conversation without a repository.

The Git panel, changed files and Fork all compare against a base, so it starts
from one empty commit. Its bytes are fixed, so the control plane knows its id at
admission and a rebuilt workspace has the same one.
"""

from __future__ import annotations

import hashlib

#: Git's empty tree, the same object in every SHA-1 repository.
EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

#: The name a new GitHub repository uses, so ``git push -u origin main`` works
#: later.
TEMPORARY_WORKSPACE_BRANCH = "main"

TEMPORARY_WORKSPACE_COMMIT_MESSAGE = "Start temporary workspace"

#: Caches and installed dependencies, which a temporary workspace has no ``.gitignore`` to keep out
#: of its changes. Its ``.git/info/exclude`` lists them for the agent's own Git, and the host's Git
#: view applies them whatever that file holds. Build output such as ``dist/`` may be the work
#: itself, so it stays listed.
TEMPORARY_WORKSPACE_IGNORES = (
    "__pycache__/",
    "*.py[cod]",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
    ".venv/",
    "node_modules/",
)

_NAME = "Cloud Agent"
_EMAIL = "cloud-agent@localhost"
# 2026-10-14T00:00:00Z; any fixed instant would do.
_DATE = "1791936000 +0000"


def temporary_workspace_commit_env() -> dict[str, str]:
    """The environment under which ``git commit-tree`` writes exactly this commit."""
    return {
        "GIT_AUTHOR_NAME": _NAME,
        "GIT_AUTHOR_EMAIL": _EMAIL,
        "GIT_AUTHOR_DATE": _DATE,
        "GIT_COMMITTER_NAME": _NAME,
        "GIT_COMMITTER_EMAIL": _EMAIL,
        "GIT_COMMITTER_DATE": _DATE,
    }


def _commit_object() -> bytes:
    """The commit's content as Git stores it; ``commit-tree -m`` ends the message with a newline."""
    signature = f"{_NAME} <{_EMAIL}> {_DATE}"
    return (
        f"tree {EMPTY_TREE_SHA}\n"
        f"author {signature}\n"
        f"committer {signature}\n"
        "\n"
        f"{TEMPORARY_WORKSPACE_COMMIT_MESSAGE}\n"
    ).encode()


def _object_id(body: bytes) -> str:
    return hashlib.sha1(b"commit %d\0" % len(body) + body, usedforsecurity=False).hexdigest()


TEMPORARY_WORKSPACE_BASE_SHA = _object_id(_commit_object())

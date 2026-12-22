"""Bounded Git views for a retained workspace.

The lightweight view fingerprints names, Git object identities and filesystem metadata, so
the browser can invalidate its on-demand full view without paying for the patch and log.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from cloud_agent_host.manager_api.workspace_commands import (
    DEFAULT_COMMAND_TIMEOUT_S,
    MAX_COMMAND_OUTPUT_BYTES,
    _run_sandbox,
)

if TYPE_CHECKING:
    from pathlib import Path

    from cloud_agent_host.container.sandbox import SandboxBackend

COMMIT_SHA = re.compile(r"^[0-9a-fA-F]{7,64}$")

# Git reads the member-writable repository configuration. These overrides disable every
# configured command the read-only views do not need.
GIT_VIEW_ENV = {
    "GIT_CONFIG_COUNT": "3",
    "GIT_CONFIG_KEY_0": "core.fsmonitor",
    "GIT_CONFIG_VALUE_0": "",
    "GIT_CONFIG_KEY_1": "core.hooksPath",
    "GIT_CONFIG_VALUE_1": "/dev/null",
    "GIT_CONFIG_KEY_2": "log.showSignature",
    "GIT_CONFIG_VALUE_2": "false",
    "GIT_ALLOW_PROTOCOL": "",
}

# Filter names are repository-controlled, so neutralize them after discovery. Only Git LFS's
# canonical driver stays: a smudged file must compare equal to its committed pointer.
NEUTRALIZE_GIT_FILTERS = """set -f; IFS='
'; n="${GIT_CONFIG_COUNT:-0}"
for key in $(git config --name-only --get-regexp '^(filter|lfs[.]extension)[.]'); do
  value=$(git config --get "$key")
  case "$key=$value" in
    'filter.lfs.clean=git-lfs clean -- %f') continue ;;
    'filter.lfs.smudge=git-lfs smudge -- %f'|'filter.lfs.smudge=git-lfs smudge --skip -- %f')
      continue ;;
    'filter.lfs.process=git-lfs filter-process'|'filter.lfs.process=git-lfs filter-process --skip')
      continue ;;
  esac
  export "GIT_CONFIG_KEY_$n=$key" "GIT_CONFIG_VALUE_$n="
  n=$((n + 1))
done
export GIT_CONFIG_COUNT="$n"; unset IFS; set +f
"""


def _status_view(status_text: str) -> tuple[str, list[dict[str, str]]]:
    """Decode porcelain ``-z`` records, keeping destination paths exact."""
    records = status_text.split("\0")
    branch = ""
    if records and records[0].startswith("## "):
        branch = records.pop(0)[3:].split("...", 1)[0]
    changes: list[dict[str, str]] = []
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if len(record) < 4:
            continue
        code = record[:2]
        changes.append({"code": code, "path": record[3:]})
        # Under -z, rename/copy destinations precede a second original-path record.
        if "R" in code or "C" in code:
            index += 1
    return branch, changes


def _raw_changes(raw_text: str) -> list[dict[str, str]]:
    """Decode base-relative ``--raw -z`` records."""
    records = raw_text.split("\0")
    changes: list[dict[str, str]] = []
    index = 0
    while index < len(records):
        header = records[index]
        index += 1
        fields = header.split()
        if len(fields) < 5 or not fields[0].startswith(":") or index >= len(records):
            continue
        status = fields[-1]
        path = records[index]
        index += 1
        if status.startswith(("R", "C")):
            if index >= len(records):
                continue
            path = records[index]
            index += 1
        changes.append({"code": f"{status[0]} ", "path": path})
    return changes


def _revision_commands(target: str, separator: str) -> str:
    """Write a content-sensitive but patch-free fingerprint transcript."""
    return (
        "git rev-parse --verify HEAD; revision_status=$?; "
        'revision_index="${TMPDIR:-/tmp}/hyi-browser-revision-index.$$"; '
        'rm -f "$revision_index"; '
        f'GIT_INDEX_FILE="$revision_index" git read-tree {target}; read_tree_status=$?; '
        '[ "$revision_status" -eq 0 ] && revision_status=$read_tree_status; '
        f"{separator}"
        f'GIT_INDEX_FILE="$revision_index" git --no-pager diff --raw -z '
        f"--no-ext-diff --no-textconv --ignore-submodules=dirty --submodule=short {target} HEAD; "
        "raw_status=$?; "
        '[ "$revision_status" -eq 0 ] && revision_status=$raw_status; '
        f"{separator}"
        'GIT_INDEX_FILE="$revision_index" git ls-files -m -o --exclude-standard -z | '
        "xargs -0 -r stat --printf='%n\\0%s\\0%y\\0%z\\0%i\\0%f\\0' -- 2>/dev/null || :; "
        'rm -f "$revision_index"; '
    )


def _patch_commands(target: str, separator: str) -> str:
    """Write the base-relative patch, then the recent commits."""
    return (
        f"{separator}"
        'index_path="${TMPDIR:-/tmp}/hyi-browser-index.$$"; '
        'rm -f "$index_path"; trap \'rm -f "$index_path"\' EXIT; '
        f'GIT_INDEX_FILE="$index_path" git read-tree {target} && '
        "{ printf '.\\0'; GIT_INDEX_FILE=\"$index_path\" git ls-files -z --stage | "
        "sed -z -n 's/^160000 [0-9a-f]* [0-3]\\t/:(exclude,literal)/p'; } | "
        'GIT_INDEX_FILE="$index_path" git add -A -N --pathspec-from-file=- '
        "--pathspec-file-nul >/dev/null 2>&1 && "
        f'GIT_INDEX_FILE="$index_path" git --no-pager diff --no-ext-diff --no-textconv '
        "--no-color --src-prefix=a/ --dst-prefix=b/ --unified=3 "
        f"--ignore-submodules=dirty --submodule=short --binary {target}; diff_status=$?; "
        f"{separator}"
        "git --no-pager log -20 --pretty=format:'%H%x09%h%x09%s%x09%an%x09%aI'; "
        "log_status=$?; "
    )


def _inspect(
    backend: SandboxBackend,
    workdir: Path | str,
    base_sha: str | None,
    *,
    patch: bool,
    timeout_s: float,
    max_output_bytes: int,
) -> list[str]:
    """The transcript's sections: status, HEAD, raw diff and file metadata, then the patch's."""
    if base_sha and not COMMIT_SHA.fullmatch(base_sha):
        raise HTTPException(status_code=400, detail="base SHA is not a commit hash")
    target = base_sha or "HEAD"
    # Random, so no workspace content can forge a section.
    tag = f"__HYI_{secrets.token_hex(16)}__"
    separator = f"printf '\n{tag}\n'; "
    statuses = ["revision_status"]
    commands = _revision_commands(target, separator)
    if patch:
        statuses += ["diff_status", "log_status"]
        commands += _patch_commands(target, separator)
    script = (
        NEUTRALIZE_GIT_FILTERS
        + "git --no-pager status --porcelain=v1 --branch -z "
        + "--untracked-files=all --ignore-submodules=dirty; overall_status=$?; "
        + separator
        + commands
        + "".join(
            f'[ "$overall_status" -eq 0 ] && overall_status=${status}; ' for status in statuses
        )
        + separator
        + "printf '%s\n' \"$overall_status\""
    )
    _exit_code, stdout, stderr = _run_sandbox(
        backend,
        workdir=workdir,
        script=script,
        env={**GIT_VIEW_ENV, "GIT_OPTIONAL_LOCKS": "0"},
        timeout_s=timeout_s,
        max_output_bytes=max_output_bytes,
    )
    *sections, git_status = stdout.split(f"\n{tag}\n")
    if len(sections) != (6 if patch else 4) or git_status.strip() != "0":
        raise HTTPException(status_code=502, detail=stderr or "git workspace inspection failed")
    return sections


def _revision(sections: list[str]) -> str:
    return hashlib.sha256("\0".join(sections[:4]).encode()).hexdigest()


def run_git_metadata(
    backend: SandboxBackend,
    workdir: Path | str,
    base_sha: str | None = None,
    *,
    timeout_s: float = DEFAULT_COMMAND_TIMEOUT_S,
    max_output_bytes: int = MAX_COMMAND_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Read branch/change names and a revision without constructing a patch."""
    sections = _inspect(
        backend,
        workdir,
        base_sha,
        patch=False,
        timeout_s=timeout_s,
        max_output_bytes=max_output_bytes,
    )
    branch, worktree_changes = _status_view(sections[0])
    changes_by_path = {change["path"]: change for change in _raw_changes(sections[2])}
    changes_by_path.update({change["path"]: change for change in worktree_changes})
    changes = sorted(changes_by_path.values(), key=lambda change: change["path"])
    return {
        "available": True,
        "revision": _revision(sections),
        "branch": branch,
        "changes": changes,
        "change_count": len(changes),
    }


def run_git(
    backend: SandboxBackend,
    workdir: Path | str,
    base_sha: str | None = None,
    *,
    timeout_s: float = DEFAULT_COMMAND_TIMEOUT_S,
    max_output_bytes: int = MAX_COMMAND_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Read status, a revision, the base-relative patch, and recent commits."""
    sections = _inspect(
        backend,
        workdir,
        base_sha,
        patch=True,
        timeout_s=timeout_s,
        max_output_bytes=max_output_bytes,
    )
    branch, changes = _status_view(sections[0])
    fields = ("sha", "short_sha", "subject", "author", "authored_at")
    commits = [
        dict(zip(fields, parts, strict=True))
        for line in sections[5].splitlines()
        if len(parts := line.split("\t", 4)) == len(fields)
    ]
    return {
        "available": True,
        "revision": _revision(sections),
        "branch": branch,
        "changes": changes,
        "change_count": len(changes),
        "patch": sections[4],
        "commits": commits,
    }

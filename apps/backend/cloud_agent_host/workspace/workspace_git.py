"""Bounded Git views for a retained workspace.

The lightweight view fingerprints names, Git object identities and filesystem metadata, so
the browser can invalidate its on-demand full view without paying for the patch and log.

Neither view is kept here. Any process in the sandbox can change a file at any time, and the walk
that would show nothing did is what the lightweight view costs.
"""

from __future__ import annotations

import hashlib
import posixpath
import re
import secrets
import shlex
import time
from dataclasses import dataclass, replace
from itertools import batched
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from cloud_agent_host.refused_call import Refused
from cloud_agent_host.workspace.project_repositories import (
    starting_commits,
    starting_commits_script,
)
from cloud_agent_host.workspace.workspace_commands import (
    DEFAULT_COMMAND_TIMEOUT_S,
    MAX_COMMAND_OUTPUT_BYTES,
    _run_sandbox,
    log_command_failure,
)
from cloud_agent_shared.contract.manager_workspaces import (
    FAILED,
    MALFORMED,
    PATH_MISSING,
    REPOSITORY_CLOSED,
    TIMED_OUT,
    TOO_LARGE,
)
from cloud_agent_shared.git.temporary_workspace import (
    TEMPORARY_WORKSPACE_BASE_SHA,
    TEMPORARY_WORKSPACE_IGNORES,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from cloud_agent_host.container.sandbox import SandboxBackend
    from cloud_agent_shared.workspace_browser import ClosedReason

COMMIT_SHA = re.compile(r"^[0-9a-fA-F]{7,64}$")
_REVISION = re.compile(r"[0-9a-f]{64}")
_MOUNT_PATH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,139}$")


@dataclass(frozen=True)
class GitMount:
    """One sub-repository mounted at ``<workdir>/<mount_path>``.

    One that is ``closed`` to the workspace's owner is not read, for the reason given.
    """

    repo: str
    mount_path: str
    base_sha: str | None = None
    closed: ClosedReason | None = None


def validate_git_mount(mount_path: str) -> str:
    """Ensure a sub-repository mount segment cannot escape ``/workspace``."""
    if not _MOUNT_PATH.fullmatch(mount_path) or mount_path.lower() == ".git":
        raise Refused(MALFORMED, "invalid repository mount path")
    return mount_path


# Git reads the member-writable repository configuration. These overrides disable every
# configured command the read-only views do not need.
GIT_VIEW_ENV = {
    "GIT_CONFIG_COUNT": "5",
    "GIT_CONFIG_KEY_0": "core.fsmonitor",
    "GIT_CONFIG_VALUE_0": "",
    "GIT_CONFIG_KEY_1": "core.hooksPath",
    "GIT_CONFIG_VALUE_1": "/dev/null",
    "GIT_CONFIG_KEY_2": "log.showSignature",
    "GIT_CONFIG_VALUE_2": "false",
    # A repository the agent made belongs to its own user, which Git otherwise refuses to read.
    "GIT_CONFIG_KEY_3": "safe.directory",
    "GIT_CONFIG_VALUE_3": "*",
    # A new mode or owner alone moves a file's ctime. Git would then read the file to compare it, and
    # call one it may not read modified. The patch reads every file it may, whatever its times.
    "GIT_CONFIG_KEY_4": "core.trustctime",
    "GIT_CONFIG_VALUE_4": "false",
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
        branch = records.pop(0)[3:].removeprefix("No commits yet on ").split("...", 1)[0]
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


#: The scripts' working files, private to the reader. They go with the shell; a read stopped at its
#: output limit is killed and leaves them, for a later read to remove.
_SCRATCH = (
    'find "${TMPDIR:-/tmp}" -maxdepth 1 -name "cloud-agent-git-view.*" -mmin +30 '
    "-exec rm -rf -- {} + 2>/dev/null; "
    'views=$(mktemp -d "${TMPDIR:-/tmp}/cloud-agent-git-view.XXXXXXXXXX") || exit 1; '
    "trap 'rm -rf \"$views\"' EXIT; "
)

#: Print a ``status -z`` transcript's paths, or only its untracked or its other ones, and a
#: ``diff --raw -z`` transcript's. A rename's original path is left out: a status names it after the
#: new one, a diff before it.
_STATUS_PATHS = "LC_ALL=C sed -z -n -E '1d; /^(R.|.R|C.|.C) /{s/^...//p; n; d}; s/^...//p'"
_UNTRACKED_PATHS = "LC_ALL=C sed -z -n -E '1d; /^(R.|.R|C.|.C) /{n; d}; s/^\\?\\? //p'"
_TRACKED_PATHS = (
    "LC_ALL=C sed -z -n -E '1d; /^(R.|.R|C.|.C) /{s/^...//p; n; d}; /^\\?\\? /d; s/^...//p'"
)
_RAW_PATHS = "LC_ALL=C sed -z -n -E '/ [RC][0-9]*$/{n; n; p; d}; n; p'"

#: ``patch_passes LIMIT``: whether the patch is known to be larger. It holds every line of a new text
#: file, so their sizes add up to a size it cannot be smaller than. Left out are a path the base or
#: the index also has, whose patch may be empty, and a file whose attributes make Git show something
#: else than its text. A file is opened only once the sizes of all of them pass LIMIT, and only its
#: first block is read. It fails when it does not know. Only a repository that lowers
#: ``core.bigFileThreshold``, so that Git compresses text, can have a smaller patch than this says.
_PATCH_PASSES = (
    "sizes_pass() { xargs -0 -r stat --printf='%s\\n' -- 2>/dev/null | { sum=0; "
    'while read -r size; do sum=$((sum + size)); [ "$sum" -le "$1" ] || exit 0; done; exit 1; }; }; '
    "patch_passes() { "
    f'{_UNTRACKED_PATHS} "$views/status" | LC_ALL=C sort -z > "$views/untracked"; '
    f'{{ {_TRACKED_PATHS} "$views/status"; {_RAW_PATHS} "$views/raw"; }} | '
    'LC_ALL=C sort -z > "$views/tracked"; '
    'LC_ALL=C comm -z -23 "$views/untracked" "$views/tracked" > "$views/new"; '
    'sizes_pass "$1" < "$views/new" || return 1; '
    'git check-attr -z --stdin filter diff < "$views/new" | '
    # Records of path, attribute, value, path, attribute, value.
    "LC_ALL=C sed -z -n 'h; n; n; /^unspecified$/!{n; n; n; d}; "
    "n; n; n; /^unspecified$/{g; p}' | "
    "LC_ALL=C xargs -0 -r grep -D skip -d skip -I -l -Z -e '' -- 2>/dev/null | "
    'sizes_pass "$1"; }; '
)


#: Give the script's Git a directory of its own, so that the configuration is read once.
#:
#: Git reads the configuration again for each command, and any process in the sandbox can change it in
#: between, after ``NEUTRALIZE_GIT_FILTERS`` looked. The copy names no other file, so what a repository
#: includes from one is ignored. The rest is linked, by name: a linked ``commondir`` would lead Git back
#: to the workspace's configuration. ``HEAD`` is copied, since Git refuses a link to one.
_OWN_GIT_DIR = (
    '[ "$(git rev-parse --is-bare-repository)" = false ] && '
    "common=$(git rev-parse --path-format=absolute --git-common-dir) && "
    "own=$(git rev-parse --absolute-git-dir) && "
    'mkdir "$views/git" && cp -P -- "$own/HEAD" "$views/git/HEAD" && '
    '{ [ ! -e "$common/config" ] || cat -- "$common/config"; } > "$views/git/config" || exit 1; '
    'if [ "$(git config --file "$views/git/config" --type=bool --get extensions.worktreeConfig)" '
    '= true ] && [ -e "$own/config.worktree" ]; then '
    '{ echo; cat -- "$own/config.worktree"; } >> "$views/git/config" || exit 1; fi; '
    'git config --file "$views/git/config" --name-only --get-regexp "^include(if)?[.]" | '
    "LC_ALL=C sort -u | while IFS= read -r key; do "
    'git config --file "$views/git/config" --unset-all "$key" || exit 1; done || exit 1; '
    # One that is not there yet is linked too: Git may pack the refs during the view.
    "for entry in objects refs packed-refs reftable info logs shallow; do "
    'ln -s -- "$common/$entry" "$views/git/$entry" || exit 1; done; '
    # Git LFS makes its folder where there is none, which it cannot through a link.
    '[ ! -d "$common/lfs" ] || ln -s -- "$common/lfs" "$views/git/lfs" || exit 1; '
    'for entry in "$own/index" "$own"/sharedindex.*; do '
    'ln -s -- "$entry" "$views/git/${entry##*/}" || exit 1; done; '
    'export GIT_DIR="$views/git" GIT_WORK_TREE="$PWD"; '
)


def _ignore_commands(target: str) -> str:
    """Leave caches and installed packages out of a temporary workspace's views.

    The workspace's own ``.git/info/exclude`` does not settle it: the agent can replace ``.git``,
    and a workspace can be older than the rule. As ``core.excludesFile`` the rule always applies,
    after the workspace's own ignore files, and never to a file Git tracks.
    """
    if target != TEMPORARY_WORKSPACE_BASE_SHA:
        return ""
    return (
        "ignores=$(git config --type=path --get core.excludesFile) || "
        'ignores="${XDG_CONFIG_HOME:-$HOME/.config}/git/ignore"; '
        f"printf '%s\\n' {shlex.join(TEMPORARY_WORKSPACE_IGNORES)} > \"$views/ignores\"; "
        '[ -f "$ignores" ] && head -c 1048576 -- "$ignores" >> "$views/ignores"; '
        'export "GIT_CONFIG_KEY_$GIT_CONFIG_COUNT=core.excludesFile" '
        '"GIT_CONFIG_VALUE_$GIT_CONFIG_COUNT=$views/ignores"; '
        "GIT_CONFIG_COUNT=$((GIT_CONFIG_COUNT + 1)); "
    )


def _tree_commands(target: str) -> str:
    """Set ``$head`` and ``$base``, what the changes are read between, and ``$unborn``.

    A branch without a commit has the empty tree for its HEAD. In a repository made anew the base is
    gone. The empty tree stands for it too while there is no commit to compare it with, and always
    for a temporary workspace's base, which is an empty commit.
    """
    anew = '[ -n "$unborn" ]' if target != TEMPORARY_WORKSPACE_BASE_SHA else "true"
    return (
        "empty=$(git hash-object -t tree /dev/null); head=HEAD; unborn=; "
        "branch=$(git symbolic-ref --quiet HEAD) && "
        '! git show-ref --verify --quiet "$branch" && head=$empty unborn=1; '
        f"base={target}; "
        f'{anew} && ! git rev-parse --verify --quiet "$base^{{commit}}" >/dev/null && base=$empty; '
    )


def _state_commands(target: str) -> str:
    """Read the status and the base-relative changes, and fingerprint them.

    The fingerprint covers HEAD, the committed changes' object ids, and the filesystem metadata of
    every file that the target, HEAD or the status names, so it follows content without reading any.
    It names HEAD's and the target's files itself: the status trusts the workspace's index, where
    the agent can mark a file it edited as unchanged.
    """
    return (
        _tree_commands(target)
        + "LC_ALL=C git --no-pager status --porcelain=v1 --branch -z --untracked-files=all "
        '--ignore-submodules=dirty > "$views/status" 2> "$views/warnings"; overall_status=$?; '
        'cat "$views/warnings" >&2; '
        'git rev-parse --verify "$head" > "$views/head" || overall_status=$?; '
        "git --no-pager diff --raw -z --no-ext-diff --no-textconv --ignore-submodules=dirty "
        '--submodule=short "$base" "$head" > "$views/raw" || overall_status=$?; '
        f'{_STATUS_PATHS} "$views/status" > "$views/paths"; '
        '{ cat "$views/paths"; for tree in "$head" "$base"; do '
        'git ls-tree -r -z --name-only "$tree" || echo failed > "$views/failed"; done; } | '
        "LC_ALL=C sort -z -u | "
        "xargs -0 -r stat --printf='%n\\0%s\\0%y\\0%z\\0%i\\0%f\\0' -- "
        '> "$views/files" 2>/dev/null; [ ! -e "$views/failed" ] || overall_status=1; '
        'revision=$( (cd "$views" && sha256sum status head raw files) | sha256sum); '
    )


def _summary_commands(separator: str, changes_limit: int | None, max_output_bytes: int) -> str:
    """Write the branch, the count, whether the patch passes the limit, and the listed changes."""
    changes = f'cat "$views/status"; {separator}cat "$views/raw"; '
    large = ""
    if changes_limit is not None:
        changes = f'if [ "$count" -le {changes_limit} ]; then {changes}else {separator}fi; '
        large = f"{_PATCH_PASSES}patch_passes {max_output_bytes} && echo large; "
    return (
        f'count=$({{ cat "$views/paths"; {_RAW_PATHS} "$views/raw"; }} | '
        "LC_ALL=C sort -z -u | tr -cd '\\0' | wc -c); "
        f'sed -z 1q "$views/status"; {separator}'
        f'echo "$count"; {separator}{large}{separator}{changes}'
    )


#: Mark which paths the patch leaves out, each as ``./path``. ``git add`` and ``git diff`` stop at the
#: first file they may not read, at a folder they may not search, and at a repository inside this one
#: that has no commit. The status only warns of a folder it may not open.
#:
#: ``$views/closed`` and ``$views/unborn`` are what Git must not touch. ``$views/unread`` is the part
#: of the closed ones to name: a file is left out of it when the status finds it as the base has it
#: and the workspace's index does not mark it as one to pass over (``$views/passed``).
_LEFT_OUT = (
    f'{{ cat "$views/paths" "$views/passed"; {_RAW_PATHS} "$views/raw"; }} | '
    "sed -z 's#^#./#' | LC_ALL=C sort -z -u > \"$views/differing\"; "
    "{ cat \"$views/differing\"; git ls-files -z | sed -z 's#^#./#'; } | "
    'LC_ALL=C sort -z -u > "$views/named"; '
    'find -files0-from "$views/named" -maxdepth 0 -type f ! -readable -print0 '
    '2>/dev/null | LC_ALL=C sort -z > "$views/files_closed"; '
    "{ LC_ALL=C sed -n \"s#^warning: could not open directory '\\(.*\\)/': .*#./\\1#p\" "
    "\"$views/warnings\" | tr '\\n' '\\0' | "
    "find -files0-from - -maxdepth 0 -type d ! -readable -printf '%p/\\0'; "
    # Every folder above a named path, for nothing under an unsearchable one can be looked at.
    "sed -z 's#/[^/]*$##' \"$views/named\" | LC_ALL=C sort -z -u | "
    "sed -z -n ':up; p; s#/[^/]*$##; t up' | LC_ALL=C sort -z -u | "
    "find -files0-from - -maxdepth 0 -type d ! -executable -printf '%p/\\0'; "
    '} 2>/dev/null | LC_ALL=C sort -z -u > "$views/folders_closed"; '
    'cat "$views/files_closed" "$views/folders_closed" > "$views/closed"; '
    '{ LC_ALL=C comm -z -12 "$views/files_closed" "$views/differing"; '
    'cat "$views/folders_closed"; } > "$views/unread"; '
    'find -files0-from "$views/named" -maxdepth 0 -type d -print0 2>/dev/null | '
    'xargs -0 -r -n 1 sh -c \'[ ! -e "$1/.git" ] || '
    'env -u GIT_DIR -u GIT_WORK_TREE git -C "$1" rev-parse --verify --quiet HEAD >/dev/null 2>&1 || '
    'printf "%s\\0" "$1"\' sh > "$views/unborn"; '
)


def _patch_commands(_target: str, separator: str) -> str:
    """Write the status, the base-relative patch, what the patch leaves out, and the recent commits.

    The patch comes from an index of its own, so Git reads every tracked file. The workspace's index
    would spare it that, but the agent can write there that a file it edited is unchanged.
    """
    return (
        f'cat "$views/status"; {separator}'
        "git ls-files -z -v | LC_ALL=C sed -z -n 's/^[a-zS] //p' > \"$views/passed\"; "
        'export GIT_INDEX_FILE="$views/index"; git read-tree "$base" && '
        f"{{ {_LEFT_OUT}"
        # One in the base stays in the index, and unread is taken to be as it was there.
        "sed -z 's#^[.]/#:(literal)#; s#/$##' \"$views/closed\" | "
        "xargs -0 -r git ls-files -z -- | "
        "git update-index -z --assume-unchanged --stdin && "
        "{ printf '.\\0'; git ls-files -z --stage | "
        "sed -z -n 's/^160000 [0-9a-f]* [0-3]\\t/:(exclude,literal)/p'; "
        'sed -z \'s#^[.]/#:(exclude,literal)#; s#/$##\' "$views/closed" "$views/unborn"; } | '
        "git add -A -N --pathspec-from-file=- --pathspec-file-nul >/dev/null && "
        "git --no-pager diff --no-ext-diff --no-textconv "
        "--no-color --src-prefix=a/ --dst-prefix=b/ --unified=3 "
        '--ignore-submodules=dirty --submodule=short --binary "$base"; } || overall_status=$?; '
        "unset GIT_INDEX_FILE; "
        f"{separator}"
        'sed -z "s#^[.]/#unreadable #" "$views/unread"; '
        'sed -z "s#^[.]/#no_commit #" "$views/unborn"; '
        f"{separator}"
        '[ -n "$unborn" ] || '
        "git --no-pager log -20 -z --pretty=format:'%H%x00%h%x00%s%x00%an%x00%aI' || "
        "overall_status=$?; "
    )


def _alone(workdir: Path | str) -> dict[str, str]:
    """Keep Git from taking a folder without a repository for part of one around it."""
    return {"GIT_CEILING_DIRECTORIES": posixpath.dirname(str(workdir))}


def _inspect(
    backend: SandboxBackend,
    workdir: Path | str,
    base_sha: str | None,
    commands: Callable[[str, str], str],
    *,
    sections: int,
    timeout_s: float,
    max_output_bytes: int,
) -> tuple[str, list[str]]:
    """The workspace's revision, and the ``sections`` that ``commands`` write for the target."""
    if base_sha and not COMMIT_SHA.fullmatch(base_sha):
        raise Refused(MALFORMED, "base SHA is not a commit hash")
    target = base_sha or "HEAD"
    # Random, so no workspace content can forge a section.
    tag = f"__HYI_{secrets.token_hex(16)}__"
    separator = f"printf '\n{tag}\n'; "
    script = (
        _SCRATCH
        + _OWN_GIT_DIR
        + NEUTRALIZE_GIT_FILTERS
        + _ignore_commands(target)
        + _state_commands(target)
        + f"printf '%.64s' \"$revision\"; {separator}"
        + commands(target, separator)
        + separator
        + "printf '%s\n' \"$overall_status\""
    )
    exit_code, stdout, stderr = _run_sandbox(
        backend,
        workdir=workdir,
        script=script,
        env={**GIT_VIEW_ENV, "GIT_OPTIONAL_LOCKS": "0", **_alone(workdir)},
        timeout_s=timeout_s,
        max_output_bytes=max_output_bytes,
    )
    # Nothing is written where the command could not start, as in a folder that is gone.
    revision, *shown = stdout.split(f"\n{tag}\n")
    git_status = shown.pop().strip() if shown else ""
    if len(shown) != sections or git_status != "0" or not _REVISION.fullmatch(revision):
        log_command_failure(exit_code, stderr)
        raise Refused(FAILED, "git workspace inspection failed")
    return revision, shown


#: Prints the size of the file at ``$FILE``, a commit and a path, and the file as base64, or its size
#: alone when it is past ``$LIMIT``, or nothing when the commit has no such file. The blob is written
#: as Git stores it, so no filter or text conversion the repository names is run.
_BASE_FILE_SCRIPT = (
    '[ "$(git cat-file -t "$FILE" 2>/dev/null)" = blob ] || exit 0; '
    'size=$(git cat-file -s "$FILE") || exit 1; echo "$size"; '
    '[ "$size" -le "$LIMIT" ] || exit 0; git cat-file blob "$FILE" | base64 -w 0'
)


def read_base_file(
    backend: SandboxBackend,
    workdir: Path | str,
    base_sha: str | None,
    relative: str,
    *,
    max_bytes: int,
    timeout_s: float = DEFAULT_COMMAND_TIMEOUT_S,
) -> dict[str, Any]:
    """Read one file as the commit the changes are measured from has it."""
    if base_sha and not COMMIT_SHA.fullmatch(base_sha):
        raise Refused(MALFORMED, "base SHA is not a commit hash")
    exit_code, stdout, stderr = _run_sandbox(
        backend,
        workdir=workdir,
        script=_BASE_FILE_SCRIPT,
        env={
            **GIT_VIEW_ENV,
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_NO_LAZY_FETCH": "1",
            **_alone(workdir),
            "FILE": f"{base_sha or 'HEAD'}:{relative}",
            "LIMIT": str(max_bytes),
        },
        timeout_s=timeout_s,
        max_output_bytes=4 * (max_bytes // 3 + 1) + 1024,
    )
    size, _, content = stdout.partition("\n")
    if exit_code != 0 or not re.fullmatch(r"\d*", size):
        log_command_failure(exit_code, stderr)
        raise Refused(FAILED, "git workspace inspection failed")
    if not size:
        raise Refused(PATH_MISSING, "the base commit has no such file")
    body: dict[str, Any] = {"path": relative, "kind": "file", "size": int(size)}
    if int(size) > max_bytes:
        return {**body, "omitted_reason": "too_large"}
    return {**body, "content_base64": content}


def run_git_metadata(
    backend: SandboxBackend,
    workdir: Path | str,
    base_sha: str | None = None,
    *,
    changes_limit: int | None = None,
    timeout_s: float = DEFAULT_COMMAND_TIMEOUT_S,
    max_output_bytes: int = MAX_COMMAND_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Read branch/change names and a revision without constructing a patch.

    ``changes_limit`` asks for a short answer: more changes than that are counted and left out of
    ``changes`` (``changes_omitted``), and ``too_large`` says that the full view is known not to fit
    its output limit.
    """
    revision, (header, count, large, status_text, raw_text) = _inspect(
        backend,
        workdir,
        base_sha,
        lambda _target, separator: _summary_commands(separator, changes_limit, max_output_bytes),
        sections=5,
        timeout_s=timeout_s,
        max_output_bytes=max_output_bytes,
    )
    branch, _ = _status_view(header)
    _, worktree_changes = _status_view(status_text)
    changes_by_path = {change["path"]: change for change in _raw_changes(raw_text)}
    changes_by_path.update({change["path"]: change for change in worktree_changes})
    changes = sorted(changes_by_path.values(), key=lambda change: change["path"])
    view = {
        "available": True,
        "revision": revision,
        "branch": branch,
        "changes": changes,
        "change_count": int(count),
    }
    if changes_limit is not None:
        view["changes_omitted"] = int(count) > changes_limit
        view["too_large"] = bool(large)
    return view


def run_git(
    backend: SandboxBackend,
    workdir: Path | str,
    base_sha: str | None = None,
    *,
    timeout_s: float = DEFAULT_COMMAND_TIMEOUT_S,
    max_output_bytes: int = MAX_COMMAND_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Read status, a revision, the base-relative patch, and recent commits.

    ``left_out`` names each path whose changes the patch cannot hold, and why.
    """
    revision, (status_text, patch, left_out, log) = _inspect(
        backend,
        workdir,
        base_sha,
        _patch_commands,
        sections=4,
        timeout_s=timeout_s,
        max_output_bytes=max_output_bytes,
    )
    branch, changes = _status_view(status_text)
    fields = ("sha", "short_sha", "subject", "author", "authored_at")
    # Split at NUL only: a subject or a name may hold tabs and any line separator.
    commits = [
        dict(zip(fields, parts, strict=True))
        for parts in batched(log.split("\0"), len(fields))
        if len(parts) == len(fields)
    ]
    return {
        "available": True,
        "revision": revision,
        "branch": branch,
        "changes": changes,
        "change_count": len(changes),
        "patch": patch,
        "left_out": [
            {"reason": reason, "path": path}
            for reason, _, path in (entry.partition(" ") for entry in left_out.split("\0"))
            if path
        ],
        "commits": commits,
    }


def _prefix_quoted_or_plain(token: str, side: str, mount_path: str) -> str:
    if token.startswith(f'"{side}/'):
        return f'"{side}/{mount_path}/' + token[len(side) + 2 :]
    if token.startswith(f"{side}/"):
        return f"{side}/{mount_path}/" + token[len(side) + 1 :]
    return token


def _rewrite_diff_git_line(line: str, mount_path: str, old: str | None = None) -> str:
    """Prefix both names of a ``diff --git`` line, which Git quotes each on its own account.

    A space may be part of a name, so the line alone tells only two equal names apart. Where they
    differ, ``old`` is the first one, as the header's ``rename from`` or ``copy from`` has it.
    """
    names = line[len("diff --git ") :]
    half = len(names) // 2
    if old is not None:
        half = len(old) + 2
    elif names[2:half] != names[half + 3 :]:
        return line
    left = _prefix_quoted_or_plain(names[:half], "a", mount_path)
    right = _prefix_quoted_or_plain(names[half + 1 :], "b", mount_path)
    return f"diff --git {left} {right}"


def _rewrite_diff_header_line(line: str, mount_path: str) -> str:
    if line.startswith("--- ") and line != "--- /dev/null":
        return "--- " + _prefix_quoted_or_plain(line[4:], "a", mount_path)
    if line.startswith("+++ ") and line != "+++ /dev/null":
        return "+++ " + _prefix_quoted_or_plain(line[4:], "b", mount_path)
    for prefix in ("rename from ", "rename to ", "copy from ", "copy to "):
        if line.startswith(prefix):
            target = line[len(prefix) :]
            if target.startswith('"'):
                return f'{prefix}"{mount_path}/{target[1:]}'
            return f"{prefix}{mount_path}/{target}"
    return line


def prefix_patch_paths(patch: str, mount_path: str) -> str:
    """Prefix unified diff file headers with ``<mount_path>/`` without touching hunk bodies."""
    if not patch:
        return ""
    lines = patch.split("\n")  # a line of a file may hold any other line separator
    in_header, first, first_line = False, 0, ""
    for number, line in enumerate(lines):
        if line.startswith("diff --git "):
            in_header, first, first_line = True, number, line
            lines[number] = _rewrite_diff_git_line(line, mount_path)
        elif line.startswith(("@@ ", "GIT binary patch")):
            in_header = False
        elif in_header:
            lines[number] = _rewrite_diff_header_line(line, mount_path)
            if line.startswith(("rename from ", "copy from ")):
                old = line.partition(" from ")[2]
                lines[first] = _rewrite_diff_git_line(first_line, mount_path, old)
    return "\n".join(lines)


def _combined_revision(parts: Sequence[tuple[str, str]]) -> str:
    joined = "\n".join(f"{mount}:{rev}" for mount, rev in parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _mount_workdir(workdir: Path | str, mount_path: str) -> str:
    return posixpath.join(str(workdir), validate_git_mount(mount_path))


def _with_starting_commits(
    backend: SandboxBackend,
    workdir: Path | str,
    mounts: Sequence[GitMount],
    *,
    timeout_s: float,
) -> list[GitMount]:
    """The mounts, each with a commit to measure from.

    The control plane learns them as the first turn ends. Until then a commit the agent makes would
    take its changes out of a view that is measured from HEAD.
    """
    unknown = [validate_git_mount(mount.mount_path) for mount in mounts if not mount.base_sha]
    if not unknown:
        return list(mounts)
    exit_code, stdout, stderr = _run_sandbox(
        backend,
        workdir=workdir,
        script=starting_commits_script(unknown),
        env={**GIT_VIEW_ENV, "GIT_OPTIONAL_LOCKS": "0"},
        timeout_s=timeout_s,
    )
    if exit_code != 0:
        log_command_failure(exit_code, stderr)
        raise Refused(FAILED, "git workspace inspection failed")
    found = starting_commits(stdout)
    return [
        replace(mount, base_sha=mount.base_sha or found.get(mount.mount_path)) for mount in mounts
    ]


#: Prints ``leads`` for each open mount that leads into a closed one, with the closed one; ``outside``
#: for one that uses a place in no open mount's folder; and each mount's remotes. ``$OPEN`` and
#: ``$CLOSED`` are folder names, which hold no space. An open folder is what the agent made of it: it can be a
#: link, and its Git directory, its working tree and its objects can be anywhere in the workspace. So
#: ``places`` prints where all of them are, with every link followed, and ``leads`` compares these with
#: the closed folders. One whose working tree is around a closed folder would show the closed files as
#: its own. Git itself names every store it reads objects from, and quotes a name with special
#: characters; such a name, and one with a line break, counts as closed since it cannot be compared.
#: Last come the checkouts inside the folder, in one walk: Git leaves out one that works, and shows
#: the files of one that lost its repository as the folder's own.
_LEADS_INTO_CLOSED = r"""set -f
unnamed=$(printf '\001')
line_end='
'
place() { git rev-parse --path-format=absolute "$@" 2>/dev/null; }
resolved() { xargs -0 readlink -m -z -- | tr '\n\0' '\001\n'; }
places() (
  cd "$1" 2>/dev/null || exit 0
  {
    printf '.\0'
    for what in --git-dir --git-common-dir --show-toplevel; do
      found=$(place "$what") && printf '%s\0' "$found"
    done
    {
      place --git-path objects
      git -c core.quotePath=false count-objects -v 2>/dev/null | sed -n 's/^alternate: //p'
    } | while IFS= read -r store; do
      case "$store" in '"'*) store=$unnamed ;; esac
      printf '%s\0' "$store"
      find -L "$store" -maxdepth 3 \( -type d -o -xtype l \) -print0 2>/dev/null
    done
    find . -name .git \( -type d -prune -o -print0 \) 2>/dev/null | tr '\n\0' '\001\n' |
      while IFS= read -r line; do
        case "$line" in *"$unnamed"*) printf '%s\0' "$unnamed"; continue ;; esac
        [ "$line" != ./.git ] || continue
        (cd "${line%/.git}" && lost_repository)
      done
  } | resolved
)
lost_repository() {
  place --resolve-git-dir .git >/dev/null && return
  if [ -L .git ]; then readlink -m -z -- .git; return; fi
  [ -f .git ] || return
  store=$(sed -n '1s/^gitdir: *//p' .git)
  [ -z "$store" ] || readlink -m -z -- "$store"
}
leads() {
  IFS=$line_end
  outside=
  while read -r at; do
    case "$at" in *"$unnamed"*) echo "leads $1 ${CLOSED%% *}"; return ;; esac
    for pair in $closed_places; do
      closed_at=${pair#* }
      case "$at/" in "${closed_at%/}"/*) echo "leads $1 ${pair%% *}"; return ;; esac
      case "$closed_at/" in "${at%/}"/*) echo "leads $1 ${pair%% *}"; return ;; esac
    done
    [ -n "$outside" ] || within_open "$at" || outside=yes
  done
  [ -z "$outside" ] || echo "outside $1"
}
within_open() {
  for open_at in $open_places; do
    case "$1/" in "$open_at"/*) return 0 ;; esac
  done
  return 1
}
open_places=$(for mount in $OPEN; do echo "$(pwd -P)/$mount"; done)
closed_places=$(
  for closed in $CLOSED; do
    [ -d "$closed" ] || continue
    {
      printf '%s\0' "$closed"
      cd "$closed" 2>/dev/null || exit 0
      for what in --git-dir --git-common-dir; do
        found=$(place "$what") && printf '%s\0' "$found"
      done
    } | resolved | sed "s/^/$closed /"
  done
)
for mount in $OPEN; do places "$mount" | leads "$mount"; done
for mount in $OPEN $CLOSED; do
  (cd "$mount" 2>/dev/null && git config --local --get-regexp '^remote[.].*[.]url$' 2>/dev/null) |
    sed "s/^/remote $mount /"
done
exit 0
"""


def _repository_of(url: str) -> str:
    """The ``owner/name`` a remote's URL ends with, in lower case."""
    return "/".join(re.split("[/:]", url.rstrip("/").lower())[-2:]).removesuffix(".git")


@dataclass(frozen=True)
class _Found:
    """What :data:`_LEADS_INTO_CLOSED` printed of the mounts."""

    leads: dict[str, str]
    outside: set[str]
    remotes: dict[str, dict[str, str]]

    @classmethod
    def read(cls, printed: str) -> _Found:
        found = cls({}, set(), {})
        for line in printed.splitlines():
            kind, _, rest = line.partition(" ")
            mount, _, value = rest.partition(" ")
            if kind == "leads":
                found.leads[mount] = value
            elif kind == "outside":
                found.outside.add(mount)
            elif kind == "remote":
                name, _, url = value.partition(" ")
                found.remotes.setdefault(mount, {})[name] = _repository_of(url)
        return found

    def repository(self, folder: str, closed: dict[str, bool]) -> str | None:
        """Which repository of the chat a folder holds, by its origin first, then a closed one."""
        remotes = self.remotes.get(folder, {})
        ours = [repo for repo in remotes.values() if repo in closed]
        origin = remotes.get("remote.origin.url")
        return origin if origin in ours else max(ours, key=closed.__getitem__, default=None)


def _closed_by(mounts: Sequence[GitMount], found: _Found) -> dict[str, GitMount]:
    """The closed mount that each open one is closed with.

    A renamed folder stays closed. An open mount that holds no repository of the chat, or uses a
    place in no open mount's folder, cannot be told apart from a closed one that is gone from its
    own folder.
    """
    by_repository = {mount.repo.lower(): mount for mount in mounts}
    closed = {repo: mount.closed is not None for repo, mount in by_repository.items()}
    by_folder = {mount.mount_path: mount for mount in mounts}
    holds = {folder: found.repository(folder, closed) for folder in by_folder}
    shut = [mount for mount in mounts if mount.closed]
    missing = next((m for m in shut if holds[m.mount_path] != m.repo.lower()), None)
    result: dict[str, GitMount] = {}
    for folder in by_folder.keys() - {mount.mount_path for mount in shut}:
        repo = holds[folder]
        if folder in found.leads:
            result[folder] = by_folder[found.leads[folder]]
        elif repo and closed[repo]:
            result[folder] = by_repository[repo]
        elif missing and (repo is None or folder in found.outside):
            result[folder] = missing
    return result


def _closed_where_they_lead(
    backend: SandboxBackend,
    workdir: Path | str,
    mounts: Sequence[GitMount],
    *,
    timeout_s: float,
) -> list[GitMount]:
    """The mounts, with an open one closed too when Git would read a closed one through it."""
    closed = [validate_git_mount(m.mount_path) for m in mounts if m.closed]
    opened = [validate_git_mount(m.mount_path) for m in mounts if not m.closed]
    if not closed or not opened:
        return list(mounts)
    exit_code, stdout, stderr = _run_sandbox(
        backend,
        workdir=workdir,
        script=_LEADS_INTO_CLOSED,
        env={
            **GIT_VIEW_ENV,
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_CEILING_DIRECTORIES": str(workdir),
            "OPEN": " ".join(opened),
            "CLOSED": " ".join(closed),
        },
        timeout_s=timeout_s,
    )
    if exit_code != 0:
        log_command_failure(exit_code, stderr)
        raise Refused(FAILED, "git workspace inspection failed")
    by = _closed_by(mounts, _Found.read(stdout))
    return [
        replace(mount, closed=by[mount.mount_path].closed) if mount.mount_path in by else mount
        for mount in mounts
    ]


def _read_mounts(
    backend: SandboxBackend,
    workdir: Path | str,
    mounts: Sequence[GitMount],
    read: Callable[[str, GitMount, float], dict[str, Any]],
    *,
    timeout_s: float,
) -> list[tuple[GitMount, dict[str, Any]]]:
    """What ``read`` finds in each repository, or why it is left out.

    A closed one is left out without being read.
    """
    deadline = time.monotonic() + timeout_s
    mounts = _closed_where_they_lead(backend, workdir, mounts, timeout_s=timeout_s)
    opened = [mount for mount in mounts if not mount.closed]
    left = max(1.0, deadline - time.monotonic())
    found = _read_open_mounts(backend, workdir, opened, read, timeout_s=left) if opened else []
    views = {mount.mount_path: (mount, view) for mount, view in found}
    return [
        (mount, _unread_view(mount.closed)) if mount.closed else views[mount.mount_path]
        for mount in mounts
    ]


def _read_open_mounts(
    backend: SandboxBackend,
    workdir: Path | str,
    mounts: Sequence[GitMount],
    read: Callable[[str, GitMount, float], dict[str, Any]],
    *,
    timeout_s: float,
) -> list[tuple[GitMount, dict[str, Any]]]:
    """What ``read`` finds in each repository, given its folder and the time it may take.

    One that Git cannot read, such as one the agent deleted, moved or made anew, is left out, and
    the others are shown. Together they have the time of one inspection, since the control plane
    waits for no more. Each has an equal share of what is left; one that needs more is read again
    after the others, with all the time that they left.
    """
    deadline = time.monotonic() + timeout_s
    mounts = _with_starting_commits(backend, workdir, mounts, timeout_s=timeout_s)
    views: dict[str, dict[str, Any]] = {}
    failures: dict[str, HTTPException] = {}
    for shared in (True, False):
        waiting = [mount for mount in mounts if mount.mount_path not in views]
        for after, mount in zip(reversed(range(len(waiting))), waiting, strict=True):
            left = deadline - time.monotonic()
            if left <= 0:
                break
            time_s = min(left, max(1.0, left / (after + 1))) if shared else left
            try:
                view = read(_mount_workdir(workdir, mount.mount_path), mount, time_s)
            except HTTPException as exc:
                if exc.status_code not in _UNREAD:
                    raise
                failures[mount.mount_path] = exc
                if exc.status_code == 408:
                    continue
                view = _unread_view(_UNREAD[exc.status_code])
            else:
                failures.pop(mount.mount_path, None)
            views[mount.mount_path] = view
    if not views.keys() - failures.keys():
        timed_out = Refused(TIMED_OUT, "workspace command timed out")
        raise next(iter(failures.values()), timed_out)
    return [(mount, views.get(mount.mount_path) or _unread_view(_UNREAD[408])) for mount in mounts]


#: Why a repository is left out, by the status that reading it ended with.
_UNREAD = {408: "too_slow", 502: "no_repository"}


def _unread_view(reason: str) -> dict[str, Any]:
    """The place of a repository that could not be read.

    Its folder counts as one change, as a path does that the patch cannot hold: nobody knows that
    nothing changed there.
    """
    return {
        "revision": hashlib.sha256(reason.encode()).hexdigest(),
        "branch": "",
        "changes": [{"code": " M", "path": ""}],
        "change_count": 1,
        "patch": "",
        "left_out": [{"reason": reason, "path": ""}],
        "commits": [],
    }


def run_multi_git_metadata(
    backend: SandboxBackend,
    workdir: Path | str,
    mounts: Sequence[GitMount],
    *,
    changes_limit: int | None = None,
    timeout_s: float = DEFAULT_COMMAND_TIMEOUT_S,
    max_output_bytes: int = MAX_COMMAND_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Read per-repository and aggregated Git metadata across ``<workdir>/<mount_path>``."""
    repo_views: list[dict[str, Any]] = []
    all_changes: list[dict[str, Any]] = []
    rev_parts: list[tuple[str, str]] = []
    total_count = 0
    any_too_large = False
    branches: list[str] = []

    def read(folder: str, mount: GitMount, left: float) -> dict[str, Any]:
        return run_git_metadata(
            backend,
            folder,
            mount.base_sha,
            changes_limit=changes_limit,
            timeout_s=left,
            max_output_bytes=max_output_bytes,
        )

    for mount, sub in _read_mounts(backend, workdir, mounts, read, timeout_s=timeout_s):
        prefixed_changes = [
            {
                "code": item["code"],
                "path": f"{mount.mount_path}/{item['path']}",
                "repo": mount.repo,
                "mount_path": mount.mount_path,
            }
            for item in sub["changes"]
        ]
        total_count += int(sub["change_count"])
        any_too_large = any_too_large or bool(sub.get("too_large"))
        if sub["branch"] and sub["branch"] not in branches:
            branches.append(sub["branch"])
        rev_parts.append((mount.mount_path, str(sub["revision"])))
        all_changes.extend(prefixed_changes)
        repo_views.append(
            {
                "repo": mount.repo,
                "mount_path": mount.mount_path,
                "base_sha": mount.base_sha,
                "revision": sub["revision"],
                "branch": sub["branch"],
                "changes": prefixed_changes,
                "change_count": int(sub["change_count"]),
            }
        )

    omitted = changes_limit is not None and total_count > changes_limit
    view: dict[str, Any] = {
        "available": True,
        "revision": _combined_revision(rev_parts),
        "branch": branches[0] if len(branches) == 1 else "",
        "changes": [] if omitted else all_changes,
        "change_count": total_count,
        "repositories": repo_views,
    }
    if changes_limit is not None:
        view["changes_omitted"] = omitted
        view["too_large"] = any_too_large
    return view


def run_multi_git(
    backend: SandboxBackend,
    workdir: Path | str,
    mounts: Sequence[GitMount],
    *,
    timeout_s: float = DEFAULT_COMMAND_TIMEOUT_S,
    max_output_bytes: int = MAX_COMMAND_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Read per-repository and aggregated live Git status, unified diff and commits."""
    repo_views: list[dict[str, Any]] = []
    all_changes: list[dict[str, Any]] = []
    all_patches: list[str] = []
    all_left_out: list[dict[str, Any]] = []
    all_commits: list[dict[str, Any]] = []
    rev_parts: list[tuple[str, str]] = []
    branches: list[str] = []
    remaining_bytes = max_output_bytes

    def read(folder: str, mount: GitMount, left: float) -> dict[str, Any]:
        return run_git(
            backend,
            folder,
            mount.base_sha,
            timeout_s=left,
            max_output_bytes=max_output_bytes,
        )

    for mount, sub in _read_mounts(backend, workdir, mounts, read, timeout_s=timeout_s):
        prefixed_patch = prefix_patch_paths(sub["patch"], mount.mount_path)
        remaining_bytes -= len(prefixed_patch.encode("utf-8", errors="replace"))
        if remaining_bytes < 0:
            raise Refused(TOO_LARGE, "workspace command output is too large")
        prefixed_changes = [
            {
                "code": item["code"],
                "path": f"{mount.mount_path}/{item['path']}",
                "repo": mount.repo,
                "mount_path": mount.mount_path,
            }
            for item in sub["changes"]
        ]
        prefixed_left_out = [
            {
                "reason": item["reason"],
                "path": f"{mount.mount_path}/{item['path']}",
                "repo": mount.repo,
                "mount_path": mount.mount_path,
            }
            for item in sub["left_out"]
        ]
        tagged_commits = [
            {**commit, "repo": mount.repo, "mount_path": mount.mount_path}
            for commit in sub["commits"]
        ]
        if sub["branch"] and sub["branch"] not in branches:
            branches.append(sub["branch"])
        rev_parts.append((mount.mount_path, str(sub["revision"])))
        all_changes.extend(prefixed_changes)
        if prefixed_patch:
            all_patches.append(prefixed_patch)
        all_left_out.extend(prefixed_left_out)
        all_commits.extend(tagged_commits)
        repo_views.append(
            {
                "repo": mount.repo,
                "mount_path": mount.mount_path,
                "base_sha": mount.base_sha,
                "revision": sub["revision"],
                "branch": sub["branch"],
                "changes": prefixed_changes,
                "change_count": len(prefixed_changes),
                "patch": prefixed_patch,
                "left_out": prefixed_left_out,
                "commits": tagged_commits,
            }
        )

    all_commits.sort(key=lambda item: item.get("authored_at") or "", reverse=True)
    return {
        "available": True,
        "revision": _combined_revision(rev_parts),
        "branch": branches[0] if len(branches) == 1 else "",
        "changes": all_changes,
        "change_count": len(all_changes),
        "patch": "".join(all_patches),
        "left_out": all_left_out,
        "commits": all_commits[:40],
        "repositories": repo_views,
    }


def read_multi_base_file(
    backend: SandboxBackend,
    workdir: Path | str,
    mounts: Sequence[GitMount],
    relative: str,
    *,
    max_bytes: int,
    timeout_s: float = DEFAULT_COMMAND_TIMEOUT_S,
) -> dict[str, Any]:
    """Read a base-commit file at ``<mount_path>/<inner_path>`` from its mounted repository."""
    mount_segment, sep, inner = relative.partition("/")
    if not sep or not inner:
        raise Refused(PATH_MISSING, "the base commit has no such file")
    matched = next((m for m in mounts if m.mount_path == mount_segment), None)
    if matched is None:
        raise Refused(PATH_MISSING, "the base commit has no such file")
    mounts = _closed_where_they_lead(backend, workdir, mounts, timeout_s=timeout_s)
    if any(m.mount_path == mount_segment and m.closed for m in mounts):
        raise Refused(REPOSITORY_CLOSED, "workspace path is in a repository that is closed")
    (matched,) = _with_starting_commits(backend, workdir, [matched], timeout_s=timeout_s)
    body = read_base_file(
        backend,
        _mount_workdir(workdir, matched.mount_path),
        matched.base_sha,
        inner,
        max_bytes=max_bytes,
        timeout_s=timeout_s,
    )
    return {**body, "path": relative}

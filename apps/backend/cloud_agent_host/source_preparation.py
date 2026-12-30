"""A chat's source, prepared by the trusted runner outside the sandbox."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import pathlib
import queue
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, BinaryIO, TypeGuard
from urllib.parse import urlparse

from cloud_agent_host.container.chat_sandbox_models import CHAT_WORKDIR
from cloud_agent_host.container.process_output import pump_process
from cloud_agent_host.container.sandbox import SandboxBackend, SandboxSpec
from cloud_agent_host.source_prefetch import SourcePrefetch
from cloud_agent_host.workspace.project_repositories import (
    finished_folders,
    finished_script,
    missing_commits_script,
    starting_commits,
    starting_commits_script,
)
from cloud_agent_shared.environment_snapshots import (
    MAX_LOCKFILES,
    EnvironmentSnapshotRef,
    is_lockfile,
)
from cloud_agent_shared.errors import SourceTooLarge
from cloud_agent_shared.git.branches import branch_name_for
from cloud_agent_shared.git.source_archive import (
    build_base_bundle,
    build_source_archive,
)
from cloud_agent_shared.git.source_cancellation import check_source_stop, checked_entries
from cloud_agent_shared.git.temporary_workspace import (
    EMPTY_TREE_SHA,
    TEMPORARY_WORKSPACE_BASE_SHA,
    TEMPORARY_WORKSPACE_BRANCH,
    TEMPORARY_WORKSPACE_COMMIT_MESSAGE,
    TEMPORARY_WORKSPACE_IGNORES,
    temporary_workspace_commit_env,
)
from cloud_agent_shared.secret_redaction import SecretRedactor

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable, Mapping, Sequence
    from contextlib import AbstractContextManager

    from cloud_agent_host.claimed_job import (
        ClaimedJob,
        ClaimedRepository,
    )
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.retained_backend import RetainedChatBackend
    from cloud_agent_host.container.sandbox_files import SandboxFiles

_GIT_TIMEOUT_S = 300.0
#: How long to wait before each further try of a fetch that failed for no lasting reason. All
#: tries together keep to ``_GIT_TIMEOUT_S``.
_FETCH_RETRY_WAITS_S = (2.0, 8.0)
#: What has to be left of that for a further try. A shorter one would only run out of time, and
#: hide what ended the one before it.
_FETCH_RETRY_MIN_S = 30.0
#: How often a running git command checks its deadline and a cancellation.
_CANCEL_POLL_S = 0.1
#: How often a bounded read of a sandbox command checks its deadline.
_READ_POLL_INTERVAL_S = 0.5
#: The shortest wait between two looks at how much a size-bounded clone has written.
_CLONE_WATCH_INTERVAL_S = 0.5

# Both are handed to git, which reads a leading `-` as an option even where an
# operand belongs; checked here too, since this process holds clone credentials.
_COMMIT_SHA = re.compile(r"[0-9a-fA-F]{7,64}")
_REPO_SLUG = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_MOUNT_PATH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,139}$")

# Read only by the runner: a job cannot choose where a repository credential goes.
ENV_REPO_CLONE_BASE_URL = "AGENT_REPO_CLONE_BASE_URL"

# For git the runner runs: no user config, hooks, credential helpers or prompts.
_GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "/bin/true",
    "GIT_LFS_SKIP_SMUDGE": "1",
}

# For git the platform runs inside the sandbox, on a repository whose configuration
# members can write; these command-line settings outrank it. ``safe.directory``:
# another user owns the repository. No fsmonitor or hook command runs. No missing
# object is fetched on demand, which would run a named remote's ``uploadpack`` or
# ``core.sshCommand``: an empty ``GIT_ALLOW_PROTOCOL`` allows no transport, and
# ``GIT_NO_LAZY_FETCH`` stops the fetch before it picks one.
SANDBOX_GIT_ENV = {
    "GIT_CONFIG_COUNT": "3",
    "GIT_CONFIG_KEY_0": "safe.directory",
    "GIT_CONFIG_VALUE_0": "*",
    "GIT_CONFIG_KEY_1": "core.fsmonitor",
    "GIT_CONFIG_VALUE_1": "",
    "GIT_CONFIG_KEY_2": "core.hooksPath",
    "GIT_CONFIG_VALUE_2": "/dev/null",
    "GIT_ALLOW_PROTOCOL": "",
    "GIT_NO_LAZY_FETCH": "1",
}
#: For a repository of a project: ``/workspace`` around it may be a repository of the agent's own.
_PROJECT_GIT_ENV = {**SANDBOX_GIT_ENV, "GIT_CEILING_DIRECTORIES": CHAT_WORKDIR}


class WorktreeError(Exception):
    """Raised when the job's repository could not be materialized."""


class CheckoutTooLarge(WorktreeError):
    """The repository is over this host's import limit; the message is written for the owner."""


class RepositoryNotFetched(WorktreeError):
    """The repository could not be fetched; the message is written for the owner.

    What Git said can name this deployment's own Git server, so it is only the ``__cause__``.
    """


class WorkspaceDamaged(WorktreeError):
    """A workspace whose repository Git cannot use, kept as it is; the message is for the owner."""

    def __init__(self, repo: str | None, found: str, repair: str) -> None:
        what = f"the repository {repo}" if repo else "this task's workspace"
        super().__init__(
            f"Your message did not reach the agent, because Git cannot use {what}: {found}. "
            f"The files were left as they are. {repair} Then send the message again, or start a new "
            "task."
        )


class SandboxGitError(WorktreeError):
    """Raised when a command run in the sandbox ended with a nonzero exit."""

    def __init__(self, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.exit_code = exit_code


#: What Git exits with for ``cat-file -e <sha>^{commit}`` when it cannot resolve
#: the commit. ``docker exec`` itself never exits so: it uses 1, 126, 127 and 128
#: plus a signal.
_GIT_FATAL = 128


def _run_git(
    args: list[str],
    *,
    cwd: str | None = None,
    env_extra: dict[str, str] | None = None,
    input_text: str | None = None,
    stop: threading.Event | None = None,
    max_bytes: int | None = None,
    timeout_s: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run one git command hermetically, ending it on ``stop``, a timeout or its size limit.

    ``timeout_s`` is ``_GIT_TIMEOUT_S`` unless given.

    ``max_bytes`` bounds what the command may write into ``cwd``, which is on the
    disk every retained chat shares: git is stopped while it writes, not refused
    after. A command that is ended is killed with its whole process group, since
    a fetch writes through children of its own. Output that is not UTF-8 is kept
    as surrogates.
    """
    check_source_stop(stop)
    limit_s = _GIT_TIMEOUT_S if timeout_s is None else timeout_s
    input_bytes = None if input_text is None else input_text.encode()
    with subprocess.Popen(
        ["git", *args],
        cwd=cwd,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **_GIT_ENV, **(env_extra or {})},
        stdin=subprocess.DEVNULL if input_bytes is None else subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        deadline = time.monotonic() + limit_s
        next_look = 0.0
        try:
            while True:
                check_source_stop(stop)
                now = time.monotonic()
                if now >= deadline:
                    raise subprocess.TimeoutExpired(process.args, limit_s)
                if cwd is not None and max_bytes is not None and now >= next_look:
                    _refuse_a_large_checkout(cwd, max_bytes)
                    # A look walks the whole checkout, so the wait grows with its cost.
                    cost = time.monotonic() - now
                    next_look = time.monotonic() + max(_CLONE_WATCH_INTERVAL_S, 4 * cost)
                try:
                    stdout, stderr = process.communicate(
                        input=input_bytes, timeout=min(_CANCEL_POLL_S, deadline - now)
                    )
                except subprocess.TimeoutExpired:
                    input_bytes = None
                    continue
                check_source_stop(stop)
                break
        except BaseException:
            # The leader may have exited while a child still holds its pipes.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise
    if cwd is not None and max_bytes is not None:
        _refuse_a_large_checkout(cwd, max_bytes)
    return subprocess.CompletedProcess(
        process.args,
        process.returncode,
        stdout.decode(errors="surrogateescape"),
        stderr.decode(errors="replace"),
    )


#: What a failed fetch's output holds, in lower case, and what it tells the owner.
_FETCH_FAILURES = (
    (
        ("not our ref", "couldn't find remote ref", "unadvertised object"),
        "the repository does not have this commit",
    ),
    (
        (
            "repository not found",
            "' not found",
            "could not read username",
            "authentication failed",
            "does not appear to be a git repository",
            "returned error: 403",
        ),
        "the repository does not exist, or this chat may not read it",
    ),
)


def _fetch_failure_reason(said: str) -> str | None:
    """Why Git could not fetch, in fixed words; ``None`` when the owner can do nothing about it."""
    lowered = said.lower()
    for marks, reason in _FETCH_FAILURES:
        if any(mark in lowered for mark in marks):
            return reason
    return None


def _refuse_a_large_checkout(workdir: str, max_bytes: int) -> None:
    if _checkout_bytes(workdir) > max_bytes:
        raise CheckoutTooLarge(
            f"source checkout exceeds this host's {max_bytes / (1 << 20):g} MiB retained "
            "import size limit; the clone was stopped before it finished"
        )


def _checkout_bytes(workdir: str) -> int:
    """Total size of the regular files under ``workdir``, as the import limit counts it."""
    total = 0
    for directory, _names, files in os.walk(workdir):
        for name in files:
            try:
                info = os.lstat(os.path.join(directory, name))
            except OSError:
                # Git renames its temporary and lock files as it goes.
                continue
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
    return total


def tracked_lockfiles(
    workdir: str, *, stop: threading.Event | None = None
) -> dict[str, str] | None:
    """Each tracked dependency manifest's object id.

    ``None`` when Git cannot say, there are too many to record, or one has a
    name that is not UTF-8.
    """
    listed = _run_git(["ls-files", "-s", "-z"], cwd=workdir, stop=stop)
    if listed.returncode != 0:
        return None
    found: dict[str, str] = {}
    for entry in checked_entries(listed.stdout.split("\0"), stop):
        meta, _, path = entry.partition("\t")
        fields = meta.split()
        if len(fields) != 3 or not is_lockfile(path):
            continue
        if any("\udc80" <= char <= "\udcff" for char in path):
            return None
        found[path] = fields[1]
        if len(found) > MAX_LOCKFILES:
            return None
    return found


def _choose_environment_snapshot(
    job: ClaimedJob,
    spec: ChatSandboxSpec,
    source: GitSourcePrefetch | None,
    *,
    new_group: bool,
    stopped: Callable[[], bool],
) -> tuple[EnvironmentSnapshotRef | None, str | None]:
    """Whether a new workspace starts from the snapshot it was handed, and what to report.

    Only a group this turn creates can, and only from a snapshot built on this
    host's sandbox image and from the checkout's own dependency manifests. The
    outcome is ``None`` when there is nothing to report.
    """
    environment = job.environment
    if (
        not new_group
        or source is None
        or environment is None
        or not environment.setup_script
        or not environment.setup_fingerprint
    ):
        return None, None
    offered = job.environment_snapshot
    if offered is None:
        return None, "absent"
    if offered.base_image != spec.sandbox_image_digest:
        return None, "image_changed"
    lockfiles = source.lockfiles(stopped=stopped)
    if lockfiles is None:
        return None, None
    if lockfiles != offered.lockfiles:
        return None, "lockfiles_changed"
    return offered, None


def _auth_env(clone_token: str | None) -> dict[str, str]:
    """Carry the clone credential in git's environment.

    So the token is never in ``.git/config``, which is about to be archived into
    the chat container, nor in process arguments, which ``ps`` shows.
    """
    if not clone_token:
        return {}
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {_basic_credential(clone_token)}",
    }


def _basic_credential(clone_token: str) -> str:
    """Return the HTTP Basic value git is given for the clone credential."""
    return base64.b64encode(f"x-access-token:{clone_token}".encode()).decode()


def _without_clone_credential(said: str, clone_token: str | None) -> str:
    """Git's output with the credential masked: a turn's own redactor does not hold it."""
    if not clone_token:
        return said
    return SecretRedactor(
        {"clone_token": clone_token, "clone_credential": _basic_credential(clone_token)}
    ).text(said)


def _assert_no_credential_on_disk(
    workdir: str, clone_token: str | None, *, stop: threading.Event | None = None
) -> None:
    """Fail rather than stream a worktree that carries the clone credential into the sandbox."""
    if not clone_token:
        return
    # Git is only handed the Basic header value. The 15-byte ``x-access-token:``
    # prefix is a whole number of base64 groups, so the token's own encoding
    # appears verbatim inside it.
    forms = (
        clone_token,
        _basic_credential(clone_token),
        base64.b64encode(clone_token.encode()).decode().rstrip("="),
    )
    git_dir = pathlib.Path(workdir) / ".git"
    for path in checked_entries(git_dir.rglob("*"), stop):
        # Object and pack files hold repository content, compressed.
        if not path.is_file() or path.is_symlink() or "objects" in path.parts:
            continue
        try:
            if path.stat().st_size > 1_000_000:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if any(form in text for form in forms):
            raise WorktreeError(
                f"refusing to run: the clone credential was written to .git/{path.name}, "
                "which the sandbox would be able to read"
            )


def _init_repository(workdir: str, stop: threading.Event | None, *, timeout_s: float) -> None:
    init = _run_git(["init", "--quiet", workdir], stop=stop, timeout_s=timeout_s)
    if init.returncode != 0:
        raise WorktreeError(f"git init failed: {init.stderr.strip()[:200]}")


def _wait_to_retry(seconds: float, stop: threading.Event | None) -> None:
    """Wait, ending with ``stop``, which may be an event that only ``is_set`` answers for."""
    until = time.monotonic() + seconds
    while (left := until - time.monotonic()) > 0:
        check_source_stop(stop)
        time.sleep(min(left, _CANCEL_POLL_S))
    check_source_stop(stop)


def _fetch_commit(
    workdir: str,
    url: str,
    ref: str,
    *,
    auth: dict[str, str],
    stop: threading.Event | None,
    max_bytes: int | None,
) -> str | None:
    """Fetch ``ref`` into a new repository in ``workdir``; what Git said if it could not.

    A failure that names no lasting reason, as a server error or a broken connection, is tried
    again. Each try starts from an empty repository, as what a broken fetch leaves behind counts
    toward ``max_bytes``. Raises ``TimeoutExpired`` once all tries took ``_GIT_TIMEOUT_S``.
    """
    deadline = time.monotonic() + _GIT_TIMEOUT_S
    waits = iter(_FETCH_RETRY_WAITS_S)
    while True:
        _init_repository(workdir, stop, timeout_s=max(0.0, deadline - time.monotonic()))
        # `--end-of-options` so a ref that survived the caller's shape check still
        # cannot be parsed as an option by a git version we did not anticipate.
        fetch = _run_git(
            ["fetch", "--quiet", "--depth", "2", url, "--end-of-options", ref],
            cwd=workdir,
            env_extra=auth,
            stop=stop,
            max_bytes=max_bytes,
            timeout_s=max(0.0, deadline - time.monotonic()),
        )
        if fetch.returncode == 0:
            return None
        said = (fetch.stderr or fetch.stdout).strip()
        wait = next(waits, None)
        if (
            wait is None
            or _fetch_failure_reason(said) is not None
            or time.monotonic() + wait + _FETCH_RETRY_MIN_S > deadline
        ):
            return said
        _wait_to_retry(wait, stop)
        try:
            shutil.rmtree(os.path.join(workdir, ".git"))
        except OSError as exc:
            raise WorktreeError("could not remove what an unfinished fetch left") from exc


def prepare_worktree(
    *,
    workdir: str,
    repo: str,
    base_sha: str | None,
    clone_token: str | None = None,
    remote_base: str = "https://github.com",
    max_bytes: int | None = None,
    stop: threading.Event | None = None,
) -> str:
    """Materialize the job's repository in ``workdir`` and return its commit.

    Runs in the trusted runner before the agent starts, while the worktree is
    still ours, so running git here is safe. The fetch, by URL, brings the
    commit and its parent, so ``git show`` is the commit's diff and a bundle can
    carry only what it adds. ``max_bytes`` bounds what may be written.
    """
    parts = repo.split("/") if repo else []
    if (
        not _REPO_SLUG.fullmatch(repo or "")
        or len(parts) != 2
        or any(part in {".", ".."} for part in parts)
    ):
        raise WorktreeError(f"repo must be 'owner/name', got {repo!r}")
    if base_sha and not _COMMIT_SHA.fullmatch(base_sha):
        raise WorktreeError(f"base_sha must be a commit hash, got {base_sha!r}")

    url = f"{remote_base.rstrip('/')}/{repo}.git"
    ref = base_sha or "HEAD"
    failed = f"could not fetch {repo}@{ref}"
    try:
        said = _fetch_commit(
            workdir, url, ref, auth=_auth_env(clone_token), stop=stop, max_bytes=max_bytes
        )
    except subprocess.TimeoutExpired as exc:
        minutes = f"{_GIT_TIMEOUT_S / 60:g} minutes"
        raise RepositoryNotFetched(f"{failed}: it did not arrive within {minutes}") from exc
    if said is not None:
        reason = _fetch_failure_reason(said)
        if not base_sha and "couldn't find remote ref head" in said.lower():
            reason = "the repository has no commit yet"
        raise RepositoryNotFetched(
            failed if reason is None else f"{failed}: {reason}"
        ) from WorktreeError(_without_clone_credential(said, clone_token) or "no output")

    checkout = _run_git(
        ["checkout", "--quiet", "--detach", "FETCH_HEAD"],
        cwd=workdir,
        stop=stop,
        max_bytes=max_bytes,
    )
    if checkout.returncode != 0:
        raise WorktreeError(f"could not check out {ref}: {checkout.stderr.strip()[:200]}")

    if _run_git(["remote", "add", "origin", url], cwd=workdir, stop=stop).returncode != 0:
        raise WorktreeError("could not record origin")
    resolved = _run_git(["rev-parse", "HEAD"], cwd=workdir, stop=stop).stdout.strip()
    _assert_no_credential_on_disk(workdir, clone_token, stop=stop)
    return resolved or (base_sha or "")


def prepare_temporary_worktree(*, workdir: str, stop: threading.Event | None = None) -> str:
    """Start a temporary workspace in ``workdir`` and return its first commit.

    One empty commit on ``main``, the same in every temporary workspace: the
    control plane already recorded it as the job's base, so it is checked.
    """

    def git(
        args: list[str],
        *,
        env_extra: dict[str, str] | None = None,
        input_text: str | None = None,
    ) -> str:
        result = _run_git(args, cwd=workdir, env_extra=env_extra, input_text=input_text, stop=stop)
        if result.returncode != 0:
            raise WorktreeError(
                f"could not start the temporary workspace: git {args[0]} failed: "
                f"{result.stderr.strip()[:200]}"
            )
        return result.stdout.strip()

    git(["init", "--quiet", workdir])
    info = pathlib.Path(workdir, ".git", "info")
    info.mkdir(exist_ok=True)
    with (info / "exclude").open("a", encoding="utf-8") as exclude:
        exclude.write("".join(f"{pattern}\n" for pattern in TEMPORARY_WORKSPACE_IGNORES))
    # Written rather than assumed: commit-tree refuses a tree it cannot read.
    if git(["mktree"], input_text="") != EMPTY_TREE_SHA:
        raise WorktreeError("could not start the temporary workspace: unexpected empty tree")
    commit = git(
        ["commit-tree", "--no-gpg-sign", EMPTY_TREE_SHA, "-m", TEMPORARY_WORKSPACE_COMMIT_MESSAGE],
        env_extra=temporary_workspace_commit_env(),
    )
    if commit != TEMPORARY_WORKSPACE_BASE_SHA:
        raise WorktreeError(
            f"temporary workspace commit {commit[:12]} is not the expected "
            f"{TEMPORARY_WORKSPACE_BASE_SHA[:12]}"
        )
    branch = f"refs/heads/{TEMPORARY_WORKSPACE_BRANCH}"
    git(["update-ref", branch, commit])
    git(["symbolic-ref", "HEAD", branch])
    return commit


def repo_clone_base_url(*, clone_token: str | None = None) -> str:
    """The operator-selected repository origin; GitHub by default.

    A repository credential is never sent over plaintext HTTP or the git protocol.
    """
    base = os.environ.get(ENV_REPO_CLONE_BASE_URL, "").strip() or "https://github.com"
    parsed = urlparse(base)
    if parsed.scheme not in {"https", "http", "git"} or not parsed.hostname:
        raise WorktreeError(f"{ENV_REPO_CLONE_BASE_URL} must be an http(s) or git URL")
    if parsed.username or parsed.password:
        # Each sandbox keeps the address as its ``origin``.
        raise WorktreeError(f"{ENV_REPO_CLONE_BASE_URL} must not contain a login")
    if clone_token and parsed.scheme != "https":
        raise WorktreeError(
            f"refusing to send a repository credential over {parsed.scheme!r}; "
            f"{ENV_REPO_CLONE_BASE_URL} must use https when clone_token is present"
        )
    return base.rstrip("/")


def _branch_refs_conflict(left: str, right: str) -> bool:
    """Git stores one branch as a file, so neither name can be a path prefix of the other."""
    a = left.strip("/")
    b = right.strip("/")
    return bool(a) and bool(b) and (a == b or b.startswith(f"{a}/") or a.startswith(f"{b}/"))


def _can_pin(base_ref: str | None, output_branch: str | None) -> TypeGuard[str]:
    """Whether ``base_ref`` can be a branch beside the workspace's own, if Git takes the name."""
    # ``--branch`` takes the name as its next argument, so a leading ``-`` would
    # be parsed as an option.
    return (
        base_ref is not None
        and base_ref != ""
        and not base_ref.startswith("-")
        and (output_branch is None or not _branch_refs_conflict(base_ref, output_branch))
    )


def pin_base_branch(
    workdir: str,
    base_ref: str | None,
    commit: str,
    *,
    output_branch: str | None = None,
    stop: threading.Event | None = None,
) -> None:
    """Point ``base_ref`` at ``commit`` so the sandbox can diff without fetching.

    A name git would refuse, or cannot store beside the workspace branch, is
    skipped: the conversation still has its commit. A name git accepts but
    cannot update fails the checkout, rather than leaving a review with no base.
    """
    if not _can_pin(base_ref, output_branch) or not _COMMIT_SHA.fullmatch(commit):
        return
    checked = _run_git(["check-ref-format", "--branch", base_ref], cwd=workdir, stop=stop)
    if checked.returncode != 0:
        return
    pinned = _run_git(
        ["update-ref", "--no-deref", f"refs/heads/{base_ref}", commit],
        cwd=workdir,
        stop=stop,
    )
    if pinned.returncode != 0:
        raise WorktreeError(f"could not pin base branch {base_ref}: {pinned.stderr.strip()[:200]}")


def checkout_output_branch(
    workdir: str, branch_id: str, *, stop: threading.Event | None = None
) -> str:
    """Put a fresh durable worktree on the conversation's local ``agent/<id>`` branch."""
    branch = branch_name_for(branch_id)
    switched = _run_git(["checkout", "--quiet", "-B", branch, "HEAD"], cwd=workdir, stop=stop)
    if switched.returncode != 0:
        raise WorktreeError(
            f"could not create workspace branch {branch}: {switched.stderr.strip()[:200]}"
        )
    return branch


def _read_bounded(process: Any, *, what: str, deadline_s: float, max_bytes: int) -> str:
    """Drain a sandbox process's stdout under a deadline and a byte cap.

    The worktree and its ``.git/config`` are the agent's: a command configured
    there that never returns would hold this runner, and its renewed lease, for
    good. ``what`` names the read in every error.
    """
    chunks: list[str] = []
    total = 0
    output = pump_process(process, process.chunks(), name="agent-git-read")
    deadline = time.monotonic() + deadline_s
    try:
        while True:
            if time.monotonic() > deadline:
                raise WorktreeError(
                    f"{what} exceeded {deadline_s:.0f}s; the working tree's git "
                    "configuration is agent-controlled and may be hostile"
                )
            try:
                chunk = output.get(timeout=_READ_POLL_INTERVAL_S)
            except queue.Empty:
                continue
            if chunk is None:
                break
            total += len(chunk.encode())
            if total > max_bytes:
                raise WorktreeError(
                    f"{what} exceeded {max_bytes} bytes of output; refusing to "
                    "buffer unbounded agent output"
                )
            chunks.append(chunk)
    except BaseException:
        output.close(drain=True)
        process.abandon()
        raise
    finally:
        output.close()

    exit_code = process.wait()
    if exit_code != 0:
        stderr = process.stderr_text().strip()
        raise SandboxGitError(f"{what} failed (exit {exit_code}): {stderr[-500:]}", exit_code)
    return "".join(chunks)


def _validate_mount_path(mount_path: str) -> str:
    """Ensure a multi-repo directory segment cannot traverse paths or inject Git options."""
    if not _MOUNT_PATH.fullmatch(mount_path) or mount_path.lower() == ".git":
        raise WorktreeError(f"invalid repository mount path: {mount_path!r}")
    return mount_path


def _directory_bytes(root: str) -> int:
    """Total regular-file and symlink bytes materialized under ``root``."""
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(dirpath, name)).st_size
    return total


def _multi_repo_manifest_digest(pairs: Sequence[tuple[str, str]]) -> str:
    """Deterministic 64-hex SHA-256 digest matching control-plane multi-repo settlement."""
    joined = "\n".join(f"{repo}:{sha}" for repo, sha in pairs)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _resident_base_ready(workdir: str, job: ClaimedJob, backend: SandboxBackend) -> bool:
    """Whether the turn's pinned base is resolvable in the retained workspace."""
    repositories = getattr(job, "repositories", ()) or ()
    if repositories:
        return not _mounts_without_base(workdir, repositories, backend)
    if not job.base_sha:
        return True
    return _sandbox_has_commit(workdir, job.base_sha, backend)


def _ask_repositories(workdir: str, script: str, what: str, backend: SandboxBackend) -> str:
    """Run a script of :mod:`cloud_agent_host.workspace.project_repositories` in the project's folder."""
    process = backend.spawn(
        SandboxSpec(
            argv=["/bin/sh", "-c", script],
            workdir=workdir,
            env=dict(SANDBOX_GIT_ENV),
            offline=True,
        )
    )
    return _read_bounded(process, what=what, deadline_s=_GIT_TIMEOUT_S, max_bytes=65536)


def _mounts_without_base(
    workdir: str, repositories: Sequence[ClaimedRepository], backend: SandboxBackend
) -> frozenset[str]:
    """The folders whose repository lost the commit its changes are measured from.

    One the agent deleted or moved away is none of them: nothing there needs the commit, and the
    chat goes on without that repository.
    """
    bases = [
        (_validate_mount_path(entry.mount_path), entry.base_sha)
        for entry in repositories
        if entry.base_sha
    ]
    if not bases:
        return frozenset()
    what = "checking the project's base commits"
    return frozenset(
        _ask_repositories(workdir, missing_commits_script(bases), what, backend).splitlines()
    )


def missing_repository_bases(
    repositories: Sequence[ClaimedRepository], backend: SandboxBackend
) -> dict[str, str]:
    """The starting commit of each repository of a project that has none recorded.

    A first turn that ended early leaves them unknown to the control plane, which records what a
    turn reports for them.
    """
    unknown = {
        _validate_mount_path(entry.mount_path): entry.repo
        for entry in repositories
        if not entry.base_sha
    }
    if not unknown:
        return {}
    found = starting_commits(
        _ask_repositories(
            CHAT_WORKDIR,
            starting_commits_script(list(unknown)),
            "reading the project's starting commits",
            backend,
        )
    )
    return {repo: found[mount] for mount, repo in unknown.items() if mount in found}


def finished_workspace_commit(job: ClaimedJob, backend: RetainedChatBackend) -> str | None:
    """The commit a new chat's workspace was prepared at, if its preparation came to its end.

    ``None`` for one that was not finished, or that does not hold the commit the chat is pinned to.
    One finished repository of a project is enough: the owner may have deleted or damaged the
    others since. Raises :class:`WorkspaceDamaged` where Git cannot tell.
    """
    repos = {_validate_mount_path(entry.mount_path): entry.repo for entry in job.repositories or ()}
    folders = list(repos) or ["."]
    what = "checking whether the workspace was prepared"
    finished, unreadable = finished_folders(
        _ask_repositories(CHAT_WORKDIR, finished_script(folders), what, backend)
    )
    if not finished:
        if not unreadable:
            return None
        folder = unreadable[0]
        config = os.path.normpath(f"{CHAT_WORKDIR}/{folder}/.git/config")
        raise WorkspaceDamaged(
            repos.get(folder, job.repo),
            f"it cannot read {config}",
            'Repair that file in the terminal. Keep the line "sharedRepository = group" under [core]: '
            "without it, the next message prepares the workspace again and removes your files.",
        )
    if repos:
        return _retained_head(backend, job.repositories)
    if job.base_sha:
        if _sandbox_has_commit(CHAT_WORKDIR, job.base_sha, backend):
            return job.base_sha
    elif found := starting_commits(
        _ask_repositories(CHAT_WORKDIR, starting_commits_script(folders), what, backend)
    ):
        return found["."]
    if not _git_opens_workspace(backend):
        raise WorkspaceDamaged(
            job.repo,
            f"it cannot open {CHAT_WORKDIR}/.git, where the file HEAD may be missing or damaged",
            "Repair it in the terminal.",
        )
    if job.base_sha:
        return None
    raise WorkspaceDamaged(
        job.repo,
        f"HEAD in {CHAT_WORKDIR} names no commit",
        "In the terminal, switch to a branch that has a commit, or make one.",
    )


def _git_opens_workspace(backend: RetainedChatBackend) -> bool:
    what = "opening the workspace's repository"
    try:
        _ask_repositories(CHAT_WORKDIR, "git rev-parse --git-dir", what, backend)
    except SandboxGitError as exc:
        if exc.exit_code != _GIT_FATAL:
            raise
        return False
    return True


def _sandbox_has_commit(
    workdir: str,
    commit: str,
    backend: SandboxBackend,
    env: Mapping[str, str] = SANDBOX_GIT_ENV,
) -> bool:
    """Does the retained workspace resolve ``commit``? Asked inside the sandbox.

    Trusted-runner git would execute what the agent left in ``.git/config``. Only
    Git's own answer means missing: a probe that ran out of time or output, or
    that Docker could not run, raises, since after an import a base read as
    missing costs the chat its context.
    """
    if not _COMMIT_SHA.fullmatch(commit):
        return False
    process = backend.spawn(
        SandboxSpec(
            argv=["git", "cat-file", "-e", f"{commit}^{{commit}}"],
            workdir=workdir,
            env=dict(env),
            offline=True,
        )
    )
    try:
        _read_bounded(
            process,
            what="checking the pinned base commit",
            deadline_s=_GIT_TIMEOUT_S,
            max_bytes=65536,
        )
    except SandboxGitError as exc:
        if exc.exit_code != _GIT_FATAL:
            raise
        return False
    return True


@dataclass(frozen=True)
class SourceRequest:
    """Which source a new workspace starts from, and where its work goes."""

    repo: str | None
    base_sha: str | None
    #: The conversation's workspace, which names the output branch.
    thread_id: str
    base_ref: str | None = None
    clone_token: str | None = field(default=None, repr=False)
    repositories: tuple[ClaimedRepository, ...] = ()

    @classmethod
    def for_job(cls, job: ClaimedJob) -> SourceRequest:
        """The source a claimed turn's new workspace starts from."""
        return cls(
            repo=job.repo,
            base_sha=job.base_sha,
            thread_id=job.thread_id,
            base_ref=job.base_ref,
            clone_token=job.clone_token,
            repositories=tuple(getattr(job, "repositories", ()) or ()),
        )


def materialize(
    request: SourceRequest,
    workdir: str,
    *,
    max_bytes: int | None = None,
    stop: threading.Event | None = None,
) -> str:
    """Check out ``request``'s base in ``workdir`` and return its commit.

    The one way a source reaches the runner's disk, for a new chat and for a
    follow-up whose base its workspace lost. With no repository, the base is the
    fixed empty commit of a temporary workspace, rebuilt exactly.
    """
    if request.repo is None:
        return prepare_temporary_worktree(workdir=workdir, stop=stop)
    return prepare_worktree(
        workdir=workdir,
        repo=request.repo,
        base_sha=request.base_sha,
        clone_token=request.clone_token,
        remote_base=repo_clone_base_url(clone_token=request.clone_token),
        max_bytes=max_bytes,
        stop=stop,
    )


class GitSourcePrefetch(SourcePrefetch):
    """A new workspace's source of at most ``max_bytes``, made with this module's Git steps."""

    def __init__(
        self,
        request: SourceRequest,
        *,
        uid: int,
        gid: int,
        max_bytes: int,
        timed: AbstractContextManager[None] | None = None,
    ) -> None:
        self._request = request
        self._uid = uid
        self._gid = gid
        self._max_bytes = max_bytes
        self._repository_bases: dict[str, str] = {}
        super().__init__(timed)

    @property
    def repository_bases(self) -> dict[str, str]:
        """Per-repository resolved starting commits for a multi-repository checkout."""
        return dict(self._repository_bases)

    def _check_out(self, workdir: str, stop: threading.Event) -> str:
        if self._request.repositories:
            return self._check_out_repositories(workdir, stop)
        base_sha = materialize(self._request, workdir, max_bytes=self._max_bytes, stop=stop)
        if self._request.repo is None:
            # Nothing to clone and nothing to publish, so no output branch.
            return base_sha
        check_source_stop(stop)
        # Without a claim sha the fetch is the repository default, so the
        # requested name would point at the wrong commit.
        if self._request.base_sha:
            pin_base_branch(
                workdir,
                self._request.base_ref,
                base_sha,
                output_branch=branch_name_for(self._request.thread_id),
                stop=stop,
            )
        checkout_output_branch(workdir, self._request.thread_id, stop=stop)
        return base_sha

    def _check_out_repositories(self, workdir: str, stop: threading.Event) -> str:
        remaining = self._max_bytes
        resolved_pairs: list[tuple[str, str]] = []
        for entry in self._request.repositories:
            check_source_stop(stop)
            mount = _validate_mount_path(entry.mount_path)
            repo_dir = os.path.join(workdir, mount)
            os.makedirs(repo_dir, exist_ok=True)
            try:
                sha = prepare_worktree(
                    workdir=repo_dir,
                    repo=entry.repo,
                    base_sha=entry.base_sha,
                    clone_token=entry.clone_token,
                    remote_base=repo_clone_base_url(clone_token=entry.clone_token),
                    max_bytes=remaining,
                    stop=stop,
                )
            except CheckoutTooLarge as exc:
                raise self._project_too_large(entry.repo) from exc
            check_source_stop(stop)
            checkout_output_branch(repo_dir, self._request.thread_id, stop=stop)
            used = _directory_bytes(repo_dir)
            remaining -= used
            if remaining < 0:
                raise self._project_too_large(entry.repo)
            self._repository_bases[entry.repo] = sha
            resolved_pairs.append((entry.repo, sha))
        return _multi_repo_manifest_digest(resolved_pairs)

    def _project_too_large(self, repo: str) -> CheckoutTooLarge:
        """The refusal at the repository that did not fit: the limit is of all of them together."""
        return CheckoutTooLarge(
            f"source checkout exceeds this host's {self._max_bytes / (1 << 20):g} MiB retained "
            f"import size limit, which the project's repositories share; the clone was stopped at "
            f"{repo}"
        )

    def _list_lockfiles(self, workdir: str, stop: threading.Event) -> dict[str, str] | None:
        if self._request.repositories:
            return None
        return tracked_lockfiles(workdir, stop=stop)

    def _build_archive(self, workdir: str, out: BinaryIO, stop: threading.Event) -> None:
        try:
            build_source_archive(
                workdir, out, uid=self._uid, gid=self._gid, max_bytes=self._max_bytes, stop=stop
            )
        except SourceTooLarge as exc:
            if not self._request.repositories:
                raise
            raise SourceTooLarge(f"{exc}, which the project's repositories share") from exc


def import_retained_base(
    *,
    request: SourceRequest,
    files: SandboxFiles,
    spec: ChatSandboxSpec,
    backend: SandboxBackend,
    max_bytes: int | None = None,
    stop: threading.Event | None = None,
) -> str:
    """Fetch a follow-up base outside the sandbox and import objects only.

    The bundle carries only what the commit adds when the workspace holds its
    parent: the whole tree of a large repository does not fit one. ``max_bytes``
    bounds each repository's checkout, of which one is on the disk at a time.
    """
    if request.repositories:
        lacking = _mounts_without_base(CHAT_WORKDIR, request.repositories, backend)
        for entry in request.repositories:
            if entry.mount_path not in lacking:
                continue
            sub_workdir = f"{CHAT_WORKDIR}/{entry.mount_path}"
            sub_request = SourceRequest(
                repo=entry.repo,
                base_sha=entry.base_sha,
                thread_id=request.thread_id,
                clone_token=entry.clone_token,
            )
            with tempfile.TemporaryDirectory(prefix="cloud-agent-base-") as source:
                resolved = materialize(sub_request, source, max_bytes=max_bytes, stop=stop)
                parent = _run_git(["rev-parse", "--verify", "--quiet", "HEAD^1"], cwd=source)
                sub_held = (parent.stdout.strip() or None) if parent.returncode == 0 else None
                if sub_held and not _sandbox_has_commit(
                    sub_workdir, sub_held, backend, _PROJECT_GIT_ENV
                ):
                    sub_held = None
                with build_base_bundle(source, commit=resolved, prerequisite=sub_held) as bundle:
                    files.import_base_bundle(
                        spec,
                        bundle,
                        commit=resolved,
                        env=dict(_PROJECT_GIT_ENV),
                        workdir=sub_workdir,
                    )
        return _multi_repo_manifest_digest(
            [(entry.repo, entry.base_sha) for entry in request.repositories if entry.base_sha]
        )
    with tempfile.TemporaryDirectory(prefix="cloud-agent-base-") as source:
        resolved = materialize(request, source, max_bytes=max_bytes, stop=stop)
        held: str | None = None
        # A temporary workspace's empty commit has no parent.
        if request.repo is not None:
            parent = _run_git(["rev-parse", "--verify", "--quiet", "HEAD^1"], cwd=source)
            held = (parent.stdout.strip() or None) if parent.returncode == 0 else None
            if held and not _sandbox_has_commit(CHAT_WORKDIR, held, backend):
                held = None
        with build_base_bundle(source, commit=resolved, prerequisite=held) as bundle:
            files.import_base_bundle(
                spec,
                bundle,
                commit=resolved,
                base_ref=(
                    request.base_ref
                    if request.repo is not None
                    and _can_pin(request.base_ref, branch_name_for(spec.thread_id))
                    else None
                ),
                env=dict(SANDBOX_GIT_ENV),
            )
    return resolved


def _retained_head(
    backend: RetainedChatBackend,
    repositories: Sequence[ClaimedRepository] = (),
) -> str:
    if repositories:
        found = missing_repository_bases(repositories, backend)
        bases = ((entry.repo, entry.base_sha or found.get(entry.repo)) for entry in repositories)
        return _multi_repo_manifest_digest([(repo, base) for repo, base in bases if base])
    process = backend.spawn(
        SandboxSpec(
            argv=["git", "rev-parse", "HEAD"],
            workdir=CHAT_WORKDIR,
            env=dict(SANDBOX_GIT_ENV),
            offline=True,
        )
    )
    return _read_bounded(
        process, what="reading the workspace's HEAD", deadline_s=_GIT_TIMEOUT_S, max_bytes=65536
    ).strip()

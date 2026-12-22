"""Real-git tests for the trusted initial checkout streamed into a chat."""

from __future__ import annotations

import base64
import os
import pathlib
import signal
import subprocess
import tempfile
import threading
import time
import traceback
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from tests.support.claims import CLAIM_DEFAULTS

from cloud_agent_host.claimed_job import ClaimedJob
from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.container.sandbox import ProcessBackend, SandboxSpec
from cloud_agent_host.service.local_settings import source_import_max_bytes
from cloud_agent_host.turn import source_preparation
from cloud_agent_host.turn.source_preparation import (
    SANDBOX_GIT_ENV,
    GitSourcePrefetch,
    WorktreeError,
    _assert_no_credential_on_disk,
    _auth_env,
    _import_retained_base,
    checkout_output_branch,
    pin_base_branch,
    prepare_worktree,
    repo_clone_base_url,
)
from cloud_agent_shared.git.source_archive import DEFAULT_MAX_SOURCE_ARCHIVE_BYTES

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from cloud_agent_host.container.sandbox import SandboxProcess


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_AUTHOR_NAME": "T",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "T",
            "GIT_COMMITTER_EMAIL": "t@example.com",
        },
    ).stdout


def test_clone_origin_defaults_to_github_and_accepts_a_local_git_service():
    assert repo_clone_base_url({}) == "https://github.com"
    assert (
        repo_clone_base_url({"AGENT_REPO_CLONE_BASE_URL": "git://local-repo/"})
        == "git://local-repo"
    )


def test_source_import_limit_is_a_host_setting_in_mib():
    assert source_import_max_bytes({}) == DEFAULT_MAX_SOURCE_ARCHIVE_BYTES
    assert source_import_max_bytes({"AGENT_SOURCE_IMPORT_MAX_MIB": " 4096 "}) == 4096 << 20


@pytest.mark.parametrize("raw", ["4G", "0", "65537"])
def test_source_import_limit_keeps_the_default_for_an_unusable_value(raw, capsys):
    assert (
        source_import_max_bytes({"AGENT_SOURCE_IMPORT_MAX_MIB": raw})
        == DEFAULT_MAX_SOURCE_ARCHIVE_BYTES
    )
    assert "ignoring AGENT_SOURCE_IMPORT_MAX_MIB" in capsys.readouterr().err


def test_clone_origin_never_sends_a_credential_over_plaintext():
    with pytest.raises(WorktreeError, match="refusing to send a repository credential"):
        repo_clone_base_url({"AGENT_REPO_CLONE_BASE_URL": "git://local-repo"}, clone_token="x")
    assert (
        repo_clone_base_url(
            {"AGENT_REPO_CLONE_BASE_URL": "https://git.example.test"}, clone_token="x"
        )
        == "https://git.example.test"
    )


@pytest.fixture()
def remote(tmp_path: Path) -> tuple[str, str, str, str]:
    source = tmp_path / "source"
    source.mkdir()
    _git("init", "--quiet", "--initial-branch", "main", ".", cwd=source)
    (source / "hello.py").write_text("def hello():\n    return 1\n")
    _git("add", "-A", cwd=source)
    _git("commit", "--quiet", "-m", "first", cwd=source)
    first = _git("rev-parse", "HEAD", cwd=source).strip()
    (source / "second.txt").write_text("later\n")
    _git("add", "-A", cwd=source)
    _git("commit", "--quiet", "-m", "second", cwd=source)
    head = _git("rev-parse", "HEAD", cwd=source).strip()

    bare = tmp_path / "remotes" / "owner" / "name.git"
    bare.parent.mkdir(parents=True)
    subprocess.run(
        ["git", "clone", "--quiet", "--bare", str(source), str(bare)],
        check=True,
        capture_output=True,
    )
    return f"file://{tmp_path / 'remotes'}", "owner/name", first, head


def test_initial_chat_checkout_records_origin_without_a_credential(tmp_path: Path, remote):
    """A checkout inside the import limit is cloned as before."""
    base, repo, _first, head = remote
    workdir = tmp_path / "job"
    workdir.mkdir()

    resolved = prepare_worktree(
        workdir=str(workdir), repo=repo, base_sha=None, remote_base=base, max_bytes=1 << 20
    )

    assert resolved == head
    assert (workdir / "hello.py").read_text() == "def hello():\n    return 1\n"
    assert (workdir / "second.txt").read_text() == "later\n"
    # origin is the plain URL: what a push buys is the GitHub relay's to decide.
    assert _git("remote", cwd=workdir).strip() == "origin"
    assert _git("remote", "get-url", "origin", cwd=workdir).strip() == f"{base}/{repo}.git"


def test_a_pinned_commit_is_the_one_streamed_into_the_container(tmp_path: Path, remote):
    base, repo, first, head = remote
    assert first != head
    workdir = tmp_path / "job"
    workdir.mkdir()

    resolved = prepare_worktree(workdir=str(workdir), repo=repo, base_sha=first, remote_base=base)

    assert resolved == first
    assert (workdir / "hello.py").exists()
    assert not (workdir / "second.txt").exists()


def test_a_new_checkout_keeps_the_parent_and_pins_the_base_branch(
    tmp_path: Path, remote, monkeypatch
):
    """A review diffs the pinned commit locally; it does not fetch ``main``."""
    base, repo, first, head = remote
    monkeypatch.setattr(source_preparation, "repo_clone_base_url", lambda **_kwargs: base)
    job = ClaimedJob(
        job_id="ajob_1",
        thread_id="athr_example",
        attempt_id=1,
        attempt_no=1,
        repo=repo,
        base_sha=head,
        task_prompt="review",
        runtime="claude-code",
        model="m",
        worker_token="w",
        base_ref="dev",
    )
    workdir = tmp_path / "job"
    workdir.mkdir()
    prefetch = GitSourcePrefetch.__new__(GitSourcePrefetch)
    prefetch._job = job
    prefetch._max_bytes = 1 << 20

    resolved = prefetch._check_out(str(workdir), threading.Event())

    assert resolved == head
    assert _git("rev-parse", "HEAD^1", cwd=workdir).strip() == first
    assert _git("rev-parse", "refs/heads/dev", cwd=workdir).strip() == head
    assert _git("branch", "--show-current", cwd=workdir).strip() == "agent/athr_example"


class _FixtureHead:
    """Claim the fixture's tip. ``None`` is a real claim with no sha."""


def _checkout(
    remote: tuple[str, str, str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    base_ref: str | None,
    base_sha: str | _FixtureHead | None = _FixtureHead(),
) -> Path:
    base, repo, _first, head = remote
    monkeypatch.setattr(source_preparation, "repo_clone_base_url", lambda **_kwargs: base)
    job = ClaimedJob(
        job_id="ajob_1",
        thread_id="athr_example",
        attempt_id=1,
        attempt_no=1,
        repo=repo,
        base_sha=head if isinstance(base_sha, _FixtureHead) else base_sha,
        task_prompt="review",
        runtime="claude-code",
        model="m",
        worker_token="w",
        base_ref=base_ref,
    )
    workdir = tmp_path / "job"
    workdir.mkdir()
    prefetch = GitSourcePrefetch.__new__(GitSourcePrefetch)
    prefetch._job = job
    prefetch._max_bytes = 1 << 20
    prefetch._check_out(str(workdir), threading.Event())
    return workdir


@pytest.mark.parametrize("base_ref", ["agent", "agent/athr_example/extra"])
def test_a_base_name_that_collides_with_the_workspace_branch_is_not_pinned(
    tmp_path: Path, remote, monkeypatch, base_ref: str
):
    """``refs/heads/agent``, or a branch under ``agent/<thread>``, would stop
    ``git checkout -B agent/<thread>``."""
    workdir = _checkout(remote, tmp_path, monkeypatch, base_ref=base_ref)

    assert _git("branch", "--show-current", cwd=workdir).strip() == "agent/athr_example"
    refs = _git("for-each-ref", "--format=%(refname)", "refs/heads", cwd=workdir)
    assert refs.split() == ["refs/heads/agent/athr_example"]


def test_a_named_base_without_a_pinned_commit_is_not_labeled(tmp_path: Path, remote, monkeypatch):
    """No claim sha means the fetch is the default branch, not ``release``."""
    workdir = _checkout(remote, tmp_path, monkeypatch, base_sha=None, base_ref="release")

    refs = _git("for-each-ref", "--format=%(refname)", "refs/heads", cwd=workdir)
    assert "refs/heads/release" not in refs.split()
    assert _git("branch", "--show-current", cwd=workdir).strip() == "agent/athr_example"


def test_an_unusable_base_name_is_left_unpinned(tmp_path: Path, remote):
    base, repo, _first, head = remote
    workdir = tmp_path / "job"
    workdir.mkdir()
    resolved = prepare_worktree(workdir=str(workdir), repo=repo, base_sha=head, remote_base=base)
    pin_base_branch(str(workdir), "--upload-pack=/bin/sh", resolved)
    pin_base_branch(str(workdir), "HEAD", resolved)
    pin_base_branch(str(workdir), None, resolved)

    assert _git("for-each-ref", "--format=%(refname)", "refs/heads", cwd=workdir).strip() == ""


def test_the_claim_keeps_the_conversations_base_branch():
    body = {
        **CLAIM_DEFAULTS,
        "job_id": "ajob_1",
        "thread_id": "athr_1",
        "attempt_id": 1,
        "attempt_no": 1,
        "repo": "owner/name",
        "base_sha": "a" * 40,
        "task_prompt": "review",
        "runtime": "claude-code",
        "model": "m",
        "worker_token": "w",
        "metadata": {"_agent_base_ref": "  release/x  ", "ticket": "ABC"},
    }

    assert ClaimedJob.from_response(body).base_ref == "release/x"
    assert ClaimedJob.from_response({**body, "metadata": {}}).base_ref is None
    forged = {**body, "metadata": {"_agent_base_ref": "dev\n"}}
    assert ClaimedJob.from_response(forged).base_ref is None
    assert ClaimedJob.from_response(body | {"metadata": None}).base_ref is None


def test_checkout_uses_the_publishers_output_branch(tmp_path: Path, remote):
    base, repo, _first, _head = remote
    workdir = tmp_path / "job"
    workdir.mkdir()
    prepare_worktree(workdir=str(workdir), repo=repo, base_sha=None, remote_base=base)

    assert checkout_output_branch(str(workdir), "athr_example") == "agent/athr_example"
    assert _git("branch", "--show-current", cwd=workdir).strip() == "agent/athr_example"


@pytest.mark.parametrize(
    "repo",
    ("", "owner/name/extra", "../name", "owner/../name"),
)
def test_a_malformed_repo_never_reaches_git(tmp_path: Path, repo: str):
    with pytest.raises(WorktreeError, match="owner/name"):
        prepare_worktree(workdir=str(tmp_path), repo=repo, base_sha=None)


def test_a_non_commit_base_sha_is_refused(tmp_path: Path):
    with pytest.raises(WorktreeError, match="commit hash"):
        prepare_worktree(workdir=str(tmp_path), repo="owner/name", base_sha="--upload-pack=/bin/sh")


def test_the_clone_credential_stays_out_of_git_argv_and_config():
    env = _auth_env("ghs_secret")
    assert "ghs_secret" not in " ".join(env)
    encoded = env["GIT_CONFIG_VALUE_0"].removeprefix("Authorization: Basic ")
    assert base64.b64decode(encoded).decode() == "x-access-token:ghs_secret"
    assert env["GIT_CONFIG_KEY_0"] == "http.extraHeader"
    assert _auth_env(None) == {}


def test_a_credential_left_on_disk_stops_the_job(tmp_path: Path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("token=ghs_leaked")
    with pytest.raises(WorktreeError, match="credential was written"):
        _assert_no_credential_on_disk(str(tmp_path), "ghs_leaked")

    (tmp_path / ".git" / "config").write_text("safe")
    _assert_no_credential_on_disk(str(tmp_path), "ghs_leaked")


def test_the_header_git_is_given_is_what_the_disk_check_looks_for(tmp_path: Path):
    """Git only ever sees the Basic header, so that is what it could persist."""
    (tmp_path / ".git").mkdir()
    header = _auth_env("ghs_leaked")["GIT_CONFIG_VALUE_0"]
    (tmp_path / ".git" / "config").write_text(f'[http]\n\textraHeader = "{header}"\n')
    with pytest.raises(WorktreeError, match="credential was written"):
        _assert_no_credential_on_disk(str(tmp_path), "ghs_leaked")

    encoded = base64.b64encode(b"ghs_leaked").decode()
    (tmp_path / ".git" / "config").write_text(f"token={encoded}")
    with pytest.raises(WorktreeError, match="credential was written"):
        _assert_no_credential_on_disk(str(tmp_path), "ghs_leaked")


def test_a_missing_pinned_commit_stops_initialization(tmp_path: Path, remote):
    base, repo, _first, _head = remote
    workdir = tmp_path / "job"
    workdir.mkdir()
    with pytest.raises(WorktreeError, match="could not fetch"):
        prepare_worktree(workdir=str(workdir), repo=repo, base_sha="0" * 40, remote_base=base)


def test_a_deeper_fetch_brings_the_parent(tmp_path: Path, remote):
    base, repo, first, head = remote
    workdir = tmp_path / "job"
    workdir.mkdir()

    resolved = prepare_worktree(
        workdir=str(workdir), repo=repo, base_sha=head, remote_base=base, depth=2
    )

    assert resolved == head
    assert _git("rev-parse", "HEAD^1", cwd=workdir).strip() == first
    with pytest.raises(ValueError, match="at least 1"):
        prepare_worktree(workdir=str(workdir), repo=repo, base_sha=head, depth=0)


def _origin_holding(tmp_path: Path, name: str, content: bytes) -> tuple[str, str]:
    """A bare origin whose one commit holds one file."""
    source = tmp_path / "large-source"
    source.mkdir()
    _git("init", "--quiet", "--initial-branch", "main", ".", cwd=source)
    (source / name).write_bytes(content)
    _git("add", "-A", cwd=source)
    _git("commit", "--quiet", "-m", "large", cwd=source)
    bare = tmp_path / "large-remotes" / "owner" / "large.git"
    bare.parent.mkdir(parents=True)
    subprocess.run(
        ["git", "clone", "--quiet", "--bare", str(source), str(bare)],
        check=True,
        capture_output=True,
    )
    return f"file://{tmp_path / 'large-remotes'}", "owner/large"


def test_a_fetch_over_the_import_limit_never_reaches_the_checkout(tmp_path: Path):
    """The limit used to be checked only after the whole clone was on disk.

    That disk is the Docker data root every retained chat on the host writes
    to, so a repository far over the limit filled it before it was refused.
    """
    base, repo = _origin_holding(tmp_path, "noise.bin", os.urandom(2 << 20))
    workdir = tmp_path / "job"
    workdir.mkdir()

    with pytest.raises(WorktreeError, match="retained import size limit"):
        prepare_worktree(
            workdir=str(workdir), repo=repo, base_sha=None, remote_base=base, max_bytes=256 << 10
        )

    assert not (workdir / "noise.bin").exists()


def test_a_small_pack_that_checks_out_huge_is_refused(tmp_path: Path):
    """Compression makes the fetch a poor measure: the checkout is held to the limit too."""
    base, repo = _origin_holding(tmp_path, "zeros.bin", bytes(4 << 20))
    workdir = tmp_path / "job"
    workdir.mkdir()

    with pytest.raises(WorktreeError, match="retained import size limit"):
        prepare_worktree(
            workdir=str(workdir), repo=repo, base_sha=None, remote_base=base, max_bytes=1 << 20
        )


def _slow_git(tmp_path: Path, monkeypatch) -> Path:
    """Put a git on PATH that starts a child of its own and waits for it.

    The clone's watcher looks at it often, so the test does not wait out the
    production interval. Returns the file the child's pid is written to once
    it is running.
    """
    child_pid = tmp_path / "child.pid"
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "git").write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {child_pid}\nwait\n")
    (tools / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    monkeypatch.setattr(source_preparation, "_CLONE_WATCH_INTERVAL_S", 0.05)
    return child_pid


def _child_started(child_pid: Path) -> bool:
    return child_pid.exists() and bool(child_pid.read_text().strip())


def _still_running(pid: int) -> bool:
    """Whether ``pid`` exists and has not exited.

    Read in one step: the process can exit between an existence check and the
    read, and a status file that vanished means it ended. A zombie (``Z``) has
    exited, and so has a process its parent is reaping (``X``): the kernel
    shows that state for a moment before the status file goes, and reading
    ``X`` as running failed this check about once in 30 runs on a busy host.
    """
    try:
        status = pathlib.Path(f"/proc/{pid}/status").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return False
    state = next((line.split()[1] for line in status.splitlines() if line.startswith("State:")), "")
    return state not in {"", "Z", "X"}


def _assert_ended(child_pid: Path) -> None:
    pid = int(child_pid.read_text())
    deadline = time.monotonic() + 5
    while _still_running(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _still_running(pid), "git's child is still running"


def test_a_clone_over_the_limit_is_stopped_with_everything_it_started(tmp_path: Path, monkeypatch):
    """A fetch writes through children of its own; stopping git has to stop them too."""
    child_pid = _slow_git(tmp_path, monkeypatch)
    # Over the limit as soon as the child that writes exists.
    monkeypatch.setattr(
        source_preparation,
        "_checkout_bytes",
        lambda _workdir: 1 << 40 if _child_started(child_pid) else 0,
    )
    started = time.monotonic()

    with pytest.raises(WorktreeError, match="retained import size limit"):
        source_preparation._run_git_within(["fetch"], cwd=str(tmp_path), max_bytes=1 << 20)

    assert time.monotonic() - started < 20, "git's own child kept the clone running"
    _assert_ended(child_pid)


def test_a_clone_nobody_will_use_is_stopped_when_asked(tmp_path: Path, monkeypatch):
    """Git's own process group keeps a terminal's Ctrl-C from reaching it.

    A turn that gives up -- interrupted, or done with a clone it will not
    import -- would otherwise wait for the whole clone at exit, since the
    thread running it is not a daemon.
    """
    child_pid = _slow_git(tmp_path, monkeypatch)
    stop = threading.Event()

    def stop_once_running() -> None:
        deadline = time.monotonic() + 10
        while not _child_started(child_pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        stop.set()

    threading.Thread(target=stop_once_running, daemon=True).start()
    started = time.monotonic()

    with pytest.raises(WorktreeError, match="abandoned"):
        source_preparation._run_git_within(
            ["fetch"], cwd=str(tmp_path), max_bytes=1 << 20, stop=stop
        )

    assert time.monotonic() - started < 20, "the clone ran on after it was abandoned"
    _assert_ended(child_pid)


def test_a_clone_past_the_time_limit_is_stopped_with_everything_it_started(
    tmp_path: Path, monkeypatch
):
    child_pid = _slow_git(tmp_path, monkeypatch)
    monkeypatch.setattr(source_preparation, "_GIT_TIMEOUT_S", 3.0)
    started = time.monotonic()

    with pytest.raises(subprocess.TimeoutExpired):
        source_preparation._run_git_within(["fetch"], cwd=str(tmp_path), max_bytes=1 << 20)

    assert time.monotonic() - started < 20, "git's own child kept the clone running"
    _assert_ended(child_pid)


def _refuse_the_clone_watcher(monkeypatch, ready: Callable[[], bool] = lambda: True) -> Exception:
    """Fail to start the clone's watcher, once ``ready``, as a host out of threads does."""
    error = RuntimeError("can't start new thread")
    start = threading.Thread.start

    def refuse(thread: threading.Thread) -> None:
        if thread.name != "git-checkout-budget":
            return start(thread)
        deadline = time.monotonic() + 10
        while not ready() and time.monotonic() < deadline:
            time.sleep(0.05)
        raise error

    monkeypatch.setattr(threading.Thread, "start", refuse)
    return error


def test_a_clone_that_cannot_be_watched_is_stopped(tmp_path: Path, monkeypatch):
    """Nothing would hold it to the time or size limit, and it would be waited for."""
    child_pid = _slow_git(tmp_path, monkeypatch)
    error = _refuse_the_clone_watcher(monkeypatch, lambda: _child_started(child_pid))
    clients: list[subprocess.Popen[str]] = []
    popen = subprocess.Popen

    def recording(*args, **kwargs):
        clients.append(popen(*args, **kwargs))
        return clients[-1]

    monkeypatch.setattr(source_preparation.subprocess, "Popen", recording)
    started = time.monotonic()

    with pytest.raises(RuntimeError) as raised:
        source_preparation._run_git_within(["fetch"], cwd=str(tmp_path), max_bytes=1 << 20)

    assert raised.value is error
    assert time.monotonic() - started < 20, "the clone ran on with nothing watching it"
    assert clients[0].returncode == -signal.SIGKILL
    _assert_ended(child_pid)


def test_a_source_whose_clone_cannot_be_watched_leaves_no_checkout(
    tmp_path: Path, remote, monkeypatch
):
    """The turn gets the error itself, without the credential, at the import."""
    base, repo, _first, head = remote
    monkeypatch.setattr(source_preparation, "repo_clone_base_url", lambda **_: base)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    error = _refuse_the_clone_watcher(monkeypatch)
    job = ClaimedJob(
        **{
            **CLAIM_DEFAULTS,
            "job_id": "ajob_1",
            "thread_id": "athr_example",
            "attempt_id": 1,
            "attempt_no": 1,
            "repo": repo,
            "base_sha": head,
            "task_prompt": "review",
            "runtime": "claude-code",
            "model": "m",
            "worker_token": "w",
            "clone_token": "ghs_secret",
        }
    )

    source = GitSourcePrefetch(job, uid=1000, gid=1000, max_bytes=1 << 20)
    with pytest.raises(RuntimeError) as raised:
        source.import_into(None, None)
    source.discard()

    assert raised.value is error
    assert "ghs_secret" not in "".join(traceback.format_exception(raised.value))
    assert not list(scratch.iterdir())


def _prerequisites(bundle: bytes) -> list[str]:
    header = bundle.split(b"\n\n", 1)[0].decode()
    return [line[1:].split()[0] for line in header.splitlines() if line.startswith("-")]


@pytest.mark.parametrize("parent_held", [True, False])
def test_a_missing_follow_up_base_ships_only_what_it_adds_to_a_held_parent(
    tmp_path: Path, remote, monkeypatch, parent_held: bool
):
    base, repo, first, head = remote
    probed: list[str] = []
    imported: dict[str, object] = {}

    def has_commit(workdir: str, commit: str, backend: object) -> bool:
        probed.append(commit)
        return parent_held

    class Manager:
        def import_base_bundle(self, spec, bundle, *, commit, env):
            payload = bundle.read()
            bundle.seek(0)
            imported.update(bundle=payload, commit=commit, env=env)

    monkeypatch.setattr(source_preparation, "repo_clone_base_url", lambda **_: base)
    monkeypatch.setattr(source_preparation, "_sandbox_has_commit", has_commit)
    job = SimpleNamespace(repo=repo, base_sha=head, clone_token=None)

    resolved = _import_retained_base(job=job, manager=Manager(), spec=None, backend=None)

    assert resolved == imported["commit"] == head
    assert probed == [first]
    # A workspace that lacks the parent gets the whole tree, as it always did.
    assert _prerequisites(imported["bundle"]) == ([first] if parent_held else [])
    # The import's Git reads the workspace's member-written configuration too.
    assert imported["env"] == SANDBOX_GIT_ENV


class _SandboxHere(ProcessBackend):
    """Runs a sandbox command here, the way the retained backend runs it there.

    With only the spec's environment over a bare ``PATH`` and ``HOME``, and in
    the workspace whatever ``workdir`` says: the retained backend always runs
    in the chat workspace.
    """

    def __init__(self, workspace: Path, home: Path) -> None:
        super().__init__(acknowledged_unsafe=True)
        self.workspace = workspace
        self.home = home
        self.specs: list[SandboxSpec] = []

    def spawn(self, spec: SandboxSpec) -> SandboxProcess:
        self.specs.append(spec)
        env = {
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "HOME": str(self.home),
            "GIT_CONFIG_NOSYSTEM": "1",
            **spec.env,
        }
        return super().spawn(replace(spec, workdir=str(self.workspace), env=env))


def _git_config_overrides(env: dict[str, str]) -> dict[str, str]:
    """The settings ``GIT_CONFIG_COUNT`` gives git, which outrank the repository's own."""
    return {
        env[f"GIT_CONFIG_KEY_{index}"]: env[f"GIT_CONFIG_VALUE_{index}"]
        for index in range(int(env["GIT_CONFIG_COUNT"]))
    }


@pytest.fixture
def planted_workspace(tmp_path: Path) -> tuple[Path, _SandboxHere, Path]:
    """A retained workspace a member made a partial clone of a remote whose
    ``uploadpack`` is a command, and the marker that command would leave.

    Members share ``.git`` (``core.sharedRepository=group``), so one can write
    its configuration and delete the packs that held an object.
    """
    workspace = tmp_path / "workspace"
    home = tmp_path / "home"
    workspace.mkdir()
    home.mkdir()
    _git("init", "-q", cwd=workspace)
    _git("commit", "-q", "--allow-empty", "-m", "base", cwd=workspace)
    marker = tmp_path / "uploadpack-ran"
    for key, value in (
        ("extensions.partialClone", "origin"),
        ("remote.origin.promisor", "true"),
        ("remote.origin.url", str(tmp_path / "nowhere")),
        ("remote.origin.uploadpack", f"touch {marker}; false"),
    ):
        _git("config", key, value, cwd=workspace)
    return workspace, _SandboxHere(workspace, home), marker


def test_a_missing_base_is_not_fetched_through_a_member_planted_remote(planted_workspace):
    """The probe runs as the platform's sandbox user, before the turn is admitted.

    Git would fetch a missing object from the promisor remote on demand, which
    runs its ``uploadpack`` as that user. A missing base is imported as a
    bundle instead, so no transport is needed, and none is allowed.
    """
    _workspace, backend, marker = planted_workspace
    missing = "0123456789abcdef0123456789abcdef01234567"
    job = SimpleNamespace(base_sha=missing)

    assert source_preparation._resident_base_ready(CHAT_WORKDIR, job, backend) is False
    assert not marker.exists(), "the member's uploadpack ran as the sandbox user"

    env = backend.specs[0].env
    assert env["GIT_ALLOW_PROTOCOL"] == ""
    assert env["GIT_NO_LAZY_FETCH"] == "1"
    assert _git_config_overrides(env) == {
        "safe.directory": "*",
        "core.fsmonitor": "",
        "core.hooksPath": "/dev/null",
    }


def test_the_base_probe_and_head_still_read_the_workspace(planted_workspace):
    workspace, backend, marker = planted_workspace
    head = _git("rev-parse", "HEAD", cwd=workspace).strip()

    assert source_preparation._sandbox_has_commit(CHAT_WORKDIR, head, backend) is True
    assert source_preparation._retained_head(backend) == head
    assert not marker.exists()
    assert [spec.env for spec in backend.specs] == [SANDBOX_GIT_ENV, SANDBOX_GIT_ENV]


class _ProbeEnds:
    """A sandbox whose Git probe runs ``script`` in place of Git."""

    def __init__(self, *scripts: str) -> None:
        self.scripts = list(scripts)

    def spawn(self, spec: SandboxSpec) -> SandboxProcess:
        return ProcessBackend(acknowledged_unsafe=True).spawn(
            SandboxSpec(argv=["/bin/sh", "-c", self.scripts.pop(0)], workdir="/", env={})
        )


@pytest.mark.parametrize(
    "script",
    [
        pytest.param("exec sleep 30", id="time-limit"),
        pytest.param("head -c 100000 /dev/zero", id="size-limit"),
        pytest.param("echo 'Error response from daemon' >&2; exit 1", id="docker-refused"),
        pytest.param("exit 126", id="docker-could-not-run-it"),
        pytest.param("exit 127", id="no-git"),
        pytest.param("exit 137", id="killed-in-the-container"),
        pytest.param("kill -9 $$", id="client-killed"),
    ],
)
def test_a_probe_git_did_not_answer_is_not_a_missing_commit(monkeypatch, script: str):
    """Reading it as missing would import a base the workspace may hold, or lose the chat."""
    monkeypatch.setattr(source_preparation, "_GIT_TIMEOUT_S", 1.0)
    with pytest.raises(WorktreeError, match="checking the pinned base commit"):
        source_preparation._sandbox_has_commit(CHAT_WORKDIR, "a" * 40, _ProbeEnds(script))

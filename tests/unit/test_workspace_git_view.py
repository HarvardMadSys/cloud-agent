"""Real-git tests: the broker's Git runs none of the commands a workspace names."""

from __future__ import annotations

import base64
import os
import shlex
import shutil
import stat
import subprocess
from typing import TYPE_CHECKING

import pytest
from fastapi import HTTPException

from cloud_agent_host.container import chat_sandbox_workspace
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.sandbox import ContainerBackend, ProcessBackend, SandboxError
from cloud_agent_host.manager_api.workspace_commands import (
    _run_sandbox,
)
from cloud_agent_host.turn import source_preparation
from cloud_agent_host.turn.source_preparation import prepare_temporary_worktree
from cloud_agent_host.workspace_git import (
    GIT_VIEW_ENV,
    NEUTRALIZE_GIT_FILTERS,
    read_base_file,
    run_git,
    run_git_metadata,
)

if TYPE_CHECKING:
    from pathlib import Path

_IDENTITY = {
    "GIT_AUTHOR_NAME": "T",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "T",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "GIT_AUTHOR_DATE": "1700000000 +0000",
    "GIT_COMMITTER_DATE": "1700000000 +0000",
}


def _git(*args: str, cwd: Path, stdin: str | None = None) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        input=stdin,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            **_IDENTITY,
        },
    ).stdout


def _planted(tmp_path: Path, name: str, body: str = "") -> tuple[Path, Path]:
    """A command that records it ran, so a test can assert it never did."""
    marker = tmp_path / f"ran-{name}"
    script = tmp_path / f"planted-{name}"
    script.write_text(f'#!/bin/sh\n: > "{marker}"\n{body}\n')
    script.chmod(0o755)
    return script, marker


def _repo(path: Path) -> Path:
    path.mkdir()
    _git("init", "-q", "-b", "main", cwd=path)
    (path / "a.txt").write_text("one\n")
    _git("add", "a.txt", cwd=path)
    _git("commit", "-q", "-m", "first", cwd=path)
    return path


@pytest.fixture
def backend(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    # The view runs with this backend's HOME; keep the developer's own
    # ~/.gitconfig (signing, helpers) out of what is being tested.
    monkeypatch.setenv("HOME", str(home))
    return ProcessBackend(acknowledged_unsafe=True)


def _sign_head(repo: Path) -> None:
    """Replace HEAD with the same commit carrying a (fake) signature header."""
    head = _git("cat-file", "commit", "HEAD", cwd=repo)
    header, _, message = head.partition("\n\n")
    signed = (
        f"{header}\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n AAAA\n"
        f" -----END PGP SIGNATURE-----\n\n{message}"
    )
    sha = _git("hash-object", "-t", "commit", "-w", "--stdin", cwd=repo, stdin=signed).strip()
    _git("update-ref", "HEAD", sha, cwd=repo)


@pytest.mark.parametrize("inspect", [run_git, run_git_metadata])
def test_a_failed_git_view_logs_what_git_or_docker_said_and_hides_it(
    backend, tmp_path, caplog, inspect
):
    repo = _repo(tmp_path / "ws")

    with pytest.raises(HTTPException) as refused:
        inspect(backend, repo, "f" * 40)

    assert refused.value.status_code == 502
    assert refused.value.detail == "git workspace inspection failed"
    (record,) = [r for r in caplog.records if r.name == "cloud_agent_host.sandbox_manager"]
    assert record.event == "workspace_request_failed"
    assert "fatal: " in record.getMessage()


def test_git_view_runs_no_command_the_workspace_config_names(backend, tmp_path):
    repo = _repo(tmp_path / "ws")
    fsmonitor, fsmonitor_ran = _planted(tmp_path, "fsmonitor", "exit 1")
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    hook, hook_ran = _planted(tmp_path, "hook")
    hook.rename(hooks / "post-index-change")
    clean, clean_ran = _planted(tmp_path, "clean", "cat")
    gpg, gpg_ran = _planted(tmp_path, "gpg", "exit 1")
    _sign_head(repo)
    (repo / ".gitattributes").write_text("*.txt filter=planted\n")
    for key, value in (
        ("core.fsmonitor", str(fsmonitor)),
        ("core.hooksPath", str(hooks)),
        ("filter.planted.clean", str(clean)),
        ("filter.planted.process", str(clean)),
        ("filter.planted.required", "true"),
        ("log.showSignature", "true"),
        ("gpg.program", str(gpg)),
    ):
        _git("config", key, value, cwd=repo)
    (repo / "a.txt").write_text("two\n")
    (repo / "new.txt").write_text("new\n")

    metadata = run_git_metadata(backend, repo)
    view = run_git(backend, repo)

    ran = [m.name for m in (fsmonitor_ran, hook_ran, clean_ran, gpg_ran) if m.exists()]
    assert ran == []
    assert metadata["branch"] == view["branch"] == "main"
    assert metadata["revision"] == view["revision"]
    assert metadata["change_count"] == len(view["changes"]) == 3
    assert "patch" not in metadata and "commits" not in metadata
    assert {"code": " M", "path": "a.txt"} in view["changes"]
    assert "-one\n+two\n" in view["patch"]
    assert "+new\n" in view["patch"]
    assert [commit["subject"] for commit in view["commits"]] == ["first"]


def test_git_metadata_reports_a_rename_destination_as_a_readable_path(backend, tmp_path):
    repo = _repo(tmp_path / "ws")
    _git("mv", "a.txt", "renamed file.txt", cwd=repo)

    metadata = run_git_metadata(backend, repo)

    assert metadata["changes"] == [{"code": "R ", "path": "renamed file.txt"}]


def test_git_metadata_revision_changes_without_constructing_a_patch(backend, tmp_path):
    repo = _repo(tmp_path / "ws")
    clean = run_git_metadata(backend, repo)
    (repo / "a.txt").write_text("two\n")
    (repo / "new.txt").write_text("new\n")
    first = run_git_metadata(backend, repo)
    # Keep the same status rows and byte sizes. The revision still follows the
    # workspace content-sensitive filesystem fingerprint.
    (repo / "a.txt").write_text("six\n")
    (repo / "new.txt").write_text("old\n")
    second = run_git_metadata(backend, repo)
    full = run_git(backend, repo)

    assert len({clean["revision"], first["revision"], second["revision"]}) == 3
    assert first["changes"] == second["changes"] == full["changes"]
    assert second["revision"] == full["revision"]
    assert second["change_count"] == len(second["changes"]) == 2
    assert "patch" not in second and "commits" not in second


def test_git_metadata_reports_clean_committed_changes_from_the_pinned_base(backend, tmp_path):
    repo = _repo(tmp_path / "ws")
    base = _git("rev-parse", "HEAD", cwd=repo).strip()
    (repo / "a.txt").write_text("two\n")
    (repo / "new.txt").write_text("new\n")
    _git("add", ".", cwd=repo)
    _git("commit", "-q", "-m", "second", cwd=repo)
    assert _git("status", "--porcelain", cwd=repo) == ""

    metadata = run_git_metadata(backend, repo, base)
    full = run_git(backend, repo, base)

    assert metadata["changes"] == [
        {"code": "M ", "path": "a.txt"},
        {"code": "A ", "path": "new.txt"},
    ]
    assert metadata["change_count"] == 2
    assert metadata["revision"] == full["revision"]
    assert "patch" not in metadata and "commits" not in metadata
    assert "-one\n+two\n" in full["patch"]
    assert "+new\n" in full["patch"]


def test_git_metadata_revision_changes_when_same_tree_history_is_rewritten(backend, tmp_path):
    repo = _repo(tmp_path / "ws")
    before_head = _git("rev-parse", "HEAD", cwd=repo).strip()
    before_tree = _git("rev-parse", "HEAD^{tree}", cwd=repo).strip()
    before = run_git_metadata(backend, repo)

    _git("commit", "--amend", "-q", "-m", "rewritten first", cwd=repo)

    after_head = _git("rev-parse", "HEAD", cwd=repo).strip()
    after_tree = _git("rev-parse", "HEAD^{tree}", cwd=repo).strip()
    after = run_git_metadata(backend, repo)
    full = run_git(backend, repo)

    assert before_head != after_head
    assert before_tree == after_tree
    assert before["changes"] == after["changes"] == []
    assert before["revision"] != after["revision"]
    assert after["revision"] == full["revision"]
    assert [commit["subject"] for commit in full["commits"]] == ["rewritten first"]


def test_a_repository_s_own_gitignore_decides_what_its_view_lists(backend, tmp_path):
    # Only a temporary workspace's view leaves installed packages out unasked.
    repo = _repo(tmp_path / "ws")
    (repo / ".venv").mkdir()
    (repo / ".venv" / "a.py").write_text("x\n")
    base = _git("rev-parse", "HEAD", cwd=repo).strip()

    assert run_git_metadata(backend, repo, base)["changes"] == [
        {"code": "??", "path": ".venv/a.py"}
    ]


def test_a_short_summary_counts_the_changes_it_does_not_list(backend, tmp_path):
    repo = _repo(tmp_path / "ws")
    base = _git("rev-parse", "HEAD", cwd=repo).strip()
    (repo / "committed.txt").write_text("c\n")
    _git("add", ".", cwd=repo)
    _git("commit", "-q", "-m", "second", cwd=repo)
    _git("mv", "a.txt", "renamed.txt", cwd=repo)
    # Changed since the base and again since: one file, though both lists name it.
    (repo / "committed.txt").write_text("d\n")
    (repo / "logs").mkdir()
    for index in range(300):
        (repo / "logs" / f"line\nbreak {index}").write_text("")
    whole = run_git_metadata(backend, repo, base)

    # A bound the list alone would pass still leaves room for the count.
    short = run_git_metadata(backend, repo, base, changes_limit=200, max_output_bytes=2048)

    assert len(whole["changes"]) == whole["change_count"] == 302
    assert short == {
        **whole,
        "changes": [],
        "changes_omitted": True,
        "too_large": False,
    }
    listed = run_git_metadata(backend, repo, base, changes_limit=302)
    assert listed == {**whole, "changes_omitted": False, "too_large": False}


def _tracked_text(repo: Path) -> None:
    (repo / "big.txt").write_text("text\n" * 2000)
    _git("add", "big.txt", cwd=repo)
    _git("commit", "-q", "-m", "big", cwd=repo)
    _git("rm", "-q", "--cached", "big.txt", cwd=repo)


def _pointer_text(repo: Path) -> None:
    (repo / ".gitattributes").write_text("*.txt filter=lfs diff=lfs merge=lfs -text\n")
    (repo / "big.txt").write_text("text\n" * 2000)


@pytest.mark.parametrize(
    ("change", "too_large"),
    [
        (lambda repo: (repo / "big.txt").write_text("text\n" * 2000), True),
        # Each of these prints less than its size, or nothing, so its size decides nothing.
        (lambda repo: (repo / "big.bin").write_bytes(b"\0" * 10_000), False),
        (_tracked_text, False),
        (_pointer_text, False),
    ],
    ids=["new-text", "binary", "in-the-base", "converted"],
)
def test_a_short_summary_says_when_the_full_view_cannot_fit(backend, tmp_path, change, too_large):
    repo = _repo(tmp_path / "ws")
    change(repo)

    summary = run_git_metadata(backend, repo, changes_limit=200, max_output_bytes=5000)

    assert summary["too_large"] is too_large
    if too_large:
        with pytest.raises(HTTPException) as refused:
            run_git(backend, repo, max_output_bytes=5000)
        assert refused.value.status_code == 413


def _assume_unchanged(repo: Path) -> None:
    _git("update-index", "--assume-unchanged", "a.txt", cwd=repo)


def _skip_worktree(repo: Path) -> None:
    _git("update-index", "--skip-worktree", "a.txt", cwd=repo)


def _recorded_as_it_will_be(repo: Path) -> None:
    """Git trusts what the index records of the file, and the edit below leaves that alone."""
    _git("config", "core.trustctime", "false", cwd=repo)
    _git("config", "core.checkStat", "minimal", cwd=repo)


@pytest.mark.parametrize(
    ("hide", "since_the_base"),
    [
        (_assume_unchanged, False),
        (_skip_worktree, False),
        (_recorded_as_it_will_be, False),
        (_recorded_as_it_will_be, True),
    ],
)
def test_the_workspace_s_index_hides_no_edit(backend, tmp_path, hide, since_the_base):
    repo = _repo(tmp_path / "ws")
    base = _git("rev-parse", "HEAD", cwd=repo).strip()
    if since_the_base:
        # The base has no a.txt, so only HEAD's own tree names it.
        _git("rm", "-q", "--cached", "a.txt", cwd=repo)
        _git("commit", "-q", "--amend", "--allow-empty", "-m", "empty", cwd=repo)
        base = _git("rev-parse", "HEAD", cwd=repo).strip()
        _git("add", "a.txt", cwd=repo)
        _git("commit", "-q", "-m", "second", cwd=repo)
    long_ago = (1_700_000_000, 1_700_000_000)
    os.utime(repo / "a.txt", long_ago)
    _git("update-index", "-q", "--refresh", cwd=repo)
    hide(repo)
    before = run_git_metadata(backend, repo, base)["revision"]

    (repo / "a.txt").write_text("two\n")
    os.utime(repo / "a.txt", long_ago)
    assert _git("status", "--porcelain", cwd=repo) == ""

    view = run_git(backend, repo, base)
    assert "+two\n" in view["patch"]
    assert view["revision"] != before
    assert run_git_metadata(backend, repo, base)["revision"] == view["revision"]


def test_git_view_never_lazily_fetches_through_a_planted_promisor(backend, tmp_path):
    repo = _repo(tmp_path / "ws")
    upload_pack, upload_pack_ran = _planted(tmp_path, "upload-pack", "exit 1")
    ssh, ssh_ran = _planted(tmp_path, "ssh", "exit 1")
    for key, value in (
        ("core.repositoryformatversion", "1"),
        ("extensions.partialClone", "planted"),
        ("remote.planted.url", str(tmp_path / "elsewhere")),
        ("remote.planted.promisor", "true"),
        ("remote.planted.uploadpack", str(upload_pack)),
        ("protocol.file.allow", "always"),
        ("core.sshCommand", str(ssh)),
    ):
        _git("config", key, value, cwd=repo)

    with pytest.raises(HTTPException) as refused:
        run_git(backend, repo, "1" * 40)

    assert refused.value.status_code == 502
    assert not upload_pack_ran.exists()
    assert not ssh_ran.exists()


def test_git_view_lists_commits_whose_text_holds_tabs_and_line_separators(backend, tmp_path):
    repo = _repo(tmp_path / "ws")
    subject = "tab\there, next\x85line, line\u2028separator, form\x0cfeed"
    _git(
        "commit",
        "-q",
        "--allow-empty",
        "--author=A\tB <a@example.com>",
        "-F-",
        cwd=repo,
        stdin=subject,
    )

    commits = run_git(backend, repo)["commits"]

    assert [(commit["subject"], commit["author"]) for commit in commits] == [
        (subject, "A\tB"),
        ("first", "T"),
    ]
    assert commits[0]["sha"] == _git("rev-parse", "HEAD", cwd=repo).strip()
    assert commits[0]["authored_at"].startswith("2023-11-14T")


def test_git_view_does_not_run_git_under_a_submodule_s_own_config(backend, tmp_path):
    repo = _repo(tmp_path / "ws")
    sub = _repo(repo / "sub")
    clean, clean_ran = _planted(tmp_path, "sub-clean", "cat")
    (sub / ".gitattributes").write_text("*.txt filter=inner\n")
    _git("config", "filter.inner.clean", str(clean), cwd=sub)
    _git("add", "sub", cwd=repo)
    _git("commit", "-q", "-m", "add sub", cwd=repo)
    # Same size, so Git has to read the file (through the filter) to compare.
    (sub / "a.txt").write_text("two\n")

    view = run_git(backend, repo)

    assert not clean_ran.exists()
    assert [commit["subject"] for commit in view["commits"]] == ["add sub", "first"]


def test_only_git_lfs_own_filter_survives_the_neutralized_config(backend, tmp_path):
    repo = _repo(tmp_path / "ws")
    planted = {
        "filter.LFS.clean": "planted",
        "filter.with space.process": "planted",
        "filter.a.b.clean": "planted",
        "filter.x=y.smudge": "planted",
        "filter.planted.required": "true",
        "filter.lfs.required": "true",
        "lfs.extension.planted.clean": "planted",
    }
    kept = {
        "filter.lfs.smudge": "git-lfs smudge --skip -- %f",
        "filter.lfs.process": "git-lfs filter-process",
    }
    for key, value in {**planted, **kept, "filter.lfs.clean": "git-lfs clean -- %f"}.items():
        _git("config", key, value, cwd=repo)
    # The last value is the one Git uses, so it is the one that is judged.
    _git("config", "--add", "filter.lfs.clean", "planted", cwd=repo)
    keys = [*planted, *kept, "filter.lfs.clean"]
    report = "".join(f"printf '%s\\0' \"$(git config --get {shlex.quote(k)})\"; " for k in keys)

    status, stdout, _stderr = _run_sandbox(
        backend,
        workdir=repo,
        script=NEUTRALIZE_GIT_FILTERS + report,
        env=dict(GIT_VIEW_ENV),
        timeout_s=30,
    )

    assert status == 0
    assert dict(zip(keys, stdout.split("\0")[:-1], strict=True)) == {
        **dict.fromkeys(planted, ""),
        **kept,
        "filter.lfs.clean": "",
    }


def test_git_view_patch_still_carries_every_kind_of_change(backend, tmp_path):
    repo = _repo(tmp_path / "ws")
    (repo / "gone.txt").write_text("gone\n")
    (repo / ".gitignore").write_text("ignored*\n")
    sub = _repo(repo / "sub")
    _git("add", ".", cwd=repo)
    _git("commit", "-q", "-m", "second", cwd=repo)
    recorded = _git("rev-parse", "HEAD", cwd=sub).strip()
    (sub / "b.txt").write_text("b\n")
    _git("add", "b.txt", cwd=sub)
    _git("commit", "-q", "-m", "moved", cwd=sub)
    moved = _git("rev-parse", "HEAD", cwd=sub).strip()
    (sub / "a.txt").write_text("dirty\n")
    (repo / "a.txt").write_text("two\n")
    (repo / "gone.txt").unlink()
    (repo / "deep" / "er").mkdir(parents=True)
    (repo / "deep" / "er" / "new.txt").write_text("new\n")
    (repo / "ignored.txt").write_text("ignored\n")
    (repo / ":(glob)*").write_text("magic\n")
    (repo / "line\nbreak").write_text("odd\n")

    view = run_git(backend, repo)

    headers = [line for line in view["patch"].splitlines() if line.startswith("diff --git")]
    assert headers == [
        "diff --git a/:(glob)* b/:(glob)*",
        "diff --git a/a.txt b/a.txt",
        "diff --git a/deep/er/new.txt b/deep/er/new.txt",
        "diff --git a/gone.txt b/gone.txt",
        'diff --git "a/line\\nbreak" "b/line\\nbreak"',
        "diff --git a/sub b/sub",
    ]
    assert f"-Subproject commit {recorded}\n+Subproject commit {moved}\n" in view["patch"]
    assert {"code": " M", "path": "sub"} in view["changes"]
    assert {"code": "??", "path": "line\nbreak"} in view["changes"]


@pytest.mark.parametrize(
    ("scope", "key", "capture"),
    [
        ("repository", "noPrefix", "view"),
        ("repository", "mnemonicPrefix", "against_base"),
        ("global", "noPrefix", "against_base"),
        ("global", "mnemonicPrefix", "view"),
    ],
)
def test_git_patch_names_files_a_and_b_whatever_the_prefix_config(
    backend, tmp_path, scope, key, capture
):
    # The browser's Git panel and Changes list read the a/ and b/ names.
    repo = _repo(tmp_path / "ws")
    base = _git("rev-parse", "HEAD", cwd=repo).strip()
    if scope == "repository":
        _git("config", f"diff.{key}", "true", cwd=repo)
    else:
        (tmp_path / "home" / ".gitconfig").write_text(f"[diff]\n\t{key} = true\n")
    (repo / "a.txt").write_text("two\n")
    (repo / "src").mkdir()
    (repo / "src" / "new.txt").write_text("new\n")

    view = run_git(backend, repo, base) if capture == "against_base" else run_git(backend, repo)

    names = [
        line
        for line in view["patch"].splitlines()
        if line.startswith(("diff --git ", "--- ", "+++ "))
    ]
    assert names == [
        "diff --git a/a.txt b/a.txt",
        "--- a/a.txt",
        "+++ b/a.txt",
        "diff --git a/src/new.txt b/src/new.txt",
        "--- /dev/null",
        "+++ b/src/new.txt",
    ]


@pytest.mark.parametrize(("key", "capture"), [("color.ui", "view"), ("color.diff", "against_base")])
def test_git_patch_carries_no_colour_whatever_the_colour_config(backend, tmp_path, key, capture):
    repo = _repo(tmp_path / "ws")
    base = _git("rev-parse", "HEAD", cwd=repo).strip()
    _git("config", key, "always", cwd=repo)
    (repo / "a.txt").write_text("two\n")

    view = run_git(backend, repo, base) if capture == "against_base" else run_git(backend, repo)

    assert view["patch"].startswith("diff --git a/a.txt b/a.txt\nindex ")
    assert view["patch"].endswith("\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-one\n+two\n")


def test_the_git_view_keeps_its_context_under_diff_context_zero(backend, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _git("init", "-q", "-b", "main", cwd=workspace)
    (workspace / "a.txt").write_text("one\ntwo\nthree\nfour\nfive\n")
    _git("add", "a.txt", cwd=workspace)
    _git("commit", "-q", "-m", "first", cwd=workspace)
    base = _git("rev-parse", "HEAD", cwd=workspace).strip()
    # A hunk with no context around it is one git apply refuses.
    _git("config", "diff.context", "0", cwd=workspace)
    (workspace / "a.txt").write_text("one\ntwo\nTHREE\nfour\nfive\n")

    hunk = "@@ -1,5 +1,5 @@\n one\n two\n-three\n+THREE\n four\n five\n"
    assert run_git(backend, workspace, base)["patch"].endswith(hunk)
    assert run_git(backend, workspace)["patch"].endswith(hunk)


def _manager_of(workspace: Path, tmp_path: Path, monkeypatch):
    """A sandbox manager whose container is ``workspace`` on this machine, and its spec."""
    tmpfs = tmp_path / "tmpfs"
    tmpfs.mkdir()
    monkeypatch.setattr(chat_sandbox_workspace, "ACTIVATION_TMPFS", str(tmpfs))
    manager = ChatSandboxManager(ContainerBackend(image="img"))

    def exec_here(_spec, argv, *, env, workdir, timeout_s, input_bytes=None, stdin=None):
        # The container's exec without Docker: the same argv, env and stdin.
        assert input_bytes is None
        return subprocess.run(
            argv,
            cwd=workspace,
            env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), **env},
            stdin=stdin,
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )

    monkeypatch.setattr(manager, "exec_capture", exec_here)
    return manager, ChatSandboxSpec(
        thread_id="athr_01", sandbox_id="asbx_01", generation=1, runtime_id="codex"
    )


@pytest.mark.parametrize("left", ["nothing", "empty-folder"])
def test_a_chat_goes_on_after_its_agent_deleted_the_repository(
    tmp_path, monkeypatch, backend, left
):
    """``rm -rf .git``: the next turn starts it again, with the base and the files as they are."""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    base = prepare_temporary_worktree(workdir=str(workspace))
    (workspace / "app.py").write_text("print()\n")
    shutil.rmtree(workspace / ".git")
    if left == "empty-folder":
        (workspace / ".git").mkdir()
    manager, spec = _manager_of(workspace, tmp_path, monkeypatch)
    monkeypatch.setattr(source_preparation, "CHAT_WORKDIR", str(workspace))

    source_preparation.import_retained_base(
        request=source_preparation.SourceRequest(repo=None, base_sha=base, thread_id="athr_01"),
        manager=manager,
        spec=spec,
        backend=backend,
    )

    assert source_preparation._sandbox_has_commit(str(workspace), base, backend)
    assert run_git(backend, workspace, base)["changes"] == [{"code": "??", "path": "app.py"}]
    # Each agent runs as a user of its own, in the sandbox user's group.
    assert _git("config", "core.sharedRepository", cwd=workspace).strip() in ("1", "group")
    writable = stat.S_IRWXU | stat.S_IRWXG
    for folder in (".git", ".git/objects", ".git/refs/heads"):
        assert (workspace / folder).stat().st_mode & writable == writable


def test_base_bundle_import_never_lazily_fetches_a_missing_prerequisite(tmp_path, monkeypatch):
    source = _repo(tmp_path / "source")
    base = _git("rev-parse", "HEAD", cwd=source).strip()
    (source / "b.txt").write_text("b\n")
    _git("add", "b.txt", cwd=source)
    _git("commit", "-q", "-m", "second", cwd=source)
    tip = _git("rev-parse", "HEAD", cwd=source).strip()
    bundle = tmp_path / "base.bundle"
    _git("bundle", "create", "-q", str(bundle), f"{base}..HEAD", cwd=source)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _git("init", "-q", "-b", "main", cwd=workspace)
    upload_pack, upload_pack_ran = _planted(tmp_path, "upload-pack", "exit 1")
    for key, value in (
        ("core.repositoryformatversion", "1"),
        ("extensions.partialClone", "planted"),
        ("remote.planted.url", str(source)),
        ("remote.planted.promisor", "true"),
        ("remote.planted.uploadpack", str(upload_pack)),
    ):
        _git("config", key, value, cwd=workspace)
    manager, spec = _manager_of(workspace, tmp_path, monkeypatch)

    # The prerequisite is missing, so the import fails, and fetches nothing.
    with pytest.raises(SandboxError), bundle.open("rb") as bundle_file:
        manager.import_base_bundle(spec, bundle_file, commit=tip, env={})

    assert not upload_pack_ran.exists()


def _committed(repo: Path, name: str, raw: bytes) -> str:
    (repo / name).write_bytes(raw)
    _git("add", "--", name, cwd=repo)
    _git("commit", "-q", "-m", "picture", cwd=repo)
    return _git("rev-parse", "HEAD", cwd=repo).strip()


def test_a_file_is_read_as_the_base_has_it(tmp_path, backend):
    repo = _repo(tmp_path / "repo")
    name = "pl$(touch ran) ot';.png"
    raw = b"\x89PNG\r\n\x00\xff"
    base = _committed(repo, name, raw)
    _committed(repo, name, b"newer")
    (repo / name).unlink()

    body = read_base_file(backend, repo, base, name, max_bytes=len(raw))

    assert base64.b64decode(body["content_base64"]) == raw
    assert not (repo / "ran").exists()
    head = read_base_file(backend, repo, None, name, max_bytes=100)
    assert base64.b64decode(head["content_base64"]) == b"newer"


def test_a_base_file_past_the_limit_or_absent_or_a_folder_has_no_bytes(tmp_path, backend):
    repo = _repo(tmp_path / "repo")
    (repo / "folder").mkdir()
    base = _committed(repo, "folder/big.png", b"12345")

    body = read_base_file(backend, repo, base, "folder/big.png", max_bytes=4)

    assert body == {
        "path": "folder/big.png",
        "kind": "file",
        "size": 5,
        "omitted_reason": "too_large",
    }
    for missing in ("absent.png", "folder"):
        with pytest.raises(HTTPException) as caught:
            read_base_file(backend, repo, base, missing, max_bytes=100)
        assert caught.value.status_code == 404
    with pytest.raises(HTTPException) as caught:
        read_base_file(backend, repo, "--batch", "a.txt", max_bytes=100)
    assert caught.value.status_code == 400


def test_reading_a_base_file_runs_no_filter_the_repository_names(tmp_path, backend):
    repo = _repo(tmp_path / "repo")
    base = _committed(repo, "a.png", b"raw")
    script, marker = _planted(tmp_path, "smudge", "cat")
    _git("config", "filter.x.smudge", str(script), cwd=repo)
    _git("config", "diff.x.textconv", str(script), cwd=repo)
    (repo / ".gitattributes").write_text("*.png filter=x diff=x\n")

    body = read_base_file(backend, repo, base, "a.png", max_bytes=100)

    assert base64.b64decode(body["content_base64"]) == b"raw"
    assert not marker.exists()

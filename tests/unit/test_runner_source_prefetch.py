"""A new chat's source is cloned while its container starts, not after."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tarfile
import threading
import time
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from tests.support.runner_fakes import decide_retries
from tests.unit.test_agent_runner_worktree import _ProbeEnds, remote as remote
from tests.unit.test_runner_host_settings import _JOB, _stamp

from cloud_agent_host import control_plane_client, source_preparation
from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.runtimes import get_runtime
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.source_preparation import RepositoryNotFetched, WorktreeError
from cloud_agent_host.turn import (
    group_reservation,
    prepared_workspace,
    shared_live_attempt,
)
from cloud_agent_shared.environment import BoundEnvironment
from cloud_agent_shared.git.source_cancellation import check_source_stop
from cloud_agent_shared.secret_redaction import SecretRedactor

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.turn.startup_stages import StartupStages

_BASE = "c" * 40
_ARCHIVE = b"normalized source tar"


class Source:
    """The host-side clone, scripted: what it did, and when it may finish."""

    def __init__(self, *, error: Exception | None = None, hold: bool = False) -> None:
        self.error = error
        self.started = threading.Event()
        self.release = threading.Event()
        if not hold:
            self.release.set()
        self.workdirs: list[str] = []
        self.archives: list[Any] = []
        self.limits: list[int] = []
        self.checkout_limits: list[int | None] = []

    def prepare_worktree(self, *, workdir: str, stop=None, max_bytes=None, **_kwargs: Any) -> str:
        self.workdirs.append(workdir)
        self.checkout_limits.append(max_bytes)
        self.started.set()
        deadline = time.monotonic() + 5
        while not self.release.wait(0.01):
            assert time.monotonic() < deadline, "the test never let the clone finish"
            check_source_stop(stop)
        if self.error is not None:
            raise self.error
        return _BASE

    def build_source_archive(self, _source: str, archive: Any, **kwargs: Any) -> None:
        self.limits.append(kwargs["max_bytes"])
        self.archives.append(archive)
        archive.write(_ARCHIVE)


def _prefetch_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == "source-prefetch"]


def _run_turn(
    monkeypatch,
    source: Source,
    *,
    has_context: bool = False,
    before_acquire: Callable[[], None] | None = None,
    heart: Any = None,
    container_action: str | None = None,
    job_changes: dict[str, Any] | None = None,
    reservation: dict[str, Any] | None = None,
    configure: Callable[[Mock, Mock], None] | None = None,
    startup: StartupStages | None = None,
    finished_commit: str | None = None,
) -> SimpleNamespace:
    """Drive one shared turn with the clone scripted and everything else mocked."""
    monkeypatch.setattr(source_preparation, "prepare_worktree", source.prepare_worktree)
    monkeypatch.setattr(
        source_preparation, "checkout_output_branch", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(source_preparation, "build_source_archive", source.build_source_archive)
    backend = ContainerBackend(image="img")
    monkeypatch.setattr(backend, "version_stamp", _stamp)
    imported: list[tuple[Any, str, bytes]] = []
    manager = Mock()
    manager.backend = backend
    manager.markers.read_prepared_workspace_marker.return_value = None
    manager.markers.read_initial_archive_marker.return_value = None
    manager.files.import_archive.side_effect = lambda spec, path, archive: imported.append(
        (spec, path, archive.read())
    )
    retained = Mock()
    retained.sandbox_metadata.return_value = {}
    retained.has_binary.return_value = True
    monkeypatch.setattr(group_reservation, "ChatSandboxManager", lambda _backend: manager)
    monkeypatch.setattr(
        shared_live_attempt, "RetainedChatBackend", lambda *_args, **_kwargs: retained
    )
    monkeypatch.setattr(shared_live_attempt, "_resident_base_ready", lambda *_args: True)
    monkeypatch.setattr(
        prepared_workspace, "finished_workspace_commit", lambda *_args: finished_commit
    )
    monkeypatch.setattr(shared_live_attempt, "runtime_version_unavailable", lambda *_args: None)
    control = Mock(spec=control_plane_client.ControlPlane, redactor=SecretRedactor({}))
    control.mark_chat_sandbox_running.return_value = {}
    control.reserve_chat_sandbox.side_effect = lambda seed: {
        **seed,
        "thread_id": _JOB.thread_id,
        "generation": 1,
        "activation_generation": 3,
        "resident_slot_id": 0,
        **(
            {"last_settled_job_id": "ajob_0", "native_session_id": "native-1"}
            if has_context
            else {}
        ),
        **(reservation or {}),
    }
    supervisor = Mock()
    lease = {
        "token": "lease",
        "container_id": "same-container",
        "activation_generation": 3,
        "context_status": "live" if has_context else "new",
        "resident_state": "live",
        **({"container_action": container_action} if container_action else {}),
    }

    def acquire(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        if before_acquire is not None:
            before_acquire()
        return lease

    supervisor.acquire_shared.side_effect = acquire
    supervisor.ensure_shared_resident.return_value = {
        "context_status": "live" if has_context else "new",
        "process_generation": 1,
    }
    supervisor.send_step.return_value = {"native_session_id": "native-1"}
    monkeypatch.setattr(shared_live_attempt, "sandbox_manager_from_env", lambda: supervisor)
    monkeypatch.setattr(
        shared_live_attempt,
        "_stream_shared_agent_turn",
        lambda **_kwargs: shared_live_attempt._TurnOutcome(0, "", [], None, None),
    )
    if configure is not None:
        configure(manager, supervisor)
    monkeypatch.setenv("AGENT_SHARED_RESIDENT_CAPACITY", "8")
    monkeypatch.setenv("AGENT_CHAT_IDLE_TIMEOUT_S", "1800")
    finish = Mock()
    job = replace(_JOB, **(job_changes or {}))
    decide_retries(control, job)
    result = shared_live_attempt._run_shared_live_attempt(
        runtime=get_runtime("claude-code"),
        job=job,
        control=control,
        heart=heart or SimpleNamespace(cancel_requested=False, lease_lost=False, ttl=120.0),
        backend=backend,
        host="host-a",
        finish_attempt=finish,
        host_settings={"source_import_max_mib": 64},
        startup=startup,
    )
    return SimpleNamespace(
        result=result,
        finish=finish,
        imported=imported,
        supervisor=supervisor,
        control=control,
        manager=manager,
    )


def test_a_new_chat_clones_while_its_container_starts(monkeypatch):
    source = Source()
    # Booting the guest takes seconds; the clone must already be under way.
    seen_during_activation: list[bool] = []

    turn = _run_turn(
        monkeypatch,
        source,
        before_acquire=lambda: seen_during_activation.append(source.started.wait(5)),
    )

    assert seen_during_activation == [True]
    assert turn.result == 0
    [(_spec, path, content)] = turn.imported
    assert (path, content) == (CHAT_WORKDIR, _ARCHIVE), "the import is what was prepared"
    assert turn.finish.call_args.kwargs["base_sha"] == _BASE
    assert source.limits == [64 * 1024 * 1024], "the turn's import limit reaches the archive"
    assert source.archives[0].closed
    assert not os.path.exists(source.workdirs[0]), "the clone's directory is removed"


def test_a_stop_ends_a_turn_whose_repositories_are_still_cloned(monkeypatch):
    """A clone may take minutes, and a project has several of them."""
    source = Source(hold=True)
    heart = SimpleNamespace(cancel_requested=False, lease_lost=False, ttl=120.0)

    def owner_stops() -> None:
        assert source.started.wait(5)
        heart.cancel_requested = True

    def configure(manager: Mock, _supervisor: Mock) -> None:
        # The last step before the turn waits for its source.
        manager.files.reset_unsettled_state.side_effect = lambda *_args, **_kwargs: owner_stops()

    turn = _run_turn(monkeypatch, source, heart=heart, configure=configure)

    assert turn.result == 0
    assert turn.finish.call_args.args[:2] == ("cancelled", "cancelled by owner")
    assert turn.imported == []
    assert not turn.control.release_turn.called
    for thread in _prefetch_threads():
        thread.join(5)
    assert len(source.workdirs) == 1 and not os.path.exists(source.workdirs[0])


def test_a_stop_ends_a_turn_that_waits_to_choose_its_environment_snapshot(monkeypatch):
    """The snapshot is chosen by files of the checkout, before the container is asked for."""
    source = Source(hold=True)
    heart = SimpleNamespace(cancel_requested=False, lease_lost=False, ttl=120.0)

    def owner_stops() -> None:
        assert source.started.wait(5)
        heart.cancel_requested = True

    owner = threading.Thread(target=owner_stops)
    owner.start()

    turn = _run_turn(
        monkeypatch,
        source,
        heart=heart,
        job_changes={
            "environment": BoundEnvironment(
                binding_id="b", setup_script="make deps", setup_fingerprint="f" * 64
            ),
            "environment_snapshot": SimpleNamespace(base_image=_stamp()["sandbox_image_digest"]),
        },
    )
    owner.join(5)

    assert turn.result == 0
    assert turn.finish.call_args.args[:2] == ("cancelled", "cancelled by owner")
    assert not turn.supervisor.acquire_shared.called
    assert not turn.control.release_turn.called


def test_a_failed_clone_fails_the_turn_at_its_checkout(monkeypatch):
    """The same failure, from the same stage, as when the clone came after the boot."""
    source = Source(error=RepositoryNotFetched("could not fetch o/n@" + "a" * 40))

    turn = _run_turn(monkeypatch, source)

    assert turn.result == 2
    assert turn.supervisor.acquire_shared.called
    assert turn.imported == []
    status, detail = turn.finish.call_args.args[:2]
    assert status == "failed"
    assert detail == "could not fetch o/n@" + "a" * 40


@pytest.mark.parametrize("clone_finished_first", [True, False])
def test_a_turn_that_stops_before_its_checkout_leaves_nothing_behind(
    monkeypatch, clone_finished_first
):
    """Whether the clone was done or still running when the turn gave up."""
    source = Source(hold=not clone_finished_first)

    def stop() -> None:
        assert source.started.wait(5)
        if clone_finished_first:
            for thread in _prefetch_threads():
                thread.join(5)
        raise SandboxManagerError(503, "shared Session Supervisor is unavailable")

    turn = _run_turn(monkeypatch, source, before_acquire=stop)
    source.release.set()
    for thread in _prefetch_threads():
        thread.join(5)

    assert turn.result == 2
    assert turn.imported == []
    assert [archive.closed for archive in source.archives] == (
        [True] if clone_finished_first else []
    )
    assert not os.path.exists(source.workdirs[0])


def test_a_follow_up_clones_nothing(monkeypatch):
    source = Source()

    turn = _run_turn(monkeypatch, source, has_context=True)

    assert turn.result == 0
    assert source.workdirs == []
    assert turn.imported == []


def test_a_stop_ends_a_follow_up_that_fetches_its_base_again(monkeypatch):
    source = Source(hold=True)
    heart = SimpleNamespace(cancel_requested=False, lease_lost=False, ttl=120.0)

    def owner_stops() -> None:
        source.started.wait(5)
        heart.cancel_requested = True

    def configure(_manager: Mock, _supervisor: Mock) -> None:
        monkeypatch.setattr(shared_live_attempt, "_resident_base_ready", lambda *_args: False)
        threading.Thread(target=owner_stops, daemon=True).start()

    turn = _run_turn(monkeypatch, source, has_context=True, heart=heart, configure=configure)

    assert turn.result == 0
    assert turn.finish.call_args.args[:2] == ("cancelled", "cancelled by owner")
    assert turn.supervisor.abandon_shared.call_args.kwargs["lost"] is False
    assert source.checkout_limits == [64 * 1024 * 1024]


def test_a_discarded_source_cannot_be_imported(monkeypatch):
    source = Source()
    monkeypatch.setattr(source_preparation, "prepare_worktree", source.prepare_worktree)
    monkeypatch.setattr(
        source_preparation, "checkout_output_branch", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(source_preparation, "build_source_archive", source.build_source_archive)
    prefetch = source_preparation.GitSourcePrefetch(
        source_preparation.SourceRequest.for_job(_JOB), uid=1000, gid=1000, max_bytes=1
    )
    for thread in _prefetch_threads():
        thread.join(5)

    prefetch.discard()

    assert source.archives[0].closed
    with pytest.raises(SandboxError, match="already discarded"):
        prefetch.import_into(Mock(), Mock())


def test_the_real_clone_and_archive_run_on_the_prefetch_thread(monkeypatch, remote):
    """No scripted clone: real git against a local origin, imported as a real tar."""
    base, repo, first, _head = remote
    monkeypatch.setattr(source_preparation, "repo_clone_base_url", lambda **_kwargs: base)
    prefetch = source_preparation.GitSourcePrefetch(
        source_preparation.SourceRequest.for_job(replace(_JOB, repo=repo, base_sha=first)),
        uid=1000,
        gid=1000,
        max_bytes=1 << 30,
    )
    imported: list[bytes] = []
    files = Mock()
    files.import_archive.side_effect = lambda _spec, _path, archive: imported.append(archive.read())

    assert prefetch.import_into(files, Mock()) == first

    with tarfile.open(fileobj=io.BytesIO(imported[0])) as archive:
        names = archive.getnames()
    assert any(name.endswith("hello.py") for name in names)
    assert not any(name.endswith("second.txt") for name in names), "the pinned base, not the tip"


@pytest.mark.skipif(sys.platform != "linux", reason="other filesystems refuse non-UTF-8 names")
def test_a_tracked_name_that_is_not_utf8_still_starts_a_chat(monkeypatch, tmp_path):
    """Git keeps a name as the bytes it was committed with, here Latin-1."""
    source = tmp_path / "source"
    source.mkdir()
    git = ["git", "-C", str(source), "-c", "user.email=a@b", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], check=True)
    (source / "uv.lock").write_text("version = 1\n")
    with open(os.path.join(os.fsencode(source), b"r\xe9sum\xe9.txt"), "wb") as handle:
        handle.write(b"cv\n")
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "base"], check=True)
    head = subprocess.run(
        [*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    subprocess.run(
        ["git", "clone", "-q", "--bare", str(source), str(tmp_path / "remotes/owner/name.git")],
        check=True,
    )
    monkeypatch.setattr(
        source_preparation,
        "repo_clone_base_url",
        lambda **_kwargs: f"file://{tmp_path / 'remotes'}",
    )
    prefetch = source_preparation.GitSourcePrefetch(
        source_preparation.SourceRequest.for_job(replace(_JOB, repo="owner/name", base_sha=head)),
        uid=1000,
        gid=1000,
        max_bytes=1 << 30,
    )
    files = Mock()

    assert prefetch.import_into(files, Mock()) == head
    files.import_archive.assert_called_once()
    assert set(prefetch.lockfiles() or {}) == {"uv.lock"}


def test_the_prefetch_clone_is_stopped_at_the_turns_import_limit(monkeypatch, remote):
    """The limit is enforced while git writes the clone, not on the finished checkout."""
    base, repo, first, _head = remote
    monkeypatch.setattr(source_preparation, "repo_clone_base_url", lambda **_kwargs: base)
    archived = Mock()
    monkeypatch.setattr(source_preparation, "build_source_archive", archived)
    prefetch = source_preparation.GitSourcePrefetch(
        source_preparation.SourceRequest.for_job(replace(_JOB, repo=repo, base_sha=first)),
        uid=1000,
        gid=1000,
        max_bytes=1,
    )
    files = Mock()

    with pytest.raises(WorktreeError, match="retained import size limit"):
        prefetch.import_into(files, Mock())

    archived.assert_not_called()
    files.import_archive.assert_not_called()


def test_discarding_stops_a_clone_that_is_still_running(monkeypatch):
    """A turn that gives up does not wait at exit for a clone it will never import."""
    started = threading.Event()
    stopped_in_time: list[bool] = []

    def clone(*, stop: threading.Event | None = None, **_kwargs: Any) -> str:
        started.set()
        stopped_in_time.append(stop is not None and stop.wait(5))
        raise WorktreeError("the clone was abandoned before it finished")

    monkeypatch.setattr(source_preparation, "prepare_worktree", clone)
    prefetch = source_preparation.GitSourcePrefetch(
        source_preparation.SourceRequest.for_job(_JOB), uid=1000, gid=1000, max_bytes=1
    )
    assert started.wait(5)

    prefetch.discard()
    for thread in _prefetch_threads():
        thread.join(10)

    assert stopped_in_time == [True]
    assert _prefetch_threads() == []


@pytest.mark.parametrize(
    ("second_probe", "lost"),
    [("exec sleep 30", False), ("exit 137", False), ("exit 1", False), ("exit 128", True)],
)
def test_only_a_base_git_says_is_missing_after_its_import_loses_the_chat(
    monkeypatch, second_probe, lost
):
    """A probe that did not finish fails the turn, and the next message can still run."""
    sandbox = _ProbeEnds("exit 128", second_probe)
    monkeypatch.setattr(source_preparation, "_GIT_TIMEOUT_S", 1.0)

    def configure(_manager, _supervisor):
        monkeypatch.setattr(
            shared_live_attempt,
            "_resident_base_ready",
            lambda workdir, job, _backend: source_preparation._resident_base_ready(
                workdir, job, sandbox
            ),
        )
        monkeypatch.setattr(shared_live_attempt, "import_retained_base", lambda **_kwargs: _BASE)

    turn = _run_turn(
        monkeypatch,
        Source(),
        has_context=True,
        job_changes={"base_sha": _BASE},
        configure=configure,
    )

    assert turn.result == 2
    assert sandbox.scripts == []
    assert turn.finish.call_args.args[0] == "failed"
    assert turn.supervisor.abandon_shared.call_args.kwargs["lost"] is lost
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is lost

"""Which workspace a new chat's next first turn keeps, and which it prepares again."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from tests.support.local_sandbox import git, local_sandbox
from tests.unit.test_runner_source_prefetch import _ARCHIVE, _BASE, PREPARED_AT, Source, _run_turn

from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.container.chat_sandbox_models import SandboxNotRunning
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.source_preparation import (
    RepositoryNotFetched,
    WorkspaceUnreadable,
    WorktreeError,
    git_reads_workspace,
    prepare_temporary_worktree,
    prepared_commit,
)
from cloud_agent_host.turn import prepared_workspace, shared_live_attempt
from cloud_agent_host.turn.run_failure import SANDBOX_NOT_PREPARED
from cloud_agent_host.turn.sandbox_room import SandboxRoom
from cloud_agent_shared.environment import BoundEnvironment
from cloud_agent_shared.shared_protocol import SANDBOX_OUT_OF_PROCESSES, SANDBOX_STOPPED

if TYPE_CHECKING:
    from pathlib import Path

_SIGN_IN = SandboxManagerError(
    503,
    "Grok Build is not signed in to Grok in this chat. (subscription_sign_in_required)",
    owner_readable=True,
)
_PINNED = {"base_sha": _BASE}
_UNPINNED = {"base_sha": None}
_TEMPORARY = {"repo": None, "base_sha": None}
_INSTALLS = {"environment": BoundEnvironment(binding_id="bound", setup_script="npm ci")}
#: A sandbox that the control plane knows, so that its owner may have used it.
_KNOWN = {"container_id": "same-container"}
_RESTORED = {"state": "restoring", "restore": {"checkpoint_id": "c" * 32}}

_JOBS = pytest.mark.parametrize(
    "job_changes", [_PINNED, _UNPINNED, _TEMPORARY], ids=["pinned", "unpinned", "temporary"]
)


def _phases(turn: Any, phase: str) -> list[dict[str, Any]]:
    events = [call.args[0] for call in turn.control.append_event.call_args_list]
    return [event.payload for event in events if event.payload.get("phase") == phase]


def _steps(turn: Any) -> list[str]:
    """What the turn did to the workspace and its mark, in order."""
    names = {
        "markers.found_workspace": "ask",
        "markers.mark_workspace_unfinished": "mark",
        "markers.mark_workspace_finished": "unmark",
        "files.import_archive": "import",
        "files.prepare_shared_workspace": "open",
    }
    steps = []
    for name, _args, kwargs in turn.manager.method_calls:
        if name == "files.reset_unsettled_state":
            steps.append("keep" if kwargs["keep_workspace"] else "empty")
        elif name in names:
            steps.append(names[name])
    return steps


def _refuse_resident(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The member's CLI refused to start: its agent is not signed in."""

    def refuse(_manager: Any, _supervisor: Any) -> None:
        def probe(*_args: Any, **_kwargs: Any) -> Any:
            raise _SIGN_IN

        monkeypatch.setattr(shared_live_attempt, "probe_live_resident", probe)

    return refuse


def _finds(answer: Any) -> Any:
    def configure(manager: Any, supervisor: Any) -> None:
        manager.markers.found_workspace.side_effect = [answer]
        supervisor.prepare_environment.return_value = {"steps": []}

    return configure


# ── the mark ────────────────────────────────────────────────────────────────


@_JOBS
@pytest.mark.parametrize("container_action", ["create", "start", "reuse", None])
def test_a_new_sandbox_is_marked_before_its_owner_can_use_it(
    monkeypatch, job_changes, container_action
):
    """Whatever the acquire did: the answer to an earlier one may have been lost."""
    order: list[str] = []
    resume = shared_live_attempt.resume_terminals

    def resumed(*args: Any, **kwargs: Any) -> None:
        order.append("terminals")
        resume(*args, **kwargs)

    monkeypatch.setattr(shared_live_attempt, "resume_terminals", resumed)

    def record(manager: Any, supervisor: Any) -> None:
        def said(name: str) -> Any:
            return lambda *_args, **_kwargs: order.append(name)

        manager.markers.mark_workspace_unfinished.side_effect = said("mark")
        manager.files.prepare_shared_workspace.side_effect = said("open")
        manager.markers.mark_workspace_finished.side_effect = said("unmark")
        acquire = supervisor.acquire_shared.side_effect
        supervisor.acquire_shared.side_effect = lambda *args, **options: (
            order.append("acquire") or acquire(*args, **options)
        )

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action=container_action,
        job_changes=job_changes,
        configure=record,
    )

    assert turn.result == 0
    assert order == ["acquire", "mark", "open", "unmark", "terminals"]
    assert _steps(turn) == ["mark", "empty", "import", "open", "unmark"]
    assert turn.manager.markers.mark_workspace_unfinished.call_args.kwargs == {
        "expected_container_id": "same-container"
    }


def test_the_control_plane_learns_of_a_sandbox_only_once_it_is_marked(monkeypatch):
    """It lets the owner open a terminal from then on."""

    def full(manager: Any, _supervisor: Any) -> None:
        manager.markers.mark_workspace_unfinished.side_effect = SandboxError("no space left")

    turn = _run_turn(
        monkeypatch, Source(), container_action="create", job_changes=_PINNED, configure=full
    )

    assert turn.result == 2
    assert not turn.control.mark_chat_sandbox_running.called
    assert _steps(turn) == ["mark"], "nothing in the workspace was touched"
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False


def test_a_follow_up_asks_for_no_mark(monkeypatch):
    turn = _run_turn(monkeypatch, Source(), has_context=True, reservation=_KNOWN)

    assert turn.result == 0
    assert not any(name.startswith("markers.") for name, *_ in turn.manager.method_calls)


# ── the next first turn ─────────────────────────────────────────────────────


@_JOBS
@pytest.mark.parametrize("reservation", [_KNOWN, _RESTORED], ids=["here", "restored"])
def test_a_finished_workspace_is_kept_and_nothing_is_cloned_into_it(
    monkeypatch, job_changes, reservation
):
    """The owner's edits are in the tree, also in one that a checkpoint brought here."""
    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="create" if reservation is _RESTORED else "start",
        job_changes={**job_changes, **_INSTALLS},
        reservation=reservation,
        configure=_finds("finished"),
    )

    assert turn.result == 0
    assert _steps(turn) == ["ask", "keep"]
    assert not turn.supervisor.forget_installation.called
    base = job_changes["base_sha"] or PREPARED_AT
    [checked_out] = _phases(turn, "checked_out")
    assert checked_out["reused"] is True and checked_out["base_sha"] == base
    assert turn.finish.call_args.kwargs["base_sha"] == base


@pytest.mark.parametrize(
    ("found", "steps"),
    [
        ("unfinished", ["ask", "empty", "import", "open", "unmark"]),
        ("empty", ["ask", "mark", "empty", "import", "open", "unmark"]),
    ],
)
def test_a_workspace_that_was_not_finished_is_prepared_again(monkeypatch, found, steps):
    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="reuse",
        job_changes=_PINNED,
        reservation=_KNOWN,
        configure=_finds(found),
    )

    assert turn.result == 0
    assert _steps(turn) == steps
    [(_spec, path, content)] = turn.imported
    assert (path, content) == (CHAT_WORKDIR, _ARCHIVE)
    [checked_out] = _phases(turn, "checked_out")
    assert checked_out["reused"] is False


def test_nothing_is_removed_where_the_mark_cannot_be_read(monkeypatch):
    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=_PINNED,
        reservation=_KNOWN,
        configure=_finds(SandboxError("the marker cannot be trusted")),
    )

    assert turn.result == 2
    assert _steps(turn) == ["ask"]
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False


def test_a_kept_workspace_gets_the_commit_it_lacks_as_a_follow_ups_does(monkeypatch):
    """One left half prepared by an earlier release, or whose repository the owner removed."""
    ready = iter([False, True])
    imports: list[Any] = []

    def configure(manager: Any, supervisor: Any) -> None:
        _finds("finished")(manager, supervisor)
        monkeypatch.setattr(shared_live_attempt, "_resident_base_ready", lambda *_: next(ready))
        monkeypatch.setattr(
            shared_live_attempt,
            "import_retained_base",
            lambda **kwargs: imports.append(kwargs) or _BASE,
        )

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=_PINNED,
        reservation=_KNOWN,
        configure=configure,
    )

    assert turn.result == 0
    assert len(imports) == 1
    assert _steps(turn) == ["ask", "keep"]


def _fails(error: Exception) -> Any:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    return fail


@pytest.mark.parametrize("broken", ["still-lacks-it", "import-fails", "no-starting-commit"])
def test_a_kept_workspace_with_a_broken_repository_tells_its_owner_and_is_never_emptied(
    monkeypatch, broken
):
    def configure(manager: Any, supervisor: Any) -> None:
        _finds("finished")(manager, supervisor)
        monkeypatch.setattr(prepared_workspace, "git_reads_workspace", lambda *_: False)
        if broken == "no-starting-commit":
            unread = _fails(WorktreeError("the starting commit cannot be read"))
            monkeypatch.setattr(prepared_workspace, "prepared_commit", unread)
            return
        imports = _fails(SandboxError("import failed")) if broken == "import-fails" else None
        monkeypatch.setattr(shared_live_attempt, "_resident_base_ready", lambda *_: False)
        monkeypatch.setattr(
            shared_live_attempt, "import_retained_base", imports or (lambda **_: _BASE)
        )

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=_UNPINNED if broken == "no-starting-commit" else _PINNED,
        reservation=_KNOWN,
        configure=configure,
    )

    assert turn.result == 2
    assert _steps(turn) == ["ask", "keep"]
    assert turn.finish.call_args.args[:2] == ("failed", str(WorkspaceUnreadable()))
    # The owner may repair it in the terminal and send the message again.
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    assert turn.control.resume_terminals.called


@pytest.mark.parametrize(
    ("error", "reads", "told"),
    [
        (SandboxError("import failed"), True, SANDBOX_NOT_PREPARED),
        (SandboxError("import failed"), SandboxError("no answer"), SANDBOX_NOT_PREPARED),
        (RepositoryNotFetched("could not fetch o/n"), False, "could not fetch o/n"),
    ],
    ids=["git-reads-it", "no-answer", "not-fetched"],
)
def test_a_repository_is_called_unreadable_only_where_git_says_so(monkeypatch, error, reads, told):
    def configure(manager: Any, supervisor: Any) -> None:
        _finds("finished")(manager, supervisor)
        monkeypatch.setattr(shared_live_attempt, "_resident_base_ready", lambda *_: False)
        monkeypatch.setattr(shared_live_attempt, "import_retained_base", _fails(error))
        monkeypatch.setattr(prepared_workspace, "git_reads_workspace", Mock(side_effect=[reads]))

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=_PINNED,
        reservation=_KNOWN,
        configure=configure,
    )

    assert turn.finish.call_args.args[:2] == ("failed", told)
    assert _steps(turn) == ["ask", "keep"]


# ── the end of a turn without its prompt ────────────────────────────────────


def test_a_first_turn_that_ends_before_its_prompt_leaves_its_tree_finished(monkeypatch):
    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="create",
        job_changes=_PINNED,
        configure=_refuse_resident(monkeypatch),
    )

    assert turn.result == 2
    assert "subscription_sign_in_required" in turn.finish.call_args.args[1]
    assert _steps(turn) == ["mark", "empty", "import", "open", "unmark"]
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False


def test_a_sandbox_that_stops_during_the_uploads_gives_the_turn_back_with_its_tree(monkeypatch):
    def stops(manager: Any, _supervisor: Any) -> None:
        def import_uploads(**_kwargs: Any) -> int:
            # Nothing runs in it from here on.
            manager.markers.mark_workspace_finished.side_effect = SandboxNotRunning("stopped")
            raise SandboxNotRunning("stopped")

        monkeypatch.setattr(shared_live_attempt, "_import_uploads", import_uploads)
        monkeypatch.setattr(
            shared_live_attempt, "sandbox_room", lambda *_args, **_kwargs: SandboxRoom(stopped=True)
        )

    first = _run_turn(
        monkeypatch, Source(), container_action="create", job_changes=_PINNED, configure=stops
    )

    assert first.result == 0
    assert _steps(first) == ["mark", "empty", "import", "open", "unmark"]
    first.control.release_turn.assert_called_once_with(SANDBOX_STOPPED)
    assert first.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    assert not first.finish.called

    uploads = Mock(return_value=0)
    monkeypatch.setattr(shared_live_attempt, "_import_uploads", uploads)
    second = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=_PINNED,
        reservation=_KNOWN,
        configure=_finds("finished"),
    )

    assert second.result == 0
    assert _steps(second) == ["ask", "keep"]
    assert uploads.call_args.kwargs["fresh_container"] is False, "the receipt says what is missing"


def _mark_that_stays(monkeypatch: pytest.MonkeyPatch, room: SandboxRoom) -> Any:
    def configure(manager: Any, _supervisor: Any) -> None:
        manager.markers.found_workspace.side_effect = ["unfinished"]
        manager.markers.mark_workspace_finished.side_effect = SandboxError("read-only")
        monkeypatch.setattr(shared_live_attempt, "sandbox_room", lambda *_args, **_kwargs: room)

    return configure


@pytest.mark.parametrize("failures", [1, 3])
def test_a_mark_that_cannot_be_removed_is_a_failed_preparation(monkeypatch, failures):
    """Once or every time: the chat is never lost, and the next first turn prepares again."""
    for number in range(failures):
        turn = _run_turn(
            monkeypatch,
            Source(),
            container_action="start" if number else "create",
            job_changes=_PINNED,
            reservation=_KNOWN if number else None,
            configure=_mark_that_stays(monkeypatch, SandboxRoom()),
        )

        assert turn.result == 2
        assert turn.finish.call_args.args[:2] == ("failed", SANDBOX_NOT_PREPARED)
        assert _steps(turn) == ["ask" if number else "mark", "empty", "import", "open", "unmark"]
        assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
        assert turn.supervisor.abandon_shared.call_args.kwargs["lost"] is False

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=_PINNED,
        reservation=_KNOWN,
        configure=_finds("unfinished"),
    )

    assert turn.result == 0
    assert _steps(turn) == ["ask", "empty", "import", "open", "unmark"]


@pytest.mark.parametrize(
    ("room", "reason"),
    [
        (SandboxRoom(stopped=True), SANDBOX_STOPPED),
        (SandboxRoom(processes=False), SANDBOX_OUT_OF_PROCESSES),
    ],
    ids=["stopped", "full"],
)
def test_a_mark_that_the_sandbox_had_no_room_to_remove_gives_the_turn_back(
    monkeypatch, room, reason
):
    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="create",
        job_changes=_PINNED,
        configure=_mark_that_stays(monkeypatch, room),
    )

    assert turn.result == 0
    turn.control.release_turn.assert_called_once_with(reason)
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False


@pytest.mark.parametrize("fails", ["clone", "permissions"])
def test_a_turn_that_fails_before_its_tree_is_finished_leaves_the_mark(monkeypatch, fails):
    def configure(manager: Any, _supervisor: Any) -> None:
        if fails == "permissions":
            manager.files.prepare_shared_workspace.side_effect = SandboxError("no")

    error = WorktreeError("could not fetch") if fails == "clone" else None
    turn = _run_turn(
        monkeypatch,
        Source(error=error),
        container_action="create",
        job_changes=_PINNED,
        configure=configure,
    )

    assert turn.result == 2
    assert not turn.manager.markers.mark_workspace_finished.called


# ── the installation ────────────────────────────────────────────────────────


def _record_steps(manager: Any, supervisor: Any) -> list[str]:
    """What the turn does about the installation and the workspace, in order."""
    steps: list[str] = []

    def step(name: str, answer: Any = None) -> Any:
        return lambda *_args, **_kwargs: steps.append(name) or answer

    supervisor.forget_installation.side_effect = step("forget")
    supervisor.prepare_environment.side_effect = step("install", {"steps": []})
    manager.files.reset_unsettled_state.side_effect = lambda _spec, *, keep_workspace: steps.append(
        "keep" if keep_workspace else "empty"
    )
    return steps


@pytest.mark.parametrize(
    ("job_changes", "reservation"),
    [(_UNPINNED, _KNOWN), (_PINNED, _KNOWN), (_PINNED, _RESTORED)],
    ids=["unpinned", "pinned", "restored"],
)
def test_an_installation_is_forgotten_before_the_workspace_is_emptied(
    monkeypatch, job_changes, reservation
):
    """In this order a turn lost between the two repeats the script. It never skips it."""
    steps: list[list[str]] = []

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="create" if reservation is _RESTORED else "start",
        job_changes={**job_changes, **_INSTALLS},
        reservation=reservation,
        configure=lambda *mocks: steps.append(_record_steps(*mocks)),
    )

    assert turn.result == 0
    assert steps == [["forget", "empty", "install"]]
    turn.supervisor.forget_installation.assert_called_once_with("athr_1", token="lease")


def test_a_workspace_whose_installation_is_still_recorded_is_not_emptied(monkeypatch):
    def refuse(_manager: Any, supervisor: Any) -> None:
        supervisor.forget_installation.side_effect = SandboxManagerError(409, "stale lease")

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes={**_UNPINNED, **_INSTALLS},
        reservation=_KNOWN,
        configure=refuse,
    )

    assert turn.result == 2
    assert not turn.manager.files.reset_unsettled_state.called
    assert turn.imported == []


@pytest.mark.parametrize(
    ("container_action", "job_changes", "lease", "kept"),
    [
        ("create", _INSTALLS, {}, False),
        ("start", _INSTALLS, {}, True),
        ("start", _INSTALLS, {"environment_snapshot_id": "5" * 32}, False),
        ("start", {"environment": BoundEnvironment(binding_id="bound")}, {}, False),
        ("start", {}, {}, False),
    ],
    ids=["created-here", "kept-tree", "from-a-snapshot", "no-script", "no-environment"],
)
def test_no_installation_is_forgotten_where_none_is_lost(
    monkeypatch, container_action, job_changes, lease, kept
):
    def configure(manager: Any, supervisor: Any) -> None:
        _record_steps(manager, supervisor)
        acquire = supervisor.acquire_shared.side_effect
        supervisor.acquire_shared.side_effect = lambda *args, **options: {
            **acquire(*args, **options),
            **lease,
        }
        manager.markers.found_workspace.return_value = "finished" if kept else "unfinished"

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action=container_action,
        job_changes={**_PINNED, **job_changes},
        reservation=None if container_action == "create" else _KNOWN,
        configure=configure,
    )

    assert turn.result == 0
    assert not turn.supervisor.forget_installation.called


# ── the commit of a chat that named none ────────────────────────────────────


def test_a_kept_workspace_goes_on_from_the_commit_it_was_checked_out_at(tmp_path, monkeypatch):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    commit = prepare_temporary_worktree(workdir=str(workspace))
    _manager, _spec, backend = local_sandbox(tmp_path / "sandbox", workspace, monkeypatch)
    git("commit", "-q", "--allow-empty", "-m", "the owner's", cwd=workspace)

    assert git("rev-parse", "HEAD", cwd=workspace) != commit
    assert prepared_commit(backend) == commit
    assert git_reads_workspace(backend)


def _no_head(workspace: Path) -> None:
    (workspace / ".git" / "HEAD").unlink()


def _bad_config(workspace: Path) -> None:
    (workspace / ".git" / "config").write_text("[core\n")


def _no_repository(workspace: Path) -> None:
    shutil.rmtree(workspace / ".git")


@pytest.mark.parametrize("damage", [_no_head, _bad_config, _no_repository])
def test_a_starting_commit_that_git_cannot_read_is_an_error(tmp_path, monkeypatch, damage):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    prepare_temporary_worktree(workdir=str(workspace))
    _manager, _spec, backend = local_sandbox(tmp_path / "sandbox", workspace, monkeypatch)
    damage(workspace)

    with pytest.raises(WorktreeError):
        prepared_commit(backend)
    assert not git_reads_workspace(backend)

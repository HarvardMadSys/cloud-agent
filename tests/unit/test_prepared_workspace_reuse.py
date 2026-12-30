"""A new chat's next turn keeps the tree an unadmitted first turn prepared."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.unit.test_runner_host_settings import _JOB
from tests.unit.test_runner_source_prefetch import _ARCHIVE, _BASE, Source, _run_turn

from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.source_preparation import SandboxGitError, WorkspaceDamaged
from cloud_agent_host.turn import prepared_workspace, shared_live_attempt
from cloud_agent_host.turn.prepared_workspace import prepared_workspace_payload
from cloud_agent_shared.environment import BoundEnvironment

_SIGN_IN = SandboxManagerError(
    503,
    "Grok Build is not signed in to Grok in this chat. (subscription_sign_in_required)",
    owner_readable=True,
)
_PINNED = {"base_sha": _BASE}
_INSTALLS = {"environment": BoundEnvironment(binding_id="bound", setup_script="npm ci")}


def _payload(**changes: Any) -> bytes:
    """The marker the harness's turn leaves, with ``changes`` to its fields."""
    from dataclasses import replace

    job = replace(_JOB, base_sha=_BASE)
    fields = json.loads(
        prepared_workspace_payload(
            job, container_id="same-container", base_sha=_BASE, snapshot_id=None
        )
    )
    return json.dumps({**fields, **changes}, sort_keys=True, separators=(",", ":")).encode()


def test_an_update_of_the_host_leaves_the_markers_there_valid():
    """A tree that is still there is not prepared, or installed into, a second time."""
    assert _payload() == (
        b'{"base_ref":null,"base_sha":"%b","container_id":"same-container",'
        b'"environment_snapshot_id":null,"format":1,"repo":"o/n","setup_sha256":null,'
        b'"thread_id":"athr_1"}' % _BASE.encode()
    )


def test_a_container_this_turn_created_has_no_marker_to_look_for(monkeypatch):
    turn = _run_turn(monkeypatch, Source(), container_action="create", job_changes=_PINNED)

    assert turn.result == 0
    assert not turn.manager.markers.read_prepared_workspace_marker.called
    assert not turn.manager.markers.read_initial_archive_marker.called
    assert len(turn.imported) == 1


def _phases(turn: Any, phase: str) -> list[dict[str, Any]]:
    events = [call.args[0] for call in turn.control.append_event.call_args_list]
    return [event.payload for event in events if event.payload.get("phase") == phase]


def _refuse_resident(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The member's CLI refused to start: its agent is not signed in."""

    def refuse(_manager: Any, _supervisor: Any) -> None:
        def probe(*_args: Any, **_kwargs: Any) -> Any:
            raise _SIGN_IN

        monkeypatch.setattr(shared_live_attempt, "probe_live_resident", probe)

    return refuse


def test_a_first_turn_that_ends_before_its_prompt_leaves_its_tree(monkeypatch):
    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="create",
        job_changes=_PINNED,
        configure=_refuse_resident(monkeypatch),
    )

    assert turn.result == 2
    assert "subscription_sign_in_required" in turn.finish.call_args.args[1]
    turn.manager.markers.write_prepared_workspace_marker.assert_called_once()
    (_spec, payload), options = turn.manager.markers.write_prepared_workspace_marker.call_args
    assert payload == _payload()
    assert options == {"expected_container_id": "same-container"}
    # A container this turn created held no marker to look for.
    assert not turn.manager.markers.read_prepared_workspace_marker.called


@pytest.mark.parametrize("container_action", ["start", "reuse", None])
def test_the_next_first_turn_keeps_that_tree_and_clones_nothing(monkeypatch, container_action):
    """Started again, found running, or held live already (no action reported)."""
    source = Source()

    def found(manager: Any, _supervisor: Any) -> None:
        manager.markers.read_prepared_workspace_marker.return_value = _payload()

    turn = _run_turn(
        monkeypatch,
        source,
        container_action=container_action,
        job_changes=_PINNED,
        configure=found,
    )

    assert turn.result == 0
    assert turn.imported == [], "the tree is the one already there"
    turn.manager.files.reset_unsettled_state.assert_called_once()
    assert turn.manager.files.reset_unsettled_state.call_args.kwargs == {"keep_workspace": True}
    # The tree is still what the marker names, whatever becomes of this turn.
    assert not turn.manager.markers.delete_prepared_workspace_marker.called
    [checked_out] = _phases(turn, "checked_out")
    assert checked_out["reused"] is True and checked_out["base_sha"] == _BASE
    assert turn.finish.call_args.kwargs["base_sha"] == _BASE
    assert not turn.manager.files.prepare_shared_workspace.called
    # It is on record already.
    assert not turn.manager.markers.write_prepared_workspace_marker.called


@pytest.mark.parametrize(
    "changes",
    [
        {"container_id": "another-container"},
        {"thread_id": "athr_other"},
        {"base_sha": "d" * 40},
        {"base_ref": "main"},
        {"repo": "o/other"},
        {"environment_snapshot_id": "snap_1"},
        {"format": 0},
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_a_tree_prepared_for_anything_else_is_prepared_again(monkeypatch, changes):
    def found(manager: Any, _supervisor: Any) -> None:
        manager.markers.read_prepared_workspace_marker.return_value = _payload(**changes)

    turn = _run_turn(
        monkeypatch, Source(), container_action="reuse", job_changes=_PINNED, configure=found
    )

    assert turn.result == 0
    [(_spec, path, content)] = turn.imported
    assert (path, content) == (CHAT_WORKDIR, _ARCHIVE)
    assert turn.manager.files.reset_unsettled_state.call_args.kwargs == {"keep_workspace": False}
    names = [call[0] for call in turn.manager.method_calls]
    # Its marker goes before the tree does, so that no later turn takes it for the new one.
    assert names.index("markers.delete_prepared_workspace_marker") < names.index(
        "files.reset_unsettled_state"
    )
    [checked_out] = _phases(turn, "checked_out")
    assert checked_out["reused"] is False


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
    ("container_action", "job_changes", "reservation"),
    [
        ("start", {"base_sha": None}, {}),
        ("reuse", _PINNED, {}),
        ("create", _PINNED, {"state": "restoring", "restore": {"checkpoint_id": "c" * 32}}),
    ],
    ids=["unpinned", "no-tree-of-this-chat", "restored"],
)
def test_an_installation_is_forgotten_before_the_workspace_is_emptied(
    monkeypatch, container_action, job_changes, reservation
):
    """In this order a turn lost between the two repeats the script. It never skips it."""
    steps: list[list[str]] = []

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action=container_action,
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
        job_changes={"base_sha": None, **_INSTALLS},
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
        manager.markers.read_prepared_workspace_marker.return_value = _payload() if kept else None

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action=container_action,
        job_changes={**_PINNED, **job_changes},
        configure=configure,
    )

    assert turn.result == 0
    assert not turn.supervisor.forget_installation.called


def test_a_turn_that_fails_before_its_tree_is_prepared_leaves_none(monkeypatch):
    from cloud_agent_host.source_preparation import WorktreeError

    turn = _run_turn(
        monkeypatch,
        Source(error=WorktreeError("could not fetch")),
        container_action="create",
        job_changes=_PINNED,
    )

    assert turn.result == 2
    assert not turn.manager.markers.write_prepared_workspace_marker.called


def test_a_tree_that_cannot_be_left_does_not_change_how_the_turn_ends(monkeypatch):
    refuse = _refuse_resident(monkeypatch)

    def refuse_and_break(manager: Any, supervisor: Any) -> None:
        refuse(manager, supervisor)
        manager.markers.write_prepared_workspace_marker.side_effect = OSError("disk gone")

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="create",
        job_changes=_PINNED,
        configure=refuse_and_break,
    )

    assert turn.result == 2
    assert "subscription_sign_in_required" in turn.finish.call_args.args[1]
    assert turn.supervisor.abandon_shared.called
    # Once before the terminals are free, and once more as the turn ends.
    assert turn.manager.markers.write_prepared_workspace_marker.call_count == 2


def test_a_tree_that_could_not_be_put_on_record_at_once_is_when_the_turn_ends(monkeypatch):
    refuse = _refuse_resident(monkeypatch)

    def refuse_and_fail_once(manager: Any, supervisor: Any) -> None:
        refuse(manager, supervisor)
        manager.markers.write_prepared_workspace_marker.side_effect = [OSError("busy"), None]

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="create",
        job_changes=_PINNED,
        configure=refuse_and_fail_once,
    )

    assert turn.result == 2
    writes = turn.manager.markers.write_prepared_workspace_marker.call_args_list
    assert [call.args[1] for call in writes] == [_payload(), _payload()]


@pytest.mark.parametrize("job_changes", [_PINNED, {"base_sha": None}], ids=["pinned", "unpinned"])
def test_a_finished_tree_that_is_not_on_record_is_kept(monkeypatch, job_changes):
    """Every write of the marker failed, and the owner had the terminals since."""
    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes={**job_changes, **_INSTALLS},
        configure=_record_steps,
        finished_commit=_BASE,
    )

    assert turn.result == 0
    assert turn.imported == []
    assert not turn.supervisor.forget_installation.called
    turn.manager.files.reset_unsettled_state.assert_called_once()
    assert turn.manager.files.reset_unsettled_state.call_args.kwargs == {"keep_workspace": True}
    assert not turn.manager.files.prepare_shared_workspace.called
    assert turn.finish.call_args.kwargs["base_sha"] == _BASE
    (_spec, payload), _options = turn.manager.markers.write_prepared_workspace_marker.call_args
    assert payload == _payload(), "and it is put on record now"


def test_a_tree_that_cannot_be_asked_about_is_not_emptied(monkeypatch):
    def unanswered(*_args: Any) -> str | None:
        raise SandboxGitError("the command was killed", 137)

    def configure(_manager: Any, _supervisor: Any) -> None:
        monkeypatch.setattr(prepared_workspace, "finished_workspace_commit", unanswered)

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=_PINNED,
        configure=configure,
    )

    assert turn.result == 2
    assert not turn.manager.files.reset_unsettled_state.called
    assert turn.imported == []


def test_the_owner_of_a_damaged_workspace_reads_what_to_repair_and_gets_the_terminals(monkeypatch):
    damaged = WorkspaceDamaged("o/n", "it cannot read /workspace/.git/config", "Repair that file.")

    def unusable(*_args: Any) -> str | None:
        raise damaged

    def configure(_manager: Any, _supervisor: Any) -> None:
        monkeypatch.setattr(prepared_workspace, "finished_workspace_commit", unusable)

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=_PINNED,
        configure=configure,
    )

    assert turn.result == 2
    assert turn.finish.call_args.args[:2] == ("failed", str(damaged))
    assert not turn.manager.files.reset_unsettled_state.called
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    assert turn.control.suspend_terminals.called and turn.control.resume_terminals.called


_ORDER = pytest.mark.parametrize(
    "job_changes",
    [_PINNED, {"base_sha": None}, {"repo": None, "base_sha": None}],
    ids=["pinned", "unpinned", "temporary"],
)


@_ORDER
def test_a_tree_is_on_record_before_its_owner_can_change_it(monkeypatch, job_changes):
    """The first prompt waits for no other step: a runner that dies from there on loses nothing."""
    order: list[str] = []
    resume = shared_live_attempt.resume_terminals

    def resumed(*args: Any, **kwargs: Any) -> None:
        order.append("terminals")
        resume(*args, **kwargs)

    monkeypatch.setattr(shared_live_attempt, "resume_terminals", resumed)

    def record(manager: Any, _supervisor: Any) -> None:
        manager.markers.write_prepared_workspace_marker.side_effect = lambda *_args, **_kwargs: (
            order.append("marker")
        )

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="create",
        job_changes=job_changes,
        configure=record,
    )

    assert turn.result == 0
    assert order == ["marker", "terminals"]
    (_spec, payload), _options = turn.manager.markers.write_prepared_workspace_marker.call_args
    assert json.loads(payload)["base_sha"] == turn.finish.call_args.kwargs["base_sha"]
    assert not any("archive" in call[0] for call in turn.supervisor.method_calls)


def test_a_turn_that_ends_between_its_tree_and_its_agent_leaves_the_tree_on_record(monkeypatch):
    """Ending, it frees the terminals too."""

    def refuse(_manager: Any, _supervisor: Any) -> None:
        monkeypatch.setattr(
            shared_live_attempt, "runtime_version_unavailable", lambda *_args: "no such version"
        )

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="create",
        job_changes=_PINNED,
        configure=refuse,
    )

    assert turn.result != 0
    (_spec, payload), _options = turn.manager.markers.write_prepared_workspace_marker.call_args
    assert payload == _payload()


@pytest.mark.parametrize(
    "job_changes",
    [{"base_sha": None}, {"repo": None, "base_sha": None}],
    ids=["repository", "temporary"],
)
def test_a_chat_that_named_no_commit_keeps_the_tree_and_the_commit_it_was_prepared_at(
    monkeypatch, job_changes
):
    """The branch may have moved on since; the owner's edits are in the tree that is there."""
    repo = job_changes.get("repo", _JOB.repo)

    def found(manager: Any, _supervisor: Any) -> None:
        manager.markers.read_prepared_workspace_marker.return_value = _payload(
            base_sha="d" * 40, repo=repo
        )

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=job_changes,
        configure=found,
    )

    assert turn.result == 0
    assert turn.imported == []
    assert turn.manager.files.reset_unsettled_state.call_args.kwargs == {"keep_workspace": True}
    assert turn.finish.call_args.kwargs["base_sha"] == "d" * 40


@pytest.mark.parametrize(
    "marker",
    [b"not json", b"[]", b'{"base_sha": "main"}', b'{"base_sha": null}'],
)
def test_a_marker_that_names_no_commit_keeps_no_tree(monkeypatch, marker):
    def found(manager: Any, _supervisor: Any) -> None:
        manager.markers.read_prepared_workspace_marker.return_value = marker

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes={"base_sha": None},
        configure=found,
    )

    assert turn.result == 0
    assert len(turn.imported) == 1


def _receipt(**changes: Any) -> bytes:
    """The receipt that a release with initial archives left in a new chat's container."""
    fields = {
        "base_sha": _BASE,
        "bundle_sha256": "e" * 64,
        "bundle_size_bytes": 1234,
        "container_id": "same-container",
        "format_version": 2,
        "generation": 1,
        "namespace_sha256": "f" * 64,
        "policy": {"bucket": "archives", "region": "us-east-2"},
        "preparation_id": "ajob_1",
        "sandbox_id": "asbx_1",
    }
    return json.dumps({**fields, **changes}, sort_keys=True, separators=(",", ":")).encode()


@pytest.mark.parametrize("job_changes", [_PINNED, {"base_sha": None}], ids=["pinned", "unpinned"])
def test_a_tree_an_earlier_release_archived_is_kept_and_put_on_record(monkeypatch, job_changes):
    """The host was updated between a first turn with no prompt and the next one."""

    def archived(manager: Any, _supervisor: Any) -> None:
        manager.markers.read_initial_archive_marker.return_value = _receipt()

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=job_changes,
        configure=archived,
    )

    assert turn.result == 0
    assert turn.imported == []
    assert turn.finish.call_args.kwargs["base_sha"] == _BASE
    (_spec, payload), _options = turn.manager.markers.write_prepared_workspace_marker.call_args
    assert payload == _payload()


@pytest.mark.parametrize(
    "receipt",
    [_receipt(container_id="another-container"), _receipt(base_sha="d" * 40), b"not json"],
    ids=["another-container", "another-commit", "unreadable"],
)
def test_an_archives_receipt_of_anything_else_keeps_no_tree(monkeypatch, receipt):
    def archived(manager: Any, _supervisor: Any) -> None:
        manager.markers.read_initial_archive_marker.return_value = receipt

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=_PINNED,
        configure=archived,
    )

    assert turn.result == 0
    assert len(turn.imported) == 1

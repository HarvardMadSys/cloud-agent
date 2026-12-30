"""A new chat's next turn keeps the tree an unadmitted first turn prepared."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.unit.test_runner_host_settings import _JOB
from tests.unit.test_runner_source_prefetch import _ARCHIVE, _BASE, Source, _run_turn

from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.turn import shared_live_attempt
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
    # Left while the turn still held the group: before it gave the lease back.
    assert turn.supervisor.abandon_shared.called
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
    # Taken, so a turn that goes on to admit its prompt leaves none behind.
    (_spec, taken), _options = turn.manager.markers.delete_prepared_workspace_marker.call_args
    assert taken == _payload()
    [checked_out] = _phases(turn, "checked_out")
    assert checked_out["reused"] is True and checked_out["base_sha"] == _BASE
    assert turn.finish.call_args.kwargs["base_sha"] == _BASE
    assert not turn.manager.files.prepare_shared_workspace.called
    # The turn settled, so its chat's later turns are follow-ups: nothing is left.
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
    assert turn.manager.markers.delete_prepared_workspace_marker.called, "taken all the same"
    [checked_out] = _phases(turn, "checked_out")
    assert checked_out["reused"] is False


@pytest.mark.parametrize(
    ("container_action", "job_changes"),
    [("create", _PINNED), ("start", {"base_sha": None})],
    ids=["created-here", "unpinned"],
)
def test_no_marker_is_looked_for_where_none_can_serve(monkeypatch, container_action, job_changes):
    """A container the turn created, or a chat with no pinned commit."""
    turn = _run_turn(
        monkeypatch, Source(), container_action=container_action, job_changes=job_changes
    )

    assert turn.result == 0
    assert not turn.manager.markers.read_prepared_workspace_marker.called
    assert len(turn.imported) == 1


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


def test_a_turn_whose_prompt_was_admitted_leaves_no_tree(monkeypatch):
    """Its CLI saw the prompt, so the tree may hold the agent's work."""

    def broken_stream(**_kwargs: Any) -> Any:
        raise DriverError("the CLI died mid-turn")

    def break_stream(_manager: Any, _supervisor: Any) -> None:
        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", broken_stream)

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="create",
        job_changes=_PINNED,
        configure=break_stream,
    )

    assert turn.result == 2
    assert not turn.manager.markers.write_prepared_workspace_marker.called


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


def test_a_turn_that_lost_its_lease_leaves_no_tree(monkeypatch):
    """Without the lease the container may be another activation's: nothing is written."""
    from cloud_agent_host.claimed_job import LeaseLost

    def lose(_manager: Any, _supervisor: Any) -> None:
        def probe(*_args: Any, **_kwargs: Any) -> Any:
            raise LeaseLost("lease lost before prompt admission")

        monkeypatch.setattr(shared_live_attempt, "probe_live_resident", probe)

    turn = _run_turn(
        monkeypatch, Source(), container_action="create", job_changes=_PINNED, configure=lose
    )

    assert turn.result == 3
    assert not turn.manager.markers.write_prepared_workspace_marker.called


@pytest.mark.parametrize(
    ("container_action", "new"), [("create", True), ("start", False), ("reuse", False)]
)
def test_the_archive_step_is_told_whether_this_turn_created_the_container(
    monkeypatch, container_action, new
):
    turn = _run_turn(monkeypatch, Source(), container_action=container_action, job_changes=_PINNED)

    assert turn.result == 0
    assert turn.supervisor.capture_initial_archive.call_args.kwargs["new_container"] is new


def test_where_an_initial_archive_is_kept_no_marker_is_left(monkeypatch):
    """That archive recovers the tree, and a marker beside it would never be taken."""
    refuse = _refuse_resident(monkeypatch)

    def archived(manager: Any, supervisor: Any) -> None:
        refuse(manager, supervisor)
        supervisor.capture_initial_archive.return_value = {"enabled": True, "stored": True}

    turn = _run_turn(
        monkeypatch, Source(), container_action="create", job_changes=_PINNED, configure=archived
    )

    assert turn.result == 2
    assert "subscription_sign_in_required" in turn.finish.call_args.args[1]
    assert not turn.manager.markers.write_prepared_workspace_marker.called


def test_a_workspace_too_large_to_archive_takes_the_turn_and_leaves_its_marker(monkeypatch):
    """No archive holds the tree, so the marker is what keeps it for the next turn."""
    refuse = _refuse_resident(monkeypatch)

    def skipped(manager: Any, supervisor: Any) -> None:
        refuse(manager, supervisor)
        supervisor.capture_initial_archive.return_value = {
            "enabled": True,
            "stored": False,
            "upload": "skipped",
        }

    turn = _run_turn(
        monkeypatch, Source(), container_action="create", job_changes=_PINNED, configure=skipped
    )

    # The turn went past the archive, to the sign-in this one stops at.
    assert "subscription_sign_in_required" in turn.finish.call_args.args[1]
    [archive] = _phases(turn, "initial_archive")
    assert (archive["enabled"], archive["stored"], archive["upload"]) == (True, False, "skipped")
    turn.manager.markers.write_prepared_workspace_marker.assert_called_once()


def test_a_kept_tree_is_left_again_when_that_turn_also_ends_unadmitted(monkeypatch):
    """Taken, still not signed in, so left once more for the turn after."""
    refuse = _refuse_resident(monkeypatch)

    def found_and_refused(manager: Any, supervisor: Any) -> None:
        manager.markers.read_prepared_workspace_marker.return_value = _payload()
        refuse(manager, supervisor)

    turn = _run_turn(
        monkeypatch,
        Source(),
        container_action="start",
        job_changes=_PINNED,
        configure=found_and_refused,
    )

    assert turn.result == 2
    assert turn.imported == []
    (_spec, taken), _options = turn.manager.markers.delete_prepared_workspace_marker.call_args
    (_spec, left), _options = turn.manager.markers.write_prepared_workspace_marker.call_args
    assert taken == left == _payload()

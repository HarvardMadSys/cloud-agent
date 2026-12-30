"""A new chat's prepared workspace, kept for its next turn when none has settled.

A first turn leaves a root-only marker in its container that names what it prepared, before the
owner's terminals are free. If the turn ends before its prompt reaches the CLI (no sign-in, a
Stop), the chat's next first turn finds the marker and keeps the workspace when it
would prepare the same: the owner may have changed files there since. A chat that named no commit
keeps the commit its workspace was prepared at. A turn whose prompt was admitted settles or loses
the chat, so none of its successors on this container is a first turn. Neither is one after a turn
whose runner died: the end of its lease loses the chat.

A marker that could not be written costs the owner nothing. The next first turn then sees by the
repository's settings that the workspace was finished, and keeps it.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from cloud_agent_host.container.sandbox_markers import PREPARED_WORKSPACE_MARKER_MAX_BYTES
from cloud_agent_host.control_plane_client import _log_control_failure
from cloud_agent_host.source_preparation import finished_workspace_commit
from cloud_agent_host.workspace.workspace_git import COMMIT_SHA

if TYPE_CHECKING:
    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.turn.shared_live_attempt import _SharedLiveAttempt

_FORMAT = 1


def prepared_workspace_payload(
    job: ClaimedJob, *, container_id: str, base_sha: str, snapshot_id: str | None
) -> bytes:
    """The marker for ``job``'s workspace at ``base_sha``: everything that decided it."""
    return json.dumps(
        {
            "format": _FORMAT,
            "thread_id": job.thread_id,
            "container_id": container_id,
            "repo": job.repo,
            "base_sha": base_sha,
            "base_ref": job.base_ref,
            # Always null, so that a marker an earlier commit left still matches.
            "setup_sha256": None,
            "environment_snapshot_id": snapshot_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _prepared_commit(marker: bytes) -> str | None:
    """The commit a marker says its workspace was prepared at."""
    try:
        base_sha = json.loads(marker)["base_sha"]
    except (ValueError, KeyError, TypeError):
        return None
    return base_sha if isinstance(base_sha, str) and COMMIT_SHA.fullmatch(base_sha) else None


def take_for(attempt: _SharedLiveAttempt) -> bool:
    """Whether a first turn starts from the tree an unadmitted earlier one left it.

    Then everything but the workspace is reset, and the source being cloned is discarded. The
    marker stays: the tree is still what it names. A marker of anything else goes before the
    workspace does.
    """
    job, manager, spec = attempt.job, attempt.manager, attempt.spec
    if attempt.startup_container_action == "create" or attempt.snapshot_outcome is not None:
        return False
    container_id = str(attempt.lease["container_id"])
    found = manager.markers.read_prepared_workspace_marker(spec, expected_container_id=container_id)
    if found is None:
        return _take_archived_baseline(attempt, container_id) or _take_unrecorded(attempt)
    # A chat that named no commit goes on from the one its workspace was prepared at.
    base_sha = job.base_sha or _prepared_commit(found)
    if base_sha is None or found != prepared_workspace_payload(
        job,
        container_id=container_id,
        base_sha=base_sha,
        snapshot_id=attempt.lease.get("environment_snapshot_id"),
    ):
        manager.markers.delete_prepared_workspace_marker(
            spec, found, expected_container_id=container_id
        )
        return False
    _keep(attempt, base_sha)
    return True


def _keep(attempt: _SharedLiveAttempt, base_sha: str) -> None:
    attempt.manager.files.reset_unsettled_state(attempt.spec, keep_workspace=True)
    attempt.base_sha = base_sha
    attempt.reused_workspace = attempt.kept_prepared = True
    if attempt.source is not None:
        attempt.source.discard()
        attempt.source = None


def _take_unrecorded(attempt: _SharedLiveAttempt) -> bool:
    """As :func:`take_for`, for a finished workspace whose marker could not be written.

    A failure to find out ends the turn: emptying the workspace could remove the owner's work. Where
    a damaged repository is why, the owner reads what to repair.
    """
    base_sha = finished_workspace_commit(attempt.job, attempt.retained)
    if base_sha is None:
        return False
    _keep(attempt, base_sha)
    attempt.workspace_prepared = True
    return True


# COMPAT(remove-after=2027-01-31): no first turn is left that a release which archived new
# workspaces prepared and ended before its prompt.
def _take_archived_baseline(attempt: _SharedLiveAttempt, container_id: str) -> bool:
    """As :func:`take_for`, by the receipt an earlier release left with its initial archive."""
    receipt = attempt.manager.markers.read_initial_archive_marker(
        attempt.spec, expected_container_id=container_id
    )
    base_sha = None if receipt is None else _prepared_commit(receipt)
    if receipt is None or base_sha is None:
        return False
    named = json.loads(receipt)
    if named.get("container_id") != container_id or attempt.job.base_sha not in (None, base_sha):
        return False
    _keep(attempt, base_sha)
    # Recorded the way the next first turn looks for it.
    attempt.workspace_prepared = True
    return True


def leave_from(attempt: _SharedLiveAttempt) -> bool:
    """Record a first turn's prepared workspace for a next first turn; whether it is on record.

    It never fails the turn.
    """
    job, base_sha = attempt.job, attempt.base_sha
    if base_sha is None or (job.base_sha is not None and base_sha != job.base_sha):
        return False
    try:
        container_id = str(attempt.lease["container_id"])
        payload = prepared_workspace_payload(
            job,
            container_id=container_id,
            base_sha=base_sha,
            snapshot_id=attempt.lease.get("environment_snapshot_id"),
        )
        if len(payload) > PREPARED_WORKSPACE_MARKER_MAX_BYTES:
            return False
        attempt.manager.markers.write_prepared_workspace_marker(
            attempt.spec, payload, expected_container_id=container_id
        )
    except Exception as exc:
        _log_control_failure("prepared_workspace_keep", job.job_id, exc)
        return False
    return True

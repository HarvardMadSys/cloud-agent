"""A new chat's prepared workspace, kept for its next turn when none has settled.

A first turn that ends before its prompt reaches the CLI (no sign-in, a Stop, a
CLI that cannot start) leaves a root-only marker in its container naming what
it prepared. The chat's next first turn takes the marker and keeps the
workspace when it would prepare exactly the same; no turn reached the CLI, so
nothing in the tree is anyone's work. Where an initial archive is kept, the
tree is that archive's to recover and no marker is left.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_markers import PREPARED_WORKSPACE_MARKER_MAX_BYTES
from cloud_agent_host.control_plane_client import _log_control_failure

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
            # Always null, so that a marker an earlier commit left still matches: a tree prepared
            # again lacks what the install script, which runs once per container, put in it.
            "setup_sha256": None,
            "environment_snapshot_id": snapshot_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def take_for(attempt: _SharedLiveAttempt) -> bool:
    """Whether a first turn starts from the tree an unadmitted earlier one left it.

    Takes the marker either way, so a turn that goes on to admit its prompt
    leaves none behind. Everything but the workspace is reset, and the source
    being cloned is discarded.
    """
    job, manager, spec = attempt.job, attempt.manager, attempt.spec
    if (
        job.base_sha is None
        or attempt.startup_container_action == "create"
        or attempt.snapshot_outcome is not None
    ):
        return False
    container_id = str(attempt.lease["container_id"])
    found = manager.read_prepared_workspace_marker(spec, expected_container_id=container_id)
    if found is None:
        return False
    manager.delete_prepared_workspace_marker(spec, found, expected_container_id=container_id)
    if found != prepared_workspace_payload(
        job,
        container_id=container_id,
        base_sha=job.base_sha,
        snapshot_id=attempt.lease.get("environment_snapshot_id"),
    ):
        return False
    manager.reset_unsettled_state(spec, keep_workspace=True)
    attempt.base_sha = job.base_sha
    attempt.reused_workspace = attempt.kept_prepared = True
    if attempt.source is not None:
        attempt.source.discard()
        attempt.source = None
    return True


def leave_from(attempt: _SharedLiveAttempt) -> None:
    """Leave an unadmitted first turn's workspace for the next turn; never fails the turn.

    Only for a pinned commit: a chat that named none takes the newest one each
    time it prepares. Called only while the turn still holds its lease.
    """
    job = attempt.job
    if job.base_sha is None or attempt.base_sha != job.base_sha:
        return
    try:
        container_id = str(attempt.lease["container_id"])
        payload = prepared_workspace_payload(
            job,
            container_id=container_id,
            base_sha=job.base_sha,
            snapshot_id=attempt.lease.get("environment_snapshot_id"),
        )
        if len(payload) <= PREPARED_WORKSPACE_MARKER_MAX_BYTES:
            attempt.manager.write_prepared_workspace_marker(
                attempt.spec, payload, expected_container_id=container_id
            )
    except Exception as exc:
        _log_control_failure("prepared_workspace_keep", job.job_id, exc)

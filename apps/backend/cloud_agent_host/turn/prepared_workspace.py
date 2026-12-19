"""A new chat's prepared workspace, kept for its next turn when none has settled.

A chat's first turn clones its repository into the sandbox, then starts its
CLI. When that turn ends before its prompt reaches the CLI (its agent is not
signed in to its subscription, the owner pressed Stop, the runtime cannot
start), nothing settles, so the chat's next turn is again a first turn. It used
to reset the workspace and clone the same pinned commit again, which on a large
repository was most of that turn's wait, though the tree was already there.

So such a turn leaves a root-only marker in its container
(``ArchiveMarkersMixin.read_prepared_workspace_marker``) naming what it
prepared: the chat, the container, the repository, its pinned commit and
branch, the setup script it ran, and the installation snapshot the container
holds. The chat's next first turn, in that same container, takes the marker
(reads and removes it) and keeps the workspace when every one of those is what
it would prepare itself; otherwise it prepares the workspace as before.
Only where no initial archive is kept: where one is, the tree is that
archive's to recover (``_resolve_initial_archive``), and no marker is left.
And only while the turn holds its lease: a turn that lost it leaves none.

Why the tree can be kept: no turn has reached the CLI. A turn whose prompt was
admitted either settles, after which the chat's turns are follow-ups that never
prepare, or is marked lost with its sandbox; and only a turn that ends before
admission leaves a marker. What is not the workspace is still reset, as before
any first turn (``reset_unsettled_state`` with the workspace kept): the member
homes a CLI started for the earlier turn left.
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_markers import PREPARED_WORKSPACE_MARKER_MAX_BYTES
from cloud_agent_host.control_plane_client import _log_control_failure

if TYPE_CHECKING:
    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.turn.shared_live_attempt import _SharedLiveAttempt

_FORMAT = 1


def prepared_workspace_payload(
    job: ClaimedJob, *, container_id: str, base_sha: str, snapshot_id: str | None
) -> bytes:
    """The marker for ``job``'s workspace at ``base_sha``: everything that decided it."""
    setup = job.setup_script if job.environment is None else None
    return json.dumps(
        {
            "format": _FORMAT,
            "thread_id": job.thread_id,
            "container_id": container_id,
            "repo": job.repo,
            "base_sha": base_sha,
            "base_ref": job.base_ref,
            "setup_sha256": hashlib.sha256(setup.encode("utf-8")).hexdigest() if setup else None,
            "environment_snapshot_id": snapshot_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def keep_prepared_workspace(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    job: ClaimedJob,
    *,
    container_id: str,
    base_sha: str | None,
    snapshot_id: str | None,
) -> bool:
    """Leave the marker for a first turn ending, unadmitted, with its workspace prepared.

    Only for a pinned commit: a chat that named none takes the repository's
    newest one each time it prepares. False when nothing was left.
    """
    if job.base_sha is None or base_sha != job.base_sha:
        return False
    payload = prepared_workspace_payload(
        job, container_id=container_id, base_sha=base_sha, snapshot_id=snapshot_id
    )
    if len(payload) > PREPARED_WORKSPACE_MARKER_MAX_BYTES:
        return False
    manager.write_prepared_workspace_marker(spec, payload, expected_container_id=container_id)
    return True


def take_prepared_workspace(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    job: ClaimedJob,
    *,
    container_id: str,
    snapshot_id: str | None,
) -> bool:
    """Whether a first turn keeps the workspace an earlier one left it; resets all else if so.

    Takes the marker either way, so a turn that goes on to admit its prompt
    leaves none behind. False, with nothing changed, for a container holding
    no marker, or one for another chat, container, commit, setup or snapshot.
    """
    if job.base_sha is None:
        return False
    found = manager.read_prepared_workspace_marker(spec, expected_container_id=container_id)
    if found is None:
        return False
    manager.delete_prepared_workspace_marker(spec, found, expected_container_id=container_id)
    wanted = prepared_workspace_payload(
        job, container_id=container_id, base_sha=job.base_sha, snapshot_id=snapshot_id
    )
    if found != wanted:
        return False
    manager.reset_unsettled_state(spec, keep_workspace=True)
    return True


def take_for(attempt: _SharedLiveAttempt) -> bool:
    """Whether a first turn starts from the tree an unadmitted earlier one left it.

    Never in a container this activation created, which holds no marker an
    earlier turn left (as ``_resolve_initial_archive`` reasons: a sandbox
    manager that already held the group live reports no action at all), and
    only when no installation snapshot is reported for this turn. If so, the turn
    discards the source it was cloning and reports the checkout as reused.
    """
    base_sha = attempt.job.base_sha
    if base_sha is None or attempt.startup_container_action == "create":
        return False
    if attempt.snapshot_outcome is not None or not take_prepared_workspace(
        attempt.manager,
        attempt.spec,
        attempt.job,
        container_id=str(attempt.lease["container_id"]),
        snapshot_id=attempt.lease.get("environment_snapshot_id"),
    ):
        return False
    attempt.base_sha = base_sha
    attempt.reused_workspace = attempt.kept_prepared = True
    if attempt.source is not None:
        attempt.source.discard()
        attempt.source = None
    return True


def leave_from(attempt: _SharedLiveAttempt) -> None:
    """Leave a first turn's prepared workspace for the chat's next turn; never fails the turn.

    Called only while the turn still holds its lease, when it ends before its
    prompt was admitted.
    """
    try:
        keep_prepared_workspace(
            attempt.manager,
            attempt.spec,
            attempt.job,
            container_id=str(attempt.lease["container_id"]),
            base_sha=attempt.base_sha,
            snapshot_id=attempt.lease.get("environment_snapshot_id"),
        )
    except Exception as exc:
        _log_control_failure("prepared_workspace_keep", attempt.job.job_id, exc)


__all__ = [
    "keep_prepared_workspace",
    "leave_from",
    "prepared_workspace_payload",
    "take_for",
    "take_prepared_workspace",
]

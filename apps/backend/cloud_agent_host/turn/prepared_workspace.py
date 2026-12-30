"""Which workspace a chat's first turn prepares, and which it keeps.

A chat can have several first turns: each that ends before its prompt reaches the CLI (no sign-in, a
Stop) is followed by another. In between its owner has the terminals and may change files, so only a
workspace whose preparation did not come to its end is emptied.

A root-only mark in the sandbox says "being prepared". It is written before anything touches the
workspace, and removed as the last step of the preparation; a removal that fails is a failed
preparation. Nothing that a turn does later needs the workspace prepared again. A workspace without
the mark is kept if it holds anything, whatever Git says of it, and is then treated like a
follow-up's. The mark is part of the container's layer, so a checkpoint carries it.

A turn whose runner died loses its chat when its lease ends, so no first turn follows it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.owner_errors import owner_text
from cloud_agent_host.source_preparation import (
    WorkspaceUnreadable,
    WorktreeError,
    git_reads_workspace,
    prepared_commit,
)
from cloud_agent_host.turn.run_failure import out_of_disk_space

if TYPE_CHECKING:
    from cloud_agent_host.turn.shared_live_attempt import _SharedLiveAttempt


def mark_new_sandbox(attempt: _SharedLiveAttempt) -> None:
    """Mark the workspace of a sandbox that the control plane does not know yet.

    Until it does, nobody can open a terminal there, so what the workspace holds is of its image or
    of a turn that never got here. A sandbox restored from a checkpoint can hold the owner's files.
    """
    if (
        not attempt.has_context
        and attempt.restore is None
        and not attempt.reservation.get("container_id")
    ):
        _mark(attempt)
        attempt.sandbox_is_new = True


def _mark(attempt: _SharedLiveAttempt) -> None:
    attempt.manager.markers.mark_workspace_unfinished(
        attempt.spec, expected_container_id=str(attempt.lease["container_id"])
    )


def take_for(attempt: _SharedLiveAttempt) -> bool:
    """Whether a first turn keeps the workspace it finds; if not, the mark is there.

    A mark that cannot be read ends the turn, and nothing is removed.
    """
    if attempt.sandbox_is_new:
        return False
    found = attempt.manager.markers.found_workspace(
        attempt.spec, expected_container_id=str(attempt.lease["container_id"])
    )
    if found == "empty":
        _mark(attempt)
    if found != "finished":
        return False
    if attempt.source is not None:
        attempt.source.discard()
        attempt.source = None
    attempt.manager.files.reset_unsettled_state(attempt.spec, keep_workspace=True)
    try:
        attempt.bring_base()
        # A chat that named no commit goes on from the one its workspace was checked out at.
        attempt.base_sha = attempt.job.base_sha or prepared_commit(
            attempt.retained, attempt.job.repositories
        )
    except (SandboxError, WorktreeError) as exc:
        if _is_unreadable(attempt, exc):
            raise WorkspaceUnreadable from exc
        raise
    attempt.reused_workspace = attempt.kept_prepared = True
    return True


def _is_unreadable(attempt: _SharedLiveAttempt, exc: Exception) -> bool:
    """Whether Git cannot read the kept repository, where the failure does not say what is wrong."""
    # The folder of a project is no repository itself.
    if owner_text(exc) is not None or out_of_disk_space(exc) or attempt.job.repositories:
        return False
    try:
        return not git_reads_workspace(attempt.retained)
    except (SandboxError, WorktreeError):
        return False  # such as a sandbox that has stopped: the first failure stands


def finish(attempt: _SharedLiveAttempt) -> None:
    """Remove the mark of a workspace whose files are all in place."""
    attempt.manager.markers.mark_workspace_finished(
        attempt.spec, expected_container_id=str(attempt.lease["container_id"])
    )

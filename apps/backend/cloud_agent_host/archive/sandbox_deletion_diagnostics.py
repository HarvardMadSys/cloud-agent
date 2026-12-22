"""What a Host logs when it refuses to discard a stopped sandbox.

Several lifecycle barriers share one refusal sentence, and the group's state is gone once the next
listing retries its recovery. So the group's barriers, counts and identity checks are logged, read
under the supervisor lock right after the refusal; a background recovery may change them in between.

Only fixed values are logged: known sentences, booleans, counts, generations, short digests and ids
that have the shape of ids; never exception text, a path, a credential or workspace content.
"""

from __future__ import annotations

import hashlib
import re
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost, SandboxRestoreFailed
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost, StaleStartFence

if TYPE_CHECKING:
    from pathlib import Path

    from cloud_agent_host.archive.sandbox_deletion_backup import ArchiveIdentity
    from cloud_agent_host.supervisor.shared_session_state import _Group
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

logger = get_logger("cloud_agent_host.sandbox_deletion_diagnostics")

#: The sentences a discard can be refused with. ``tests/unit/test_sandbox_discard_diagnostics.py``
#: checks each against the host source.
KNOWN_REASONS = frozenset(
    {
        # The deletion receipts.
        "sandbox discard does not upload an archive",
        "sandbox discard request identity changed",
        "sandbox archive request cannot be discarded",
        "sandbox discard target is no longer absent",
        "sandbox archive receipt is unreadable",
        "sandbox archive receipt changed",
        # The supervisor's archive and deletion fences.
        "sandbox archive generation is stale",
        "another sandbox archive is in progress",
        "sandbox archive requires an idle group",
        "shared sandbox container identity was lost",
        "sandbox lifecycle archive must finish before deletion",
        "shared sandbox lifecycle check is in progress",
        "shared workspace snapshot capture is in progress",
        "shared workspace stop is in progress",
        "shared workspace start is in progress",
        "shared workspace final archive is blocked by native flush failure",
        "shared workspace final archive retry is pending",
        "shared workspace orphan finalization is pending",
        "shared workspace start archive completion is pending",
        "shared sandbox lifecycle changed during observation",
        "shared sandbox container identity changed",
        "sandbox archive identity changed",
        "sandbox archive request is stale",
        "sandbox deletion requires an idle group",
        "shared workspace creation is in progress",
        "archived sandbox identity changed during deletion",
        # Docker's exact-container checks.
        "sandbox archive requires this deployment's ownership label",
        "sandbox archive requires a stopped or dead container",
        "archived sandbox removal failed",
        "archived sandbox still exists after removal",
        "chat sandbox exact container is missing",
        "chat sandbox container identity changed",
    }
)

#: The id is logged as its own field instead.
_NO_MEMBERSHIP = re.compile(r"chat '[^']*' has no shared sandbox membership")


#: Every receipt one deletion request can have written.
RECEIPTS = (
    "prepare",
    "upload",
    "commit",
    "deleted",
    "abort",
    "discard",
    "discarded",
)

_ID = re.compile(r"[A-Za-z0-9_.-]{1,128}")
_HEX = re.compile(r"[0-9a-f]{12,128}")


def refusal_reason(exc: BaseException) -> str:
    """The fixed sentence ``exc`` was raised with, or ``unrecognized``."""
    text = str(exc)
    if text in KNOWN_REASONS:
        return text
    if _NO_MEMBERSHIP.fullmatch(text):
        return "chat has no shared sandbox membership"
    return "unrecognized"


def _status(exc: BaseException) -> int:
    """The status the Sandbox Manager answers ``exc`` with (``supervisor_error``)."""
    if isinstance(exc, SandboxRestoreFailed):
        return 424
    if isinstance(exc, RetainedChatLost):
        return 410
    if isinstance(exc, (SessionBusy, SessionLeaseLost)):
        return 409
    if isinstance(exc, ValueError):
        return 422
    if isinstance(exc, OSError):
        # No route handles it: the app's last-resort handler answers 500.
        return 500
    return 503


def _error(exc: BaseException) -> str:
    for kind in (
        StaleStartFence,
        SessionBusy,
        SessionLeaseLost,
        SandboxRestoreFailed,
        RetainedChatLost,
        SandboxError,
        ValueError,
        OSError,
    ):
        if isinstance(exc, kind):
            return kind.__name__
    return "other"


def _safe_id(value: object) -> str:
    return value if isinstance(value, str) and _ID.fullmatch(value) else "invalid"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def _container(value: object) -> str:
    """A Docker id's short form, as ``docker ps`` prints it."""
    return value[:12] if isinstance(value, str) and _HEX.fullmatch(value) else "invalid"


def _group_state(
    supervisor: SharedChatSessionSupervisor, group: _Group, identity: ArchiveIdentity
) -> dict[str, Any]:
    """The fields of ``group`` a deletion's fences read. The caller holds the lock."""
    try:
        bridge = (
            supervisor.state.manager.network.network_for(group.spec) in group.inspection.networks
        )
    except Exception:
        bridge = None
    request = group.life.archive_request_id
    archive_request = "none" if request is None else "other"
    if request == identity.request_id:
        archive_request = "this"
    members = group.members.values()
    return {
        "group_generation": group.spec.generation,
        "container_matches": group.inspection.container_id == identity.expected_container_id,
        "container_running": group.inspection.running,
        "bridge_attached": bridge,
        "archive_request": archive_request,
        "lifecycle_check": group.life.check is not None,
        # See ``Operation.IDLE_DELETION`` in ``group_lifecycle.ADMISSION``.
        "barriers": [name for name, held in group.life.flags().items() if held],
        "operations": len(group.operation_tokens),
        "terminals": len(group.terminal_tokens),
        "members": len(group.members),
        "leased_members": sum(member.lease_token is not None for member in members),
        "active_turns": sum(member.current_turn is not None for member in members),
    }


def _state(supervisor: SharedChatSessionSupervisor, identity: ArchiveIdentity) -> dict[str, Any]:
    with supervisor.state.lock:
        group = supervisor.state.members.get(identity.thread_id)
        if group is None:
            return {"member_known": False}
        return {"member_known": True, **_group_state(supervisor, group, identity)}


def _render(value: object) -> str:
    """One value for the text format; a sentence is quoted."""
    if isinstance(value, list):
        return ",".join(map(str, value)) or "none"
    if value is None:
        return "unknown"
    if isinstance(value, bool):
        return str(value).lower()
    text = str(value)
    return f'"{text}"' if " " in text else text


def log_discard_refusal(
    supervisor: SharedChatSessionSupervisor,
    identity: ArchiveIdentity,
    *,
    sandbox_id: str,
    directory: Path,
    exc: BaseException,
) -> None:
    """Log one refused discard with the group state its fences read; never raise."""
    fields: dict[str, Any] = {
        "reason": refusal_reason(exc),
        "error": _error(exc),
        "status": _status(exc),
        **({"errno": exc.errno} if isinstance(exc, OSError) and isinstance(exc.errno, int) else {}),
        "thread_id": _safe_id(identity.thread_id),
        "sandbox_id": _safe_id(sandbox_id),
        "request_digest": _digest(identity.request_id),
        "generation": identity.generation,
        "container": _container(identity.expected_container_id),
    }
    try:
        fields["receipts"] = [name for name in RECEIPTS if (directory / f"{name}.json").exists()]
        fields.update(_state(supervisor, identity))
        fields["state"] = "after_refusal"
    except Exception as state_error:
        fields["state"] = "unavailable"
        fields["state_error"] = _error(state_error)
    summary = " ".join(f"{key}={_render(value)}" for key, value in fields.items())
    logger.warning(
        "sandbox discard refused: %s",
        summary,
        extra={"event": "sandbox_discard_refused", **fields},
    )

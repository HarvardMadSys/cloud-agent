"""The deployment-wide runner policy: its lock, and the row as a heartbeat reads it.

Every host heartbeat holds off policy changes (:func:`lock_runner_policy`)
before it writes its host row, and the answer it sends back is made of that
same row: the settings set for every server, the archive policy, and what each
host must hold of every agent update. The row is decoded here, for the
heartbeat and for each reader that asks for one of these on its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeVar

from cloud_agent.sandbox_archive.sandbox_archive_credentials import (
    archive_settings_payload,
    stored_archive_policy,
)
from cloud_agent.storage._sql.rows import load_json
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

_T = TypeVar("_T")

#: The advisory lock that stands for the policy row (:func:`lock_runner_policy`).
POLICY_LOCK = 1884925204069813913

#: The policy columns a heartbeat reads, under the shared policy lock its write takes.
HEARTBEAT_POLICY_COLUMNS = (
    "host_settings, host_settings_import_excluded, runtime_versions, runtime_upgrades, "
    "sandbox_archive_settings, sandbox_archive_revision, sandbox_archive_updated_at"
)

#: What reading a stored value of the wrong shape raises: an array or a string
#: where an object belongs, or an archive policy that does not parse.
_UNDECODABLE = (AttributeError, TypeError, ValueError)


async def lock_runner_policy(conn: Any, *, exclusive: bool = False) -> None:
    """Lock the runner policy until the transaction ends: shared to act on it, exclusive to change it.

    A claim, a heartbeat or a Fork reads the policy and then acts on it, so it
    holds off any change until it commits, and a change waits for those in
    flight. That was a ``FOR SHARE`` lock on the row, but a share lock taken
    while another is held writes a new MultiXact to the row, and a fleet's
    claims and heartbeats overlap all the time: enough MultiXacts to force an
    anti-wraparound vacuum within days. An advisory lock writes nothing.

    Take it in a statement of its own, before reading the row: under READ
    COMMITTED each statement reads as of its own start, so a read in the same
    statement could see the row from before a change it waited for. Not for a
    REPEATABLE READ transaction, whose first statement fixes what it reads; such
    a reader locks the row ``FOR SHARE``, and every writer locks the row as well
    as taking this lock, so it is held off too.
    """
    function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    await conn.execute(f"SELECT {function}($1::bigint)", POLICY_LOCK)


def download_of(record: Mapping[str, Any]) -> dict[str, str]:
    """The part of a stored record a heartbeat answer carries."""
    return {key: str(record.get(key) or "") for key in ("version", "before", "nonce")}


def download_targets(policy: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """What a heartbeat answer tells hosts to hold, from the policy's selection and updates.

    See ``HostPoolRepository.runtime_download_targets`` for the rules.
    """
    selection = {} if policy is None else dict(load_json(policy["runtime_versions"]) or {})
    upgrades = {} if policy is None else dict(load_json(policy["runtime_upgrades"]) or {})
    targets: list[dict[str, str]] = []
    for runtime, record in sorted(upgrades.items()):
        if not isinstance(record, dict):
            continue
        own = {"runtime": runtime, **download_of(record)}
        held = record.get("previous_download")
        if not isinstance(held, dict) or held.get("version") == record.get("version"):
            targets.append(own)
        elif not record.get("activated_at"):
            if held.get("version") == selection.get(runtime):
                targets.append({"runtime": runtime, **download_of(held)})
            targets.append(own)
        else:
            targets.append(own)
            if held.get("version") == record.get("previous_version"):
                targets.append({"runtime": runtime, **download_of(held)})
    return targets


def archive_settings(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """The normalized archive policy and when it was set, from the policy row."""
    if policy is None:
        # The baseline normally creates the singleton. Keep a missing row
        # readable during restore/bootstrap; the first write recreates it.
        return archive_settings_payload(SandboxArchivePolicy(), None)
    return archive_settings_payload(
        stored_archive_policy(policy), policy["sandbox_archive_updated_at"]
    )


def _host_settings(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """The runtime settings set for every server, from the policy row."""
    return {} if policy is None else dict(load_json(policy["host_settings"]) or {})


def _upgrade_waiting(policy: Mapping[str, Any] | None) -> bool:
    """Whether an agent update is still waiting to switch new chats, from the policy row."""
    upgrades = {} if policy is None else load_json(policy["runtime_upgrades"]) or {}
    return any(
        isinstance(target, dict) and not target.get("activated_at") for target in upgrades.values()
    )


def _decoded(
    read: Callable[[Mapping[str, Any] | None], _T], policy: Mapping[str, Any] | None
) -> _T | None:
    """``read(policy)``, or ``None`` when the stored value it reads does not decode."""
    try:
        return read(policy)
    except _UNDECODABLE:
        return None


def heartbeat_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """What a heartbeat answer needs of the policy row.

    The global ``host_settings``, the ``sandbox_archive_settings``, the
    ``runtime_download_targets``, and whether an agent update is still waiting
    to switch new chats (``runtime_upgrade_waiting``).

    Each is ``None`` when the stored value it is read from does not decode.
    The beat is recorded by then, and its residencies and observations still
    have to be handled, so the answer reads that part again once they are,
    through the store's own read, and fails there, as it did before the beat
    read the policy itself.
    """
    return {
        "host_settings": _decoded(_host_settings, policy),
        "sandbox_archive_settings": _decoded(archive_settings, policy),
        "runtime_download_targets": _decoded(download_targets, policy),
        "runtime_upgrade_waiting": _decoded(_upgrade_waiting, policy),
    }

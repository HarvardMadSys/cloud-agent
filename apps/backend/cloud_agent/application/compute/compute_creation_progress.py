"""What a server being created says while its provider boots it or is slow to answer.

A provider's API can miss a read or two in the minutes a creation takes. A missed
read keeps the creation's progress message until reads have failed for
``CREATION_PATIENCE_SECONDS``. A provider that answers, but never shows the server
ready, is waited for no longer than ``BOOT_LIMIT``, and a deployed Host that the
control plane cannot reach no longer than ``HOST_LIMIT``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Final

from cloud_agent.application.compute.compute_clock import moment
from cloud_agent.domain.compute import TRANSIENT_OBSERVATION_ERRORS

CREATION_PATIENCE_SECONDS = 600
#: How long a provider may take to show a server ready. Six times the longest usual boot below,
#: which leaves room for loading a large disk image and running a profile's startup scripts.
BOOT_LIMIT = timedelta(hours=2)
#: An administrator's server still not ready after ``BOOT_LIMIT``; a retry waits as long again.
BOOT_TIMEOUT: Final = "boot_timeout"
#: The result that says since when the provider has shown the server ready without all its nodes.
UNLISTED_SINCE: Final = "unlisted_since"
#: How long a deployed Host may take to be reached. Its own checks have passed by then, and it
#: sends its first heartbeat within a minute of starting.
HOST_LIMIT = timedelta(minutes=30)
#: A deployed Host that the control plane did not reach within ``HOST_LIMIT``.
HOST_NOT_ANSWERING: Final = "host_not_answering"
#: The most that the time between two looks counts toward ``BOOT_LIMIT`` or ``HOST_LIMIT``. A
#: waiting acquisition looks every 30 seconds, and one whose requests fail every ten minutes.
_LOOK_GAP = timedelta(minutes=10)
#: How long each provider usually takes from the request to a booted node.
_USUAL_BOOT = {"cloudlab": "10 to 15 minutes", "chameleon": "10 to 20 minutes"}
_NAMES = {"cloudlab": "CloudLab", "chameleon": "Chameleon"}


def provider_name(provider_id: str | None) -> str:
    """Who creates the server, for messages that name the one not answering."""
    return _NAMES.get(provider_id or "", "The provider")


def booting_message(provider_id: str | None) -> str:
    """The progress message while the provider makes a new server's node ready."""
    usual = _USUAL_BOOT.get(provider_id or "")
    if usual is None:
        return "Waiting for the provider to make the resource ready."
    return f"Waiting for {provider_name(provider_id)} to boot the node. This usually takes {usual}."


def boot_look(operation: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The result of a look that finds the server not ready: how long it was waited for.

    A gap of any length counts as ``_LOOK_GAP`` at most. In a longer one the control plane was
    away or the operation was stopped, and nothing asked the provider for the next step of the
    boot.
    """
    return _look(operation, "boot", now)


def host_look(operation: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The result of a look that does not reach the deployed Host, counted as ``boot_look`` does."""
    return _look(operation, "host", now)


def _look(operation: dict[str, Any], what: str, now: datetime) -> dict[str, Any]:
    result = operation.get("result") or {}
    waited = float(result.get(f"{what}_waited_seconds") or 0)
    last = moment(result.get(f"{what}_looked_at"))
    if last is not None and now > last:
        waited += min(now - last, _LOOK_GAP).total_seconds()
    return {f"{what}_looked_at": now.isoformat(), f"{what}_waited_seconds": waited}


def boot_wait_begins(now: datetime) -> dict[str, Any]:
    """The result that starts the wait for a server again."""
    return {"boot_looked_at": now.isoformat(), "boot_waited_seconds": 0}


def host_wait_begins(now: datetime) -> dict[str, Any]:
    """The result that starts the wait for a Host again."""
    return {"host_looked_at": now.isoformat(), "host_waited_seconds": 0}


def boot_overdue(operation: dict[str, Any]) -> bool:
    """Whether the server was waited for as long as ``BOOT_LIMIT``."""
    waited = (operation.get("result") or {}).get("boot_waited_seconds") or 0
    return float(waited) >= BOOT_LIMIT.total_seconds()


def host_overdue(operation: dict[str, Any]) -> bool:
    """Whether the deployed Host was waited for as long as ``HOST_LIMIT``."""
    waited = (operation.get("result") or {}).get("host_waited_seconds") or 0
    return float(waited) >= HOST_LIMIT.total_seconds()


def boot_retried(operation: dict[str, Any]) -> bool:
    """Whether an administrator retried since the last look, which drops the wait so far."""
    return "boot_looked_at" not in (operation.get("result") or {})


def progress_result(operation: dict[str, Any], result: dict[str, Any] | None) -> dict[str, Any]:
    """An acquisition that made progress drops an earlier refusal's reasons and clock.

    Operation results are merged, so both would outlast the next good answer.
    """
    merged = dict(result or {})
    if operation.get("kind") == "acquire":
        merged.setdefault("blocked_reasons", [])
        merged.setdefault("transient_since", None)
    return merged


def missed_read(
    operation: dict[str, Any], code: str, provider_id: str | None, now: datetime | None = None
) -> tuple[str, dict[str, Any]] | None:
    """The message and result for a creation's missed read, or None for other refusals.

    Only a read of a resource the provider already made: a create it refused stays
    a refusal.
    """
    earlier = operation.get("result") or {}
    if (
        operation.get("kind") != "acquire"
        or code not in TRANSIENT_OBSERVATION_ERRORS
        or not earlier.get("resource_ref")
    ):
        return None
    now = now or datetime.now(UTC)
    previous = earlier.get("transient_since")
    since = now
    if isinstance(previous, str):
        try:
            since = min(datetime.fromisoformat(previous), now)
        except ValueError:
            since = now
    result: dict[str, Any] = {"transient_since": since.isoformat()}
    if (now - since).total_seconds() < CREATION_PATIENCE_SECONDS:
        result["blocked_reasons"] = list(earlier.get("blocked_reasons") or [])
        return operation.get("message") or booting_message(provider_id), result
    minutes = int((now - since).total_seconds() // 60)
    message = (
        f"{provider_name(provider_id)} has not answered for {minutes} minutes. Cloud Agent "
        "keeps retrying, and the server is set up once it answers."
    )
    result["blocked_reasons"] = [{"code": code, "message": message}]
    return message, result

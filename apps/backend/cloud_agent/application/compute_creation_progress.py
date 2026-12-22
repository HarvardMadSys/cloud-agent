"""What a server being created says while its provider boots it or is slow to answer.

A provider's API can miss a read or two in the minutes a creation takes. A missed
read keeps the creation's progress message until reads have failed for
``CREATION_PATIENCE_SECONDS``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from cloud_agent.domain.compute import TRANSIENT_OBSERVATION_ERRORS

CREATION_PATIENCE_SECONDS = 600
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

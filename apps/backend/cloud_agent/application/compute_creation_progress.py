"""What a server being created says while its provider boots it or is slow to answer.

Creating a cloud server takes minutes, and a provider's API can miss a read
or two meanwhile (CloudLab's portal sometimes takes over a minute). A missed
read says nothing new about the server, so it keeps the creation's progress
message until reads have failed for ``CREATION_PATIENCE_SECONDS``; only then
does the operation say the provider is not answering.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from cloud_agent.domain.compute import TRANSIENT_OBSERVATION_ERRORS

#: How long reads of a server being created may fail before the failure is shown.
CREATION_PATIENCE_SECONDS = 600
#: How long each provider usually takes from the request to a booted node,
#: as seen on its servers: CloudLab boots an experiment's node, Chameleon
#: starts the lease and then deploys the bare-metal instance.
_USUAL_BOOT = {"cloudlab": "10 to 15 minutes", "chameleon": "10 to 20 minutes"}
#: The providers' names as their registrations label them.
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

    Operation results are merged, so without this a refusal's reasons, and
    the start of a run of missed reads, would outlast the next good answer.
    A result that states its own reasons keeps them, and only a missed read
    states its own clock.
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

    Within the patience the operation keeps its message and reasons, and
    records when the run of missed reads began; after it, it says who is not
    answering. Only a read of a resource the provider already made is held: a
    create it refused stays a refusal, whose code a node move judges by.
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
        # What the operation said before the missed read stands, reasons included.
        result["blocked_reasons"] = list(earlier.get("blocked_reasons") or [])
        return operation.get("message") or booting_message(provider_id), result
    minutes = int((now - since).total_seconds() // 60)
    message = (
        f"{provider_name(provider_id)} has not answered for {minutes} minutes. Cloud Agent "
        "keeps retrying, and the server is set up once it answers."
    )
    result["blocked_reasons"] = [{"code": code, "message": message}]
    return message, result

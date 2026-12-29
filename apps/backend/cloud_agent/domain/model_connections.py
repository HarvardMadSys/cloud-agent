"""Owner model connections: what a connection may hold and when a turn may use one.

Pure rules, no I/O. A model runs only on the APIs its own verification at the connection's current
``config_revision`` showed working, never on a manual declaration. A turn runs at Auto unless it
names a reasoning level the provider's listing declared and the runtime's CLI can send
(``domain.model_efforts``); any other level is refused, never rounded.
"""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import urlsplit

from cloud_agent.domain.errors import Refused
from cloud_agent.domain.model_efforts import (
    EFFORT_SUPPORTED,
    EFFORT_UNKNOWN,
    EffortOffer,
    effort_offer,
)
from cloud_agent_shared.model_connections import (
    CONNECTION_ID,
    MAX_BASE_URL_CHARS,
    MAX_MODELS,
    MODEL_ID,
    PROTOCOLS,
    ProtocolPlan,
    runtime_plans,
    runtime_protocol,
)

MAX_NAME_CHARS = 64
#: Where a model's check entry keeps the context size its provider lists.
CONTEXT_LENGTH = "context_length"

UnusableReason = Literal[
    "not_found",
    "disabled",
    "deleted",
    "model_not_listed",
    "runtime_unsupported",
    "model_unverified",
    "protocol_unsupported",
    "effort_unsupported",
    "effort_unknown",
    "effort_level_unsupported",
    "changed",
    "feature_disabled",
    "no_connection",
    "provided_unavailable",
    "provided_model_unavailable",
    "subscription_unavailable",
    "subscription_model_unavailable",
    "subscription_agent_mismatch",
    "subscription_effort_auto",
]

#: What the owner is told when a turn cannot run on its connection; none falls back to anything.
UNUSABLE_MESSAGES: dict[str, str] = {
    "not_found": "That model connection does not exist.",
    "disabled": "This task's model connection is disabled. Enable it, or choose another model.",
    "deleted": "This task's model connection was deleted. Choose another model.",
    "model_not_listed": "That model is not listed on its connection. Add it, or choose another.",
    "runtime_unsupported": "This agent cannot run on a model connection.",
    "model_unverified": (
        "This model has not been verified on its connection yet, or the connection's key or "
        "Base URL changed since. Verify it in Settings, or choose another model."
    ),
    "protocol_unsupported": (
        "This model's verification found no way for this agent to use it. Verify it again, "
        "or choose another agent or model."
    ),
    "effort_unsupported": (
        "This model's provider declares no reasoning level this agent can send. "
        "Leave reasoning on Auto."
    ),
    "effort_unknown": (
        "This model's provider has not declared which reasoning levels it accepts, so only "
        "Auto can run. Leave reasoning on Auto. On a connection of your own, refresh its "
        "reasoning levels in Settings; a model this deployment provides is refreshed by the "
        "deployment administrator."
    ),
    "effort_level_unsupported": (
        "That reasoning level is not one this model's provider declares for this agent. "
        "Choose an offered level, or Auto."
    ),
    "feature_disabled": (
        "This deployment has not turned on model connections. Contact the deployment administrator."
    ),
    "changed": (
        "This task's model connection changed while the turn was starting. "
        "The turn did not run on the old key."
    ),
    "no_connection": (
        "This task has no model connection, so it cannot run. Start a new task on a model "
        "from one of your own model connections."
    ),
    # A provided model is its administrator's to fix.
    "provided_unavailable": (
        "This deployment no longer provides the model source this task ran on. "
        "Choose another model."
    ),
    "provided_model_unavailable": (
        "This deployment no longer provides that model for this agent. Choose another model."
    ),
    "subscription_unavailable": (
        "This deployment does not let this agent run on your own subscription. "
        "Choose another model."
    ),
    "subscription_model_unavailable": (
        "This deployment does not offer that model on your own subscription. Choose another model."
    ),
    "subscription_agent_mismatch": (
        "A subscription runs only its own agent. Choose a model this agent offers."
    ),
    "subscription_effort_auto": (
        "On your own subscription the agent chooses its reasoning level. Leave reasoning on Auto."
    ),
}

#: ``require_usable``'s reasons that a provided connection reports to the owner as one.
PROVIDED_MODEL_REASONS: frozenset[str] = frozenset(
    {"model_not_listed", "model_unverified", "protocol_unsupported"}
)


class ModelConnectionInvalid(ValueError):
    """What the owner typed is not a connection this platform can hold."""


class ModelConnectionConflict(Refused):
    """The owner already has a live connection with that name."""

    def __init__(self, name: str) -> None:
        super().__init__(
            "conflict",
            "model_connection_name_taken",
            f"You already have a connection named {name}.",
        )


class ModelConnectionModelTaken(Exception):
    """Another of the owner's live connections lists a model that a save would add."""

    def __init__(self, model: str, name: str) -> None:
        """Name the model, and the connection that lists it."""
        super().__init__(model)
        self.model = model
        self.name = name


class ModelConnectionAccessEnded(Refused):
    """The local owner no longer has Agent access when a verified save commits."""

    def __init__(self) -> None:
        super().__init__(
            "forbidden",
            "model_connection_access_ended",
            "Agent access ended while the connection was being saved. Nothing was saved.",
        )


class ModelConnectionUnusable(Exception):
    """A turn cannot run on the connection it names, for a reason its owner can act on."""

    def __init__(self, reason: UnusableReason, *, offered: list[str] | None = None) -> None:
        """``offered`` is, for an effort refusal, the levels that would run."""
        message = UNUSABLE_MESSAGES[reason]
        if offered:
            message = f"{message} Offered: Auto, {', '.join(offered)}."
        super().__init__(message)
        self.reason: UnusableReason = reason
        self.offered: list[str] = list(offered or [])


def clean_name(value: str) -> str:
    """A display name: trimmed, one line, bounded."""
    name = " ".join(value.split())
    if not 1 <= len(name) <= MAX_NAME_CHARS:
        raise ModelConnectionInvalid(f"A name is 1 to {MAX_NAME_CHARS} characters.")
    return name


def clean_base_url(value: str) -> str:
    """The Base URL as the sandbox CLI and the check will both use it.

    HTTPS on port 443 only: a sandbox reaches nothing else, and the key must not travel in the
    clear. No credentials, query or fragment, since a CLI appends its own path to it.
    """
    raw = value.strip()
    if not raw or len(raw) > MAX_BASE_URL_CHARS:
        raise ModelConnectionInvalid("Enter the provider's Base URL.")
    if any(ord(ch) <= 32 or ord(ch) > 126 for ch in raw):
        raise ModelConnectionInvalid("A Base URL cannot contain spaces or non-ASCII characters.")
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise ModelConnectionInvalid("That Base URL cannot be parsed.") from exc
    if parts.scheme.lower() != "https":
        raise ModelConnectionInvalid("A Base URL must use https://.")
    if not parts.hostname:
        raise ModelConnectionInvalid("A Base URL needs a host.")
    if parts.username or parts.password:
        raise ModelConnectionInvalid("Put the key in the API key field, not in the URL.")
    if port not in (None, 443):
        raise ModelConnectionInvalid("A sandbox reaches HTTPS on port 443 only.")
    if parts.query or parts.fragment or raw.endswith(("?", "#")):
        raise ModelConnectionInvalid("A Base URL cannot carry a query or fragment.")
    host = parts.hostname.lower()
    if ":" in host:
        raise ModelConnectionInvalid("A sandbox reaches IPv4 only; use a host name.")
    path = parts.path.rstrip("/")
    return f"https://{host}{path}"


def clean_models(values: list[str]) -> list[str]:
    """The model ids an owner typed: trimmed, de-duplicated in order, bounded."""
    models: list[str] = []
    for raw in values:
        model = raw.strip()
        if not model:
            continue
        if not MODEL_ID.fullmatch(model):
            raise ModelConnectionInvalid(f"{model[:80]!r} is not a model id.")
        if model not in models:
            models.append(model)
    if not 1 <= len(models) <= MAX_MODELS:
        raise ModelConnectionInvalid(f"List 1 to {MAX_MODELS} model ids.")
    return models


def taken_model(
    models: list[str], others: list[dict[str, Any]], *, other_than: str = ""
) -> tuple[str, str] | None:
    """The first of ``models`` another connection already lists, with that connection's name.

    A model id is listed once among an owner's connections, and once among the provided ones, so a
    picker never shows one name twice. ``other_than`` is the connection being edited.
    """
    for model in models:
        for row in others:
            if row["id"] != other_than and model in (row.get("models") or []):
                return model, str(row["name"])
    return None


def is_connection_id(value: object) -> bool:
    """Whether ``value`` has the shape of a connection id."""
    return isinstance(value, str) and CONNECTION_ID.fullmatch(value) is not None


#: A verification outcome for one native API.
SUPPORTED = "supported"
UNSUPPORTED = "unsupported"
FAILED = "failed"


def current_check(connection: dict[str, Any], model: str) -> dict[str, Any] | None:
    """``model``'s verification, if it tested the connection as it is now; else ``None``."""
    checks = connection.get("model_checks")
    entry = checks.get(model) if isinstance(checks, dict) else None
    if not isinstance(entry, dict):
        return None
    if entry.get("revision") != connection.get("config_revision"):
        return None
    return entry


def stored_context_length(connection: dict[str, Any], model: str) -> int | None:
    """The context size in tokens the provider's listing gave ``model``, if any."""
    size = (current_check(connection, model) or {}).get(CONTEXT_LENGTH)
    return size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else None


def supported_protocols(result: dict[str, Any] | None) -> list[str]:
    """The native APIs one verification found working, in the platform's order."""
    results = result.get("protocols") if isinstance(result, dict) else None
    if not isinstance(results, dict):
        return []
    return [
        protocol
        for protocol in PROTOCOLS
        if isinstance(results.get(protocol), dict) and results[protocol].get("status") == SUPPORTED
    ]


def verified_protocols(connection: dict[str, Any], model: str) -> list[str]:
    """The native APIs ``model`` runs on: those its verification at this revision found."""
    return supported_protocols(current_check(connection, model))


def model_paths(connection: dict[str, Any], model: str) -> dict[str, ProtocolPlan]:
    """Every runtime ``model`` can run on through ``connection``, with its plan."""
    if model not in (connection.get("models") or []):
        return {}
    return runtime_plans(verified_protocols(connection, model))


def require_usable(
    connection: dict[str, Any] | None,
    *,
    runtime: str,
    model: str,
    reasoning_effort: str | None = None,
) -> ProtocolPlan:
    """The plan ``runtime`` will use on ``connection`` for ``model``, or refuse.

    The one predicate admission, follow-ups, waiting messages, goal rounds, claims, residencies and
    Fork all ask. Callers read ``connection`` scoped to the turn's owner, so another owner's is
    ``not_found`` exactly as a missing one is.
    """
    if connection is None:
        raise ModelConnectionUnusable("not_found")
    if connection.get("deleted_at") is not None:
        raise ModelConnectionUnusable("deleted")
    if not connection.get("enabled"):
        raise ModelConnectionUnusable("disabled")
    if runtime_protocol(runtime) is None:
        raise ModelConnectionUnusable("runtime_unsupported")
    if model not in (connection.get("models") or []):
        raise ModelConnectionUnusable("model_not_listed")
    if current_check(connection, model) is None:
        raise ModelConnectionUnusable("model_unverified")
    plan = model_paths(connection, model).get(runtime)
    if plan is None:
        raise ModelConnectionUnusable("protocol_unsupported")
    if reasoning_effort is not None:
        _require_offered(model_effort_offer(connection, model, runtime), reasoning_effort)
    return plan


def model_effort_offer(connection: dict[str, Any], model: str, runtime: str) -> EffortOffer | None:
    """The levels ``runtime`` may run ``model`` at; ``None`` when it cannot run it."""
    plan = model_paths(connection, model).get(runtime)
    if plan is None:
        return None
    return effort_offer(current_check(connection, model), runtime=runtime, plan=plan)


def _require_offered(offer: EffortOffer | None, level: str) -> None:
    if offer is None or offer.status == EFFORT_UNKNOWN:
        raise ModelConnectionUnusable("effort_unknown")
    if offer.status != EFFORT_SUPPORTED:
        raise ModelConnectionUnusable("effort_unsupported")
    if level not in offer.levels:
        raise ModelConnectionUnusable("effort_level_unsupported", offered=offer.levels)

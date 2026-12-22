"""Detect a stranded queue during ordinary operation as well as deployment.

Alerts go to the operator's webhook, which is a URL an administrator types
and the control plane then POSTs to. It is held to the policy every other
address a person chooses is held to (``cloud_agent.mcp.net_policy``): each
address its host resolves to must be public, never loopback, a private or
link-local network, the metadata service or a block the deployment protects.
That is checked when the URL is saved and again before every delivery, whose
connection is pinned to the addresses just checked and follows no redirect.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import httpx

from cloud_agent.application.running_turn_exceptions import running_turn_exceptions_may_exist
from cloud_agent.mcp.net_policy import protected_policy
from cloud_agent.mcp.transports import TransportError, guard_target, pinned_transport
from cloud_agent.sandbox_manager.sandbox_manager_routing import ENV_SANDBOX_MANAGER_TOKEN
from cloud_agent.settings import integer_setting, number_setting, setting_env
from cloud_agent.tokens import ENV_SIGNING_SECRET, signing_key_configured

if TYPE_CHECKING:
    from cloud_agent.mcp.net_policy import NormalizedEndpoint
    from cloud_agent.ports import HostPoolRepository

logger = logging.getLogger(__name__)
ENV_ALERT_WEBHOOK = "AGENT_ALERT_WEBHOOK_URL"
#: How long resolving the webhook's host may take, and then its answer.
WEBHOOK_TIMEOUT_S = 5


class WebhookRefused(ValueError):
    """The webhook would reach an address the platform does not POST to."""


async def guard_webhook(url: str) -> NormalizedEndpoint:
    """The webhook as it will be dialled, once every address of its host passed the policy.

    The addresses are pinned for the request that follows in this task, so a
    second lookup cannot answer with another. Plain HTTP stays allowed, as the
    setting allows it; only the address is held to the policy.
    """
    try:
        async with asyncio.timeout(WEBHOOK_TIMEOUT_S):
            return await guard_target(url, protected_policy(allow_plain_http=True))
    except TransportError as exc:
        raise WebhookRefused(str(exc)) from None
    except TimeoutError:
        raise WebhookRefused("the webhook's host was not resolved in time") from None


#: The deployment cannot hand any turn to a host: its sandbox manager
#: credential or its host and worker signing key is empty. Every claim is
#: refused (503) until it is saved.
EXECUTION_UNCONFIGURED = "execution_unconfigured"


def _unconfigured_fix(configuration: dict[str, int]) -> str:
    """What an operator is told to do about it, in the log line."""
    steps = [
        f"the {name} is empty; save it in Admin > Settings ({label})"
        for count, name, label in (
            (
                "sandbox_manager_credential_missing",
                "sandbox manager credential",
                "Sandbox manager credential",
            ),
            (
                "control_signing_key_missing",
                "host and worker signing key",
                "Host and worker signing key",
            ),
        )
        if configuration.get(count)
    ]
    return f"no agent turn can start: {'; '.join(steps)}"


def execution_configuration() -> dict[str, int]:
    """Counts that say whether this control plane can hand turns to hosts at all.

    Empty when it can. The claim endpoint and every call to a host's sandbox
    manager read the credential through the saved settings, so an empty saved
    value stops execution even when ``AGENT_SANDBOX_MANAGER_TOKEN`` is in the
    environment. That is how a staging deployment ran no turn for 57 hours
    with nothing but ``queue_not_starting`` to show for it (#1532), so the
    environment's value is reported too: it is the one to save.

    The key that signs host and worker credentials is reported the same way.
    Without it no host or running turn can be authenticated, and each request
    is only refused, so this is where an operator learns why.
    """
    missing: dict[str, int] = {}
    if not (setting_env(ENV_SANDBOX_MANAGER_TOKEN) or "").strip():
        missing["sandbox_manager_credential_missing"] = 1
        missing["sandbox_manager_credential_in_environment"] = int(
            bool((os.environ.get(ENV_SANDBOX_MANAGER_TOKEN) or "").strip())
        )
    if not signing_key_configured():
        missing["control_signing_key_missing"] = 1
        missing["control_signing_key_in_environment"] = int(
            bool(os.environ.get(ENV_SIGNING_SECRET))
        )
    return missing


def queue_alarm(snapshot: dict[str, int]) -> str:
    """Separate missing execution capacity from normal occupied slots."""
    if snapshot.get("sandbox_manager_credential_missing") or snapshot.get(
        "control_signing_key_missing"
    ):
        # Before the queue's own alarms: no host could take a turn anyway.
        return EXECUTION_UNCONFIGURED
    if snapshot["unavailable"]:
        return "queued_without_host"
    if snapshot["queued"] and not snapshot["running"]:
        return "queue_not_starting"
    return ""


#: How long one look at the queue answers every reader in this process. The
#: look takes the runner policy's lock, as the monitor's does, so readers who
#: open a waiting turn at the same time share it rather than each taking it.
QUEUE_STATUS_TTL_S = 15.0

#: The alarms a waiting turn's owner is told about. They name what the
#: deployment lacks, never its counts, hosts or settings' values.
OWNER_VISIBLE_ALARMS = frozenset(
    {EXECUTION_UNCONFIGURED, "queued_without_host", "queue_not_starting"}
)


@dataclass(frozen=True)
class QueueStatus:
    """One look at whether queued turns can start, and why not."""

    #: ``queue_alarm``'s answer, or ``queue_health_unavailable``; ``""`` when
    #: nothing is stalled.
    alarm: str
    #: The counts it was decided from; empty when they could not be read.
    queue: dict[str, int]
    checked_at: datetime


class QueueStatusReader:
    """The queue's status as the monitor decides it, read at most once per TTL.

    Unlike the monitor, one look decides: a reader asks because a turn is
    waiting now, and the next look is ``QUEUE_STATUS_TTL_S`` away. A failed
    read is ``queue_health_unavailable``, which no owner is shown.
    """

    def __init__(self, *, ttl_seconds: float = QUEUE_STATUS_TTL_S) -> None:
        self._ttl = ttl_seconds
        self._lock = asyncio.Lock()
        self._status: QueueStatus | None = None
        self._read_at = 0.0

    async def status(self, store: HostPoolRepository | None) -> QueueStatus:
        """The last look if it is younger than the TTL, otherwise a new one."""
        async with self._lock:
            if self._status is None or time.monotonic() - self._read_at >= self._ttl:
                self._status = await _look(store)
                self._read_at = time.monotonic()
            return self._status


async def _look(store: HostPoolRepository | None) -> QueueStatus:
    configuration = execution_configuration()
    snapshot: dict[str, int] = {}
    alarm = ""
    try:
        if store is not None:
            async with asyncio.timeout(15):
                snapshot = await store.queue_health(
                    expected_deployment_sha=os.environ.get("AGENT_DEPLOYMENT_SHA", ""),
                    queue_alert_after_s=number_setting("queue_alert_after_s"),
                    max_running_turns_per_user=integer_setting("turns.max_running_per_user"),
                    running_turn_exceptions=running_turn_exceptions_may_exist(),
                )
        snapshot = {**snapshot, **configuration}
        alarm = queue_alarm({"queued": 0, "unavailable": 0, "running": 0, **snapshot})
    except Exception:
        logger.warning("queue_status_read_failed", exc_info=True)
        # The configuration needs no database: an empty secret still stops every turn.
        snapshot = dict(configuration)
        alarm = EXECUTION_UNCONFIGURED if configuration else "queue_health_unavailable"
    return QueueStatus(alarm=alarm, queue=snapshot, checked_at=datetime.now(UTC))


async def deliver_alert(event: str, snapshot: dict[str, int]) -> None:
    """Deliver counts only to the operator-configured webhook, if present."""
    await _post(
        {
            "text": f"Cloud Agent: {event}",
            "event": event,
            "deployment_sha": os.environ.get("AGENT_DEPLOYMENT_SHA", ""),
            "queue": snapshot,
        }
    )


async def deliver_event(event: str, details: dict[str, str]) -> None:
    """Deliver one named event with identifiers and reason codes, never remote output."""
    summary = ", ".join(f"{key}={value}" for key, value in details.items())
    await _post(
        {
            "text": f"Cloud Agent: {event}" + (f" ({summary})" if summary else ""),
            "event": event,
            "deployment_sha": os.environ.get("AGENT_DEPLOYMENT_SHA", ""),
            "details": details,
        }
    )


async def _post(payload: dict[str, object]) -> None:
    url = (setting_env(ENV_ALERT_WEBHOOK) or "").strip()
    if not url:
        return
    endpoint = await guard_webhook(url)
    async with httpx.AsyncClient(
        timeout=WEBHOOK_TIMEOUT_S, follow_redirects=False, transport=pinned_transport()
    ) as client:
        response = await client.post(endpoint.url, json=payload)
        response.raise_for_status()


async def monitor_queue(
    store: HostPoolRepository, *, interval_seconds: float | None = None
) -> None:
    """Report persistent failures, recovery and a bounded reminder.

    Two consecutive observations suppress one transient database failure.
    Delivery failure retries on the next pass and cannot stop the monitor or
    any request/reaper. A destination is configuration, not a feature gate:
    structured failure/recovery events are always emitted.
    """
    previous = ""
    observed = ""
    last_sent = 0.0
    _report_unconfigured_execution()
    while True:
        await asyncio.sleep(
            interval_seconds
            if interval_seconds is not None
            else number_setting("queue_monitor_interval_s")
        )
        snapshot: dict[str, int] = {}
        try:
            async with asyncio.timeout(15):
                snapshot = await store.queue_health(
                    expected_deployment_sha=os.environ.get("AGENT_DEPLOYMENT_SHA", ""),
                    queue_alert_after_s=number_setting("queue_alert_after_s"),
                    max_running_turns_per_user=integer_setting("turns.max_running_per_user"),
                    running_turn_exceptions=running_turn_exceptions_may_exist(),
                )
            snapshot = {**snapshot, **execution_configuration()}
            event = queue_alarm(snapshot)
        except Exception:
            event = "queue_health_unavailable"
        if event != observed:
            observed = event
            continue
        if event == previous and (
            not event or time.monotonic() - last_sent < number_setting("queue_alert_cooldown_s")
        ):
            continue
        notification = event or "queue_recovered"
        logger.log(
            logging.ERROR if event else logging.INFO,
            f"{notification}: {_unconfigured_fix(snapshot)}"
            if event == EXECUTION_UNCONFIGURED
            else notification,
            extra={"event": notification, "queue": snapshot},
        )
        try:
            await deliver_alert(notification, snapshot)
        except Exception as exc:
            # Webhook URLs often contain credentials; never log the exception
            # message or traceback from the HTTP client.
            logger.warning("operational alert delivery failed (%s)", type(exc).__name__)
            continue
        previous = event
        last_sent = time.monotonic()


def _report_unconfigured_execution() -> None:
    """Say at once, when the monitor starts, that no turn can start.

    The alert itself waits for two passes of the monitor, as every alert does;
    an operator watching a deployment start should not have to.
    """
    configuration = execution_configuration()
    if configuration:
        logger.error(
            f"{EXECUTION_UNCONFIGURED}: {_unconfigured_fix(configuration)}",
            extra={"event": EXECUTION_UNCONFIGURED, **configuration},
        )

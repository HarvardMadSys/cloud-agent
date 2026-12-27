"""Detect a stranded queue during ordinary operation, and alert the operator's webhook.

The webhook is an address a person chose, so each address its host resolves to must be

public. That is checked when the URL is saved and before every delivery, whose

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
from cloud_agent.domain.loop_passes import pass_recorder
from cloud_agent.mcp.net_policy import protected_policy
from cloud_agent.mcp.tls import shared_tls_context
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

    The addresses are pinned for the request that follows in this task.
    """
    try:
        async with asyncio.timeout(WEBHOOK_TIMEOUT_S):
            return await guard_target(url, protected_policy(allow_plain_http=True))
    except TransportError as exc:
        raise WebhookRefused(str(exc)) from None
    except TimeoutError:
        raise WebhookRefused("the webhook's host was not resolved in time") from None


#: The deployment cannot hand any turn to a host: its sandbox manager credential or its host and
#: worker signing key is empty, and every claim is refused.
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
    """What keeps this control plane from handing turns to hosts at all; empty when nothing does.

    Only the saved settings count, so an empty saved value stops execution even when the

    environment has one (#1532). The environment's is reported too: it is the one to save.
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
        return EXECUTION_UNCONFIGURED
    if snapshot["unavailable"]:
        return "queued_without_host"
    storage_low = snapshot.get("storage_low", 0)
    if snapshot["queued"] > storage_low and not snapshot["running"]:
        return "queue_not_starting"
    if storage_low:
        return "queued_without_storage"
    if snapshot.get("restore_failing"):
        return "sandbox_restore_failing"
    return ""


#: What an alarm's end is reported as when it says nothing of the queue. This one ends too when the
#: waiting messages are cancelled, with the sandbox still in its checkpoint.
_RECOVERY_EVENTS = {"sandbox_restore_failing": "sandbox_restore_not_waited_for"}

#: How long one look at the queue answers every reader: it takes the runner policy's lock.
QUEUE_STATUS_TTL_S = 15.0

#: The alarms a waiting turn's owner is told about.
OWNER_VISIBLE_ALARMS = frozenset(
    {EXECUTION_UNCONFIGURED, "queued_without_host", "queue_not_starting"}
)


@dataclass(frozen=True)
class QueueStatus:
    """One look at whether queued turns can start, and why not."""

    #: ``queue_alarm``'s answer or ``queue_health_unavailable``; ``""`` when nothing is stalled.
    alarm: str
    #: Empty when it could not be read.
    queue: dict[str, int]
    checked_at: datetime


class QueueStatusReader:
    """The queue's status as the monitor decides it, read at most once per TTL.

    One look decides: a reader asks because a turn is waiting now.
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


async def _queue_health(store: HostPoolRepository) -> dict[str, int]:
    async with asyncio.timeout(15):
        return await store.queue_health(
            expected_deployment_sha=os.environ.get("AGENT_DEPLOYMENT_SHA", ""),
            queue_alert_after_s=number_setting("queue_alert_after_s"),
            max_running_turns_per_user=integer_setting("turns.max_running_per_user"),
            running_turn_exceptions=running_turn_exceptions_may_exist(),
        )


async def _look(store: HostPoolRepository | None) -> QueueStatus:
    configuration = execution_configuration()
    try:
        counts = await _queue_health(store) if store is not None else {}
        snapshot = {**counts, **configuration}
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
        timeout=WEBHOOK_TIMEOUT_S,
        follow_redirects=False,
        transport=pinned_transport(verify=shared_tls_context()),
    ) as client:
        response = await client.post(endpoint.url, json=payload)
        response.raise_for_status()


async def monitor_queue(
    store: HostPoolRepository, *, interval_seconds: float | None = None
) -> None:
    """Report persistent failures, recovery and a bounded reminder.

    Two consecutive observations suppress one transient database failure. A failed delivery

    retries on the next pass and cannot stop the monitor; the events are always logged.
    """
    previous = ""
    observed = ""
    last_sent = 0.0
    succeeded = pass_recorder()
    _report_unconfigured_execution()
    while True:
        await asyncio.sleep(
            interval_seconds
            if interval_seconds is not None
            else number_setting("queue_monitor_interval_s")
        )
        snapshot: dict[str, int] = {}
        try:
            snapshot = {**await _queue_health(store), **execution_configuration()}
            event = queue_alarm(snapshot)
            succeeded()
        except Exception:
            event = "queue_health_unavailable"
        if event != observed:
            observed = event
            continue
        if event == previous and (
            not event or time.monotonic() - last_sent < number_setting("queue_alert_cooldown_s")
        ):
            continue
        notification = event or _RECOVERY_EVENTS.get(previous, "queue_recovered")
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
            # Webhook URLs often contain credentials: never log the client's message or traceback.
            logger.warning("operational alert delivery failed (%s)", type(exc).__name__)
            continue
        previous = event
        last_sent = time.monotonic()


def _report_unconfigured_execution() -> None:
    """Say at once, when the monitor starts, that no turn can start; the alert waits two passes."""
    configuration = execution_configuration()
    if configuration:
        logger.error(
            f"{EXECUTION_UNCONFIGURED}: {_unconfigured_fix(configuration)}",
            extra={"event": EXECUTION_UNCONFIGURED, **configuration},
        )

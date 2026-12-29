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
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx

from cloud_agent.application.running_turn_exceptions import running_turn_exceptions_may_exist
from cloud_agent.domain.loop_passes import pass_recorder
from cloud_agent.mcp.transports import (
    TransportError,
    guard_target,
)
from cloud_agent.outbound.addresses import protected_policy
from cloud_agent.outbound.network_failure import network_failure
from cloud_agent.outbound.pinned_dial import pinned_transport
from cloud_agent.outbound.tls import shared_tls_context
from cloud_agent.sandbox_manager.sandbox_manager_routing import refuses_our_credential
from cloud_agent.settings import integer_setting, number_setting, setting_env
from cloud_agent.tokens import ENV_SIGNING_SECRET, signing_key_configured

if TYPE_CHECKING:
    from cloud_agent.outbound.addresses import NormalizedEndpoint
    from cloud_agent.ports import HostPoolRepository

logger = logging.getLogger(__name__)
ENV_ALERT_WEBHOOK = "AGENT_ALERT_WEBHOOK_URL"
#: How long each step of a delivery may take, such as resolving the webhook's host.
WEBHOOK_TIMEOUT_S = 5
#: How long a whole delivery may take. The limit of a step starts again with every byte of an
#: answer, so without this one a slow receiver would hold up its caller for ever. It leaves every
#: step its time: the address, the connection, TLS, the request's head and body, and the answer.
WEBHOOK_DELIVERY_TIMEOUT_S = 6 * WEBHOOK_TIMEOUT_S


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


#: The deployment cannot hand any turn to a host: its host and worker signing key is empty, and
#: every claim is refused.
EXECUTION_UNCONFIGURED = "execution_unconfigured"


#: What an operator is told to do about it, in the log line.
_UNCONFIGURED_FIX = (
    "no agent turn can start: the host and worker signing key is empty; save it in "
    "Admin > Settings (Host and worker signing key)"
)


def execution_configuration() -> dict[str, int]:
    """What keeps this control plane from handing turns to hosts at all; empty when nothing does.

    Only the saved settings count, so an empty saved value stops execution even when the

    environment has one (#1532). The environment's is reported too: it is the one to save.
    """
    missing: dict[str, int] = {}
    if not signing_key_configured():
        missing["control_signing_key_missing"] = 1
        missing["control_signing_key_in_environment"] = int(
            bool(os.environ.get(ENV_SIGNING_SECRET))
        )
    return missing


def queue_alarm(snapshot: dict[str, int]) -> str:
    """Separate missing execution capacity from normal occupied slots."""
    if snapshot.get("control_signing_key_missing"):
        return EXECUTION_UNCONFIGURED
    if snapshot["unavailable"]:
        return "queued_without_host"
    storage_low = snapshot.get("storage_low", 0)
    update_outstanding = snapshot.get("update_outstanding", 0)
    if snapshot["queued"] > storage_low + update_outstanding and not snapshot["running"]:
        return "queue_not_starting"
    if update_outstanding:
        return "queued_for_server_update"
    if storage_low:
        return "queued_without_storage"
    if snapshot.get("restore_failing"):
        return "sandbox_restore_failing"
    # Last: it lasts until somebody acts, and must not hide a fault of the pool.
    if snapshot.get("host_removed"):
        return "queued_for_removed_host"
    return ""


#: What an alarm's end is reported as when it says nothing of the queue. These end too when the
#: waiting messages are cancelled, with the sandbox still in its checkpoint or on the removed host.
_RECOVERY_EVENTS = {
    "sandbox_restore_failing": "sandbox_restore_not_waited_for",
    "queued_for_removed_host": "removed_host_not_waited_for",
}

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
    #: Those that turns wait for and that take none until their update.
    servers_to_update: tuple[str, ...] = ()
    #: Those that turns wait for and that were removed.
    removed_servers: tuple[str, ...] = ()


class QueueStatusReader:
    """The queue's status as the monitor decides it, read at most once per TTL.

    One look decides: a reader asks because a turn is waiting now. No reader waits for a server:
    which of them take no turn is asked meanwhile, and a look has the last answer.
    """

    def __init__(self, *, ttl_seconds: float = QUEUE_STATUS_TTL_S) -> None:
        self._ttl = ttl_seconds
        self._lock = asyncio.Lock()
        self._status: QueueStatus | None = None
        self._read_at = 0.0
        self._refusing: tuple[str, ...] = ()
        self._refusing_seen: tuple[str, ...] = ()
        self._asking: asyncio.Task[None] | None = None

    async def status(self, store: HostPoolRepository | None) -> QueueStatus:
        """The last look if it is younger than the TTL, otherwise a new one."""
        async with self._lock:
            due = self._status is None or time.monotonic() - self._read_at >= self._ttl
            if self._status is None or due or self._refusing != self._refusing_seen:
                if due and store is not None and (self._asking is None or self._asking.done()):
                    self._asking = asyncio.create_task(self._ask(store))
                self._refusing_seen = self._refusing
                self._status = await _look(store, self._refusing_seen)
                self._read_at = time.monotonic()
            return self._status

    async def _ask(self, store: HostPoolRepository) -> None:
        self._refusing = await _refusing_hosts(store)


async def _queue_health(
    store: HostPoolRepository, refusing_hosts: tuple[str, ...]
) -> dict[str, int]:
    async with asyncio.timeout(15):
        return await store.queue_health(
            expected_deployment_sha=os.environ.get("AGENT_DEPLOYMENT_SHA", ""),
            queue_alert_after_s=number_setting("queue_alert_after_s"),
            max_running_turns_per_user=integer_setting("turns.max_running_per_user"),
            running_turn_exceptions=running_turn_exceptions_may_exist(),
            refusing_hosts=refusing_hosts,
        )


async def _refusing_hosts(store: HostPoolRepository) -> tuple[str, ...]:
    """The servers turns wait for that refuse our credential; none when that cannot be read.

    Such a server is online and takes no turn until it is updated, however many run elsewhere.
    """
    try:
        async with asyncio.timeout(15):
            hosts = await store.hosts_waited_for()
            refused = await asyncio.gather(*(refuses_our_credential(host) for host in hosts))
    except Exception:
        logger.warning("queue_servers_read_failed", exc_info=True)
        return ()
    return tuple(str(h["host"]) for h, refuses in zip(hosts, refused, strict=True) if refuses)


async def _removed_hosts(store: HostPoolRepository, snapshot: dict[str, int]) -> tuple[str, ...]:
    """The removed servers that the counted turns wait for; none when they cannot be read."""
    if not snapshot.get("host_removed"):
        return ()
    try:
        async with asyncio.timeout(15):
            return tuple(
                await store.removed_hosts_waited_for(
                    queue_alert_after_s=number_setting("queue_alert_after_s")
                )
            )
    except Exception:
        logger.warning("queue_removed_servers_read_failed", exc_info=True)
        return ()


async def _look(store: HostPoolRepository | None, refusing_hosts: tuple[str, ...]) -> QueueStatus:
    configuration = execution_configuration()
    try:
        counts = await _queue_health(store, refusing_hosts) if store is not None else {}
        snapshot = {**counts, **configuration}
        alarm = queue_alarm({"queued": 0, "unavailable": 0, "running": 0, **snapshot})
    except Exception:
        logger.warning("queue_status_read_failed", exc_info=True)
        # The configuration needs no database: an empty secret still stops every turn.
        snapshot = dict(configuration)
        alarm = EXECUTION_UNCONFIGURED if configuration else "queue_health_unavailable"
    return QueueStatus(
        alarm=alarm,
        queue=snapshot,
        checked_at=datetime.now(UTC),
        servers_to_update=refusing_hosts if snapshot.get("update_outstanding") else (),
        removed_servers=() if store is None else await _removed_hosts(store, snapshot),
    )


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


@dataclass(frozen=True)
class AlertAnswer:
    """What came back for a test alert.

    ``message`` never quotes the receiver's body: it can repeat the URL, whose credential the
    settings page does not show.
    """

    delivered: bool
    message: str
    #: The HTTP status the receiver answered with, if it answered.
    status: int | None = None


async def send_test_alert() -> AlertAnswer:
    """Post one test message to the webhook, as every alert is, and say what came back.

    It is no event of this deployment: what the alerts remember of the last one stays as it is.
    """
    payload: dict[str, object] = {
        "text": "Cloud Agent: this is a test alert and reports no problem. Alerts of this "
        "deployment arrive here.",
        "event": "test_alert",
        "deployment_sha": os.environ.get("AGENT_DEPLOYMENT_SHA", ""),
    }
    try:
        response = await _post(payload)
    except WebhookRefused as exc:
        return AlertAnswer(False, f"Nothing was sent: {delivery_failure(exc)}.")
    except (httpx.HTTPError, OSError) as exc:
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
        return AlertAnswer(False, f"Not delivered: {delivery_failure(exc)}.", status)
    if response is None:
        return AlertAnswer(False, "Nothing was sent: no alert webhook URL is saved.")
    return AlertAnswer(
        True,
        f"Delivered: the receiver answered {_status_words(response.status_code)}.",
        response.status_code,
    )


def delivery_failure(error: Exception) -> str:
    """Why an alert was not delivered, for the log and for who sends a test.

    A webhook URL often holds a credential, and a client's own message may quote it. Its host may be
    named, as in the log of every request. An error that no delivery raises is its type alone.
    """
    if isinstance(error, WebhookRefused):
        return str(error).rstrip(".")
    if isinstance(error, httpx.HTTPStatusError):
        response = error.response
        answered = f"the receiver answered {_status_words(response.status_code)}"
        if response.is_redirect:
            return f"{answered}. Alerts follow no redirect: save the address it leads to"
        return answered
    if isinstance(error, httpx.HTTPError | OSError):
        return network_failure(error, log=False)
    return type(error).__name__


def _status_words(status: int) -> str:
    """``404 Not Found``, or the number alone when it is no registered status."""
    try:
        return f"{status} {HTTPStatus(status).phrase}"
    except ValueError:
        return str(status)


async def _post(payload: dict[str, object]) -> httpx.Response | None:
    """Post to the operator's webhook, raising unless it takes the message; ``None`` without one.

    Only the status says so. The body is not read: a receiver may never end it.
    """
    url = (setting_env(ENV_ALERT_WEBHOOK) or "").strip()
    if not url:
        return None
    async with asyncio.timeout(WEBHOOK_DELIVERY_TIMEOUT_S):
        endpoint = await guard_webhook(url)
        async with (
            httpx.AsyncClient(
                timeout=WEBHOOK_TIMEOUT_S,
                follow_redirects=False,
                transport=pinned_transport(verify=shared_tls_context()),
            ) as client,
            client.stream("POST", endpoint.url, json=payload) as response,
        ):
            response.raise_for_status()
            return response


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
    #: The kind of error the queue cannot be read for now.
    unread: type[Exception] | None = None
    succeeded = pass_recorder()
    _report_unconfigured_execution()
    while True:
        await asyncio.sleep(
            interval_seconds
            if interval_seconds is not None
            else number_setting("queue_monitor_interval_s")
        )
        snapshot: dict[str, int] = {}
        refusing = await _refusing_hosts(store)
        try:
            snapshot = {**await _queue_health(store, refusing), **execution_configuration()}
            event = queue_alarm(snapshot)
            unread = None
            succeeded()
        except Exception as exc:
            event = "queue_health_unavailable"
            if type(exc) is not unread:
                logger.warning(
                    "the queue could not be read; it is read again, with another warning only for "
                    "another kind of error",
                    exc_info=True,
                    extra={"event": "queue_monitor_read_failed"},
                )
            unread = type(exc)
        if event != observed:
            observed = event
            continue
        if event == previous and (
            not event or time.monotonic() - last_sent < number_setting("queue_alert_cooldown_s")
        ):
            continue
        removed = await _removed_hosts(store, snapshot)
        notification = event or _RECOVERY_EVENTS.get(previous, "queue_recovered")
        logger.log(
            logging.ERROR if event else logging.INFO,
            f"{notification}: {_UNCONFIGURED_FIX}"
            if event == EXECUTION_UNCONFIGURED
            else notification,
            extra={
                "event": notification,
                "queue": snapshot,
                "servers_to_update": list(refusing) if snapshot.get("update_outstanding") else [],
                "removed_servers": list(removed),
            },
        )
        try:
            await deliver_alert(notification, snapshot)
        except Exception as exc:
            logger.warning("operational alert delivery failed (%s)", delivery_failure(exc))
            continue
        previous = event
        last_sent = time.monotonic()


def _report_unconfigured_execution() -> None:
    """Say at once, when the monitor starts, that no turn can start; the alert waits two passes."""
    configuration = execution_configuration()
    if configuration:
        logger.error(
            f"{EXECUTION_UNCONFIGURED}: {_UNCONFIGURED_FIX}",
            extra={"event": EXECUTION_UNCONFIGURED, **configuration},
        )

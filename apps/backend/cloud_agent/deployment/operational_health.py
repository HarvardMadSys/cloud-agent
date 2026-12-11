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
from typing import TYPE_CHECKING

import httpx

from cloud_agent.mcp.net_policy import protected_policy
from cloud_agent.mcp.transports import TransportError, guard_target, pinned_transport
from cloud_agent.settings import number_setting, setting_env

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


def queue_alarm(snapshot: dict[str, int]) -> str:
    """Separate missing execution capacity from normal occupied slots."""
    if snapshot["unavailable"]:
        return "queued_without_host"
    if snapshot["queued"] and not snapshot["running"]:
        return "queue_not_starting"
    return ""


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
                )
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
            notification,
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

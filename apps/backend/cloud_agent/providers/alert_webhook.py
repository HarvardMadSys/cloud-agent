"""Deliver alerts to the operator's webhook.

The webhook is an address a person chose, so each address its host resolves to must be
public. That is checked when the URL is saved and before every delivery, whose
connection is pinned to the addresses just checked and follows no redirect.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx

from cloud_agent.outbound.addresses import EndpointRejected, checked_endpoint, protected_policy
from cloud_agent.outbound.clients import AddressPolicy, outbound_client
from cloud_agent.outbound.network_failure import network_failure
from cloud_agent.outbound.tls import shared_tls_context
from cloud_agent.settings import setting_env

if TYPE_CHECKING:
    from cloud_agent.outbound.addresses import NormalizedEndpoint

ENV_ALERT_WEBHOOK = "AGENT_ALERT_WEBHOOK_URL"
#: How long each step of a delivery may take, such as resolving the webhook's host.
WEBHOOK_TIMEOUT_S = 5
#: How long a whole delivery may take. The limit of a step starts again with every byte of an
#: answer, so without this one a slow receiver would hold up its caller for ever. It leaves every
#: step its time: the address, the connection, TLS, the request's head and body, and the answer.
WEBHOOK_DELIVERY_TIMEOUT_S = 6 * WEBHOOK_TIMEOUT_S


class WebhookRefused(ValueError):
    """The webhook would reach an address the platform does not POST to."""


def webhook_saved() -> bool:
    """Whether an alert goes anywhere but to the log."""
    return bool(_webhook_url())


def _webhook_url() -> str:
    return (setting_env(ENV_ALERT_WEBHOOK) or "").strip()


async def guard_webhook(url: str) -> NormalizedEndpoint:
    """The webhook as it will be dialled, once every address of its host passed the policy.

    The addresses are pinned for the request that follows in this task.
    """
    try:
        async with asyncio.timeout(WEBHOOK_TIMEOUT_S):
            return await checked_endpoint(url, protected_policy(allow_plain_http=True))
    except EndpointRejected as exc:
        raise WebhookRefused(str(exc)) from None
    except TimeoutError:
        raise WebhookRefused("the webhook's host was not resolved in time") from None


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
        return AlertAnswer(False, "Nothing was sent: no alert webhook is saved.")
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
    url = _webhook_url()
    if not url:
        return None
    async with asyncio.timeout(WEBHOOK_DELIVERY_TIMEOUT_S):
        endpoint = await guard_webhook(url)
        async with (
            outbound_client(
                AddressPolicy.USER_NAMED, timeout=WEBHOOK_TIMEOUT_S, verify=shared_tls_context()
            ) as client,
            client.stream("POST", endpoint.url, json=payload) as response,
        ):
            response.raise_for_status()
            return response

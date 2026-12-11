"""Queue monitoring notices outages without paging for ordinary backpressure."""

from __future__ import annotations

import asyncio
import socket
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpcore
import httpx
import pytest

from cloud_agent.deployment import operational_health as health

_PUBLIC = "93.184.216.34"


def _resolving(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    """Each lookup answers the next address, the last one from then on; returns the lookups."""
    lookups: list[str] = []

    def getaddrinfo(host: str, port: Any, *_args: Any, **_kwargs: Any) -> list[Any]:
        address = answers[min(len(lookups), len(answers) - 1)]
        lookups.append(host)
        if ":" in address:
            return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (address, port, 0, 0))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return lookups


@pytest.mark.parametrize(
    "snapshot,expected",
    [
        ({"queued": 0, "unavailable": 0, "running": 0}, ""),
        ({"queued": 2, "unavailable": 0, "running": 3}, ""),
        ({"queued": 2, "unavailable": 1, "running": 3}, "queued_without_host"),
        ({"queued": 2, "unavailable": 0, "running": 0}, "queue_not_starting"),
    ],
)
def test_queue_alarm(snapshot, expected):
    assert health.queue_alarm(snapshot) == expected


async def test_monitor_deduplicates_recovers_and_survives_delivery_failure(monkeypatch):
    failed = {"queued": 1, "unavailable": 1, "running": 0}
    healthy = {"queued": 0, "unavailable": 0, "running": 0}
    samples = [failed, failed, failed, failed, healthy, healthy]
    store = SimpleNamespace(queue_health=AsyncMock(side_effect=samples))
    send = AsyncMock(side_effect=[RuntimeError("receiver down"), None, None])
    monkeypatch.setattr(health, "deliver_alert", send)
    remaining = len(samples)

    async def tick(_):
        nonlocal remaining
        if remaining == 0:
            raise asyncio.CancelledError
        remaining -= 1

    monkeypatch.setattr(health, "asyncio", SimpleNamespace(sleep=tick, timeout=asyncio.timeout))
    with pytest.raises(asyncio.CancelledError):
        await health.monitor_queue(store)
    assert [call.args[0] for call in send.await_args_list] == [
        "queued_without_host",
        "queued_without_host",
        "queue_recovered",
    ]


async def test_delivery_has_no_user_data_and_no_redirects(monkeypatch):
    monkeypatch.setenv(health.ENV_ALERT_WEBHOOK, "https://alerts.example.invalid/secret")
    _resolving(monkeypatch, _PUBLIC)
    post = AsyncMock(return_value=SimpleNamespace(raise_for_status=lambda: None))

    class Client:
        def __init__(self, **kwargs):
            assert kwargs.pop("timeout") == 5
            assert kwargs.pop("follow_redirects") is False
            # Pinned to the addresses the policy checked, by the one pinning transport.
            assert isinstance(kwargs.pop("transport"), httpx.AsyncHTTPTransport)
            assert kwargs == {}

        async def __aenter__(self):
            return SimpleNamespace(post=post)

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(health.httpx, "AsyncClient", Client)
    await health.deliver_alert("queued_without_host", {"queued": 2})
    assert post.call_args.args == ("https://alerts.example.invalid/secret",)
    assert set(post.call_args.kwargs["json"]) == {"text", "event", "deployment_sha", "queue"}


@pytest.mark.parametrize(
    ("url", "address"),
    [
        ("http://127.0.0.1:9000/hook", "127.0.0.1"),
        ("http://[::1]:9000/hook", "::1"),
        ("https://alerts.example/hook", "10.0.0.5"),
        ("https://alerts.example/hook", "169.254.169.254"),
        ("https://alerts.example/hook", "::ffff:127.0.0.1"),
        # Public, but in a block this deployment protects.
        ("https://alerts.example/hook", _PUBLIC),
    ],
)
async def test_a_webhook_reaching_anything_but_a_public_address_is_never_posted_to(
    monkeypatch, url, address
):
    monkeypatch.setenv(health.ENV_ALERT_WEBHOOK, url)
    monkeypatch.setenv("AGENT_EGRESS_PROTECTED_CIDRS", "93.184.216.0/24")
    _resolving(monkeypatch, address)

    def refused_client(**_kwargs: Any) -> None:
        pytest.fail("a client was built for a webhook the policy refuses")

    monkeypatch.setattr(health.httpx, "AsyncClient", refused_client)
    with pytest.raises(health.WebhookRefused):
        await health.deliver_event("compute_replacement_failed", {"host": "h1"})


async def test_an_alert_is_posted_to_the_address_that_was_checked(monkeypatch):
    """A name that would answer a second lookup with a private address is not looked up again."""
    monkeypatch.setenv(health.ENV_ALERT_WEBHOOK, "https://alerts.example/hook")
    lookups = _resolving(monkeypatch, _PUBLIC, "10.0.0.5")
    dialled: list[tuple[str, int]] = []

    async def connect_tcp(_backend: Any, host: str, port: int, **_kwargs: Any) -> Any:
        dialled.append((host, port))
        raise httpcore.ConnectError("not connected in a test")

    # The backend httpx dials through, beneath the pin.
    monkeypatch.setattr("httpcore._backends.auto.AutoBackend.connect_tcp", connect_tcp)
    with pytest.raises(httpx.ConnectError):
        await health.deliver_alert("queued_without_host", {"queued": 2})
    assert lookups == ["alerts.example"]
    assert dialled == [(_PUBLIC, 443)]

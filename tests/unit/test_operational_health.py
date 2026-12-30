"""Queue monitoring notices outages without paging for ordinary backpressure."""

from __future__ import annotations

import asyncio
import json
import socket
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import httpcore
import httpx
import pytest
from tests.support.storage import partial_storage

from cloud_agent import settings
from cloud_agent.deployment import operational_health as health
from cloud_agent.outbound.addresses import UncheckedTarget
from cloud_agent.providers import alert_webhook
from cloud_agent.tokens import ENV_SIGNING_SECRET
from cloud_agent.workers.offline_hosts import OfflineHostAlerts

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

_PUBLIC = "93.184.216.34"


@pytest.fixture(autouse=True)
def _signing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set, unless a test is about its absence."""
    monkeypatch.setenv(ENV_SIGNING_SECRET, "a-signing-key-only-this-test-uses")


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
        ({"queued": 2, "unavailable": 0, "running": 3}, ""),
        ({"queued": 2, "unavailable": 1, "running": 3}, "queued_without_host"),
        ({"queued": 2, "unavailable": 0, "running": 0}, "queue_not_starting"),
        ({"queued": 2, "unavailable": 0, "running": 3, "storage_low": 1}, "queued_without_storage"),
        ({"queued": 2, "unavailable": 0, "running": 0, "storage_low": 2}, "queued_without_storage"),
        ({"queued": 3, "unavailable": 0, "running": 0, "storage_low": 2}, "queue_not_starting"),
        ({"queued": 2, "unavailable": 1, "running": 0, "storage_low": 1}, "queued_without_host"),
        (
            {"queued": 2, "unavailable": 0, "running": 3, "update_outstanding": 1},
            "queued_for_server_update",
        ),
        (
            {"queued": 2, "unavailable": 0, "running": 0, "update_outstanding": 2},
            "queued_for_server_update",
        ),
        (
            {"queued": 3, "unavailable": 0, "running": 0, "update_outstanding": 2},
            "queue_not_starting",
        ),
        (
            {"queued": 0, "unavailable": 0, "running": 3, "restore_failing": 1},
            "sandbox_restore_failing",
        ),
        (
            {"queued": 2, "unavailable": 1, "running": 3, "restore_failing": 1},
            "queued_without_host",
        ),
    ],
)
def test_queue_alarm(snapshot, expected):
    assert health.queue_alarm(snapshot) == expected


@pytest.mark.parametrize(
    ("counts", "alarm", "ended"),
    [
        ({"queued": 1, "unavailable": 1}, "queued_without_host", "queue_recovered"),
        # Its end may be a cancelled message, so it does not say that anything recovered.
        ({"restore_failing": 1}, "sandbox_restore_failing", "sandbox_restore_not_waited_for"),
        ({"host_removed": 1}, "queued_for_removed_host", "removed_host_not_waited_for"),
    ],
)
async def test_monitor_deduplicates_recovers_and_survives_delivery_failure(
    monkeypatch, counts, alarm, ended
):
    failed = {"queued": 0, "unavailable": 0, "running": 0} | counts
    healthy = {"queued": 0, "unavailable": 0, "running": 0}
    samples = [failed, failed, failed, failed, healthy, healthy]
    store = SimpleNamespace(
        hosts_waited_for=AsyncMock(return_value=[]),
        queue_health=AsyncMock(side_effect=samples),
        removed_hosts_waited_for=AsyncMock(return_value=["runner-a"]),
    )
    send = AsyncMock(side_effect=[RuntimeError("receiver down"), None, None])
    monkeypatch.setattr(health, "deliver_alert", send)
    remaining = len(samples)

    async def tick(_):
        nonlocal remaining
        if remaining == 0:
            raise asyncio.CancelledError
        remaining -= 1

    monkeypatch.setattr(
        health,
        "asyncio",
        SimpleNamespace(sleep=tick, timeout=asyncio.timeout, gather=asyncio.gather),
    )
    with pytest.raises(asyncio.CancelledError):
        await health.monitor_queue(partial_storage(host_pool=store))
    assert [call.args[0] for call in send.await_args_list] == [
        alarm,
        alarm,
        ended,
    ]


async def test_a_queue_that_cannot_be_read_is_logged_with_its_cause_once(monkeypatch, caplog):
    down = OSError("the database is away")
    refused = PermissionError("the database refuses the account")
    healthy = {"queued": 0, "unavailable": 0, "running": 0}
    samples = [down, down, refused, refused, healthy, refused, asyncio.CancelledError]
    store = SimpleNamespace(
        hosts_waited_for=AsyncMock(return_value=[]), queue_health=AsyncMock(side_effect=samples)
    )
    monkeypatch.setattr(health, "deliver_alert", AsyncMock())

    with pytest.raises(asyncio.CancelledError):
        await health.monitor_queue(partial_storage(host_pool=store), interval_seconds=0)

    read_failed = [
        record
        for record in caplog.records
        if getattr(record, "event", None) == "queue_monitor_read_failed"
    ]
    # One for each time that it begins or gets another cause, whatever the number of passes.
    assert [record.exc_info[1] for record in read_failed] == [down, refused, refused]
    assert store.queue_health.await_count == len(samples)


def test_an_empty_signing_key_comes_before_the_queue(monkeypatch):
    monkeypatch.delenv(ENV_SIGNING_SECRET)
    missing = health.execution_configuration()
    assert missing == {"control_signing_key_missing": 1, "control_signing_key_in_environment": 0}
    snapshot = {"queued": 2, "unavailable": 1, "running": 0, **missing}
    assert health.queue_alarm(snapshot) == "execution_unconfigured"
    # Nothing queued is no comfort: no turn sent now could start either.
    assert health.queue_alarm({"queued": 0, "unavailable": 0, "running": 0, **missing}) == (
        "execution_unconfigured"
    )
    monkeypatch.setenv(ENV_SIGNING_SECRET, "configured")
    assert health.execution_configuration() == {}


def test_a_signing_key_only_in_the_environment_is_named(monkeypatch):
    """The trap behind #1532: the saved setting wins, empty, over the environment's."""
    monkeypatch.setenv(ENV_SIGNING_SECRET, "in-the-environment")
    monkeypatch.setattr(settings, "setting_env", lambda _name, default=None: "")
    assert health.execution_configuration() == {
        "control_signing_key_missing": 1,
        "control_signing_key_in_environment": 1,
    }


async def test_startup_names_the_empty_signing_key_and_where_to_save_it(monkeypatch, caplog):
    monkeypatch.delenv(ENV_SIGNING_SECRET)

    async def stop(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(health, "asyncio", SimpleNamespace(sleep=stop, timeout=asyncio.timeout))
    with pytest.raises(asyncio.CancelledError):
        await health.monitor_queue(partial_storage(host_pool=SimpleNamespace()))

    (record,) = caplog.records
    assert record.levelname == "ERROR"
    assert record.getMessage() == (
        "execution_unconfigured: no agent turn can start: the server signing key is "
        "empty; save it in Admin > Settings > Security (Server signing key)"
    )
    assert record.control_signing_key_missing == 1


async def test_monitor_reports_unconfigured_execution_at_once_then_alerts(monkeypatch, caplog):
    monkeypatch.delenv(ENV_SIGNING_SECRET)
    empty = {"queued": 1, "unavailable": 0, "running": 0}
    store = SimpleNamespace(
        hosts_waited_for=AsyncMock(return_value=[]), queue_health=AsyncMock(return_value=empty)
    )
    send = AsyncMock()
    monkeypatch.setattr(health, "deliver_alert", send)
    passes = {"n": 0}

    async def tick(_):
        if passes["n"] == 2:
            monkeypatch.setenv(ENV_SIGNING_SECRET, "saved")
        if passes["n"] == 4:
            raise asyncio.CancelledError
        passes["n"] += 1

    monkeypatch.setattr(
        health,
        "asyncio",
        SimpleNamespace(sleep=tick, timeout=asyncio.timeout, gather=asyncio.gather),
    )
    with caplog.at_level("INFO", logger=health.__name__), pytest.raises(asyncio.CancelledError):
        await health.monitor_queue(partial_storage(host_pool=store))

    first = caplog.records[0]
    assert first.levelname == "ERROR"
    assert first.getMessage().startswith("execution_unconfigured: no agent turn can start")
    assert "Admin > Settings" in first.getMessage()
    assert first.control_signing_key_missing == 1
    assert [call.args[0] for call in send.await_args_list] == [
        "execution_unconfigured",
        "queue_not_starting",
    ]
    alerted = send.await_args_list[0].args[1]
    assert alerted["control_signing_key_missing"] == 1


async def test_delivery_has_no_user_data_and_no_redirects(monkeypatch):
    monkeypatch.setenv(alert_webhook.ENV_ALERT_WEBHOOK, "https://alerts.example.invalid/secret")
    _resolving(monkeypatch, _PUBLIC)
    stream = MagicMock()
    stream.return_value.__aenter__.return_value = SimpleNamespace(raise_for_status=lambda: None)

    class Client:
        def __init__(self, **kwargs):
            assert kwargs.pop("timeout") == 5
            assert kwargs.pop("follow_redirects") is False
            # Pinned to the addresses the policy checked, by the one pinning transport.
            assert isinstance(kwargs.pop("transport"), httpx.AsyncHTTPTransport)
            assert kwargs == {}

        async def __aenter__(self):
            return SimpleNamespace(stream=stream)

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(alert_webhook.httpx, "AsyncClient", Client)
    await alert_webhook.deliver_alert("queued_without_host", {"queued": 2})
    assert stream.call_args.args == ("POST", "https://alerts.example.invalid/secret")
    assert set(stream.call_args.kwargs["json"]) == {"text", "event", "deployment_sha", "queue"}


@pytest.mark.parametrize(
    ("url", "address"),
    [
        ("http://127.0.0.1:9000/hook", "127.0.0.1"),
        ("https://alerts.example/hook", "169.254.169.254"),
        ("https://alerts.example/hook", "::ffff:127.0.0.1"),
        # Public, but in a block this deployment protects.
        ("https://alerts.example/hook", _PUBLIC),
    ],
)
async def test_a_webhook_reaching_anything_but_a_public_address_is_never_posted_to(
    monkeypatch, url, address
):
    monkeypatch.setenv(alert_webhook.ENV_ALERT_WEBHOOK, url)
    monkeypatch.setenv("AGENT_EGRESS_PROTECTED_CIDRS", "93.184.216.0/24")
    _resolving(monkeypatch, address)

    def refused_client(**_kwargs: Any) -> None:
        pytest.fail("a client was built for a webhook the policy refuses")

    monkeypatch.setattr(alert_webhook.httpx, "AsyncClient", refused_client)
    with pytest.raises(alert_webhook.WebhookRefused):
        await alert_webhook.deliver_event("compute_replacement_failed", {"host": "h1"})


async def test_an_alert_is_posted_to_the_address_that_was_checked(monkeypatch):
    """A name that would answer a second lookup with a private address is not looked up again."""
    monkeypatch.setenv(alert_webhook.ENV_ALERT_WEBHOOK, "https://alerts.example/hook")
    lookups = _resolving(monkeypatch, _PUBLIC, "10.0.0.5")
    dialled: list[tuple[str, int]] = []

    async def connect_tcp(_backend: Any, host: str, port: int, **_kwargs: Any) -> Any:
        dialled.append((host, port))
        raise httpcore.ConnectError("not connected in a test")

    # The backend httpx dials through, beneath the pin.
    monkeypatch.setattr("httpcore._backends.auto.AutoBackend.connect_tcp", connect_tcp)
    with pytest.raises(httpx.ConnectError):
        await alert_webhook.deliver_alert("queued_without_host", {"queued": 2})
    assert lookups == ["alerts.example"]
    assert dialled == [(_PUBLIC, 443)]


class _Trickle(httpcore.AsyncNetworkStream):
    """An answer that sends one byte after another and never ends."""

    def __init__(self) -> None:
        self.sent = 0
        self.closed = False

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        await asyncio.sleep(0.005)
        self.sent += 1
        return b"HTTP/1.1 200 OK\r\nx: "[self.sent - 1 : self.sent] or b"x"

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:
        """Take the request."""

    async def aclose(self) -> None:
        self.closed = True


def _trickling(monkeypatch: pytest.MonkeyPatch) -> _Trickle:
    """A saved webhook whose receiver never ends its answer, with a short limit for a delivery."""
    monkeypatch.setenv(alert_webhook.ENV_ALERT_WEBHOOK, "http://alerts.example/hook")
    monkeypatch.setattr(alert_webhook, "WEBHOOK_DELIVERY_TIMEOUT_S", 0.5)
    _resolving(monkeypatch, _PUBLIC)
    stream = _Trickle()

    async def connect_tcp(_backend: Any, *_args: Any, **_kwargs: Any) -> _Trickle:
        return stream

    monkeypatch.setattr("httpcore._backends.auto.AutoBackend.connect_tcp", connect_tcp)
    return stream


async def test_a_receiver_that_trickles_its_answer_ends_as_a_failed_delivery(monkeypatch):
    """Every byte comes within the limit of a step, so only the limit of the whole ends it."""
    stream = _trickling(monkeypatch)
    delivery = asyncio.create_task(alert_webhook.deliver_event("host_offline", {"host": "h1"}))
    # Not a timeout around it, which would raise the same error.
    ended, _ = await asyncio.wait({delivery}, timeout=10)
    delivery.cancel()
    assert ended, "the delivery goes on for as long as the receiver sends"
    assert isinstance(delivery.exception(), TimeoutError)
    assert stream.sent > 1
    assert stream.closed


async def test_the_log_names_the_servers_whose_update_turns_wait_for(monkeypatch, caplog):
    store = SimpleNamespace(
        queue_health=AsyncMock(
            return_value={"queued": 1, "unavailable": 0, "running": 5, "update_outstanding": 1}
        ),
        hosts_waited_for=AsyncMock(return_value=[{"host": "runner-a"}]),
    )
    monkeypatch.setattr(health, "refuses_our_credential", AsyncMock(return_value=True))
    sent = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(health, "deliver_alert", sent)

    with pytest.raises(asyncio.CancelledError):
        await health.monitor_queue(partial_storage(host_pool=store), interval_seconds=0)

    (record,) = [r for r in caplog.records if r.message == "queued_for_server_update"]
    assert record.servers_to_update == ["runner-a"]
    assert store.queue_health.await_args.kwargs["refusing_hosts"] == ("runner-a",)
    # The webhook gets counts only.
    sent.assert_awaited_once_with(
        "queued_for_server_update",
        {"queued": 1, "unavailable": 0, "running": 5, "update_outstanding": 1},
    )


@pytest.mark.parametrize("readable", [True, False])
async def test_the_log_names_the_removed_servers_that_turns_wait_for(monkeypatch, caplog, readable):
    counts = {"queued": 0, "unavailable": 0, "running": 5, "host_removed": 2}
    names = AsyncMock(return_value=["runner-a"])
    if not readable:
        names.side_effect = RuntimeError("database down")
    store = SimpleNamespace(
        queue_health=AsyncMock(return_value=counts),
        hosts_waited_for=AsyncMock(return_value=[]),
        removed_hosts_waited_for=names,
    )
    sent = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(health, "deliver_alert", sent)

    with pytest.raises(asyncio.CancelledError):
        await health.monitor_queue(partial_storage(host_pool=store), interval_seconds=0)

    (record,) = [r for r in caplog.records if r.message == "queued_for_removed_host"]
    assert record.removed_servers == (["runner-a"] if readable else [])
    # The webhook gets counts only.
    sent.assert_awaited_once_with("queued_for_removed_host", counts)


def _receiver(monkeypatch: pytest.MonkeyPatch, answer: Any) -> list[httpx.Request]:
    """A saved webhook on a public address, whose receiver gives ``answer`` or raises it."""
    monkeypatch.setenv(alert_webhook.ENV_ALERT_WEBHOOK, "https://alerts.example/hooks/secret")
    _resolving(monkeypatch, _PUBLIC)
    received: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(
        "cloud_agent.outbound.clients.pinned_transport", lambda **_: httpx.MockTransport(handle)
    )
    return received


@pytest.mark.parametrize(
    ("answer", "delivered", "status", "message"),
    [
        (httpx.Response(200), True, 200, "Delivered: the receiver answered 200 OK."),
        (httpx.Response(299), True, 299, "Delivered: the receiver answered 299."),
        (
            # A receiver's body may name the URL it was asked for.
            httpx.Response(404, text="no such hook: /hooks/secret"),
            False,
            404,
            "Not delivered: the receiver answered 404 Not Found.",
        ),
        (
            httpx.Response(302, headers={"location": "https://other.example/hooks/secret"}),
            False,
            302,
            "Not delivered: the receiver answered 302 Found. Alerts follow no redirect: save the "
            "address it leads to.",
        ),
        (
            httpx.ReadTimeout("https://alerts.example/hooks/secret"),
            False,
            None,
            "Not delivered: no answer arrived in time.",
        ),
        (
            # What the pinned connection raises itself, outside httpx's own errors.
            UncheckedTarget("alerts.example could not be reached within its connect budget"),
            False,
            None,
            "Not delivered: the network connection failed.",
        ),
    ],
    ids=["accepted", "unnamed-status", "missing", "redirect", "timeout", "unreached"],
)
async def test_a_test_alert_says_what_came_back(monkeypatch, answer, delivered, status, message):
    received = _receiver(monkeypatch, answer)

    result = await alert_webhook.send_test_alert()

    assert (result.delivered, result.status, result.message) == (delivered, status, message)
    [request] = received
    body = json.loads(request.content)
    assert (request.method, body["event"]) == ("POST", "test_alert")
    assert body["text"] == (
        "Cloud Agent: this is a test alert and reports no problem. Alerts of this deployment "
        "arrive here."
    )


class _EndlessBody(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            yield b"."
            await asyncio.sleep(0)


async def test_an_alert_does_not_wait_for_the_end_of_the_answer(monkeypatch):
    """The status says whether it was taken; a body without an end would also fill memory."""
    _receiver(monkeypatch, httpx.Response(200, stream=_EndlessBody()))
    monkeypatch.setattr(alert_webhook, "WEBHOOK_TIMEOUT_S", 0.2)

    result = await alert_webhook.send_test_alert()

    assert result.message == "Delivered: the receiver answered 200 OK."


async def test_a_test_alert_never_reaches_a_private_address(monkeypatch):
    received = _receiver(monkeypatch, httpx.Response(200))
    _resolving(monkeypatch, "10.0.0.5")

    result = await alert_webhook.send_test_alert()

    assert not result.delivered
    assert result.message.startswith("Nothing was sent: ")
    assert received == []


async def test_a_test_alert_has_the_time_limit_of_every_delivery(monkeypatch):
    stream = _trickling(monkeypatch)
    sending = asyncio.create_task(alert_webhook.send_test_alert())
    ended, _ = await asyncio.wait({sending}, timeout=10)
    sending.cancel()
    assert ended, "the test goes on for as long as the receiver sends"
    assert sending.result() == alert_webhook.AlertAnswer(
        False, "Not delivered: no answer arrived in time."
    )
    assert stream.closed


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(404, text="no such hook: /hooks/secret"),
        httpx.Response(302, headers={"location": "https://other.example/hooks/secret"}),
        httpx.ReadTimeout("https://alerts.example/hooks/secret"),
        httpx.ProtocolError("https://alerts.example/hooks/secret"),
        "10.0.0.5",
    ],
    ids=["missing", "redirect", "timeout", "unknown", "private"],
)
async def test_the_log_of_a_failed_alert_says_what_a_test_says(monkeypatch, caplog, answer):
    """The queue's alert and an offline host's, without the URL."""
    _receiver(monkeypatch, answer)
    if isinstance(answer, str):
        _resolving(monkeypatch, answer)
    # The handler of the process cuts the URLs that httpx logs to their host.
    caplog.set_level("WARNING", logger="httpx")
    caplog.set_level("INFO", logger="cloud_agent")
    tested = await alert_webhook.send_test_alert()
    stranded = {"queued": 1, "unavailable": 1, "running": 0}
    store = SimpleNamespace(
        hosts_waited_for=AsyncMock(return_value=[]),
        queue_health=AsyncMock(side_effect=[stranded, stranded, asyncio.CancelledError]),
        offline_hosts=AsyncMock(return_value={"runner-a": False}),
    )

    with pytest.raises(asyncio.CancelledError):
        await health.monitor_queue(partial_storage(host_pool=store), interval_seconds=0)
    await OfflineHostAlerts(partial_storage(host_pool=store))._report({"runner-a"})

    failed = [
        record.getMessage().removeprefix("operational alert delivery failed ")
        for record in caplog.records
        if record.getMessage().startswith("operational alert delivery failed ")
    ]
    reason = tested.message.partition(": ")[2].removesuffix(".")
    assert failed == [f"({reason})"] * 2
    assert "secret" not in caplog.text


@pytest.mark.parametrize("status", [200, 500])
async def test_a_test_alert_changes_nothing_about_the_real_ones(monkeypatch, status):
    """Sent before every look at the queue and the hosts, delivered or not."""
    received: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        event = json.loads(request.content)["event"]
        received.append(event)
        return httpx.Response(status if event == "test_alert" else 200)

    _receiver(monkeypatch, None)
    monkeypatch.setattr(
        "cloud_agent.outbound.clients.pinned_transport", lambda **_: httpx.MockTransport(handle)
    )
    stranded = {"queued": 1, "unavailable": 1, "running": 0}
    healthy = {"queued": 0, "unavailable": 0, "running": 0}
    looks = iter([stranded, stranded, stranded, healthy, healthy, stranded, stranded])

    async def queue_health(**_limits: Any) -> dict[str, int]:
        await alert_webhook.send_test_alert()
        if (snapshot := next(looks, None)) is None:
            raise asyncio.CancelledError
        return snapshot

    store = SimpleNamespace(
        hosts_waited_for=AsyncMock(return_value=[]),
        queue_health=queue_health,
        offline_hosts=AsyncMock(return_value={"runner-a": False}),
    )
    with pytest.raises(asyncio.CancelledError):
        await health.monitor_queue(partial_storage(host_pool=store), interval_seconds=0)
    clock = SimpleNamespace(now=0.0)
    hosts = OfflineHostAlerts(partial_storage(host_pool=store), clock=lambda: clock.now)
    for clock.now in (0.0, 60.0, 86400.0):
        await alert_webhook.send_test_alert()
        await hosts._report({"runner-a"})

    assert [event for event in received if event != "test_alert"] == [
        "queued_without_host",
        "queue_recovered",
        "queued_without_host",
        # Once, not again a minute later, and again after the reminder interval.
        "host_offline",
        "host_offline",
    ]
    assert received.count("test_alert") == 11

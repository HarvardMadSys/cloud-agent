"""The one egress check every outbound MCP request runs before it is sent."""

from __future__ import annotations

import asyncio
import gc
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent.application.integrations.ssh_servers import resolve_public_ipv4
from cloud_agent.application.models.model_connection_check import guard_base_url
from cloud_agent.outbound import addresses
from cloud_agent.outbound.addresses import (
    EgressPolicy,
    EndpointRejected,
    dial_host,
    normalize_url,
    pinned_addresses,
    resolve_checked,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator


def _answers(*addresses: str) -> list[Any]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)) for address in addresses]


def _resolver(monkeypatch: pytest.MonkeyPatch, answers: list[Any], asked: list[str]) -> None:
    def getaddrinfo(host: str, *_args: Any, **_kwargs: Any) -> list[Any]:
        asked.append(host)
        return answers

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


async def test_a_public_answer_is_checked_and_pinned_in_resolver_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []
    _resolver(monkeypatch, _answers("93.184.216.34", "93.184.216.35", "93.184.216.34"), asked)
    endpoint = normalize_url("https://mcp.example.com/mcp")

    addresses = await resolve_checked(endpoint, EgressPolicy())

    assert asked == [dial_host("mcp.example.com")]
    assert addresses == ("93.184.216.34", "93.184.216.35")
    assert pinned_addresses("mcp.example.com") == addresses


async def test_a_unicode_name_is_resolved_as_it_will_be_dialled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []
    _resolver(monkeypatch, _answers("93.184.216.34"), asked)

    await resolve_checked(normalize_url("https://bücher.example/mcp"), EgressPolicy())

    assert asked == [dial_host("bücher.example")]
    assert asked != ["bücher.example"]


async def test_one_private_address_in_the_answer_refuses_the_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _resolver(monkeypatch, _answers("93.184.216.34", "10.0.0.5"), [])
    endpoint = normalize_url("https://rebind.example.com/mcp")

    with pytest.raises(EndpointRejected):
        await resolve_checked(endpoint, EgressPolicy())

    assert pinned_addresses("rebind.example.com") == ()


async def test_a_failed_lookup_is_an_os_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def unresolvable(*_args: Any, **_kwargs: Any) -> list[Any]:
        raise socket.gaierror(socket.EAI_NONAME, "no such name")

    monkeypatch.setattr(socket, "getaddrinfo", unresolvable)

    with pytest.raises(OSError):
        await resolve_checked(normalize_url("https://missing.example.com/"), EgressPolicy())


@pytest.fixture
def slow_name(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """A resolver that answers ``slow.example.com`` only once ``answer`` is set, others at once."""
    slow = SimpleNamespace(asked=[], answer=threading.Event(), error=None)

    def getaddrinfo(host: str, *_args: Any, **_kwargs: Any) -> list[Any]:
        slow.asked.append(host)
        if host == "slow.example.com":
            slow.answer.wait(60)
            if slow.error is not None:
                raise slow.error
        return _answers("93.184.216.34")

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    yield slow
    slow.answer.set()


async def _mcp_server(host: str) -> Any:
    return await resolve_checked(normalize_url(f"https://{host}/mcp"), EgressPolicy())


async def _model_provider(host: str) -> Any:
    return await guard_base_url(f"https://{host}/v1")


@pytest.mark.parametrize("check", [_mcp_server, _model_provider, resolve_public_ipv4])
async def test_a_name_that_answers_slowly_holds_up_nothing_else(
    check: Callable[[str], Awaitable[Any]], slow_name: SimpleNamespace
) -> None:
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(1))
    waiting = [asyncio.ensure_future(check("slow.example.com")) for _ in range(8)]
    await asyncio.sleep(0.05)
    async with asyncio.timeout(3):
        answer = await check("other.example.com")
        await asyncio.to_thread(int)
    # The eight share one lookup, and one that gives up leaves the others their answer.
    waiting[0].cancel()
    slow_name.answer.set()
    results = await asyncio.gather(*waiting, return_exceptions=True)
    assert isinstance(results[0], asyncio.CancelledError)
    assert results[1:] == [answer] * 7
    assert slow_name.asked.count("slow.example.com") == 1
    # Nothing is kept: the next request asks again.
    await check("slow.example.com")
    assert slow_name.asked.count("slow.example.com") == 2


async def test_a_lookup_nobody_waits_for_any_more_takes_no_thread(
    slow_name: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(addresses, "_LOOKUPS", ThreadPoolExecutor(1))
    running = asyncio.ensure_future(_mcp_server("slow.example.com"))
    given_up = [asyncio.ensure_future(_mcp_server("queued.example.com")) for _ in range(2)]
    wanted = asyncio.ensure_future(_mcp_server("wanted.example.com"))
    await asyncio.sleep(0.05)
    for asker in given_up:
        asker.cancel()
    await asyncio.wait(given_up)
    # Asked again before the dropped lookup's end has been noted.
    again = asyncio.ensure_future(_mcp_server("queued.example.com"))
    await asyncio.sleep(0)
    slow_name.answer.set()
    async with asyncio.timeout(3):
        assert await running == await wanted == await again
    assert slow_name.asked == ["slow.example.com", "wanted.example.com", "queued.example.com"]


async def test_a_lookup_that_fails_after_everyone_gave_up_logs_no_error(
    slow_name: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    slow_name.error = socket.gaierror(socket.EAI_AGAIN, "try again")
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(_mcp_server("slow.example.com"), 0.05)
    slow_name.answer.set()
    await asyncio.sleep(0.2)
    gc.collect()
    assert caplog.records == []

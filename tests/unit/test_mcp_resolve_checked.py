"""The one egress check every outbound MCP request runs before it is sent.

``resolve_checked`` looks a name up under the spelling the connection dials,
checks every address it answered with, and pins them, in the resolver's
order, for this task's dial.
"""

from __future__ import annotations

import asyncio
import socket
from typing import Any

import pytest

from cloud_agent.mcp.net_policy import (
    EgressPolicy,
    EndpointRejected,
    dial_host,
    normalize_url,
    pinned_addresses,
    resolve_checked,
)


def _answers(*addresses: str) -> list[Any]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)) for address in addresses]


def _resolver(monkeypatch: pytest.MonkeyPatch, answers: list[Any], asked: list[str]) -> None:
    async def getaddrinfo(host: str, _port: Any, **_kwargs: Any) -> list[Any]:
        asked.append(host)
        return answers

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", getaddrinfo)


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
    async def unresolvable(*_args: Any, **_kwargs: Any) -> list[Any]:
        raise socket.gaierror(socket.EAI_NONAME, "no such name")

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", unresolvable)

    with pytest.raises(OSError):
        await resolve_checked(normalize_url("https://missing.example.com/"), EgressPolicy())

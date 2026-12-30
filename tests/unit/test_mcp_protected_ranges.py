"""The deployment's protected blocks bound every MCP dial, read as the hosts read them."""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import replace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from cloud_agent.api import mcp_authorization
from cloud_agent.api.ssh_servers import _address
from cloud_agent.application.integrations.ssh_servers import CheckFailed, resolve_public_ipv4
from cloud_agent.application.models.model_connection_check import CheckStop, guard_base_url
from cloud_agent.bootstrap import lifespan as lifespan_module
from cloud_agent.deployment import deploy_readiness
from cloud_agent.domain.errors import Refused
from cloud_agent.mcp import net_policy, oauth, oauth_authorization
from cloud_agent.mcp.host import McpHost
from cloud_agent.mcp.transports import TransportError, fetch_metadata, guard_target
from cloud_agent.outbound import addresses
from cloud_agent_shared.egress import SandboxNetworkError, protected_cidrs

_BLOCKS = "93.184.216.0/24, 10.20.0.0/16"
_INSIDE = "93.184.216.34"
_OUTSIDE = "93.184.217.34"
_REFUSED = "leads to a private, reserved or protected address"
_UNREADABLE = "cannot be read"


@pytest.fixture
def protected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_EGRESS_PROTECTED_CIDRS", _BLOCKS)


@pytest.fixture
def unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_EGRESS_PROTECTED_CIDRS", "93.184.216.0/24, 8.8.8.0/invalid-mask")


def _resolving_to(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET

    def getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> list[Any]:
        sockaddr = (address, port or 443, 0, 0) if family == socket.AF_INET6 else (address, port)
        return [(family, socket.SOCK_STREAM, 6, "", sockaddr)]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


# -- the one reader -------------------------------------------------------------------


def test_the_hosts_parser_reads_the_blocks_for_the_control_plane(protected) -> None:
    blocks = (ipaddress.IPv4Network("93.184.216.0/24"), ipaddress.IPv4Network("10.20.0.0/16"))
    assert protected_cidrs() == blocks
    assert net_policy.policy_from_environment().protected == blocks


@pytest.mark.parametrize("value", ["8.8.8.0/invalid-mask", "2001:db8::/32", "10.0.0.1/8"])
def test_a_value_that_does_not_parse_is_refused_whole_never_read_in_part(value: str) -> None:
    with pytest.raises(SandboxNetworkError, match="AGENT_EGRESS_PROTECTED_CIDRS"):
        protected_cidrs({"AGENT_EGRESS_PROTECTED_CIDRS": f"93.184.216.0/24, {value}"})


# -- the start ------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("background", [True, False], ids=["control-plane", "relay"])
async def test_nothing_starts_with_a_value_that_does_not_parse(
    monkeypatch: pytest.MonkeyPatch, unreadable, background: bool
) -> None:
    async def no_database(_dsn: str) -> None:
        raise AssertionError("the database was opened")

    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(lifespan_module, "create_database_pool", no_database)

    with pytest.raises(SandboxNetworkError, match="AGENT_EGRESS_PROTECTED_CIDRS="):
        async with lifespan_module.lifespan(FastAPI(), background=background):
            pass


def test_the_deployment_stops_before_it_replaces_anything(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], unreadable
) -> None:
    async def wait(**_kwargs: Any) -> bool:
        raise AssertionError("the hosts were waited for")

    monkeypatch.setattr(deploy_readiness, "wait_for_shared_live", wait)

    assert deploy_readiness.main(["--expected-deployment-sha", "a" * 40]) == 1
    assert "ERROR: AGENT_EGRESS_PROTECTED_CIDRS='8.8.8.0/invalid-mask'" in capsys.readouterr().err


# -- the MCP policy -------------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        _INSIDE,
        # The same address in the IPv6 forms a translator or tunnel delivers.
        "::ffff:93.184.216.34",
        "64:ff9b::5db8:d822",
        "2002:5db8:d822::1",
        # A private block the deployment protects, with private targets allowed.
        "10.20.0.5",
    ],
)
@pytest.mark.parametrize("allow_private", ["true"])
def test_the_mcp_policy_refuses_a_protected_block_whatever_it_opens(
    protected, monkeypatch: pytest.MonkeyPatch, address: str, allow_private: str
) -> None:
    monkeypatch.setenv("AGENT_MCP_ALLOW_PRIVATE_TARGETS", allow_private)
    policy = net_policy.policy_from_environment()

    for widened in (policy, replace(policy, allowed_hosts=frozenset({"mcp.example"}))):
        with pytest.raises(addresses.EndpointRejected, match=_REFUSED):
            addresses.check_addresses("mcp.example", [_OUTSIDE, address], widened)


@pytest.mark.parametrize(
    ("address", "rule"),
    [
        (_INSIDE, "in a range this deployment protects (93.184.216.0/24)"),
        ("10.1.2.3", "a private or loopback address (10.0.0.0/8)"),
        ("169.254.169.254", "in a range this platform never dials (169.254.0.0/16)"),
    ],
)
def test_every_refused_address_is_answered_in_the_same_words(
    protected, address: str, rule: str
) -> None:
    """The rule that matched is the cause alone, which a traceback in the log shows."""
    with pytest.raises(addresses.EndpointRejected) as refused:
        addresses.check_addresses("mcp.example", [address], net_policy.policy_from_environment())
    assert str(refused.value) == (
        "mcp.example leads to a private, reserved or protected address, which this deployment "
        "does not dial. Use the server's public URL."
    )
    assert str(refused.value.__cause__) == f"{address} is {rule}"


def test_an_address_outside_the_blocks_is_still_dialled(protected) -> None:
    policy = net_policy.policy_from_environment()
    assert addresses.check_addresses("mcp.example", [_OUTSIDE], policy) == (_OUTSIDE,)


def test_blocks_the_control_plane_cannot_read_refuse_every_dial(unreadable) -> None:
    policy = net_policy.policy_from_environment()
    with pytest.raises(addresses.EndpointRejected, match=_UNREADABLE):
        addresses.check_addresses("mcp.example", [_OUTSIDE], policy)


def test_a_host_built_without_a_policy_still_refuses_the_blocks(protected) -> None:
    with pytest.raises(addresses.EndpointRejected, match=_REFUSED):
        addresses.check_addresses("mcp.example", [_INSIDE], McpHost()._policy())


# -- every request built from it ------------------------------------------------------


def _never_sent(request: httpx.Request) -> httpx.Response:
    pytest.fail(f"a request reached {request.url} although the policy refuses it")


async def test_mcp_traffic_to_a_protected_block_is_refused(protected, monkeypatch) -> None:
    _resolving_to(monkeypatch, _INSIDE)
    with pytest.raises(TransportError, match=_REFUSED):
        await guard_target("https://mcp.example/mcp", net_policy.policy_from_environment())


async def test_an_oauth_metadata_document_there_is_never_fetched(protected, monkeypatch) -> None:
    _resolving_to(monkeypatch, "::ffff:93.184.216.34")
    with pytest.raises(TransportError, match=_REFUSED):
        await fetch_metadata(
            "https://auth.example/.well-known/oauth-authorization-server",
            policy=net_policy.policy_from_environment(),
            client=httpx.AsyncClient(transport=httpx.MockTransport(_never_sent)),
        )


async def test_a_registration_endpoint_there_is_never_posted_to(protected, monkeypatch) -> None:
    _resolving_to(monkeypatch, _INSIDE)
    with pytest.raises(Refused, match=_REFUSED):
        await oauth_authorization.post_json(
            "https://auth.example/register",
            {"client_name": "Cloud Agent"},
            policy=net_policy.policy_from_environment(),
        )


async def test_a_token_endpoint_there_is_never_sent_a_code(protected, monkeypatch) -> None:
    _resolving_to(monkeypatch, _INSIDE)
    request = oauth.TokenRequest(
        url="https://auth.example/token",
        data={"grant_type": "authorization_code", "code": "code"},
        client=oauth.ClientIdentity(client_id="client", registration="preregistered"),
    )
    with pytest.raises(TransportError, match=_REFUSED):
        await mcp_authorization._post_form(request, policy=net_policy.policy_from_environment())


# -- the other two checks -------------------------------------------------------------


async def test_a_model_connection_answering_in_any_form_inside_a_block_is_refused(
    protected,
) -> None:
    async def resolve(_host: str, _port: int) -> list[str]:
        return [_OUTSIDE, "::ffff:93.184.216.34"]

    with pytest.raises(CheckStop) as stop:
        await guard_base_url("https://provider.example/v1", resolve=resolve)
    assert stop.value.category == "blocked_address"


async def test_an_ssh_server_is_not_checked_against_blocks_nobody_could_read(unreadable) -> None:
    """An entry that did not parse was skipped, which protected less than the value said."""
    with pytest.raises(CheckFailed) as failed:
        await resolve_public_ipv4(_OUTSIDE)
    assert failed.value.error == "failed"


def test_an_ssh_address_is_not_saved_against_blocks_nobody_could_read(unreadable) -> None:
    with pytest.raises(ValueError, match="protected ranges are corrected"):
        _address(_OUTSIDE)

"""Each client's abuse limits and audit address are its own behind the shipped edge.

Behind the edge, every request reached the control plane from one address,
the edge's, and the per-address abuse limits keyed on it: a handful of junk
sign-ins, mails or codes from anyone closed them for everyone. The edge now
derives each client's address and writes it into ``X-Forwarded-For``, the
control plane believes that header from the edge alone, and an address that
is still a proxy's keys no window anyone could fill.
"""

from __future__ import annotations

import logging
import threading
import time
from types import SimpleNamespace

import pytest
from starlette.datastructures import Headers

from cloud_agent.api import _local_auth, deps
from cloud_agent.api._local_auth import UNRESOLVED_SHARE, address_windows, client_bucket
from cloud_agent.api.client_address import EdgePeers, is_local
from cloud_agent.api.deps import get_client_ip

_EDGE = "172.18.0.5"
_GATEWAY = "172.18.0.1"
_CLIENT = "198.51.100.7"


def _request(peer: str, *forwarded: str) -> SimpleNamespace:
    return SimpleNamespace(
        headers=Headers(raw=[(b"x-forwarded-for", entry.encode()) for entry in forwarded]),
        client=SimpleNamespace(host=peer),
    )


class _Resolver:
    """The deployment's resolver: what the edge's name answers, and who asked."""

    def __init__(self, *addresses: str, missing: bool = False) -> None:
        self.addresses = frozenset(addresses)
        self.missing = missing
        self.asked: list[str] = []

    def __call__(self, name: str) -> frozenset[str]:
        self.asked.append(name)
        if self.missing:
            raise OSError("no such host")
        return self.addresses


@pytest.fixture
def resolver(monkeypatch) -> _Resolver:
    """The edge resolves to ``_EDGE``, already looked up; trust is off."""
    monkeypatch.delenv(deps.ENV_TRUST_PROXY_HEADERS, raising=False)
    found = _Resolver(_EDGE)
    peers = EdgePeers(resolve=found)
    peers.refresh()
    found.asked.clear()
    monkeypatch.setattr(deps, "EDGE", peers)
    monkeypatch.setattr(_local_auth, "_collapse_reported", False)
    return found


def test_the_edge_is_believed_without_any_setting(resolver):
    assert get_client_ip(_request(_EDGE, _CLIENT)) == _CLIENT
    assert client_bucket(_request(_EDGE, _CLIENT)) == _CLIENT


def test_only_the_edges_entry_is_believed(resolver):
    """The edge overwrites the header, so its rightmost entry is the edge's own."""
    assert get_client_ip(_request(_EDGE, "203.0.113.50", _CLIENT)) == _CLIENT


@pytest.mark.parametrize(
    "peer",
    [
        # A host's tunnel or a process on this machine, through the published port.
        _GATEWAY,
        # Another container on the deployment's network, such as the web app's server.
        "172.18.0.9",
        "127.0.0.1",
    ],
)
def test_anything_else_that_reaches_the_api_chooses_no_address(resolver, peer):
    assert get_client_ip(_request(peer, _CLIENT)) == peer
    assert client_bucket(_request(peer, _CLIENT)) is None


def test_a_public_peer_is_recorded_as_itself_and_never_looked_up(resolver):
    assert get_client_ip(_request("203.0.113.9", _CLIENT)) == "203.0.113.9"
    assert client_bucket(_request("203.0.113.9", _CLIENT)) == "203.0.113.9"
    assert resolver.asked == []


def test_without_an_edge_nobody_is_believed(monkeypatch):
    monkeypatch.delenv(deps.ENV_TRUST_PROXY_HEADERS, raising=False)
    absent = EdgePeers(resolve=_Resolver(missing=True))
    absent.refresh()
    monkeypatch.setattr(deps, "EDGE", absent)

    assert get_client_ip(_request(_EDGE, _CLIENT)) == _EDGE


def test_trust_believes_every_peer(resolver, monkeypatch):
    """For a proxy of the deployment's own that is the only way to the API."""
    monkeypatch.setenv(deps.ENV_TRUST_PROXY_HEADERS, "true")

    assert get_client_ip(_request(_GATEWAY, _CLIENT)) == _CLIENT


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "172.31.255.254",
        "192.168.1.20",
        "169.254.1.1",
        "::1",
        "fd00::7",
        "fe80::1",
        "::ffff:10.1.2.3",
    ],
)
def test_a_loopback_private_or_link_local_address_keys_no_window(resolver, address):
    assert is_local(address)
    assert client_bucket(_request(address)) is None
    assert address_windows(_request(address), ("login_ip", 3600, 20)) == []


def test_a_local_address_shares_one_wide_window_where_asked(resolver):
    """For limits on what can be spread over many accounts, mailboxes or numbers."""
    windows = (("mail_ip", 3600, 10), ("phone_send_ip_day", 86400, 100))

    assert address_windows(_request("172.18.0.5"), *windows, shared=True) == [
        ("mail_ip_unresolved", "", 3600, 10 * UNRESOLVED_SHARE),
        ("phone_send_ip_day_unresolved", "", 86400, 100 * UNRESOLVED_SHARE),
    ]
    assert address_windows(_request("198.51.100.7"), *windows, shared=True) == [
        ("mail_ip", "198.51.100.7", 3600, 10),
        ("phone_send_ip_day", "198.51.100.7", 86400, 100),
    ]


@pytest.mark.parametrize("address", ["198.51.100.7", "203.0.113.9", "8.8.8.8", "2001:db8::7"])
def test_a_clients_own_address_keys_its_windows(resolver, address):
    bucket = client_bucket(_request(address))

    assert not is_local(address)
    assert bucket is not None
    assert address_windows(_request(address), ("login_ip", 3600, 20)) == [
        ("login_ip", bucket, 3600, 20)
    ]


def test_a_believed_header_naming_a_local_address_keys_no_window(resolver):
    """A front that reported no client leaves the edge with its own private address."""
    assert client_bucket(_request(_EDGE, _GATEWAY)) is None


def test_a_request_with_no_address_still_answers_unknown(resolver):
    request = SimpleNamespace(headers=Headers(), client=None)

    assert client_bucket(request) == "unknown"


def test_collapsed_addresses_are_reported_once(resolver, caplog):
    with caplog.at_level(logging.WARNING, logger=_local_auth.logger.name):
        client_bucket(_request(_GATEWAY))
        client_bucket(_request("10.0.0.9"))

    reports = [record for record in caplog.records if "collapsed" in record.getMessage()]
    assert len(reports) == 1


def test_the_edges_name_is_resolved_off_the_request_path():
    """A lookup never waits: the first one starts a refresh and answers from none."""
    started = threading.Event()
    release = threading.Event()

    def slow(name: str) -> frozenset[str]:
        started.set()
        release.wait(5)
        return frozenset({_EDGE})

    peers = EdgePeers(resolve=slow)

    assert peers.include(_EDGE) is False
    assert started.wait(5)
    assert peers.include(_EDGE) is False, "one refresh at a time, and no wait for it"
    release.set()
    deadline = time.monotonic() + 5
    while not peers.include(_EDGE) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert peers.include(_EDGE) is True


def test_a_stale_answer_is_resolved_again():
    """A restarted edge may come back on another address."""
    clock = [1000.0]
    found = _Resolver(_EDGE)
    peers = EdgePeers(resolve=found, refresh_s=30.0, clock=lambda: clock[0])
    peers.refresh()
    found.addresses = frozenset({"172.18.0.6"})

    assert peers.include("172.18.0.6") is False
    clock[0] += 31.0
    peers.include("172.18.0.6")
    # The refresh runs in a thread of its own; give it a moment.
    for _ in range(500):
        if peers.include("172.18.0.6"):
            break
        time.sleep(0.01)

    assert peers.include("172.18.0.6") is True
    assert peers.include(_EDGE) is False
    assert found.asked == ["edge", "edge"]

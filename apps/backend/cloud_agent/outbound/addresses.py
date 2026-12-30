"""What a connection may dial.

Every address a name resolves to is checked, and the dial is pinned to the
checked ones. Private space is closed unless the deployment opens it; the
metadata services and ``AGENT_EGRESS_PROTECTED_CIDRS`` are never opened.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import threading
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from cloud_agent.outbound.network_failure import network_failure
from cloud_agent_shared.egress import PROTECTED_CIDRS_ENV, SandboxNetworkError, protected_cidrs

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: The addresses each name was validated at in the current task, for the dial that follows. Task-local,
#: so one request's pin never becomes another's destination, and keyed by every spelling the dialler
#: might use.
_ACTIVE_PINS: ContextVar[Mapping[str, tuple[str, ...]] | None] = ContextVar(
    "dial_pins", default=None
)

#: Whose names the current task looks up. A child task inherits it, so an authenticated request's
#: whole work counts as its owner's; ``None`` is the deployment's own.
_LOOKING_UP_FOR: ContextVar[str | None] = ContextVar("looking_up_for", default=None)

_Address = ipaddress.IPv4Address | ipaddress.IPv6Address


def _networks(*blocks: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    return tuple(ipaddress.ip_network(block) for block in blocks)


#: Always refused, whatever the policy says. Link-local covers the IPv4 metadata services; AWS's
#: (``fd00:ec2::254``) and Google Cloud's (``fd20:ce::254``) IPv6 ones sit in unique-local space,
#: and Azure's WireServer (``168.63.129.16``) on a public address, so each is named.
ALWAYS_BLOCKED_NETWORKS = _networks(
    "169.254.0.0/16",
    "168.63.129.16/32",
    "fd00:ec2::254/128",
    "fd20:ce::254/128",
    "fe80::/10",
    "::/128",
    "ff00::/8",
    "224.0.0.0/4",
    "240.0.0.0/4",
    "0.0.0.0/8",
    "100.64.0.0/10",
)

#: Refused unless the deployment widens the policy.
PRIVATE_NETWORKS = _networks(
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "127.0.0.0/8",
    "::1/128",
    "fc00::/7",
    # IETF protocol assignments, documentation and benchmarking, which some networks and fake-IP
    # resolvers use as private space.
    "192.0.0.0/24",
    "192.0.2.0/24",
    "198.18.0.0/15",
    "198.51.100.0/24",
    "203.0.113.0/24",
    # Site-local, and local-use NAT64, whose embedded IPv4 address only its operator can locate.
    "fec0::/10",
    "64:ff9b:1::/48",
)

#: The well-known NAT64 prefix, delivered to the IPv4 address in the last 32 bits.
_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")

#: The IPv4-compatible form, delivered the same way. ``::`` and ``::1`` share the prefix but are
#: checked as themselves.
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")


class UncheckedTarget(OSError):
    """A name nothing in this task validated was about to be dialled.

    Falling back to the resolver is exactly the lookup a rebinding name waits for.
    """


class EndpointRejected(ValueError):
    """Raised when an address may not be dialled, with an actionable reason."""

    def __init__(self, message: str, *, kind: str = "blocked_target") -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class EgressPolicy:
    """One deployment's answer to "what may a connection reach"."""

    allow_private: bool = False
    allow_plain_http: bool = False
    #: Refused as ALWAYS_BLOCKED_NETWORKS are: nothing opens them.
    protected: tuple[ipaddress.IPv4Network, ...] = ()
    #: The protected blocks could not be read, so every address is refused.
    protection_unreadable: bool = False

    @property
    def schemes(self) -> tuple[str, ...]:
        """The URL schemes this policy accepts."""
        return ("http", "https") if self.allow_plain_http else ("https",)


@dataclass(frozen=True)
class NormalizedEndpoint:
    """A validated endpoint: the URL as it will be dialled, and its origin."""

    url: str
    scheme: str
    host: str
    port: int
    origin: str
    path: str


def normalize_url(raw: str) -> NormalizedEndpoint:
    """Parse a URL into the shape the policy checks, with no network work."""
    candidate = (raw or "").strip()
    if not candidate:
        raise EndpointRejected("a connection needs a URL", kind="unreachable")
    try:
        parts = urlsplit(candidate)
    except ValueError as exc:
        raise EndpointRejected(f"that URL cannot be parsed: {exc}") from exc
    if not parts.scheme or not parts.hostname:
        raise EndpointRejected("that URL needs a scheme and a host")
    if parts.username or parts.password:
        # They would be replayed into logs, the database and error messages.
        raise EndpointRejected("put the credential in the connection's auth settings, not the URL")
    try:
        port = parts.port
    except ValueError as exc:
        raise EndpointRejected(f"that URL has an invalid port: {exc}") from exc
    scheme = parts.scheme.lower()
    host = parts.hostname.lower()
    # ``hostname`` omits an IPv6 literal's brackets.
    authority_host = f"[{host}]" if ":" in host else host
    netloc = authority_host if port is None else f"{authority_host}:{port}"
    path = parts.path or "/"
    url = urlunsplit((scheme, netloc, path, parts.query, ""))
    try:
        # What the HTTP client cannot send: a control character, a bad international name, or a
        # URL of excessive length. Reading the host decodes its name.
        _ = httpx.URL(url).host
    except (httpx.InvalidURL, ValueError) as exc:
        raise EndpointRejected("that URL cannot be used for a request") from exc
    return NormalizedEndpoint(
        url=url,
        scheme=scheme,
        host=host,
        port=port or (443 if scheme == "https" else 80),
        origin=f"{scheme}://{netloc}",
        path=path,
    )


def _delivered_to(address: _Address) -> tuple[_Address, ...]:
    """Every address a packet to ``address`` can end up at, itself included.

    IPv4-mapped, IPv4-compatible, NAT64, 6to4 and Teredo forms carry an IPv4 address
    for a translator or tunnel: ``64:ff9b::7f00:1`` can reach loopback.
    """
    if not isinstance(address, ipaddress.IPv6Address):
        return (address,)
    embedded: list[ipaddress.IPv4Address] = []
    if address.ipv4_mapped is not None:
        embedded.append(address.ipv4_mapped)
    if address in _IPV4_COMPATIBLE and int(address) > 1:
        embedded.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    if address in _NAT64_WELL_KNOWN:
        embedded.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    if address.sixtofour is not None:
        embedded.append(address.sixtofour)
    if address.teredo is not None:
        embedded.extend(address.teredo)
    return (address, *embedded)


def _blocked_reason(
    address: _Address,
    *,
    allow_private: bool,
    protected: tuple[ipaddress.IPv4Network, ...],
) -> str | None:
    # ``in`` is false across IP versions.
    for network in ALWAYS_BLOCKED_NETWORKS:
        if address in network:
            return f"{address} is in a range this platform never dials ({network})"
    for block in protected:
        if address in block:
            return f"{address} is in a range this deployment protects ({block})"
    if allow_private:
        return None
    for network in PRIVATE_NETWORKS:
        if address in network:
            return f"{address} is a private or loopback address ({network})"
    return None


def check_addresses(
    host: str,
    addresses: Iterable[str],
    policy: EgressPolicy,
) -> tuple[str, ...]:
    """Refuse a host unless every address it resolved to is allowed, and pin them for this task's dial."""
    resolved = tuple(addresses)
    if not resolved:
        raise EndpointRejected(f"{host} did not resolve to any address", kind="unreachable")
    if policy.protection_unreadable:
        raise EndpointRejected(
            f"this deployment's protected address ranges ({PROTECTED_CIDRS_ENV}) cannot be "
            "read, so it dials nothing until its operator corrects them"
        )
    for raw in resolved:
        try:
            address = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise EndpointRejected(f"{host} resolved to something that is not an address") from exc
        for candidate in _delivered_to(address):
            reason = _blocked_reason(
                candidate, allow_private=policy.allow_private, protected=policy.protected
            )
            if reason is not None:
                # One wording for every refusal. The rule that matched is the cause, for the log.
                raise EndpointRejected(
                    f"{host} leads to a private, reserved or protected address, which this "
                    "deployment never dials. Use the server's public URL."
                ) from ValueError(reason)
    _pin(host, resolved)
    return resolved


def dial_spellings(host: str) -> tuple[str, ...]:
    """Every spelling of ``host`` a dialler might ask for: as typed, and UTS-46 encoded."""
    candidate = host.strip().strip(".").lower()
    if not candidate:
        return ()
    encoded = _encoded_host(candidate)
    return (candidate,) if encoded in (None, candidate) else (candidate, encoded)


def _encoded_host(host: str) -> str | None:
    """The form the connection layer dials, asked of httpx itself.

    ``str.encode("idna")`` is the 2003 encoding: it maps ``faß.example`` to
    ``fass.example``, while httpx and anyio dial ``xn--fa-hia.example``.
    """
    import httpx

    try:
        return httpx.URL(f"https://{host}/").raw_host.decode("ascii").lower()
    except Exception:
        return None


def dial_host(host: str) -> str:
    """The host to hand the resolver: ``getaddrinfo`` would encode a unicode name differently."""
    spellings = dial_spellings(host)
    return spellings[-1] if spellings else host


def _pin(host: str, addresses: tuple[str, ...]) -> None:
    """Record every checked address, so a dual-stack dial can fall back to the next one."""
    pins = dict.fromkeys(dial_spellings(host), addresses)
    _ACTIVE_PINS.set({**(_ACTIVE_PINS.get() or {}), **pins})


def pinned_addresses(host: str) -> tuple[str, ...]:
    """The addresses ``host`` was validated at in this task, if it was."""
    pins = _ACTIVE_PINS.get() or {}
    for spelling in dial_spellings(host):
        if spelling in pins:
            return pins[spelling]
    return ()


def validate_endpoint(raw: str, policy: EgressPolicy) -> NormalizedEndpoint:
    """Validate a URL, its scheme against ``policy`` and its host name, without resolving it."""
    endpoint = normalize_url(raw)
    if endpoint.scheme not in policy.schemes:
        allowed = ", ".join(policy.schemes)
        raise EndpointRejected(f"{endpoint.scheme} is not allowed here; use one of: {allowed}")
    if not _is_resolvable_name(endpoint.host):
        raise EndpointRejected("that URL's host is not a valid name", kind="unreachable")
    return endpoint


def _is_resolvable_name(host: str) -> bool:
    """Whether ``getaddrinfo`` can be asked for ``host``.

    It raises ``UnicodeError``, not ``OSError``, for a name with an empty label or one
    over 63 characters. ``dial_host`` strips the outer dots, so those are checked here.
    """
    if ":" in host:
        return True
    if host.startswith(".") or host.endswith(".."):
        return False
    try:
        dial_host(host).encode("idna")
    except UnicodeError:
        return False
    return True


#: Lookups of names that users choose. Such a lookup keeps its thread until the resolver gives up,
#: so these have threads of their own, and the service's other lookups do not wait for them.
#: Sixty-four is how many requests the MCP relay lets one chat have open.
_LOOKUPS = ThreadPoolExecutor(max_workers=64, thread_name_prefix="name-lookup")
#: Of them, how many one owner's lookups may hold, so that names which never answer do not take
#: every thread from the others.
OWNER_MAX_LOOKUPS = 16


class _OwnerLookups:
    """How many lookups each owner has. One counts until its thread is free, however many left."""

    def __init__(self) -> None:
        """Start with none."""
        self._lock = threading.Lock()  # A lookup ends on its own thread.
        self._running: Counter[str] = Counter()

    def begin(self, owner: str) -> None:
        """Count one more, or refuse it as a lookup that failed for now."""
        with self._lock:
            if self._running[owner] >= OWNER_MAX_LOOKUPS:
                raise socket.gaierror(
                    socket.EAI_AGAIN, "this account already has as many name lookups as it may"
                )
            self._running[owner] += 1

    def end(self, owner: str, _job: Future[list[Any]] | None = None) -> None:
        """Count one less."""
        with self._lock:
            self._running[owner] -= 1
            if not self._running[owner]:
                del self._running[owner]


_OWNER_LOOKUPS = _OwnerLookups()


def look_up_for(owner: str) -> None:
    """Count this task's lookups from here on as ``owner``'s. Set where a request is let in."""
    _LOOKING_UP_FOR.set(owner)


def _submitted(host: str, port: int | None, type: int) -> Future[list[Any]]:
    """The lookup, given to a thread and counted as its owner's until that thread is free."""
    owner = _LOOKING_UP_FOR.get()
    if owner is None:
        return _LOOKUPS.submit(socket.getaddrinfo, host, port, type=type)
    _OWNER_LOOKUPS.begin(owner)
    try:
        job = _LOOKUPS.submit(socket.getaddrinfo, host, port, type=type)
    except BaseException:
        _OWNER_LOOKUPS.end(owner)
        raise
    job.add_done_callback(partial(_OWNER_LOOKUPS.end, owner))
    return job


@dataclass(eq=False)
class _Lookup:
    """One lookup, its answer for the event loop, and how many wait for it."""

    job: Future[list[Any]]
    answer: asyncio.Future[list[Any]]
    waiting: int = 0


_looking_up: dict[tuple[object, ...], _Lookup] = {}


async def look_up(host: str, port: int | None, *, type: int = 0) -> list[Any]:
    """``getaddrinfo`` for a name a user chose. All who ask while it runs share one lookup.

    One that has no thread yet is dropped once nobody waits for it, so that names whose
    askers have given up do not hold up later ones. Past :data:`OWNER_MAX_LOOKUPS` of the task's
    owner (:func:`look_up_for`), a new one fails with :class:`OSError` at once.
    """
    key = (asyncio.get_running_loop(), host, port, type)  # A future serves one loop.
    lookup = _looking_up.get(key)
    if lookup is None:
        job = _submitted(host, port, type)
        lookup = _looking_up[key] = _Lookup(job, asyncio.wrap_future(job))
        lookup.answer.add_done_callback(partial(_looked_up, key))
    lookup.waiting += 1
    try:
        # Shielded, so that a caller who gives up does not cancel it for the others.
        return await asyncio.shield(lookup.answer)
    finally:
        lookup.waiting -= 1
        if not lookup.waiting and lookup.job.cancel():  # False once it runs.
            del _looking_up[key]


def _looked_up(key: tuple[object, ...], answer: asyncio.Future[list[Any]]) -> None:
    if answer.cancelled():
        return  # ``look_up`` dropped it.
    del _looking_up[key]
    # Read here too: if everyone gave up, asyncio would log the failure as an error.
    answer.exception()


async def resolve_checked(endpoint: NormalizedEndpoint, policy: EgressPolicy) -> tuple[str, ...]:
    """Resolve ``endpoint`` as it will be dialled, check every address and pin them.

    Raises :class:`EndpointRejected` when the policy refuses an address, and
    :class:`OSError` when the lookup fails; either way nothing has been sent.
    """
    infos = await look_up(dial_host(endpoint.host), endpoint.port)
    # In the resolver's order, once each.
    addresses = dict.fromkeys(str(info[4][0]) for info in infos)
    return check_addresses(endpoint.host, addresses, policy)


async def checked_endpoint(
    url: str, policy: EgressPolicy, *, origin: str | None = None
) -> NormalizedEndpoint:
    """Validate a URL and every address it resolves to before anything dials it.

    ``origin`` binds the target to the one a credential belongs to. Raises
    :class:`EndpointRejected`, also when the name cannot be looked up.
    """
    endpoint = validate_endpoint(url, policy)
    if origin is not None and endpoint.origin != origin:
        raise EndpointRejected(
            f"{endpoint.origin} is not the origin this connection's credential belongs to"
        )
    try:
        await resolve_checked(endpoint, policy)
    except OSError as exc:
        raise EndpointRejected(
            f"{endpoint.host} could not be resolved: {network_failure(exc)}", kind="unreachable"
        ) from exc
    return endpoint


def protected_policy(
    *, allow_private: bool = False, allow_plain_http: bool = False
) -> EgressPolicy:
    """A policy that also refuses the deployment's protected blocks, or everything if unreadable."""
    policy = EgressPolicy(allow_private=allow_private, allow_plain_http=allow_plain_http)
    try:
        return replace(policy, protected=protected_cidrs())
    except SandboxNetworkError:
        return replace(policy, protection_unreadable=True)

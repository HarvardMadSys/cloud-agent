"""Resolve the sandbox manager that owns a retained chat group, from its host's row alone.

There is deliberately no process-global fallback: a missing host fence would silently
address another machine's container. Each manager accepts a credential of its own, derived from
its host's name, so what one host learns opens no other host's sandboxes.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpcore
import httpx

from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.tls import shared_tls_context
from cloud_agent.mcp.transports import DelegatingNetworkBackend, transport_dialling_with
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent.sandbox_manager.sandbox_manager_pool import SandboxManagerPoolLease
from cloud_agent.settings import setting_env
from cloud_agent.tokens import SigningKeyMissing, sandbox_manager_token, signing_key_configured
from cloud_agent_shared.shared_protocol import SANDBOX_MANAGER_REFUSAL

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from cloud_agent.ports import HostPoolRepository

logger = get_logger(__name__)

#: Hosts a sandbox manager URL may name; empty means any. A bare hostname admits that host on any
#: scheme and port, a ``scheme://host:port`` origin exactly that origin.
ENV_SANDBOX_MANAGER_HOSTS = "AGENT_SANDBOX_MANAGER_URL_ALLOWED_HOSTS"


class SandboxManagerUrlRefused(ValueError):
    """A host reported a sandbox manager address this deployment will not talk to."""


def _origin(scheme: str, hostname: str, port: int | None) -> str:
    """Render one origin canonically, with its default port made explicit."""
    host = f"[{hostname}]" if ":" in hostname else hostname
    return f"{scheme}://{host}:{port or (443 if scheme == 'https' else 80)}"


def _allowlisted(entry: str, hostname: str, origin: str) -> bool:
    """Whether one allowlist entry admits this sandbox manager address."""
    if "://" not in entry:
        return entry.lower() == hostname
    try:
        parsed = urlsplit(entry)
        port = parsed.port
    except ValueError:
        return False  # An entry that is not an origin admits nothing.
    if parsed.hostname is None or parsed.path not in ("", "/"):
        return False
    return _origin(parsed.scheme.lower(), parsed.hostname, port) == origin


#: Addresses no sandbox manager lives at, whatever the allowlist says: link-local holds the cloud
#: metadata services, and a probe there would be a credentialed request to the control plane's own
#: instance identity. Loopback and private ranges stay allowed.
_NEVER_SANDBOX_MANAGER_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)


def _literal_address(hostname: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The address a numeric host names, in any spelling the resolver accepts, else ``None``."""
    name = hostname.rstrip(".")
    try:
        address: ipaddress.IPv4Address | ipaddress.IPv6Address = ipaddress.ip_address(name)
    except ValueError:
        try:
            # The resolver also takes shorthand ``ip_address`` refuses: "2852039166" and
            # "0xa9fea9fe" both name 169.254.169.254.
            address = ipaddress.IPv4Address(socket.inet_aton(name))
        except (OSError, ValueError):
            return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _never_sandbox_manager(host: str) -> bool:
    """Whether a numeric host is an address no sandbox manager lives at."""
    address = _literal_address(host)
    return address is not None and any(
        address in network for network in _NEVER_SANDBOX_MANAGER_NETWORKS
    )


def validate_sandbox_manager_url(url: str | None) -> str | None:
    """Return ``url`` if this deployment may send its host's sandbox manager credential there.

    **A host proposes this address, and the control plane sends it requests**, so a compromised
    host could name anything. It receives only that host's own credential. Only an http(s) origin
    is accepted: requests append a path, so a path, query, fragment or credentials would send
    them elsewhere. Never a link-local address, in any spelling, and only what the allowlist
    admits when one is configured. :class:`_ManagerNetworkBackend` checks what a *name*
    resolves to.

    Raises:
        SandboxManagerUrlRefused: Rather than dropping the address, which would look enrolled

            and silently never serve a workspace.
    """
    if url is None or not url.strip():
        return None
    candidate = url.strip()
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        raise SandboxManagerUrlRefused("sandbox_manager_url must be a valid http(s) URL") from None
    try:
        port = parsed.port
    except ValueError:
        raise SandboxManagerUrlRefused(
            f"sandbox_manager_url has an invalid port, got {candidate!r}"
        ) from None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SandboxManagerUrlRefused(
            f"sandbox_manager_url must be an http(s) URL, got {candidate!r}"
        )
    if "@" in parsed.netloc:
        raise SandboxManagerUrlRefused("sandbox_manager_url must not carry credentials")
    if (
        parsed.path not in ("", "/")
        or "?" in candidate
        or "#" in candidate
        or "\\" in candidate
        or any(character.isspace() for character in candidate)
    ):
        raise SandboxManagerUrlRefused(
            f"sandbox_manager_url must be a scheme://host:port origin with no path, query or "
            f"fragment, got {candidate!r}"
        )
    if not parsed.hostname.isprintable():
        # The resolver stops reading a host at a NUL: it would dial another than was checked.
        raise SandboxManagerUrlRefused(
            "sandbox_manager_url host must not contain control characters"
        )
    if _never_sandbox_manager(parsed.hostname):
        raise SandboxManagerUrlRefused(
            f"sandbox_manager_url host {parsed.hostname!r} is a link-local address, "
            "where no sandbox manager runs"
        )

    allowed = [
        entry.strip()
        for entry in (setting_env(ENV_SANDBOX_MANAGER_HOSTS) or "").split(",")
        if entry.strip()
    ]
    origin = _origin(parsed.scheme, parsed.hostname, port)
    if allowed and not any(_allowlisted(entry, parsed.hostname, origin) for entry in allowed):
        raise SandboxManagerUrlRefused(
            f"sandbox_manager_url {origin!r} is not in {ENV_SANDBOX_MANAGER_HOSTS}"
        )
    return candidate


def sandbox_manager_configuration_error(host: dict[str, Any] | None) -> str | None:
    """Describe an unusable sandbox manager configuration without exposing URLs or secrets."""
    if host is None:
        return (
            "The owning host is no longer registered. Restore that host's registration "
            "and sandbox manager before retrying deletion."
        )
    try:
        url = validate_sandbox_manager_url(host.get("sandbox_manager_url"))
    except SandboxManagerUrlRefused:
        return (
            "The owning host's sandbox manager URL is invalid or refused by the host allowlist. "
            "Check its advertised URL and the Sandbox manager host allowlist in Admin Settings."
        )
    if not url:
        return (
            "The owning host has not advertised a sandbox manager URL. Configure its "
            "advertised URL and send a new host heartbeat before retrying deletion."
        )
    if not signing_key_configured():
        return (
            "The control plane has no host and worker signing key, which the owning host's "
            "sandbox manager credential comes from. Restore it in Admin Settings."
        )
    return None


#: ``{host: (url, pool)}``, one connection pool per enrolled host, outliving the
#: per-request clients. Keyed by host, not by URL: a heartbeat chooses the URL, so a
#: URL-keyed dictionary would grow at the far side's will.
_POOLS: dict[str, tuple[str, httpx.AsyncClient]] = {}
_POOL_LEASES: dict[httpx.AsyncClient, SandboxManagerPoolLease] = {}
SANDBOX_MANAGER_POOL_IDLE_S = 600.0
_NEXT_POOL_SWEEP = 0.0


#: Closes in flight, held so the garbage collector cannot cancel one part-way.
_RETIRING: set[asyncio.Task[None]] = set()


def _retire(pool: httpx.AsyncClient) -> None:
    """Close a pool its host moved away from, without blocking the caller.

    An idle httpx pool never closes its own sockets.
    """
    lease = _POOL_LEASES.pop(pool, None)
    if lease is not None:
        lease.retired = True
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # pragma: no cover - every caller is async today
        return
    task = loop.create_task(lease.aclose() if lease is not None else pool.aclose())
    _RETIRING.add(task)
    task.add_done_callback(_RETIRING.discard)


def retire_sandbox_manager_hosts(hosts: Iterable[str]) -> None:
    """Forget removed hosts immediately, draining requests already in flight."""
    for host in hosts:
        _PROBE_CACHE.pop(host, None)
        cached = _POOLS.pop(host, None)
        if cached is not None:
            _retire(cached[1])


def sweep_sandbox_manager_clients() -> None:
    """Reclaim idle pools even when another process handled host removal."""
    global _NEXT_POOL_SWEEP
    now = time.monotonic()
    if now < _NEXT_POOL_SWEEP:
        return
    _NEXT_POOL_SWEEP = now + 60
    stale = [
        host
        for host, (_, pool) in _POOLS.items()
        if (lease := _POOL_LEASES[pool]).active == 0
        and now - lease.last_used >= SANDBOX_MANAGER_POOL_IDLE_S
    ]
    retire_sandbox_manager_hosts(stale)
    for host, (expires, _) in list(_PROBE_CACHE.items()):
        if expires <= now:
            _PROBE_CACHE.pop(host, None)


class _ManagerNetworkBackend(DelegatingNetworkBackend):
    """Hold a connection to the address rule before any request, and its token, goes out on it."""

    async def connect_tcp(self, host: str, port: int, *args: Any, **kwargs: Any) -> Any:
        """Dial, then refuse an answer from where no sandbox manager lives."""
        stream = await super().connect_tcp(host, port, *args, **kwargs)
        peer = stream.get_extra_info("server_addr")
        if not peer or _never_sandbox_manager(str(peer[0])):
            await stream.aclose()
            raise httpcore.ConnectError("the name resolves to where no sandbox manager runs")
        return stream


def _pool_for(host: str, url: str) -> httpx.AsyncClient:
    """Return this host's pool, replacing it when the host moved."""
    sweep_sandbox_manager_clients()
    existing = _POOLS.get(host)
    if existing is not None:
        cached_url, pool = existing
        if cached_url == url and not pool.is_closed:
            _POOL_LEASES[pool].last_used = time.monotonic()
            return pool
        # The address changed, or shutdown closed the pool under us.
        del _POOLS[host]
        _retire(pool)
    # Every borrowed call passes its own timeout.
    pool = httpx.AsyncClient(
        transport=transport_dialling_with(_ManagerNetworkBackend, verify=shared_tls_context())
    )
    _POOL_LEASES[pool] = SandboxManagerPoolLease(pool)
    _POOLS[host] = (url, pool)
    return pool


async def close_sandbox_manager_clients() -> None:
    """Close every sandbox manager pool this process opened, at shutdown; failures are swallowed."""
    global _NEXT_POOL_SWEEP
    retire_sandbox_manager_hosts(list(_POOLS))
    _PROBE_CACHE.clear()
    _NEXT_POOL_SWEEP = 0.0
    retiring = list(_RETIRING)
    if retiring:
        await asyncio.gather(*retiring, return_exceptions=True)


def _client_for(host: dict[str, Any]) -> SandboxManagerClient | None:
    """Apply current address policy before lending a credential or cached pool."""
    name = str(host.get("host") or "").strip()
    try:
        url = validate_sandbox_manager_url(host.get("sandbox_manager_url"))
    except SandboxManagerUrlRefused:
        # Host rows can predate a narrowed allowlist: a pooled connection to the host must go too.
        existing = _POOLS.pop(name, None)
        if existing is not None:
            _retire(existing[1])
        _PROBE_CACHE.pop(name, None)
        logger.warning(
            "agent_sandbox_manager_policy_refused",
            extra={"event": "agent_sandbox_manager_policy_refused", "host": name},
        )
        return None
    if not url or not name:
        return None
    try:
        token = sandbox_manager_token(host=name)
    except SigningKeyMissing:
        return None
    pool = _pool_for(name, url)
    return SandboxManagerClient(url, token, client=pool, borrow=_POOL_LEASES[pool].borrow)


def sandbox_manager_for_host(host: dict[str, Any]) -> SandboxManagerClient | None:
    """Reach a Host whose row the caller already read."""
    return _client_for(host)


async def sandbox_manager_for_attempt(
    store: HostPoolRepository | None, attempt_id: int | None
) -> SandboxManagerClient | None:
    """Resolve the enrolled host sandbox manager holding ``attempt_id``'s container."""
    if store is not None and attempt_id is not None:
        host = await store.host_for_attempt(attempt_id=attempt_id)
        if host is not None:
            return _client_for(host)
    return None


async def sandbox_manager_for_job(
    store: HostPoolRepository | None, job_id: str | None
) -> SandboxManagerClient | None:
    """Resolve the sandbox manager for a job, via its current attempt's host."""
    if store is not None and job_id:
        host = await store.host_for_job(job_id=job_id)
        if host is not None:
            return _client_for(host)
    return None


async def hydrate_shared_sandbox_manager(
    job: Mapping[str, Any],
    sandbox_manager: SandboxManagerClient | None,
) -> SandboxManagerClient | None:
    """Restore a shared group's aliases before a generic workspace request.

    Forked thread ids are database-owned aliases a restarted manager cannot know. Registering
    them never starts the container, so it needs no start fence.
    """
    sandbox = job.get("thread_sandbox")
    if not isinstance(sandbox, dict):
        return None
    if sandbox.get("state") in {"cold", "restoring"}:
        # No container to alias yet: a manager may only recreate it from the restoring turn's
        # checkpoint.
        return sandbox_manager
    if sandbox_manager is not None:
        await sandbox_manager.register_shared_sandbox(sandbox)
    return sandbox_manager


#: How long a probe result is reused: heartbeats arrive every 30 s, and probing each would tie the
#: control plane's liveness to a second service's.
SANDBOX_MANAGER_PROBE_INTERVAL_S = 60.0

#: ``{host: (monotonic_deadline, url_probed)}``
_PROBE_CACHE: dict[str, tuple[float, str]] = {}

#: Probe answers about this deployment's own configuration.
PROBE_NO_URL = "host did not advertise a sandbox manager URL"
PROBE_NO_CREDENTIAL = "control plane has no signing key for sandbox manager credentials"
PROBE_REFUSED_BY_POLICY = "sandbox manager is unavailable under the current configuration"
#: The manager answered, but does not know this deployment's credential for its host.
PROBE_CREDENTIAL_REFUSED = "the sandbox manager refused the control plane's credential"
#: What a host is told about every other probe failure.
PROBE_FAILED_FOR_HOST = (
    "the control plane could not reach or authenticate to the advertised sandbox manager; "
    "the control-plane log has the detail"
)


def refuses_credential(error: str) -> bool:
    """Whether a probe failure is a manager's own refusal of the credential, so it was reached."""
    return error.startswith(PROBE_CREDENTIAL_REFUSED)


def probe_error_for_host(error: str | None) -> str | None:
    """Reduce a probe failure to what the host that advertised the address may see.

    The full reason quotes whatever answered at an address the host chose, which would make

    the control plane an oracle for its own network. The operator reads it in the log.
    """
    if error is None or error in (PROBE_NO_URL, PROBE_NO_CREDENTIAL, PROBE_REFUSED_BY_POLICY):
        return error
    return PROBE_FAILED_FOR_HOST


async def probe_sandbox_manager(
    host: str, sandbox_manager_url: str | None, *, force: bool = False
) -> str | None:
    """Check that this deployment can use ``sandbox_manager_url``: ``None``, or a short reason.

    Until something tries it from here, nobody knows whether the address a host reports means

    anything on this machine, or whether its token matches. Re-probes once per interval per

    host, and always when the URL changes.
    """
    url = (sandbox_manager_url or "").strip()
    if not url:
        return PROBE_NO_URL

    # Revalidate even a cached successful probe after a live policy change.
    client = _client_for({"host": host, "sandbox_manager_url": url})
    if client is None:
        if not signing_key_configured():
            return PROBE_NO_CREDENTIAL
        return PROBE_REFUSED_BY_POLICY

    now = time.monotonic()
    cached = _PROBE_CACHE.get(host)
    if not force and cached is not None and cached[0] > now and cached[1] == url:
        return None

    try:
        await client.health()
    except SandboxManagerError as exc:
        _PROBE_CACHE.pop(host, None)
        # Another service or a proxy at that address may answer 401 too, in other words.
        refused = (
            exc.answered
            and exc.status_code == 401
            and SANDBOX_MANAGER_REFUSAL in (exc.log_reason or exc.message)
        )
        return f"{PROBE_CREDENTIAL_REFUSED if refused else exc.message} ({url})"
    except Exception as exc:
        _PROBE_CACHE.pop(host, None)
        return f"{type(exc).__name__}: {exc} ({url})"

    current = _POOLS.get(host)
    if current is not None and current[1] is client._client:
        _PROBE_CACHE[host] = (now + SANDBOX_MANAGER_PROBE_INTERVAL_S, url)
    return None

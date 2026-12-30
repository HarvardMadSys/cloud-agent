"""Resolve the sandbox manager that owns a retained chat group, from its host's row alone.

There is deliberately no process-global fallback: a missing host fence would silently
address another machine's container. Each manager accepts a credential of its own, derived from
its host's name, so what one host learns opens no other host's sandboxes.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlsplit

import httpx

from cloud_agent.domain.errors import Refused
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.manager_address import manager_transport, never_sandbox_manager
from cloud_agent.sandbox_manager.sandbox_commands import register_group
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent.sandbox_manager.sandbox_manager_pool import SandboxManagerPoolLease
from cloud_agent.settings import setting_env
from cloud_agent.tokens import SigningKeyMissing, sandbox_manager_token, signing_key_configured

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

logger = get_logger(__name__)

#: Hosts a sandbox manager URL may name; empty means any. A bare hostname admits that host on any
#: scheme and port, a ``scheme://host:port`` origin exactly that origin.
ENV_SANDBOX_MANAGER_HOSTS = "AGENT_SANDBOX_MANAGER_URL_ALLOWED_HOSTS"


class SandboxManagerUrlRefused(Refused):
    """A host reported a sandbox manager address this deployment will not talk to."""

    def __init__(self, message: str) -> None:
        super().__init__("invalid", "invalid_sandbox_manager_url", message)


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


def validate_sandbox_manager_url(url: str | None) -> str | None:
    """Return ``url`` if this deployment may send its host's sandbox manager credential there.

    **A host proposes this address, and the control plane sends it requests**, so a compromised
    host could name anything. It receives only that host's own credential. Only an http(s) origin
    is accepted: requests append a path, so a path, query, fragment or credentials would send
    them elsewhere. Never a link-local address, in any spelling, and only what the allowlist
    admits when one is configured. :class:`ManagerNetworkBackend` checks what a *name*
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
    if never_sandbox_manager(parsed.hostname):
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
            "Check its advertised URL and Allowed sandbox manager addresses in Admin Settings."
        )
    if not url:
        return (
            "The owning host has not advertised a sandbox manager URL. Configure its "
            "advertised URL and send a new host heartbeat before retrying deletion."
        )
    if not signing_key_configured():
        return (
            "The control plane has no server signing key, which the owning host's "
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
        _CREDENTIAL_ANSWERS.pop(host, None)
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
    for host, answer in list(_CREDENTIAL_ANSWERS.items()):
        # A refusal outlasts its deadline. A good answer ends it, or that the host is forgotten:
        # when it is removed, or was not called for SANDBOX_MANAGER_POOL_IDLE_S.
        if answer.holds_until <= now and not answer.refused:
            _CREDENTIAL_ANSWERS.pop(host, None)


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
    pool = httpx.AsyncClient(transport=manager_transport())
    _POOL_LEASES[pool] = SandboxManagerPoolLease(pool)
    _POOLS[host] = (url, pool)
    return pool


async def close_sandbox_manager_clients() -> None:
    """Close every sandbox manager pool this process opened, at shutdown; failures are swallowed."""
    global _NEXT_POOL_SWEEP
    retire_sandbox_manager_hosts(list(_POOLS))
    _PROBE_CACHE.clear()
    _CREDENTIAL_ANSWERS.clear()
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


class _WorkHosts(Protocol):
    """What this module asks of ``Storage.host_pool``."""

    async def host_for_attempt(self, *, attempt_id: int) -> dict[str, Any] | None: ...

    async def host_for_job(self, *, job_id: str) -> dict[str, Any] | None: ...


async def sandbox_manager_for_attempt(
    hosts: _WorkHosts | None, attempt_id: int | None
) -> SandboxManagerClient | None:
    """Resolve the enrolled host sandbox manager holding ``attempt_id``'s container."""
    if hosts is not None and attempt_id is not None:
        host = await hosts.host_for_attempt(attempt_id=attempt_id)
        if host is not None:
            return _client_for(host)
    return None


async def sandbox_manager_for_job(
    hosts: _WorkHosts | None, job_id: str | None
) -> SandboxManagerClient | None:
    """Resolve the sandbox manager for a job, via its current attempt's host."""
    if hosts is not None and job_id:
        host = await hosts.host_for_job(job_id=job_id)
        if host is not None:
            return _client_for(host)
    return None


def container_not_made(sandbox: Mapping[str, Any]) -> bool:
    """Whether no host has said yet that it made the group's container."""
    return sandbox.get("state") in {"provisioning", "starting"} and not sandbox.get("container_id")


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
    if container_not_made(sandbox):
        # The registration would make the container, and only a turn's own request may.
        return sandbox_manager
    if sandbox_manager is not None:
        await register_group(sandbox_manager, sandbox)
    return sandbox_manager


#: How long a probe result is reused: heartbeats arrive every 30 s, and probing each would tie the
#: control plane's liveness to a second service's.
SANDBOX_MANAGER_PROBE_INTERVAL_S = 60.0

#: ``{host: (monotonic_deadline, url_probed)}``
_PROBE_CACHE: dict[str, tuple[float, str]] = {}

#: How long a manager may take to answer whether it takes the credential.
CREDENTIAL_QUESTION_TIMEOUT_S = 3.0

#: How long a manager that gave no answer to it is not asked again.
CREDENTIAL_UNANSWERED_S = 5.0


@dataclass(frozen=True, slots=True)
class _CredentialAnswer:
    """What is known of one manager and the credential, and until when it is not asked again."""

    url: str
    refused: bool
    holds_until: float


_CREDENTIAL_ANSWERS: dict[str, _CredentialAnswer] = {}

#: ``{(host, url): question}``: the questions being asked now, for the callers that come meanwhile.
_CREDENTIAL_QUESTIONS: dict[tuple[str, str], asyncio.Task[bool]] = {}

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


async def refuses_our_credential(host: Mapping[str, Any]) -> bool:
    """Whether a host's sandbox manager refuses the credential, as it does until its update.

    A refusal is asked for again each time, so the host is served as soon as it takes the
    credential. A lost answer does not end it: a manager that then gives none still refuses. A good
    answer holds for the probe interval, and no answer for a few seconds. Callers that come while
    a manager is asked share the question.
    """
    name, url = str(host.get("host") or "").strip(), str(host.get("sandbox_manager_url") or "")
    url = url.strip()
    known = _CREDENTIAL_ANSWERS.get(name)
    if known is not None and known.url == url and known.holds_until > time.monotonic():
        return known.refused
    question = _credential_question(host, name, url)
    # A caller that goes away does not end the question for the others.
    return question is not None and await asyncio.shield(question)


def lately_refused_our_credential(host: Mapping[str, Any]) -> bool:
    """What :func:`refuses_our_credential` last found, for a caller that may not wait for it.

    A manager that is due to be asked is asked meanwhile, so the next caller knows.
    """
    name, url = str(host.get("host") or "").strip(), str(host.get("sandbox_manager_url") or "")
    url = url.strip()
    known = _CREDENTIAL_ANSWERS.get(name)
    if known is None or known.url != url or known.holds_until <= time.monotonic():
        _credential_question(host, name, url)
    return known is not None and known.url == url and known.refused


def _credential_question(host: Mapping[str, Any], name: str, url: str) -> asyncio.Task[bool] | None:
    """The question put to this manager now, or None for one that cannot be called."""
    client = _client_for(dict(host))
    if client is None:
        return None
    question = _CREDENTIAL_QUESTIONS.get((name, url))
    if question is None:
        question = asyncio.create_task(_ask_whether_refused(client, name, url))
        _CREDENTIAL_QUESTIONS[name, url] = question
        question.add_done_callback(lambda _: _CREDENTIAL_QUESTIONS.pop((name, url), None))
    return question


async def _ask_whether_refused(client: SandboxManagerClient, name: str, url: str) -> bool:
    """Ask a manager once, and remember what it answered."""
    try:
        async with asyncio.timeout(CREDENTIAL_QUESTION_TIMEOUT_S):
            await client.health()
    except Exception as exc:
        if isinstance(exc, SandboxManagerError) and exc.credential_refused:
            return _credential_refused(name, url)
        logger.warning(
            "agent_sandbox_manager_ask_failed",
            exc_info=True,
            extra={"event": "agent_sandbox_manager_ask_failed", "host": name},
        )
        # Read now: a probe may have had an answer meanwhile.
        known = _CREDENTIAL_ANSWERS.get(name)
        refused = known is not None and known.url == url and known.refused
        _remember_credential(name, url, refused=refused, for_s=CREDENTIAL_UNANSWERED_S)
        return refused
    _remember_credential(name, url, refused=False, for_s=SANDBOX_MANAGER_PROBE_INTERVAL_S)
    return False


def _remember_credential(name: str, url: str, *, refused: bool, for_s: float) -> None:
    _CREDENTIAL_ANSWERS[name] = _CredentialAnswer(url, refused, time.monotonic() + for_s)


def _credential_refused(name: str, url: str) -> bool:
    """Note a manager's refusal, which is asked for again at once."""
    _PROBE_CACHE.pop(name, None)
    _remember_credential(name, url, refused=True, for_s=0)
    return True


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
        if exc.credential_refused:
            _credential_refused(host, url)
        refused = PROBE_CREDENTIAL_REFUSED if exc.credential_refused else exc.message
        return f"{refused} ({url})"
    except Exception as exc:
        _PROBE_CACHE.pop(host, None)
        return f"{type(exc).__name__}: {exc} ({url})"

    current = _POOLS.get(host)
    if current is not None and current[1] is client._client:
        _PROBE_CACHE[host] = (now + SANDBOX_MANAGER_PROBE_INTERVAL_S, url)
        _remember_credential(host, url, refused=False, for_s=SANDBOX_MANAGER_PROBE_INTERVAL_S)
    return None

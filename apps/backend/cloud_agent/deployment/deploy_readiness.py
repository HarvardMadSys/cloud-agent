"""Deployment-time readiness for the shared-live sandbox protocol.

The deploy runs this from a one-off control-plane container before it replaces the live
one: every new-chat placement host must have heartbeated at the target commit, and every
online retained owner must have proved its sandbox manager path. Only the control plane
can answer, since it needs its host rows and its own dial with the pool credential.

A Host this control plane installed is not a placement host here: only the new control
plane rolls it forward, so waiting for it would never end. Until then it is checked like
any other retained owner, except that its sandbox manager may refuse the credential: the new
control plane gives it another. A pool of only such Hosts passes once each online one answers,
unless a Host that someone else updates was online lately: its own update may have just failed.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.domain.host_pool import HOST_DISABLED, HOST_DRAINING, HOST_ONLINE
from cloud_agent.sandbox_manager.sandbox_manager_routing import (
    probe_sandbox_manager,
    refuses_credential,
)
from cloud_agent_shared.egress import SandboxNetworkError, protected_cidrs
from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_CAPABILITY,
    shared_deployment_capability,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.ports import HostPoolRepository

    SandboxManagerProbe = Callable[..., Awaitable[str | None]]

ENV_DATABASE_URL = "AGENT_DATABASE_URL"
#: How long a silent Host that someone else updates still has to prove the target. A Host whose
#: update failed is shown as offline after a few missed heartbeats, and the deployment may be
#: repeated later that day. One that is silent for longer is taken to be retired.
_LATELY_ONLINE = timedelta(hours=24)


@dataclass(frozen=True)
class SharedLiveReadiness:
    """One readiness verdict, safe to print in deploy logs."""

    ready: bool
    detail: str
    host: str | None = None


def _heartbeat_at(row: dict[str, Any]) -> datetime | None:
    value = row.get("last_heartbeat_at")
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _follows_control_plane(row: dict[str, Any]) -> bool:
    """Whether the control plane, once it runs the target, rolls this Host forward."""
    return bool(row.get("release_follows_control_plane"))


def _host_rejection(
    row: dict[str, Any],
    *,
    not_before: datetime,
    expected_deployment_sha: str,
    required_status: str = HOST_ONLINE,
    require_idle: bool = False,
    require_target_deployment: bool = True,
    require_two_slots: bool = True,
) -> str | None:
    """Return why a host cannot be the deployment barrier, or ``None``."""
    if row.get("status") != required_status:
        return f"status is {row.get('status') or 'unset'}"
    if require_idle:
        slots_used = row.get("slots_used")
        if not isinstance(slots_used, int) or isinstance(slots_used, bool) or slots_used != 0:
            return f"host is not idle (slots_used is {slots_used!r})"
    if not bool(row.get("enrolled")):
        return "host is not enrolled"
    capabilities = row.get("capabilities")
    if not isinstance(capabilities, list) or SHARED_SANDBOX_CAPABILITY not in capabilities:
        return f"host has not advertised {SHARED_SANDBOX_CAPABILITY}"
    deployment_capability = shared_deployment_capability(expected_deployment_sha)
    if require_target_deployment and deployment_capability not in capabilities:
        return f"host has not completed target deployment {expected_deployment_sha}"
    slots = row.get("slots_total")
    if require_two_slots and (not isinstance(slots, int) or isinstance(slots, bool) or slots < 2):
        return "host has fewer than two declared slots"
    heartbeat_at = _heartbeat_at(row)
    if heartbeat_at is None:
        return "host has never heartbeated"
    if heartbeat_at < not_before:
        return "host has not heartbeated since this deployment check began"
    if not str(row.get("sandbox_manager_url") or "").strip():
        return "host reported no control-plane-reachable sandbox manager URL"
    return None


def _placement_rows(
    rows: list[dict[str, Any]],
    rows_by_host: dict[str, dict[str, Any]],
    *,
    active_host: str | None,
    draining_host: str | None,
) -> list[dict[str, Any]]:
    """The hosts that may place a new chat, and the draining host a rollout replaces."""
    if active_host is not None:
        # New chats stay on the pin, while a rollout may replace another enrolled host,
        # which must then stay draining and idle.
        placement = [
            row
            for row in rows
            if row.get("host") == active_host and not _follows_control_plane(row)
        ]
        add_draining = draining_host is not None and draining_host != active_host
    else:
        # Any online shared-live host may claim a new job, so each must be proved.
        placement = [
            row
            for row in rows
            if row.get("status") == HOST_ONLINE
            and isinstance(row.get("capabilities"), list)
            and SHARED_SANDBOX_CAPABILITY in row["capabilities"]
            and not _follows_control_plane(row)
        ]
        # The deployment fence took this host out of the online pool; its explicit name
        # is the authority to include that one draining row.
        add_draining = draining_host is not None and all(
            row.get("host") != draining_host for row in placement
        )
    if add_draining and draining_host in rows_by_host:
        placement.append(rows_by_host[draining_host])
    return placement


def _hosts_to_follow(
    rows: list[dict[str, Any]], placement_rows: list[dict[str, Any]], *, active_host: str | None
) -> set[str]:
    """The online Hosts that stand in for placement hosts in a pool of only managed Hosts."""
    if placement_rows or active_host is not None:
        return set()
    return {
        str(row["host"])
        for row in rows
        if row.get("host")
        and row.get("status") == HOST_ONLINE
        and isinstance(row.get("capabilities"), list)
        and SHARED_SANDBOX_CAPABILITY in row["capabilities"]
        and _follows_control_plane(row)
    }


def _must_prove_target(row: dict[str, Any], *, not_before: datetime) -> bool:
    """Whether a Host that is in no placement set still keeps managed Hosts from standing in.

    A Host in the middle of its own activation does not advertise shared-live, and one whose
    activation failed is offline soon after. A disabled Host lost its credential for good, and
    a server that is being released takes no more chats.
    """
    if _follows_control_plane(row) or row.get("is_being_released"):
        return False
    if row.get("status") in {HOST_ONLINE, HOST_DRAINING}:
        return True
    seen = _heartbeat_at(row) or row.get("first_seen_at")
    return (
        row.get("status") != HOST_DISABLED
        and seen is not None
        and seen >= not_before - _LATELY_ONLINE
    )


def _unproved_hosts(
    rows: list[dict[str, Any]], *, not_before: datetime, expected_deployment_sha: str
) -> SharedLiveReadiness | None:
    """Refuse to let managed Hosts stand in while another Host has to prove the target."""
    reasons = [
        f"{row.get('host') or 'unknown'!s}: "
        f"{_host_rejection(row, not_before=not_before, expected_deployment_sha=expected_deployment_sha)}"
        for row in rows
        if _must_prove_target(row, not_before=not_before)
    ]
    if not reasons:
        return None
    return SharedLiveReadiness(
        False,
        "host pool is not shared-live ready: the control plane does not update these hosts, and "
        f"they were online in the last 24 hours: {'; '.join(reasons)}",
    )


def _not_checked(rows: list[dict[str, Any]], checked: set[str]) -> list[str]:
    """Every other Host of a pool of only managed Hosts, with why it was not checked."""

    def why(row: dict[str, Any]) -> str:
        if row.get("status") != HOST_ONLINE:
            return str(row.get("status"))
        if SHARED_SANDBOX_CAPABILITY in (row.get("capabilities") or []):
            return "came online during the check"
        return f"no {SHARED_SANDBOX_CAPABILITY}"

    return [
        f"{row['host']} ({why(row)})"
        for row in rows
        if row.get("host") and str(row["host"]) not in checked and not row.get("is_being_released")
    ]


def _empty_placement_readiness(
    rows: list[dict[str, Any]],
    *,
    active_host: str | None,
    not_before: datetime,
    expected_deployment_sha: str,
) -> SharedLiveReadiness:
    """Explain why the pool has no new-chat placement host to prove."""
    if active_host is not None:
        return SharedLiveReadiness(
            False,
            f"pinned host {active_host!r} follows this release only after the control "
            "plane runs it, and no draining host proves the target",
        )
    reasons = [
        f"{row.get('host') or 'unknown'!s}: "
        f"{_host_rejection(row, not_before=not_before, expected_deployment_sha=expected_deployment_sha)}"
        for row in rows
    ]
    detail = "; ".join(reasons) if reasons else "no host is registered"
    return SharedLiveReadiness(False, f"host pool is not shared-live ready: {detail}")


def _placement_rejections(
    placement_rows: list[dict[str, Any]],
    *,
    draining_host: str | None,
    not_before: datetime,
    expected_deployment_sha: str,
) -> list[str]:
    """Reject each new-chat placement host that has not proved the target."""
    rejected: list[str] = []
    for row in placement_rows:
        host = str(row.get("host") or "unknown")
        is_draining_target = host == draining_host
        reason = _host_rejection(
            row,
            not_before=not_before,
            expected_deployment_sha=expected_deployment_sha,
            required_status=HOST_DRAINING if is_draining_target else HOST_ONLINE,
            require_idle=is_draining_target,
        )
        if reason is not None:
            rejected.append(f"{host}: {reason}")
    return rejected


def _retained_probe_rows(
    placement_rows: list[dict[str, Any]],
    rows_by_host: dict[str, dict[str, Any]],
    retained_hosts: set[str],
    following: set[str],
    rejected: list[str],
    *,
    not_before: datetime,
    expected_deployment_sha: str,
) -> list[dict[str, Any]]:
    """Add every online retained owner and ``following`` Host to the probe set, or reject it."""
    probe_rows = list(placement_rows)
    probed_hosts = {str(row.get("host")) for row in probe_rows}
    for owner in sorted(retained_hosts | following):
        owner_row = rows_by_host.get(owner)
        if owner_row is None or owner_row.get("status") != HOST_ONLINE or owner in probed_hosts:
            continue
        reason = _host_rejection(
            owner_row,
            not_before=not_before,
            expected_deployment_sha=expected_deployment_sha,
            require_target_deployment=False,
            require_two_slots=False,
        )
        if reason is not None:
            kind = "retained owner" if owner in retained_hosts else "managed host"
            rejected.append(f"{kind} {owner}: {reason}")
            continue
        probe_rows.append(owner_row)
        probed_hosts.add(owner)
    return probe_rows


async def _probe_sandbox_managers(
    probe_rows: list[dict[str, Any]],
    placement_host_names: list[str],
    rejected: list[str],
    sandbox_manager_probe: SandboxManagerProbe,
    *,
    expected_deployment_sha: str,
) -> tuple[list[str], list[str]]:
    """Dial each host's sandbox manager in order.

    Returns the hosts that answered, and those let through although they refused the credential.
    A managed host that already runs the target gets no update, so its refusal would last.
    """
    target = shared_deployment_capability(expected_deployment_sha)
    ready_hosts: list[str] = []
    let_through: list[str] = []
    for row in probe_rows:
        host = str(row.get("host") or "unknown")
        sandbox_manager_url = str(row["sandbox_manager_url"]).strip()
        sandbox_manager_error = await sandbox_manager_probe(host, sandbox_manager_url, force=True)
        if (
            sandbox_manager_error is not None
            and _follows_control_plane(row)
            and host not in placement_host_names
            and target not in row["capabilities"]
            and refuses_credential(sandbox_manager_error)
        ):
            let_through.append(host)
            continue
        if sandbox_manager_error is not None:
            rejected.append(
                f"{host}: control plane cannot use its sandbox manager: {sandbox_manager_error}"
            )
            continue
        ready_hosts.append(host)
    return ready_hosts, let_through


def _probed_host_change(
    probe_rows: list[dict[str, Any]],
    current_by_host: dict[str, dict[str, Any]],
    current_placement_names: set[str],
    *,
    draining_host: str | None,
    not_before: datetime,
    expected_deployment_sha: str,
) -> SharedLiveReadiness | None:
    """Reject a probed host whose fresh row no longer matches what was probed."""
    for row in probe_rows:
        host = str(row["host"])
        current = current_by_host.get(host)
        if current is None:
            return SharedLiveReadiness(
                False, f"host {host} disappeared while its sandbox manager was probed"
            )
        placement = host in current_placement_names
        reason = _host_rejection(
            current,
            not_before=not_before,
            expected_deployment_sha=expected_deployment_sha,
            required_status=HOST_DRAINING if host == draining_host else HOST_ONLINE,
            require_idle=host == draining_host,
            require_target_deployment=placement,
            require_two_slots=placement,
        )
        if reason is not None:
            return SharedLiveReadiness(
                False,
                f"host {host} changed while its sandbox manager was probed: {reason}",
            )
        if (
            str(current.get("sandbox_manager_url") or "").strip()
            != str(row.get("sandbox_manager_url") or "").strip()
        ):
            return SharedLiveReadiness(
                False,
                f"host {host} changed sandbox manager URL while its previous sandbox manager was probed",
            )
    return None


async def _recheck_after_probes(
    store: HostPoolRepository,
    probe_rows: list[dict[str, Any]],
    placement_host_names: list[str],
    *,
    active_host: str | None,
    retained_hosts: set[str],
    draining_host: str | None,
    not_before: datetime,
    expected_deployment_sha: str,
) -> tuple[SharedLiveReadiness | None, list[dict[str, Any]]]:
    """Re-read the pool and reject any placement change made during the probes."""
    (
        current_rows,
        current_active_host,
        _,
        current_retained_hosts,
    ) = await store.deployment_runner_pool()
    current_by_host = {str(row.get("host")): row for row in current_rows if row.get("host")}
    if current_active_host != active_host or set(current_retained_hosts) != set(retained_hosts):
        return (
            SharedLiveReadiness(
                False,
                "host placement or retained ownership changed while sandbox managers were probed",
            ),
            current_rows,
        )
    current_placement_names = {
        str(row["host"])
        for row in _placement_rows(
            current_rows, current_by_host, active_host=active_host, draining_host=draining_host
        )
    }
    if current_placement_names != set(placement_host_names):
        return (
            SharedLiveReadiness(
                False,
                "new-chat placement changed while sandbox managers were probed",
            ),
            current_rows,
        )
    if not current_placement_names:
        unproved = _unproved_hosts(
            current_rows, not_before=not_before, expected_deployment_sha=expected_deployment_sha
        )
        if unproved is not None:
            return unproved, current_rows
    changed = _probed_host_change(
        probe_rows,
        current_by_host,
        current_placement_names,
        draining_host=draining_host,
        not_before=not_before,
        expected_deployment_sha=expected_deployment_sha,
    )
    return changed, current_rows


def _ready_verdict(
    ready_hosts: list[str],
    placement_host_names: list[str],
    let_through: list[str],
    current_rows: list[dict[str, Any]],
    *,
    expected_deployment_sha: str,
) -> SharedLiveReadiness:
    """Describe the successful barrier for the deploy log."""
    if placement_host_names:
        parts = [
            f"new-chat placement hosts {', '.join(placement_host_names)} completed target "
            f"deployment {expected_deployment_sha}, sent fresh {SHARED_SANDBOX_CAPABILITY} "
            "heartbeats, and their sandbox_managers answered"
        ]
    else:
        parts = [
            "no host proves the target before activation, because the control plane updates "
            "every online host itself"
        ]
    others = sorted(set(ready_hosts) - set(placement_host_names))
    if others:
        kind = "compatible retained owners also" if placement_host_names else "managed hosts"
        parts.append(f"{kind} answered: {', '.join(others)}")
    if let_through:
        parts.append(
            "let through although they refused the control plane's credential, because their "
            f"update gives them the new one: {', '.join(let_through)}"
        )
    following_hosts = sorted(
        str(row["host"])
        for row in current_rows
        if row.get("host")
        and row.get("status") == HOST_ONLINE
        and _follows_control_plane(row)
        and str(row["host"]) not in placement_host_names
    )
    if following_hosts:
        parts.append(
            "the control plane rolls its managed hosts forward after activation: "
            + ", ".join(following_hosts)
        )
    not_checked = (
        [] if placement_host_names else _not_checked(current_rows, {*ready_hosts, *let_through})
    )
    if not_checked:
        parts.append(f"not checked: {', '.join(not_checked)}")
    return SharedLiveReadiness(
        True, "; ".join(parts), host=ready_hosts[0] if ready_hosts else let_through[0]
    )


async def shared_live_readiness(
    store: HostPoolRepository,
    *,
    not_before: datetime,
    expected_deployment_sha: str,
    draining_host: str | None = None,
    sandbox_manager_probe: SandboxManagerProbe = probe_sandbox_manager,
) -> SharedLiveReadiness:
    """Require a fresh capability heartbeat and an authoritative sandbox manager dial.

    A recent row could be the previous runner generation's: only a heartbeat after

    ``not_before`` proves the process live now.
    """
    expected_deployment_sha = expected_deployment_sha.strip()
    if not expected_deployment_sha:
        return SharedLiveReadiness(False, "target deployment SHA is empty")
    if draining_host is not None:
        draining_host = draining_host.strip()
        if not draining_host:
            return SharedLiveReadiness(False, "draining host name is empty")

    rows, active_host, _, retained_hosts = await store.deployment_runner_pool()
    rows_by_host = {str(row.get("host")): row for row in rows if row.get("host")}
    if draining_host is not None and draining_host not in rows_by_host:
        return SharedLiveReadiness(False, f"draining host {draining_host!r} is not registered")
    if active_host is not None and active_host not in rows_by_host:
        return SharedLiveReadiness(False, f"pinned host {active_host!r} is not registered")
    placement_rows = _placement_rows(
        rows, rows_by_host, active_host=active_host, draining_host=draining_host
    )
    following = _hosts_to_follow(rows, placement_rows, active_host=active_host)
    if not placement_rows and not following:
        return _empty_placement_readiness(
            rows,
            active_host=active_host,
            not_before=not_before,
            expected_deployment_sha=expected_deployment_sha,
        )
    if following:
        unproved = _unproved_hosts(
            rows, not_before=not_before, expected_deployment_sha=expected_deployment_sha
        )
        if unproved is not None:
            return unproved

    rejected = _placement_rejections(
        placement_rows,
        draining_host=draining_host,
        not_before=not_before,
        expected_deployment_sha=expected_deployment_sha,
    )
    if rejected:
        scope = f"pinned host {active_host!r}" if active_host is not None else "host pool"
        return SharedLiveReadiness(
            False, f"{scope} is not shared-live ready: {'; '.join(rejected)}"
        )

    # A host switch does not move retained containers, so an online previous owner keeps
    # serving follow-ups. It need not run the target commit, but must be reachable.
    probe_rows = _retained_probe_rows(
        placement_rows,
        rows_by_host,
        retained_hosts,
        following,
        rejected,
        not_before=not_before,
        expected_deployment_sha=expected_deployment_sha,
    )
    if rejected:
        return SharedLiveReadiness(
            False,
            "new-chat placement or an online retained owner is not shared-live ready: "
            + "; ".join(rejected),
        )

    placement_host_names = [str(row["host"]) for row in placement_rows]
    ready_hosts, let_through = await _probe_sandbox_managers(
        probe_rows,
        placement_host_names,
        rejected,
        sandbox_manager_probe,
        expected_deployment_sha=expected_deployment_sha,
    )

    scope = (
        f"pinned host {active_host!r} and online retained owners"
        if active_host is not None
        else "host pool"
    )
    if rejected:
        return SharedLiveReadiness(
            False, f"{scope} is not shared-live ready: {'; '.join(rejected)}"
        )

    # The probes are network awaits: re-read the pool, so a host that changed while they
    # ran cannot satisfy the deployment with a stale snapshot.
    changed, current_rows = await _recheck_after_probes(
        store,
        probe_rows,
        placement_host_names,
        active_host=active_host,
        retained_hosts=retained_hosts,
        draining_host=draining_host,
        not_before=not_before,
        expected_deployment_sha=expected_deployment_sha,
    )
    if changed is not None:
        return changed
    return _ready_verdict(
        ready_hosts,
        placement_host_names,
        let_through,
        current_rows,
        expected_deployment_sha=expected_deployment_sha,
    )


async def wait_for_shared_live(
    *,
    timeout_seconds: float,
    interval_seconds: float,
    expected_deployment_sha: str,
    draining_host: str | None = None,
) -> bool:
    """Poll until a post-start heartbeat and sandbox manager probe both succeed."""
    dsn = (os.environ.get(ENV_DATABASE_URL) or "").strip()
    if not dsn:
        print(f"[deploy-readiness] ERROR: {ENV_DATABASE_URL} is not configured", file=sys.stderr)
        return False

    # Captured before opening the pool, so a heartbeat concurrent with startup counts.
    not_before = datetime.now(UTC)
    deadline = time.monotonic() + timeout_seconds
    from cloud_agent.storage.assembly import Storage

    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=1)
    storage = Storage(pool)
    store = storage.host_pool
    last_detail = ""
    try:
        from cloud_agent.settings import initialize_settings
        from cloud_agent.tokens import signing_key_configured

        # This runs with the control-plane service's environment, before the new API: it
        # must seed a missing settings row itself, or activation would deadlock.
        await initialize_settings(storage.settings, seed=True)
        if not signing_key_configured():
            print(
                "[deploy-readiness] ERROR: save the host and worker signing key in Admin Settings",
                file=sys.stderr,
            )
            return False
        while True:
            try:
                verdict = await shared_live_readiness(
                    store,
                    not_before=not_before,
                    expected_deployment_sha=expected_deployment_sha,
                    draining_host=draining_host,
                )
            except Exception as exc:  # deployment polling must tolerate one transient read
                verdict = SharedLiveReadiness(
                    False,
                    f"readiness query failed: {type(exc).__name__}: {exc}",
                )
            if verdict.ready:
                print(f"[deploy-readiness] ready: {verdict.detail}", flush=True)
                return True
            if verdict.detail != last_detail:
                print(f"[deploy-readiness] waiting: {verdict.detail}", flush=True)
                last_detail = verdict.detail
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print(
                    f"[deploy-readiness] ERROR: timed out after {timeout_seconds:g}s: "
                    f"{verdict.detail}",
                    file=sys.stderr,
                )
                return False
            await asyncio.sleep(min(interval_seconds, remaining))
    finally:
        await pool.close()


def main(argv: list[str] | None = None) -> int:
    """Run the deployment readiness waiter and return its process status."""
    parser = argparse.ArgumentParser(description="wait for shared-live host readiness")
    parser.add_argument("--timeout-seconds", type=float, default=900.0)
    parser.add_argument("--interval-seconds", type=float, default=3.0)
    parser.add_argument(
        "--expected-deployment-sha",
        required=True,
        help="exact host deployment commit that must have completed its local attestation",
    )
    parser.add_argument(
        "--draining-host",
        help=(
            "explicit host that must remain draining with zero occupied slots while "
            "readiness is checked"
        ),
    )
    args = parser.parse_args(argv)
    if args.timeout_seconds <= 0 or args.interval_seconds <= 0:
        parser.error("timeouts must be positive")
    try:
        protected_cidrs()
    except SandboxNetworkError as exc:
        # Changed since `deploy.sh` checked it. The target API does not start with it.
        print(f"[deploy-readiness] ERROR: {exc}", file=sys.stderr)
        return 1
    return (
        0
        if asyncio.run(
            wait_for_shared_live(
                timeout_seconds=args.timeout_seconds,
                interval_seconds=args.interval_seconds,
                expected_deployment_sha=args.expected_deployment_sha,
                draining_host=args.draining_host,
            )
        )
        else 1
    )


if __name__ == "__main__":  # pragma: no cover - exercised by deployment
    raise SystemExit(main())

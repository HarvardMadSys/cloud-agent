"""What a turn asks of its sandbox group, checked and reserved before the attempt starts."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from cloud_agent_host.claimed_job import ClaimedJob, LeaseLost
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.service.local_settings import (
    container_limits,
    host_setting,
)
from cloud_agent_host.turn.run_failure import (
    control_plane_failure,
    log_hidden_cause,
    with_reason,
)
from cloud_agent_host.turn.startup_requests import (
    HandBack,
    ask_control_plane,
)
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.host_settings import MAX_RESIDENT_SLOTS, MIN_RESIDENT_SLOTS
from cloud_agent_shared.log_context import bind_process
from cloud_agent_shared.sandbox_manager_wire import member_manifest
from cloud_agent_shared.shared_protocol import FORK_HELPER, PLATFORM_MCP_SERVER_PREFIX

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_host.container.sandbox import SandboxBackend
    from cloud_agent_host.control_plane_client import ControlPlane
    from cloud_agent_host.service.attempt_lease import Heartbeater

logger = get_logger("cloud_agent_host.runner")


#: The fault is the deployment's and only an admin can fix it, so this names no
#: variable the owner cannot set.
SITE_MISCONFIGURED_MCP = (
    "Site misconfigured: this chat uses connected tools, but the server that ran it "
    "has no MCP relay. Ask an admin to finish setting up the site."
)


#: Spelled out: the host cannot import the control plane's ``ExecutionProfile``.
UNTRUSTED_EXECUTION_PROFILE = "untrusted-kata-v1"

#: Recommended, not required: a group's writable layer survives ``docker stop``,
#: so without a quota one tenant can fill the disk every other group writes to.
UNTRUSTED_DISK_QUOTA_RECOMMENDED = (
    "this untrusted sandbox has no container disk quota: set Container disk "
    "(sandbox_disk_mib) above 0 for this server, on Docker overlay2 backed by XFS "
    "with project quotas"
)


def shared_group_manifest(reservation: dict[str, Any], *, thread_id: str) -> list[dict[str, Any]]:
    """Project the durable member manifest onto the sandbox manager's strict wire shape."""
    raw = reservation.get("group_members")
    members = [dict(item) for item in raw or [] if isinstance(item, dict)] or [dict(reservation)]
    projected = member_manifest(members)
    if not any(member.get("thread_id") == thread_id for member in projected):
        raise SandboxError("shared sandbox manifest omitted the claimed chat")
    for member in projected:
        if member.get("resident_slot_id") is None:
            raise SandboxError("shared sandbox manifest contains an unassigned resident slot")
    return projected


class GroupRefused(Exception):
    """The turn cannot run here; nothing has started, and the attempt is finished failed."""


@dataclass(frozen=True)
class GroupPlan:
    """What a turn asks of its sandbox group before the control plane reserves it."""

    job: ClaimedJob
    mcp_url: str
    manager: ChatSandboxManager
    stamp: dict[str, Any]
    existing: dict[str, Any]
    origin_thread_id: str
    seed_spec: ChatSandboxSpec


def plan_group(
    job: ClaimedJob,
    *,
    backend: SandboxBackend,
    host: str | None,
    settings: Mapping[str, float],
) -> GroupPlan:
    """Check the turn can run here and describe the group it will reserve."""
    if not isinstance(backend, ContainerBackend):
        raise GroupRefused("shared live chats require the container or kata backend")
    if not host or not job.thread_id:
        raise GroupRefused("shared live chats require an enrolled host and thread id")
    mcp_url = _sandbox_mcp_url()
    if job.mcp_bindings and not mcp_url:
        if any(not alias.startswith(PLATFORM_MCP_SERVER_PREFIX) for alias in job.mcp_bindings):
            # Before any container work: the runtime would refuse these tools
            # only at the resident launch, after the checkout.
            raise GroupRefused(SITE_MISCONFIGURED_MCP)
        # Only the platform's own tools, which every turn carries.
        job = replace(job, mcp_bindings=[])

    manager = ChatSandboxManager(backend)
    # The downloaded versions would take a Docker listing of seconds.
    stamp = backend.version_stamp(downloads="skip")
    existing = job.thread_sandbox or {}
    _refuse_a_changed_group(job, existing, stamp)

    # An existing group's member slots are built into its container.
    capacity = int(
        existing["resident_slot_capacity"]
        if existing
        else host_setting("shared_resident_capacity", settings)
    )
    if not MIN_RESIDENT_SLOTS <= capacity <= MAX_RESIDENT_SLOTS:
        raise GroupRefused(
            "shared resident capacity must be between "
            f"{MIN_RESIDENT_SLOTS} and {MAX_RESIDENT_SLOTS}"
        )
    memory_limit, cpu_limit, disk_limit_mib = _group_limits(job, existing, settings, host=host)
    sandbox_id = str(existing.get("sandbox_id") or f"asbx_{secrets.token_hex(16)}")
    origin_thread_id = str(existing.get("origin_thread_id") or job.thread_id)
    seed_spec = ChatSandboxSpec(
        thread_id=origin_thread_id,
        sandbox_id=sandbox_id,
        generation=int(existing.get("generation") or 1),
        runtime_id=str(existing.get("runtime_id") or job.runtime),
        runtime_version=(existing.get("runtime_version") if existing else job.runtime_version),
        sandbox_image_digest=(
            existing.get("sandbox_image_digest")
            if existing
            else (stamp.get("sandbox_image_digest") or None)
        ),
        resident_slot_capacity=capacity,
        memory_limit=memory_limit,
        cpu_limit=cpu_limit,
        disk_limit_mib=disk_limit_mib,
        stop_timeout_s=int(existing.get("stop_timeout_seconds") or 10),
    )
    if existing:
        if existing.get("host") != host:
            raise GroupRefused("shared chat was claimed on the wrong host")
        if existing.get("container_name") != seed_spec.container_name:
            raise GroupRefused("shared chat container identity does not match its labels")
    return GroupPlan(
        job=job,
        mcp_url=mcp_url,
        manager=manager,
        stamp=stamp,
        existing=existing,
        origin_thread_id=origin_thread_id,
        seed_spec=seed_spec,
    )


def _refuse_a_changed_group(
    job: ClaimedJob, existing: dict[str, Any], stamp: dict[str, Any]
) -> None:
    """Refuse a group the control plane describes as something this turn cannot reuse."""
    if not existing and not str(stamp.get("sandbox_image_digest") or "").strip():
        raise GroupRefused("shared live chat creation requires an inspected image digest")
    if existing and existing.get("runtime_id") != job.runtime:
        raise GroupRefused(f"this shared chat is pinned to runtime {existing.get('runtime_id')!r}")
    if existing and existing.get("execution_profile") != job.execution_profile:
        raise GroupRefused("shared chat execution profile cannot change in place")


def _group_limits(
    job: ClaimedJob,
    existing: dict[str, Any],
    settings: Mapping[str, float],
    *,
    host: str,
) -> tuple[str, str, int]:
    """The group's memory, CPU and disk limits: its own, or this turn's settings for a new one."""
    if existing:
        # A settings edit must not change a retained group's reservation.
        return (
            str(existing["memory_limit"]),
            str(existing["cpu_limit"]),
            int(existing["disk_limit_mib"]),
        )
    try:
        memory_limit, cpu_limit, disk_limit_mib = container_limits(settings)
    except ValueError as exc:
        raise GroupRefused(str(exc)) from exc
    if job.execution_profile == UNTRUSTED_EXECUTION_PROFILE and not disk_limit_mib:
        logger.warning(
            UNTRUSTED_DISK_QUOTA_RECOMMENDED,
            extra={
                "event": "agent_untrusted_sandbox_without_disk_quota",
                "job_id": job.job_id,
                "host": host,
            },
        )
    return memory_limit, cpu_limit, disk_limit_mib


#: What the control plane must confirm exactly as this host asked it.
_CONFIRMED_LIMITS = (
    "resident_slot_capacity",
    "memory_limit",
    "cpu_limit",
    "disk_limit_mib",
    "stop_timeout_seconds",
)


#: What the owner reads before the reason a reservation failed for.
_NOT_RESERVED = "could not reserve shared chat sandbox"


def reserve_group(
    plan: GroupPlan,
    *,
    control: ControlPlane,
    heart: Heartbeater,
    host: str | None,
    measurement: operation_profiling.Measurement | None,
) -> dict[str, Any]:
    """Reserve the group under this attempt's fence and check the limits it confirms."""
    requested = plan.seed_spec.reservation_fields()
    request = {
        **requested,
        "execution_profile": plan.job.execution_profile,
        "host": host,
        # The new container's image's, so Fork can ask it of this group
        # after the host moves on. An existing group recorded its own.
        "fork_helper_version": (
            None if plan.existing else (plan.stamp.get("helper_versions") or {}).get(FORK_HELPER)
        ),
    }
    operation_profiling.mark(measurement, "reserve")
    try:
        reservation = ask_control_plane(
            "sandbox_reserve_retry",
            plan.job,
            lambda: control.reserve_chat_sandbox(request),
            heart=heart,
            failure=_NOT_RESERVED,
        )
    except (LeaseLost, HandBack):
        raise
    except Exception as exc:
        log_hidden_cause(exc, stage="reserve", job_id=plan.job.job_id, redactor=control.redactor)
        raise GroupRefused(with_reason(_NOT_RESERVED, control_plane_failure(exc))) from exc

    _name_the_sandbox(plan.job, reservation, host=host)
    if any(reservation.get(key) != requested[key] for key in _CONFIRMED_LIMITS):
        raise GroupRefused(
            "Site misconfigured: the control plane did not confirm the reserved "
            "container's sessions, stop timeout, and CPU, memory and disk limits. "
            "Update the control plane and host together."
        )
    return reservation


def _name_the_sandbox(job: ClaimedJob, reservation: Mapping[str, Any], *, host: str | None) -> None:
    """Give this process's log lines the sandbox too, and log once where the attempt runs."""
    sandbox_id = reservation.get("sandbox_id")
    bind_process(sandbox_id=sandbox_id)
    logger.info(
        "agent_attempt_placed",
        extra={
            "event": "agent_attempt_placed",
            "job_id": job.job_id,
            "attempt_id": job.attempt_id,
            "thread_id": job.thread_id,
            "sandbox_id": sandbox_id,
            "host": host,
        },
    )


def _sandbox_mcp_url() -> str:
    """This host's MCP relay, as its sandboxes reach it; empty when it has none."""
    return (os.environ.get("AGENT_SANDBOX_MCP_URL") or "").strip()

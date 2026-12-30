"""Why a turn could not borrow its chat's live CLI process, for the startup measurement.

When the lease says a member's resident is ``live``, the runner first probes the sandbox
manager with no credential, which may only borrow, never open, a process. A refused probe
costs a process restart, seconds slower. The supervisor names the differing fields in its
refusal and the runner copies only that field list into the measurement: the rest of an error
message is free text, and a measurement is not redacted. The answer to an accepted probe names
what the process was started with, which its turn masks.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from cloud_agent_host.launch.facets import launch_secrets
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.operation_profiling import SANDBOX_MANAGER_PRODUCER

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.launch.facets import ResidentLaunch
    from cloud_agent_host.resident_transport import ResidentTransport
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState

_REFUSAL_FIELDS = re.compile(r"\(differs: ([a-z_]+(?:,[a-z_]+)*)\)")
_LEASE_STATES = frozenset({"starting", "restarting", "stopped", "live", "lost"})


def probe_refusal_message(
    current: ResidentTransport[Any], launch: ResidentLaunch, same_residency: bool
) -> str:
    """The refusal of a credential-less probe, naming what differs by field name only.

    ``residency_generation`` means the process holds an older grant. Values stay out: several
    of these fields are credentials.
    """
    fields = list(current.incompatible_fields(launch))
    if not same_residency:
        fields.append("residency_generation")
    differs = ",".join(fields) or "unknown"
    return f"resident process restart requires a renewable credential (differs: {differs})"


def probe_refusal_fields(message: str) -> str:
    """The process-fixed fields a refused probe named, or ``other`` when it named none."""
    found = _REFUSAL_FIELDS.search(message or "")
    return found.group(1) if found else "other"


def borrowed_secrets(state: SharedSessionState, thread_id: str, token: str) -> dict[str, str]:
    """What the leased member's live process was started with and output must not show, by name.

    The turn that borrows the process was sent none of it, and masks it in what it stores.
    """
    with state.lock:
        _group, member = state.leased_member(thread_id, token)
        return {} if member.transport is None else launch_secrets(member.transport.launch)


def probe_lease_state(value: Any) -> str:
    """A lease's resident state from a known vocabulary, for a measurement fact."""
    state = str(value or "")
    if not state:
        return "absent"
    return state if state in _LEASE_STATES else "other"


def probe_live_resident(
    measurement: operation_profiling.Measurement | None,
    supervisor: Any,
    *,
    lease: dict[str, Any],
    thread_id: str,
    token: str,
    launch: ResidentLaunch,
    call: Callable[..., dict[str, Any]] = lambda ask, *args, **kwargs: ask(*args, **kwargs),
) -> tuple[dict[str, Any] | None, str | None]:
    """Borrow the member's live process if the lease says it has one.

    ``call`` makes the call to the sandbox manager, and hears its answer or its error.
    Returns the sandbox manager's descriptor and the fragment call id it answered, or
    ``(None, None)``: the caller then rotates this member's grant and resumes its session.
    """
    if lease.get("resident_state") != "live":
        operation_profiling.set_attributes(
            measurement,
            resident_probe="skipped",
            resident_probe_lease_state=probe_lease_state(lease.get("resident_state")),
        )
        return None, None
    call_id = operation_profiling.expect_fragment(
        measurement, SANDBOX_MANAGER_PRODUCER, "resident_start"
    )
    # Timed here: a refused probe answers with an error, which carries no fragment.
    started = measurement.offset_us() if measurement is not None else 0
    try:
        descriptor = call(
            supervisor.ensure_shared_resident,
            thread_id,
            token=token,
            launch=launch,
            profiling=operation_profiling.measurement_context(measurement, call_id),
            borrow_only=True,
        )
    except SandboxManagerError as exc:
        operation_profiling.set_attributes(
            measurement,
            resident_probe="refused",
            resident_probe_us=measurement.offset_us() - started if measurement is not None else 0,
            resident_probe_status=exc.status_code,
            resident_probe_differs=probe_refusal_fields(exc.message),
        )
        return None, None
    operation_profiling.set_attributes(measurement, resident_probe="accepted")
    return descriptor, call_id

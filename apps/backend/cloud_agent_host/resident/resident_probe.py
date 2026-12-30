"""The refusal of a probe for a chat's live CLI process, which names what differs."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cloud_agent_host.launch.facets import ResidentLaunch
    from cloud_agent_host.resident.resident_transport import ResidentTransport


def differing_fields(
    current: ResidentTransport[Any], launch: ResidentLaunch, same_residency: bool
) -> list[str]:
    """What keeps ``launch`` from borrowing the live process, by field name only.

    ``residency_generation`` means the process holds an older grant. Values stay out: several
    of these fields are credentials. The list is empty if nothing differs and the process
    took no further turn.
    """
    fields = list(current.incompatible_fields(launch))
    if not same_residency:
        fields.append("residency_generation")
    return fields


def probe_refusal_message(fields: list[str]) -> str:
    """The refusal of a credential-less probe, naming the ``fields`` that differ."""
    differs = ",".join(fields) or "unknown"
    return f"resident process restart requires a renewable credential (differs: {differs})"

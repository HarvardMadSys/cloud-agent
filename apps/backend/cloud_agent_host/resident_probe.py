"""The refusal of a probe for a chat's live CLI process, written and read.

The supervisor names the differing fields in its refusal and the runner copies only that field
list into the startup measurement: the rest of an error message is free text, and a measurement
is not redacted.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cloud_agent_host.launch.facets import ResidentLaunch
    from cloud_agent_host.resident_transport import ResidentTransport

_REFUSAL_FIELDS = re.compile(r"\(differs: ([a-z_]+(?:,[a-z_]+)*)\)")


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

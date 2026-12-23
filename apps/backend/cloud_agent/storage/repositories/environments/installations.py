"""What an installation depends on."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from cloud_agent.environments.environments import EnvironmentCipher, EnvironmentEncryptionError

if TYPE_CHECKING:
    from cloud_agent_shared.environment import EnvironmentVariable


def setup_fingerprint(setup_script: str | None, variables: list[EnvironmentVariable]) -> str:
    """HMAC of what an installation depends on: the script and setup-time values.

    Equal fingerprints install the same thing, so an installation snapshot made
    for one serves the other. Keyed, so a fingerprint written into a container
    tells its code nothing about the values.
    """
    material = json.dumps(
        {
            "v": 1,
            "setup_script": setup_script or "",
            "variables": sorted([v.name, v.value] for v in variables if v.phase != "runtime"),
        },
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return EnvironmentCipher().mac(material)


def runtime_only(variables: list[EnvironmentVariable]) -> list[EnvironmentVariable]:
    """A member's personal globals, as a team environment uses them: at run time only.

    Installation is the team's alone, so it is the same for every member and
    their snapshots can be shared; a member's own values still reach the
    agent and the commands it runs. The team's definition of a name wins.
    """
    return [v.model_copy(update={"phase": "runtime"}) for v in variables if v.phase != "setup"]


def optional_setup_fingerprint(
    setup_script: str | None, variables: list[EnvironmentVariable]
) -> str | None:
    """The fingerprint, or ``None`` without setup or without the deployment's key.

    Snapshots need the key; tasks do not, so a deployment without it simply
    never snapshots.
    """
    if not setup_script:
        return None
    try:
        return setup_fingerprint(setup_script, variables)
    except EnvironmentEncryptionError:
        return None

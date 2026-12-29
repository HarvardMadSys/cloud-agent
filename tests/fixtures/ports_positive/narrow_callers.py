"""Positive control: the assembly's repository classes satisfy their callers' Protocols.

A caller that takes ``Storage`` is checked against the repository at each call.
One that declares a Protocol of its own is checked only where a typed caller
passes the capability: behind ``Depends(get_storage)`` it receives ``Any``, so
nothing in the production gate would notice that Protocol drifting.
``tests/unit/test_storage_ports_gate.py`` runs mypy over this file and fails
unless mypy accepts it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cloud_agent.providers.compute.compute_secrets import ComputeConnectionReader
    from cloud_agent.storage.assembly import Storage


def wired(storage: Storage) -> None:
    """Each capability is assignable to the Protocol its caller declares."""
    connections: ComputeConnectionReader = storage.compute_resources
    del connections

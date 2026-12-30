"""Negative control: objects that must NOT satisfy a port.

Deliberately wrong, and never imported by anything but the gate test.
``tests/unit/test_storage_ports_gate.py`` runs mypy over this file and fails if
mypy accepts it. That is what turns "the gate would have caught a mis-wired
port" into a checked claim: a gate nobody has ever seen fail is not evidence.

Three shapes, failing for three different reasons:

* ``NotASecretResolver`` has one of the port's methods and not the other,
  so it fails on a missing member;
* ``WrongSignature`` declares **both** methods of ``SecretResolver`` with
  one keyword spelled differently and is otherwise identical, so it fails on the
  signature alone. This is the case a ``runtime_checkable`` Protocol accepts,
  because that only asks whether an attribute exists;
* a decoded row offered where the capability that owns it was asked for, which
  is the boundary confusion this whole refactor exists to make impossible.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    # Imported for types only, which is how every real caller takes a port.
    # The rejection below must not depend on the port existing at runtime.
    from cloud_agent.ports.external.compute_provider import SecretResolver
    from cloud_agent.storage.repositories.compute import PostgresComputeResourceRepository


class NotASecretResolver:
    """One method of the port, and not the other."""

    async def resolve(self, ref: str, *, address: str | None = None) -> str:
        """Present, and not enough."""
        raise NotImplementedError


class WrongSignature:
    """Both methods, and ``host`` where the port says ``address``."""

    async def resolve(self, ref: str, *, host: str | None = None) -> str:
        """The port declares ``address``, so this is a different operation."""
        raise NotImplementedError

    async def bundle(self, ref: str) -> bytes:
        """Correctly shaped, and irrelevant while resolve is not."""
        raise NotImplementedError


def wire_secrets(resolver: SecretResolver) -> None:
    """Takes the secret resolver."""


def wire_compute_resources(store: PostgresComputeResourceRepository) -> None:
    """Takes the compute-resource surface."""


def miswired_port() -> None:
    """A value that is missing members of the port it is passed as."""
    wire_secrets(NotASecretResolver())


def miswired_signature() -> None:
    """Every member present, one signature wrong."""
    wire_secrets(WrongSignature())


def mismapped_boundary() -> None:
    """A decoded row offered where the capability that owns it was required."""
    row: dict[str, Any] = {"host": "runner-a"}
    wire_compute_resources(row)

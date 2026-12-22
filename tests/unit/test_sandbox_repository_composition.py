"""The sandbox repository's mixins define each method once, inside its own package.

``PostgresSandboxRepository`` is composed of one mixin per aggregate. Two
mixins defining one name would let the MRO pick which body runs.
"""

from __future__ import annotations

import inspect
from typing import Generic

from cloud_agent.storage.repositories.sandbox.repository import PostgresSandboxRepository


def _implementing_classes(cls: type) -> list[type]:
    """The classes whose bodies can run: the port's Protocol only declares the contract."""
    return [
        klass
        for klass in cls.__mro__
        if klass not in (object, Generic) and not getattr(klass, "_is_protocol", False)
    ]


def _defined_methods(cls: type) -> dict[str, list[str]]:
    """Each method name the class and its bases define, with every defining class.

    ``__subclasshook__`` is left out: ``typing.Protocol`` sets it on every
    class derived from the port.
    """
    found: dict[str, list[str]] = {}
    for klass in _implementing_classes(cls):
        for name, value in vars(klass).items():
            if name == "__subclasshook__":
                continue
            if isinstance(value, staticmethod | classmethod) or inspect.isfunction(value):
                found.setdefault(name, []).append(klass.__qualname__)
    return found


def test_no_method_is_defined_by_two_mixins() -> None:
    twice = {
        name: owners
        for name, owners in _defined_methods(PostgresSandboxRepository).items()
        if len(owners) > 1
    }
    assert twice == {}


def test_every_mixin_lives_in_the_sandbox_repository_package() -> None:
    package = "cloud_agent.storage.repositories.sandbox"
    outside = [
        klass.__module__
        for klass in _implementing_classes(PostgresSandboxRepository)
        if not klass.__module__.startswith(f"{package}.")
    ]
    assert outside == []

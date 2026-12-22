"""The compute repository's mixins define each method once, over one shared base.

``storage/repositories/compute/`` holds one mixin per aggregate and composes
them into ``PostgresComputeResourceRepository``; no mixin may shadow another.
"""

from __future__ import annotations

import inspect
from typing import Generic

from cloud_agent.storage.repositories.compute import PostgresComputeResourceRepository
from cloud_agent.storage.repositories.compute._common import ComputeRepositoryBase


def _defined_methods(klass: type) -> set[str]:
    """The functions ``klass`` defines itself, static methods included.

    ``__subclasshook__`` is left out: ``typing.Protocol`` sets it on every
    class derived from the port.
    """
    return {
        name
        for name, value in vars(klass).items()
        if (inspect.isfunction(value) or isinstance(value, staticmethod))
        and name != "__subclasshook__"
    }


def _own_classes() -> list[type]:
    """The repository's classes, from the composition down to the shared base.

    The port's Protocol declares the contract rather than a body that could
    run, so it is not one of them.
    """
    return [
        klass
        for klass in PostgresComputeResourceRepository.__mro__
        if klass not in (object, Generic) and not getattr(klass, "_is_protocol", False)
    ]


def test_each_method_is_defined_by_exactly_one_class() -> None:
    """No mixin shadows another, so the MRO order cannot change which body runs."""
    owners: dict[str, list[str]] = {}
    for klass in _own_classes():
        for name in _defined_methods(klass):
            owners.setdefault(name, []).append(klass.__name__)
    assert {name: where for name, where in owners.items() if len(where) > 1} == {}


def test_composition_adds_no_methods_and_every_mixin_shares_the_base() -> None:
    """The repository is only its mixins; each builds on the shared pool and steps."""
    assert _defined_methods(PostgresComputeResourceRepository) == set()
    for mixin in PostgresComputeResourceRepository.__bases__:
        assert issubclass(mixin, ComputeRepositoryBase), mixin

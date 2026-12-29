"""What the audit record of a configuration change says of the values it changed.

``{field: {"previous": ..., "value": ...}}`` for each field that differs. A nested form is compared
field by field, each named by its path (``renewal_policy.enabled``).
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator

#: A longer text is recorded by this many of its first characters, its length and a hash.
_AUDITED_CHARS = 4096


def recorded_value(value: Any) -> Any:
    """``value`` as recorded; the hash tells apart two texts that differ only in what is cut."""
    if not isinstance(value, str) or len(value) <= _AUDITED_CHARS:
        return value
    digest = hashlib.sha256(value.encode()).hexdigest()[:16]
    return f"{value[:_AUDITED_CHARS]}… ({len(value):,} characters, SHA-256 {digest})"


def is_cut(recorded: Any) -> bool:
    """Whether :func:`recorded_value` kept only the start of a text."""
    return isinstance(recorded, str) and len(recorded) > _AUDITED_CHARS


def _fields(
    values: Mapping[str, Any], secrets: Collection[str], prefix: str = ""
) -> Iterator[tuple[str, Any]]:
    """Each value by its path; a secret is not looked into."""
    for key, value in values.items():
        path = f"{prefix}{key}"
        if isinstance(value, Mapping) and path not in secrets:
            yield from _fields(value, secrets, f"{path}.")
        else:
            yield path, value


def audited_changes(
    previous: Mapping[str, Any],
    current: Mapping[str, Any],
    *,
    unset: Mapping[str, Any] | None = None,
    secrets: Collection[str] = (),
) -> dict[str, dict[str, Any]]:
    """The fields that differ, each with its previous and its new value.

    ``unset`` is what a field that is not saved reads as; without it, ``None``. ``secrets`` are the
    paths whose value is never recorded, only whether there was one before and after:
    ``{"secret": True, "previous": bool, "value": bool}``.
    """
    defaults = dict(_fields(unset or {}, secrets))
    before = {**defaults, **dict(_fields(previous, secrets))}
    after = {**defaults, **dict(_fields(current, secrets))}
    changes: dict[str, dict[str, Any]] = {}
    for path in sorted(before.keys() | after.keys()):
        old, new = before.get(path), after.get(path)
        if old == new:
            continue
        if path not in secrets:
            changes[path] = {"previous": recorded_value(old), "value": recorded_value(new)}
        elif old or new:
            changes[path] = {"secret": True, "previous": bool(old), "value": bool(new)}
    return changes

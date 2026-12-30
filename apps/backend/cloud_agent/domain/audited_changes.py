"""What the audit record of a configuration change says of the values it changed.

``{field: {"previous": ..., "value": ...}}`` for each field that differs. A nested form is compared
field by field, each named by its path (``renewal_policy.enabled``). :func:`recorded_changes` reads
it back, together with every other form in which a record names what changed.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator

#: A longer text is recorded by this many of its first characters, its length and a hash.
_AUDITED_CHARS = 4096
_CUT = re.compile(r"… \(([\d,]+) characters, SHA-256 [0-9a-f]{16}\)")
#: What an earlier release wrote in place of a secret.
_REDACTED = "[redacted]"
_MISSING = object()


def recorded_value(value: Any) -> Any:
    """``value`` as recorded; the hash tells apart two texts that differ only in what is cut.

    What is recorded already stays as it is.
    """
    if not isinstance(value, str) or len(value) <= _AUDITED_CHARS or start_and_length(value):
        return value
    digest = hashlib.sha256(value.encode()).hexdigest()[:16]
    return f"{value[:_AUDITED_CHARS]}… ({len(value):,} characters, SHA-256 {digest})"


def start_and_length(recorded: Any) -> tuple[str, int] | None:
    """What :func:`recorded_value` kept of a text that it cut, and how long the text was.

    An earlier release recorded a longer text whole.
    """
    found = _CUT.fullmatch(recorded, _AUDITED_CHARS) if isinstance(recorded, str) else None
    return found and (recorded[:_AUDITED_CHARS], int(found[1].replace(",", "")))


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


@dataclass(frozen=True)
class RecordedChange:
    """One field in the record of a change."""

    key: str
    #: The record of an earlier release may hold no previous value.
    has_previous: bool
    #: Of a secret, whether one was set.
    previous: Any
    value: Any
    secret: bool


def recorded_changes(details: Mapping[str, Any]) -> list[RecordedChange]:
    """The fields that a record says were changed.

    It holds ``changes`` as :func:`audited_changes` writes it. Earlier releases wrote the new values
    alone, with ``old_values`` beside them or not, or ``old_<name>`` and ``new_<name>``. The record
    of an account's state has ``from`` and ``to``. These pairs are one value or a whole form each.
    A field that a record names twice is told once, by the last.
    """
    found = [*_listed(details)]
    if "to" in details:
        found += _compared("value", details.get("from", _MISSING), details["to"])
    for key, old in details.items():
        name = key.removeprefix("old_")
        # A revision counts the changes and is none.
        if name not in (key, "revision") and f"new_{name}" in details:
            found += _compared(name, old, details[f"new_{name}"])
    changed = {
        one.key: one
        for one in found
        # A secret that was there before and after was replaced.
        if not one.has_previous or one.previous != one.value or (one.secret and one.value)
    }
    return list(changed.values())


def _listed(details: Mapping[str, Any]) -> Iterator[RecordedChange]:
    changes, old = details.get("changes"), details.get("old_values")
    for key, change in changes.items() if isinstance(changes, Mapping) else ():
        if isinstance(change, Mapping) and "previous" in change:
            known, previous, value = True, change["previous"], change.get("value")
        elif isinstance(old, Mapping):
            known, previous, value = key in old, old.get(key), change
        else:
            known, previous, value = False, None, change
        if _REDACTED in (previous, value) or (isinstance(change, Mapping) and "secret" in change):
            yield RecordedChange(key, known, bool(previous), bool(value), secret=True)
        else:
            yield RecordedChange(key, known, previous, value, secret=False)


def _compared(name: str, old: Any, new: Any) -> Iterator[RecordedChange]:
    if not isinstance(old, Mapping) and not isinstance(new, Mapping):
        known = old is not _MISSING
        yield RecordedChange(name, known, old if known else None, new, secret=False)
        return
    before = old if isinstance(old, Mapping) else {}
    after = new if isinstance(new, Mapping) else {}
    for key in dict.fromkeys((*before, *after)):
        yield RecordedChange(
            key, isinstance(old, Mapping), before.get(key), after.get(key), secret=False
        )

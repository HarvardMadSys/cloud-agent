"""Unambiguous connection identities within one conversation."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from cloud_agent.mcp.models import ALIAS_PATTERN

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


def default_alias(row: Mapping[str, object]) -> str:
    """The alias a connection gets when the caller names none.

    Its template when that is a usable alias, else ``mcp<id>``. Never its
    label, which the owner can edit: an alias that changed under a rename would
    look to a running session as if its tools had disappeared. It does not
    depend on where the connection sits in a request: when two ask for the
    same name, :func:`binding_aliases` gives the second a suffix of its own id.
    """
    template = str(row.get("template") or "").strip()
    if template and re.fullmatch(ALIAS_PATTERN, template):
        return template
    return f"mcp{row['id']}"


def binding_aliases(entries: Sequence[tuple[int, str | None, str]]) -> list[str]:
    """Reserve explicit aliases first, then allocate collision-free defaults.

    Each entry carries its connection id, optional caller alias and preferred
    default. Duplicate connections and explicit aliases are caller errors.
    Existing explicit names never move when an automatic name needs a suffix.
    """
    connections: set[int] = set()
    reserved: set[str] = set()
    for connection_id, explicit, _ in entries:
        if connection_id in connections:
            raise ValueError(f"MCP connection {connection_id} is included more than once")
        connections.add(connection_id)
        if not explicit:
            continue
        alias = explicit.strip()
        if not re.fullmatch(ALIAS_PATTERN, alias):
            raise ValueError(
                f"{alias!r} is not a usable MCP alias: use letters, digits, underscore "
                "and hyphen, starting with a letter or digit, up to 40 characters"
            )
        if alias in reserved:
            raise ValueError(f"MCP alias {alias!r} is used by more than one connection")
        reserved.add(alias)

    result: list[str] = []
    for connection_id, explicit, preferred in entries:
        if explicit:
            result.append(explicit.strip())
            continue
        base = preferred if re.fullmatch(ALIAS_PATTERN, preferred) else f"mcp{connection_id}"
        candidate = base
        counter = 1
        while candidate in reserved:
            suffix = f"-{connection_id}" + (f"-{counter}" if counter > 1 else "")
            candidate = base[: 40 - len(suffix)] + suffix
            counter += 1
        reserved.add(candidate)
        result.append(candidate)
    return result

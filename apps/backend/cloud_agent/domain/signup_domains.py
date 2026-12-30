"""The email domains whose people need no approval, as one setting keeps them.

``example.edu, *.lab.edu``: an entry names a domain, or with ``*.`` its subdomains and not the
domain itself. The ``domains`` policy that reads them is in ``cloud_agent.accounts.policy``.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from email_validator import EmailNotValidError, validate_email

if TYPE_CHECKING:
    from collections.abc import Iterable

SIGNUP_DOMAINS = "accounts.signup_domains"

_DOMAIN = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")
_WILDCARD = "*."
_MAX_DOMAIN = 253


def ascii_domain(domain: str) -> str:
    """An international domain in its ``xn--`` form; any other text unchanged."""
    if domain.isascii():
        return domain
    try:
        return validate_email(f"a@{domain}", check_deliverability=False).ascii_domain or domain
    except EmailNotValidError:
        return domain


def domain_entry(raw: str) -> str:
    """An administrator's entry as it is kept, or :class:`ValueError`.

    An international domain is kept in its ``xn--`` form, as an address's is compared.
    """
    value = raw.strip().lower().rstrip(".")
    wildcard = value.startswith(_WILDCARD)
    value = ascii_domain(value.removeprefix(_WILDCARD))
    if not _DOMAIN.fullmatch(value) or len(value) > _MAX_DOMAIN:
        raise ValueError("Enter a domain such as example.edu or *.example.edu.")
    return _WILDCARD + value if wildcard else value


def domain_entries(text: str) -> list[str]:
    """The entries of a saved text."""
    return [entry.strip() for entry in text.split(",") if entry.strip()]


def domain_text(entries: Iterable[str]) -> str:
    """The text to save, each entry once and by its domain: the list has no order of its own."""
    return ", ".join(
        sorted(set(entries), key=lambda entry: (entry.removeprefix(_WILDCARD), entry[0] == "*"))
    )


def checked_domains(text: str) -> str:
    """An administrator's text as it is saved, or :class:`ValueError` that names the first mistake."""
    kept = []
    for entry in domain_entries(text):
        try:
            kept.append(domain_entry(entry))
        except ValueError as exc:
            shown = entry if len(entry) <= 80 else f"{entry[:80]}…"
            raise ValueError(f"“{shown}” is not a domain. {exc}") from None
    return domain_text(kept)


def lists_domain(entries: Iterable[str], domain: str) -> bool:
    """Whether an entry names the lowercase ASCII ``domain``."""
    return any(
        domain.endswith(entry[1:]) if entry.startswith(_WILDCARD) else domain == entry
        for entry in entries
    )

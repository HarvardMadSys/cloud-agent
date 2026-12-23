"""Read a user's own words safely: no control characters, credentials or quotations."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# It scans text a sandbox writes, on an event loop, so no alternative may rescan a run of text
# from each place in it that could start a match: an encoded token is looked for once per run,
# and a URL's user name ends at its first colon.
_CREDENTIAL_FORMATS = (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"\b(?:sk-[A-Za-z0-9_-]{12,}|github_pat_[A-Za-z0-9_]+|gh[pousr]_[A-Za-z0-9]+|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16})\b|"
    r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*\beyJ[A-Za-z0-9_-])"
    r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b|"
    r"\bbearer\s+[A-Za-z0-9._~+/-]{8,}|https?://[^\s/@:]*:[^\s/@]+@"
)
_CREDENTIAL_NAME = (
    r"\b(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|auth[_ -]?token|"
    r"password|passwd|secret|credential|token)[\"'`]?\s*([:=]|\bis\b)\s*"
)
CREDENTIAL = re.compile(rf"{_CREDENTIAL_FORMATS}|{_CREDENTIAL_NAME}\S+", re.IGNORECASE)

# What `holds_typed_credential` lets through. Each list is closed and short on purpose: a rule it
# does not know is refused, and its writer is told how to reword it.
_FORMATTED_CREDENTIAL = re.compile(_CREDENTIAL_FORMATS, re.IGNORECASE)
_NAMED_CREDENTIAL = re.compile(rf"{_CREDENTIAL_NAME}(?=\S)", re.IGNORECASE)
_RULE_WORD = re.compile(r"\b(?:never|not|don['\u2019]t|avoid|without)\b", re.IGNORECASE)
#: What a rule may tell its reader to use: a place or a stand-in, not a word that may be the value.
_SAFE_SOURCE = (
    r"(?:(?:[a-z]+\s+){0,5}(?:environment|env|variables?|vault|keychain|manager|store|"
    r"placeholders?)\b|`?[A-Z]+_[A-Z])"
)
_INSTRUCTION = re.compile(
    rf"use\s+{_SAFE_SOURCE}|"
    r"(?:never|always|do|don['\u2019]t|ask|read|get|fetch|load|take|keep|store|put|pass|mask|"
    r"redact|rotate|remove|leave|prefer)\s+[a-z`]",
    re.IGNORECASE,
)
_CREDENTIAL_STATE = re.compile(
    r"(?:needed|required|missing|absent|unset|necessary|optional|available|unavailable|expired|"
    r"invalid|rejected|revoked|leaked|exposed|never|not)\b",
    re.IGNORECASE,
)
#: Words that may put the value itself after a harmless clause.
_STATED = re.compile(
    r"\b(?:it|this|that|which)(?:\s+is|['\u2019]s)\s+\S|"
    rf"\b(?:use|try|enter|type)\s+(?!(?:it|one|them)\b|{_SAFE_SOURCE})\S",
    re.IGNORECASE,
)
#: A word of prose, or the name of an environment variable: no digits, quotes, odd casing or
#: length that a password or a key may have.
_PLAIN_WORD = re.compile(
    r"\(?(?:(?:[A-Z]?[a-z]{0,15}|[A-Z]{1,5})(?:['\u2019-][a-z]{1,15})?|`?[A-Z]+(?:_[A-Z]+)+`?)"
    r"[),.;:!?]*"
)


def normalize_text(value: str) -> str:
    """Collapse whitespace and drop control and format characters."""
    return " ".join(
        "".join(
            char
            for char in value
            if char.isspace() or not unicodedata.category(char).startswith("C")
        ).split()
    )


def clean(value: Any, *, limit: int) -> str:
    """Normalized text within ``limit``, or empty when it is not text or holds a credential."""
    if not isinstance(value, str):
        return ""
    value = normalize_text(value)
    # Normalized, untruncated text: format characters or truncation must not hide a credential.
    if CREDENTIAL.search(value):
        return ""
    if len(value) > limit:
        value = value[: limit - 1].rstrip() + "…"
    return value


def holds_typed_credential(text: str) -> bool:
    """Whether normalized text a person typed may hold a credential's value.

    ``CREDENTIAL`` also matches a rule that only names one, such as "Never commit a token: use
    environment variables." or "If a secret is needed, ask me first." Those two forms pass, and
    only when every word of the text is plain prose; anything else ``CREDENTIAL`` matches does
    not. It is for a person's own words alone: text from a sandbox is held to ``CREDENTIAL``.
    """
    if _FORMATTED_CREDENTIAL.search(text):
        return True
    named = list(_NAMED_CREDENTIAL.finditer(text))
    if not named:
        return False
    if not all(map(_PLAIN_WORD.fullmatch, text.split())):
        return True
    rule = _RULE_WORD.search(text)
    last_separator = max(text.rfind(":"), text.rfind("="))
    for match in named:
        if match[1] == ":":
            # "Staging password: never gonna give you up" states a password, not a rule.
            is_rule = rule is not None and rule.end() <= match.start()
            allowed = is_rule and _INSTRUCTION.match(text, match.end())
        else:
            allowed = match[1] != "=" and _CREDENTIAL_STATE.match(text, match.end())
        if not allowed or last_separator >= match.end():
            return True
    return _STATED.search(text, named[0].end()) is not None


def user_sentences(content: Any) -> list[str]:
    """The sentences a user wrote themselves, without quoted lines or code blocks."""
    if not isinstance(content, str):
        return []
    # Drop quoted and code lines first, so later sentences in a blockquote cannot pass for the
    # user's own words.
    lines: list[str] = []
    fence_char: str | None = None
    fence_length = 0
    for line in content[:8000].splitlines():
        fence = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$", line)
        if fence_char:
            if (
                fence
                and fence[1][0] == fence_char
                and len(fence[1]) >= fence_length
                and not fence[2].strip()
            ):
                fence_char = None
            continue
        if fence:
            fence_char, fence_length = fence[1][0], len(fence[1])
            continue
        if line.startswith(("    ", "\t")) or line.lstrip().startswith((">", '"', "'", "`")):
            continue
        lines.append(line)
    text = "\n".join(lines)
    return [
        cleaned
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", text)
        if not sentence.lstrip().startswith((">", "`", '"', "'"))
        if (cleaned := clean(sentence, limit=500))
    ]

"""Read a user's own words safely: no control characters, credentials or quotations."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# It scans text a sandbox writes, on an event loop, so no alternative may rescan a run of text
# from each place in it that could start a match: an encoded token is looked for once per run,
# and a URL's user name ends at its first colon.
_SHAPED = (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"\b(?:sk-[A-Za-z0-9_-]{12,}|github_pat_[A-Za-z0-9_]+|gh[pousr]_[A-Za-z0-9]+|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16})\b|"
    r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*\beyJ[A-Za-z0-9_-])"
    r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b|"
    r"\bbearer\s+[A-Za-z0-9._~+/-]{8,}|https?://[^\s/@:]*:[^\s/@]+@"
)
_NAMED = (
    r"\b(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|auth[_ -]?token|"
    r"password|passwd|secret|credential|token)[\"'`]?\s*"
)
CREDENTIAL = re.compile(
    rf"{_SHAPED}|{_NAMED}(?:[:=]|\bis\b)\s*\S+",
    re.IGNORECASE,
)
#: A credential in a rule a person or an agent states, which may speak of a token or a
#: secret: a value after ``:`` or ``is`` counts only when it looks like one (quoted, with a
#: digit or a symbol, or one long word), so "a token: use the environment" is a rule. A
#: sandbox's notes keep the stricter ``CREDENTIAL``.
STATED_CREDENTIAL = re.compile(
    rf"{_SHAPED}|{_NAMED}(?:=\s*\S|(?::|\bis\b)\s*(?:[\"'`]\S|"
    r"(?=[^\s,.;!?]*[0-9!@#%^&*+/=~|\\])|[^\s,.;!?]{24}))",
    re.IGNORECASE,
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

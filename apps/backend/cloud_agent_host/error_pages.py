"""An HTML error page that an agent quotes as the reason a model request failed.

A proxy in front of a model provider answers with a page of its own when it cannot reach the
provider, and the CLIs repeat the whole body. Of a page only its title is for a reader. A reason
that only mentions HTML is left alone.

What is left is not cut here: a cut before masking could keep a piece of a secret.
"""

from __future__ import annotations

import html
import re
from itertools import islice
from typing import Any

#: How much of a text is looked at, and how many places in it that may start a page.
_LOOKED_AT_CHARS = 32 * 1024
_PLACES = 8
_START = re.compile(r"<!doctype\s{1,8}html\b|<html\b", re.IGNORECASE)
#: What comes before a page's head: its type, its root element, comments and space.
_PROLOG = re.compile(
    r"(?:\s|<!--(?:[^-]|-(?!->))*+-->|<!doctype[^<>]*>|<html(?:\s[^<>]*)?>)*+", re.IGNORECASE
)
_IN_PAGE = re.compile(r"<(?:head|title|body)\b|</html", re.IGNORECASE)
#: What stands before an answer's body: nothing, or its status, as "(status 520):" or "502".
_BEFORE_BODY = re.compile(r"(?:^|\b[1-5]\d\d\b(?:[^\n:]{0,80}:)?)\s*$")
_TITLE = re.compile(r"<title[^<>]{0,200}>([^<]{0,2000})</title", re.IGNORECASE)
_NO_TITLE = "the model provider answered with a web page"
#: The field with what a provider said, by the phase of the lifecycle event that has it.
_LIFECYCLE_FIELDS = {
    "api_retry": "message",
    "compaction_aborted": "text",
    "compact_boundary": "text",
}


def page_title(page: str) -> str:
    """The title of an HTML page as one line, or empty."""
    title = _TITLE.search(page[:_LOOKED_AT_CHARS])
    return " ".join(html.unescape(title[1]).split()) if title else ""


def _page_start(text: str) -> int | None:
    """Where a page starts in ``text``: a document's beginning, or a body that is markup."""
    for start in islice(_START.finditer(text), _PLACES):
        at = start.start()
        rest = _PROLOG.match(text, at)
        after = rest.end() if rest else at
        if after == at:
            # A root element or a type that was cut off, or that is no element at all.
            continue
        if _IN_PAGE.match(text, after):
            return at
        ends = after == len(text) or text[after] == "<"
        if ends and _BEFORE_BODY.search(text[max(0, at - 120) : at]):
            return at
    return None


def without_page(text: str) -> str:
    """``text`` with an HTML page in it, and all that follows, replaced by the page's title."""
    looked_at = text[:_LOOKED_AT_CHARS]
    at = _page_start(looked_at)
    if at is None:
        return text
    before = text[:at].rstrip().rstrip(":")
    title = page_title(looked_at[at:]) or _NO_TITLE
    return f"{before}: {title}" if before else title


def without_page_in(event_type: str, payload: Any) -> Any:
    """An event's payload, without a page in what a provider said of a failure."""
    if not isinstance(payload, dict):
        return payload
    phase = payload.get("phase")
    if event_type == "error":
        name = "text"
    elif event_type == "lifecycle" and isinstance(phase, str) and phase in _LIFECYCLE_FIELDS:
        name = _LIFECYCLE_FIELDS[phase]
    else:
        return payload
    said = payload.get(name)
    return {**payload, name: without_page(said)} if isinstance(said, str) else payload

"""An HTML error page that an agent quotes as the reason a model request failed.

A proxy in front of a model provider answers with a page of its own when it cannot reach the
provider, and the CLIs repeat the whole body. Of a page only its title is for a reader.
"""

from __future__ import annotations

import html
import re
from typing import Any

#: The longest title that is kept.
_TITLE_CHARS = 200
_PAGE = re.compile(r"<!doctype\s+html[^>]*>\s*<|<html[\s>]", re.IGNORECASE)
_TITLE = re.compile(r"<title[^>]*>([^<]*)</title", re.IGNORECASE)
_NO_TITLE = "the model provider answered with a web page"


def page_title(page: str) -> str:
    """The title of an HTML page as one line, or empty."""
    title = _TITLE.search(page)
    return " ".join(html.unescape(title[1]).split())[:_TITLE_CHARS] if title else ""


def without_page(text: str) -> str:
    """``text`` with an HTML page in it, and all that follows, replaced by the page's title."""
    page = _PAGE.search(text)
    if page is None:
        return text
    before = text[: page.start()].rstrip().rstrip(":")
    title = page_title(text[page.start() :]) or _NO_TITLE
    return f"{before}: {title}" if before else title


def without_page_in(event_type: str, payload: Any) -> Any:
    """An event's payload, without a page in the text of a failure or of a retry's notice."""
    if not isinstance(payload, dict):
        return payload
    if event_type == "error":
        name = "text"
    elif event_type == "lifecycle" and payload.get("phase") == "api_retry":
        name = "message"
    else:
        return payload
    said = payload.get(name)
    return {**payload, name: without_page(said)} if isinstance(said, str) else payload

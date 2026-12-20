"""Short task titles: a compact name taken from a conversation's first prompt.

A conversation is titled from its first prompt when it is created, and its
owner may rename it. The platform asks no model for a title. The name is the
prompt's first meaningful sentence, tidied the way a person would title it: a
link becomes its host and last path segment, list, heading and quote markers
and fenced code are left out, and a request opener ("Can you …", "Please …",
"请帮我…") and wrapping quotes are dropped. The web app fits the result to the
width it has, so :data:`MAX_TITLE_CHARS` only keeps a long first sentence from
becoming the whole name.

An agent that names its own session during a turn names the conversation
instead, unless its owner renamed it (:func:`agent_title` tidies that name).
"""

from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit

if TYPE_CHECKING:
    from collections.abc import Iterator

#: Characters an automatic title keeps, its ellipsis included.
MAX_TITLE_CHARS = 80
#: How far back from the limit a cut looks for a space to end on.
_WORD_CUT_WINDOW = 24
#: Characters of the prompt, outside fenced code, searched for a title. A
#: prompt may hold 100,000 characters, and a title is taken while the request
#: that creates the conversation waits.
_SCAN_CHARS = 4096
NO_TITLE = "New task"

_FENCE = re.compile(r"^\s*(?:```|~~~)")
_LINE_MARKERS = re.compile(r"^(?:(?:#{1,6}|>+|[-*+•]|\d{1,3}[.)])\s+|\[[ xX]\]\s+)+")
# Neither part may run past the next bracket, so no text is scanned twice.
_MARKDOWN_LINK = re.compile(r"!?\[([^\[\]]*)\]\(\s*<?[^()\[\]\s<>]*>?\s*\)")
_URL = re.compile(
    r"(?P<open>[\"'“\u2018<]?)(?P<url>https?://[^\s<>\"'`“”\u2018\u2019]+)"
    r"(?P<close>[\"'”\u2019>]?)",
    re.IGNORECASE,
)
#: Punctuation that ends the sentence around a link rather than the link.
_URL_TAIL = ".,;:!?)]}"
_BOLD = re.compile(r"\*\*(?=[^\s*])([^*]+)(?<=\S)\*\*")
#: A Latin sentence ends at ``.``, ``!`` or ``?`` before a space and a capital
#: or an opening quote; a CJK one at its full-width mark.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'“\u2018(])|(?<=[。\uff01\uff1f])")
_ABBREVIATION = re.compile(r"\b(?:e\.g|i\.e|etc|vs|cf|approx|incl)\.$", re.IGNORECASE)
#: A greeting ends at punctuation before a space or the end, so ``hello.py``
#: and ``Hi-C`` are not greetings; a dash may also end one before a word. The
#: word after the greeting is matched possessively, so a long run of dashes
#: takes linear time.
_GREETING = re.compile(
    r"^(?:hi|hello|hey|hiya)(?:\s+[^\s,!.:;—\u2013]++)?"
    r"(?:\s*[,!.:;—\u2013-]+(?:(?<=[—\u2013])|(?=\s|$))\s*|\s*$)",
    re.IGNORECASE,
)
_REQUEST = re.compile(
    r"^(?:"
    r"(?:please|pls|plz|kindly)[\s,]+"
    r"|(?:can|could|would|will)\s+(?:you|u)\s+(?:please\s+|kindly\s+)?"
    r"|i\s*(?:'d|\u2019d|\s+would)\s+like\s+(?:you\s+)?to\s+"
    r"|i\s+(?:want|need)\s+(?:you\s+)?to\s+"
    r"|help\s+me\s+(?:to\s+)?"
    r"|(?:请帮我|请帮忙|麻烦帮我|麻烦你|帮我|请你)(?!们)"
    r")",
    re.IGNORECASE,
)
_QUOTE_PAIRS = {'"': '"', "'": "'", "“": "”", "\u2018": "\u2019", "「": "」", "『": "』"}
_CLOSING_QUOTES = {closer: opener for opener, closer in _QUOTE_PAIRS.items()}
_WRAPPERS = {"<": ">", **_QUOTE_PAIRS}
_TRAILING = ".,;:…。\uff0c\uff1b\uff1a、 "


def _printable(text: str) -> str:
    """Drop control and format characters, and collapse whitespace."""
    kept = "".join(
        char for char in text if char.isspace() or not unicodedata.category(char).startswith("C")
    )
    return " ".join(kept.split())


def _short_url(url: str) -> str:
    """``https://www.host/a/b/c?q`` as ``host/…/c``: enough to tell links apart.

    A last segment that is only a number keeps the one before it, so an issue
    reads ``host/…/issues/123``.
    """
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").removeprefix("www.")
    except ValueError:
        return url
    if not host:
        return url
    segments = [_printable(unquote(segment)) for segment in parts.path.split("/")]
    segments = [segment for segment in segments if segment]
    kept = 2 if len(segments) >= 2 and segments[-1].isdigit() else 1
    if len(segments) <= kept:
        return "/".join([host, *segments])
    return "/".join([host, "…", *segments[-kept:]])


def _replace_url(match: re.Match[str]) -> str:
    """Shorten one link, and drop the quotes or angle brackets that only wrap it."""
    url = match["url"]
    trimmed = url.rstrip(_URL_TAIL)
    tail = url[len(trimmed) :]
    opener, closer = match["open"], match["close"]
    if opener and not tail and _WRAPPERS.get(opener) == closer:
        return _short_url(trimmed)
    return f"{opener}{_short_url(trimmed)}{tail}{closer}"


def _plain_line(line: str) -> str:
    """A printable prompt line without its markup: markers, links, code ticks and bold."""
    text = _LINE_MARKERS.sub("", line)
    text = _MARKDOWN_LINK.sub(lambda match: match[1], text)
    text = _URL.sub(_replace_url, text)
    text = _BOLD.sub(lambda match: match[1], text.replace("`", ""))
    return _printable(text)


def _sentences(text: str) -> list[str]:
    """Split a line into sentences, keeping "e.g." and the like inside one."""
    sentences: list[str] = []
    start = 0
    for boundary in _SENTENCE_END.finditer(text):
        end = boundary.start()
        # Only the few characters an abbreviation can take, however long the piece.
        if _ABBREVIATION.search(text, max(start, end - 12), end):
            continue
        sentences.append(text[start:end])
        start = boundary.end()
    sentences.append(text[start:])
    return [sentence.strip() for sentence in sentences if sentence.strip()]


def _strip_quotes(text: str) -> str:
    """Drop quotes that wrap the whole text, and one left open at either end.

    A pair wraps the text only when its closing quote does not also occur
    inside it: ``"Add" button should read "Save"`` quotes two phrases.
    """
    while len(text) >= 2 and _QUOTE_PAIRS.get(text[0]) == text[-1] and text[-1] not in text[1:-1]:
        text = text[1:-1].strip()
    # An apostrophe at either end is usually part of a word ("the users'").
    first = text[:1]
    if first in _QUOTE_PAIRS and first != "'" and _QUOTE_PAIRS[first] not in text[1:]:
        text = text[1:].lstrip()
    last = text[-1:]
    if last in _CLOSING_QUOTES and last != "'" and _CLOSING_QUOTES[last] not in text[:-1]:
        text = text[:-1].rstrip()
    return text


def _without_opener(text: str) -> tuple[str, bool]:
    """Drop a greeting and a request opener; say whether anything was dropped."""
    stripped = _REQUEST.sub("", _GREETING.sub("", text, count=1), count=1)
    return stripped, stripped != text


def _capitalized(text: str) -> str:
    """Capitalize a first word written all in lowercase ASCII, as a title starts."""
    first = text.split(" ", 1)[0]
    if first.isascii() and first.isalpha() and first.islower():
        return text[0].upper() + text[1:]
    return text


def _meaningful(text: str) -> str | None:
    """``text`` without wrapping quotes and trailing punctuation, if a word is left."""
    text = _strip_quotes(text.strip()).rstrip(_TRAILING)
    return text if any(char.isalnum() for char in text) else None


def _title_of(sentence: str) -> str | None:
    """A title for one sentence, or ``None`` when it is only a greeting or markup."""
    text, dropped = _without_opener(_strip_quotes(sentence))
    if not dropped:
        return _meaningful(text)
    # "Can you fix X?" names the task "Fix X".
    title = _meaningful(text.rstrip("?\uff1f "))
    return _capitalized(title) if title is not None else None


def _shorten_title(value: str) -> str:
    """Cut ``value`` to :data:`MAX_TITLE_CHARS`, at a word's end when one is near."""
    if len(value) <= MAX_TITLE_CHARS:
        return value
    cut = value[: MAX_TITLE_CHARS - 1]
    space = cut.rfind(" ")
    if space >= MAX_TITLE_CHARS - 1 - _WORD_CUT_WINDOW:
        cut = cut[:space]
    return cut.rstrip(_TRAILING) + "…"


def _prompt_lines(prompt: str) -> Iterator[str]:
    """The prompt's printable lines outside fenced code, :data:`_SCAN_CHARS` in all."""
    budget = _SCAN_CHARS
    fenced = False
    for line in prompt.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
            continue
        text = "" if fenced else _printable(line)[:budget]
        if text:
            yield text
            budget -= len(text)
            if budget <= 0:
                return


def fallback_title(prompt: str) -> str:
    """Return a short title for ``prompt``: its first meaningful sentence, tidied.

    A sentence that is only a greeting ("Hi!") is passed over for the next one;
    a prompt that is nothing but a greeting keeps it.
    """
    greeting: str | None = None
    for line in _prompt_lines(prompt):
        for sentence in _sentences(_plain_line(line)):
            title = _title_of(sentence)
            if title is not None:
                return _shorten_title(title)
            greeting = greeting or _meaningful(sentence)
    return _shorten_title(greeting) if greeting else NO_TITLE


def agent_title(reported: object) -> str | None:
    """The name an agent gave its session, tidied as a title; ``None`` when none is left.

    Its first line with a word in it, printable, without wrapping quotes or
    trailing punctuation, cut to :data:`MAX_TITLE_CHARS` like a prompt's title.
    """
    if not isinstance(reported, str):
        return None
    for line in reported[:_SCAN_CHARS].splitlines():
        title = _meaningful(_printable(line))
        if title is not None:
            return None if is_warmup_title(title) else _shorten_title(title)
    return None


def is_warmup_title(value: Any) -> bool:
    """Recognize the proxy's completion-shaped status, including old truncations."""
    return isinstance(value, str) and value.strip().strip("\"'“”\u2018\u2019` ").startswith(
        "⏳ The model is starting up"
    )

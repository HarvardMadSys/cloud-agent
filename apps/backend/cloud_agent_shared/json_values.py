"""How many values a JSON text holds, told before it is decoded.

Decoding keeps the event loop busy, and its cost in time and memory follows the number of values
more than the size of the text.
"""

from __future__ import annotations

from typing import Final

#: A text of more strings than this is not split at its quotes, as each piece is an object too:
#: half of them is already more values than any caller takes.
_MOST_STRINGS: Final = 500_000


def count_values(text: str) -> int:
    """The number of values in the JSON ``text``; an empty list or object may count twice.

    Every value but the first follows a comma or opens its container, so the commas and openings
    outside strings are counted. ``text`` must be the very string that is decoded: given bytes,
    ``json.loads`` also reads UTF-16, whose quotes are not found here.
    """
    raw = text.encode(errors="surrogatepass").replace(b"\\\\", b"").replace(b'\\"', b"")
    strings = raw.count(b'"') // 2
    if strings > _MOST_STRINGS:
        # At least every second string is a value, the others being names, and all are in one.
        return 1 + strings // 2
    outside = b"".join(raw.split(b'"')[::2])
    return 1 + len(outside) - len(outside.translate(None, b",[{"))

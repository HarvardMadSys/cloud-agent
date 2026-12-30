"""A tokenizer-free estimate of how many tokens a text takes, always labelled as one.

Four characters per token, but one per CJK character and one per two characters
of other non-ASCII text, as BPE vocabularies such as cl100k and o200k roughly
encode them. Dense code encodes closer to three, so it is undercounted.
"""

from __future__ import annotations

import re
from typing import NamedTuple

#: Runs of CJK ideographs, kana, Hangul, and full-width forms. Whole runs, because one match for each
#: character of a long text is slow.
_CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿가-힯豈-﫿＀-￯]+")
CHARS_PER_TOKEN = 4

ESTIMATE_BASIS = "chars_cjk_v1"


class TextSize(NamedTuple):
    """How long a text is: its characters, and the tokens they are estimated to take."""

    chars: int
    tokens: int


def size_of(text: str) -> TextSize:
    """The size of ``text``."""
    return TextSize(len(text), estimate_from_counts(*split_counts(text)))


def split_counts(text: str) -> tuple[int, int, int]:
    """(ASCII characters, CJK characters, other characters) of ``text``."""
    if text.isascii():
        return len(text), 0, 0
    cjk = len(text) - len(_CJK.sub("", text))
    ascii_chars = len(text.encode("ascii", "ignore"))
    return ascii_chars, cjk, max(0, len(text) - ascii_chars - cjk)


def estimate_from_counts(ascii_chars: int, cjk: int, other: int) -> int:
    """Estimated tokens from the three character counts."""
    ascii_tokens = -(-max(0, ascii_chars) // CHARS_PER_TOKEN)
    other_tokens = -(-max(0, other) // 2)
    return ascii_tokens + max(0, cjk) + other_tokens

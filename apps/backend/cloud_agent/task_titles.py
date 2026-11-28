"""Short task titles: the first meaningful line of a conversation's prompt.

A conversation is titled from its first prompt when it is created, and its
owner may rename it. No model is asked for a title.
"""

from __future__ import annotations

import unicodedata

from cloud_agent.settings import integer_setting


def _shorten_title(value: str) -> str:
    max_chars = integer_setting("task_titles.max_chars")
    if len(value) <= max_chars:
        return value
    return value[: max_chars - 1].rstrip() + "…"


def fallback_title(prompt: str) -> str:
    """Return a compact first meaningful line of ``prompt``."""
    for line in prompt.splitlines():
        cleaned = " ".join(
            "".join(
                char
                for char in line
                if char.isspace() or not unicodedata.category(char).startswith("C")
            ).split()
        )
        if any(char.isalnum() for char in cleaned):
            return _shorten_title(cleaned)
    return "New task"

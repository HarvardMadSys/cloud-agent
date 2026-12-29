"""The prompt of the turn a chat is forked at, by which its place in the agent's history is found."""

from __future__ import annotations

from hashlib import sha256
from typing import NamedTuple


class ForkPrompt(NamedTuple):
    """A prompt by its length and digest, and its place among the chat's equal ones.

    The platform puts files, skills and a goal before a prompt, so the text in the history ends
    with it. Turns whose prompts end with this one's text count as equal.
    """

    #: In characters, without the space around the text.
    length: int
    sha256: str
    #: Which of the equal turns it is, from 1, and how many the chat has.
    nth: int
    of: int


def fork_prompt(text: str, nth: int, of: int) -> ForkPrompt | None:
    """The prompt ``text`` as the ``nth`` of ``of`` equal ones, or ``None`` if nothing tells it."""
    text = text.strip()
    if not text or not 1 <= nth <= of:
        return None
    return ForkPrompt(len(text), sha256(text.encode("utf-8", "surrogatepass")).hexdigest(), nth, of)

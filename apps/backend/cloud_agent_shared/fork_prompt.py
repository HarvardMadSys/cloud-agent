"""The prompt of the turn a chat is forked at, by which its place in the agent's history is found."""

from __future__ import annotations

from hashlib import sha256
from typing import NamedTuple

#: What :meth:`str.strip` takes off a text, for a database query that has to do the same.
WHITESPACE = (
    "\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006"
    "\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)


class ForkPrompt(NamedTuple):
    """A prompt by its length and digest, and its place among the chat's equal ones.

    The platform puts files, skills and a goal before a prompt, so the text in the history ends
    with it. Turns whose prompts end with this one's text count as equal. Claude does not keep the
    space between a command's name and its arguments, so any space there is equal too.
    """

    #: In characters, without the space around the text, and with one after a command's name.
    length: int
    sha256: str
    #: Which of the equal turns it is, from 1, and how many the chat has.
    nth: int
    of: int
    #: How many interrupted ones are among them, up to this turn and after it. The history may
    #: lack their prompts.
    interrupted_to: int = 0
    interrupted_after: int = 0


def prompt_parts(text: str) -> tuple[str, str]:
    """The name of the slash command that ``text`` is, or nothing, and the rest of it."""
    name, *rest = text.split(None, 1) if text.lstrip().startswith("/") else ("", text)
    return name, "".join(rest).strip()


def fork_prompt(
    text: str, nth: int, of: int, interrupted_to: int = 0, interrupted_after: int = 0
) -> ForkPrompt | None:
    """The prompt ``text`` as the ``nth`` of ``of`` equal ones; None if it cannot be compared."""
    text = " ".join(filter(None, prompt_parts(text)))
    if not text or not 1 <= nth <= of:
        return None
    digest = sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    return ForkPrompt(len(text), digest, nth, of, interrupted_to, interrupted_after)

"""The UUIDs by which a Fork knows a message that Claude read after its answer.

Claude keeps the UUID of every message in its history. ``claude-session-fork`` has the same
constants and reads them there.
"""

from __future__ import annotations

import uuid

#: How the UUID of a message sent into a running turn begins.
SENT_INTO_TURN = "5e17da7e-1a7e-"
#: How that of a prompt begins which is such a message, sent again. The rest is the message's own.
SENT_AGAIN = "5e17da7e-1a7f-"


def id_in_turn() -> str:
    """A new UUID for a message sent into a running turn."""
    return SENT_INTO_TURN + str(uuid.uuid4())[len(SENT_INTO_TURN) :]


def id_sent_again(unread: dict[str, str], prompt: str) -> str | None:
    """The UUID for ``prompt`` if it is one of ``unread``, the texts by UUID, which it leaves.

    The platform may have put files or notes before the message, so the longest text that the
    prompt ends with is it, and the first of equal ones.
    """
    texts = {sent_as: text.strip() for sent_as, text in unread.items()}
    ends = [sent_as for sent_as, text in texts.items() if text and prompt.rstrip().endswith(text)]
    if not ends:
        return None
    sent_as = max(ends, key=lambda end: len(texts[end]))
    del unread[sent_as]
    return SENT_AGAIN + sent_as[len(SENT_INTO_TURN) :]

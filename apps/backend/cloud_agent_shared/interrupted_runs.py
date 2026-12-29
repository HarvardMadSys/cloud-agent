"""What a run that was cut short says when its chat keeps its session.

The host sends the text with its report, and the control plane ends the turn with it whoever ends
the turn. It knows such a turn by it when a later Fork has to find a message in the agent's
history. The web app shows its own words.
"""

from __future__ import annotations

from typing import NamedTuple

#: In every such text, and is how the control plane and the web app know it.
RUN_INTERRUPTED = "This run was interrupted."

RUN_INTERRUPTED_GUIDANCE = (
    f"{RUN_INTERRUPTED} The agent may have worked on for a while, and commands it started may go "
    "on until your next message. Your message or the run's last steps may be missing from its "
    "memory. Check the files, then send a message to go on."
)

#: The same of a run that was admitted, but whose runner never sent the prompt.
MESSAGE_NOT_SENT_GUIDANCE = (
    f"{RUN_INTERRUPTED} Your message did not reach the agent. Send it again to go on."
)


def message_not_sent_detail(reason: str | None = None) -> str:
    """The detail of a run whose prompt was never sent, with why when its owner may read that."""
    return f"{MESSAGE_NOT_SENT_GUIDANCE} ({reason})" if reason else MESSAGE_NOT_SENT_GUIDANCE


#: After so many interrupted runs with no settled one between them, the next gives the chat up.
MAX_INTERRUPTED_IN_A_ROW = 3


def interrupted_detail(reason: str | None = None) -> str:
    """The detail of an interrupted run, with why it ended when its owner may read that."""
    return RUN_INTERRUPTED_GUIDANCE if not reason else f"{RUN_INTERRUPTED_GUIDANCE} ({reason})"


class NumberedTurns(NamedTuple):
    """The numbers of a chat's turns, seen from the turn it is forked at.

    The agent's history holds the prompts in the order of these numbers. It may lack the prompt of
    an interrupted turn, which has a number all the same.
    """

    #: The highest number.
    latest: int
    #: How many interrupted turns have a number up to the forked turn's, and how many a higher one.
    interrupted_to: int = 0
    interrupted_after: int = 0

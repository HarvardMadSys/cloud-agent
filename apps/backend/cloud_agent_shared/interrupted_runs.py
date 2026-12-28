"""What a run that was cut short says when its chat keeps its session.

The host sends the text with its report, and the control plane ends the turn with it whoever ends
the turn. It finds such a turn by it when a later Fork has to count the prompts in the agent's
history. The web app shows its own words.
"""

from __future__ import annotations

#: In every such text, and is how the control plane and the web app know it.
RUN_INTERRUPTED = "This run was interrupted."

RUN_INTERRUPTED_GUIDANCE = (
    f"{RUN_INTERRUPTED} The agent may have worked on for a while, and commands it started may go "
    "on until your next message. Your message or the run's last steps may be missing from its "
    "memory. Check the files, then send a message to go on."
)

#: After so many interrupted runs with no settled one between them, the next gives the chat up.
MAX_INTERRUPTED_IN_A_ROW = 3


def interrupted_detail(reason: str | None = None) -> str:
    """The detail of an interrupted run, with why it ended when its owner may read that."""
    return RUN_INTERRUPTED_GUIDANCE if not reason else f"{RUN_INTERRUPTED_GUIDANCE} ({reason})"

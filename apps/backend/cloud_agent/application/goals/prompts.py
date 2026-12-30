"""The two places a goal reaches a model: the turn preamble, and an automatic round.

Both travel the ordinary ``task_prompt``, and the report is the model's own final
message, so every runtime can run a goal without a tool.
"""

from __future__ import annotations

import json
from typing import Any

from cloud_agent.application.goals.report import (
    GOAL_REPORT_FENCE,
    MAX_EVIDENCE_CHARS,
    MAX_EVIDENCE_ITEMS,
    REPORT_VERSION,
)
from cloud_agent.domain.goals import MAX_REASON_CHARS

REPORT_INSTRUCTIONS = (
    "If and only if you are finishing — the objective is met, or you genuinely "
    "need something from the user that you cannot get inside this workspace — "
    "end your final message with this block, last, with nothing after it:\n"
    f"```{GOAL_REPORT_FENCE}\n"
    f'{{"version":{REPORT_VERSION},"outcome":"complete","reason":"<what was done and how it was verified>",'
    '"evidence":["<command you ran and its result>"]}\n'
    "```\n"
    'Use "needs_input" instead of "complete" when you are blocked on the user, '
    "and put exactly what you need in reason. Anything else — still working, "
    "nothing to report — means no block at all: keep working and say so in prose."
)

#: For a round that no owner started, so that nobody may be there to answer. A question holds
#: the turn until its time limit.
_NO_QUESTIONS = (
    "Nobody may be watching this round, so do not ask the user a question with a tool that "
    'waits for the answer. Report "needs_input" instead.'
)

_REPORT_BOUNDS = (
    f"`reason` is required and at most {MAX_REASON_CHARS} characters; "
    f"`evidence` is optional, at most {MAX_EVIDENCE_ITEMS} items, "
    f"each at most {MAX_EVIDENCE_CHARS} characters."
)


def prompt_with_goal(prompt: str, goal: dict[str, Any] | None) -> str:
    """Prefix an active goal to a turn's prompt; pass everything else through."""
    if goal is None or goal["state"] != "active":
        return prompt
    header = (
        "<conversation_goal>\n"
        f"Objective: {json.dumps(goal['objective'], ensure_ascii=False)}\n"
        f"Automatic rounds run so far: {goal['rounds_used']}{_rounds_bound(goal)}\n"
        "This conversation has a completion goal set by the user. Work toward it "
        "in every turn. "
        f"{REPORT_INSTRUCTIONS}\n"
        f"{_REPORT_BOUNDS}\n"
        'Report "complete" only after you have run the check the objective names '
        "and the result is in this turn's own output.\n"
        "</conversation_goal>\n\n"
    )
    return f"{header}{prompt}"


def _rounds_bound(goal: dict[str, Any]) -> str:
    bound = goal["max_rounds"]
    return "" if bound is None else f" of at most {bound} the user allows"


def render_round_prompt(
    *,
    objective: str,
    round_number: int,
    max_rounds: int | None,
    previous: str | None = None,
) -> str:
    """The body of one automatic work round."""
    total = "" if max_rounds is None else f' of="{max_rounds}"'
    lines = [
        f'<goal_round kind="work" round="{round_number}"{total}>',
        "This turn was started by the platform because the conversation has an "
        "active goal. Continue working toward the objective in this same "
        "conversation. Treat the current workspace, tool results and files as "
        "authoritative; inspect them instead of assuming earlier narration is "
        "still current. Make concrete progress and verify the result before "
        "reporting.",
    ]
    if previous:
        lines.append(f"What the previous turn reported: {previous}")
    lines.append(f"Objective: {json.dumps(objective, ensure_ascii=False)}")
    lines.append(REPORT_INSTRUCTIONS)
    lines.append(_NO_QUESTIONS)
    lines.append(_REPORT_BOUNDS)
    lines.append("</goal_round>")
    return "\n".join(lines)


__all__ = ["REPORT_INSTRUCTIONS", "prompt_with_goal", "render_round_prompt"]

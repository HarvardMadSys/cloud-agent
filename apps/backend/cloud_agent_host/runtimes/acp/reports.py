"""What an agent over ACP reports in fields of its own: its token usage and its tools' output.

ACP names neither. The shapes are those of Grok Build 1.0.92 and Antigravity 1.5.25.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: Grok's counters of one prompt. Its input includes what the cache served.
_GROK_USAGE = {
    "input_tokens": "inputTokens",
    "output_tokens": "outputTokens",
    "cache_read_tokens": "cachedReadTokens",
    "cache_write_tokens": "cacheCreationTokens",
    "reasoning_output_tokens": "reasoningTokens",
}
#: Antigravity's counters of one prompt. Its input leaves the cache out, and its output
#: includes the reasoning.
_ANTIGRAVITY_USAGE = {
    "input_tokens": "inputTokens",
    "output_tokens": "outputTokens",
    "cache_read_tokens": "cachedReadTokens",
    "cache_write_tokens": "cachedWriteTokens",
    "reasoning_output_tokens": "thoughtTokens",
}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def _counters(usage: object, names: Mapping[str, str]) -> dict[str, int] | None:
    """The counters by the platform's names, or ``None`` unless every one is a whole number."""
    counters = {ours: _mapping(usage).get(theirs) for ours, theirs in names.items()}
    if all(type(count) is int and count >= 0 for count in counters.values()):
        return counters  # type: ignore[return-value]
    return None


def grok_usage(line: Mapping[str, Any], session_id: str | None) -> dict[str, int] | None:
    """What a prompt spent, from the notification by which Grok ends it, failed ones included.

    A subagent's is about a session of its own. Grok adds a subagent it waited for to the
    prompt itself.
    """
    params = _mapping(line.get("params"))
    update = _mapping(params.get("update"))
    if update.get("sessionUpdate") != "turn_completed" or params.get("sessionId") != session_id:
        return None
    return _counters(update.get("usage"), _GROK_USAGE)


def antigravity_usage(line: Mapping[str, Any]) -> dict[str, int] | None:
    """What a prompt spent, from its answer."""
    return _counters(_mapping(line.get("result")).get("usage"), _ANTIGRAVITY_USAGE)


def exit_code(raw: object) -> int:
    """The exit code in a command's ``rawOutput``: both agents call a command that ran completed.

    Grok names what its output is of. Its search has an exit code too, 1 where nothing matched.
    """
    output = _mapping(raw)
    code = output.get("exit_code")
    return code if type(code) is int and output.get("type") in (None, "Bash") else 0


def grok_output(raw: object) -> str | None:
    """The text in a ``rawOutput`` of Grok's that the call's content leaves out."""
    output = _mapping(raw)
    kind = str(output.get("type"))
    read = _GROK_TEXTS.get(kind)
    if read is None:
        return None
    text = read(output)
    if text is None:
        # A failure is named by its kind, and its reason is all it holds.
        text = next((value for key, value in output.items() if key != "type"), None)
    return text if isinstance(text, str) else None


def _command_text(output: Mapping[str, Any]) -> object:
    """A failed command's output with the exit code before it, which the content never names."""
    return output.get("output_for_prompt") if exit_code(output) else ""


def _task_text(output: Mapping[str, Any]) -> str | None:
    """How the commands in the background that were asked after are doing, and their output."""
    several = _mapping(output.get("MultiResult")).get("results")
    tasks = several if isinstance(several, list) else [output.get("Result")]
    texts = []
    for task in map(_mapping, tasks):
        if not task:
            continue
        code = task.get("exit_code")
        state = f"{task.get('status')}" + (f", exit code {code}" if type(code) is int else "")
        name = f"{task.get('command')}: " if several is not None else ""
        texts.append(f"{name}{state}\n{task.get('output') or ''}".strip())
    return "\n\n".join(texts) or None


def _schedules_text(output: Mapping[str, Any]) -> str:
    """The schedules, one to a line."""
    tasks = output.get("tasks")
    lines = [
        f"{task.get('intervalHuman')}: {task.get('prompt')}"
        for task in map(_mapping, tasks if isinstance(tasks, list) else ())
    ]
    return "\n".join(lines) or "No scheduled tasks."


#: The text of each kind of output that Grok sends without content.
_GROK_TEXTS: dict[str, Callable[[Mapping[str, Any]], object]] = {
    "Bash": _command_text,
    "ListDir": lambda output: _mapping(output.get("Content")).get("content"),
    "Todo": lambda output: _mapping(output.get("TodosUpdated")).get("summary_for_prompt"),
    "TaskOutput": _task_text,
    "KillTask": lambda output: _mapping(output.get("Result")).get("message"),
    "Monitor": lambda output: f"Monitor {output.get('taskId')} started.",
    "SchedulerCreate": lambda output: f"Scheduled {output.get('humanSchedule')}.",
    "SchedulerDelete": lambda output: output.get("message"),
    "SchedulerList": _schedules_text,
    "Workflow": lambda output: output.get("message"),
}

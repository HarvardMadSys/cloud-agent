"""What an agent over ACP reports in its own way: token usage, tools' output and retries.

ACP names none of them. The shapes are those of Grok Build 1.0.92 and Antigravity 1.5.25.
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


def grok_retry(line: Mapping[str, Any]) -> dict[str, Any] | None:
    """The notice that Grok sends a failed model request again, as Claude Code's adapter has it.

    A subagent's requests are reported too, for its own session.
    """
    update = _mapping(_mapping(line.get("params")).get("update"))
    if update.get("sessionUpdate") != "retry_state" or update.get("type") != "retrying":
        return None
    counts = {name: update.get(name) for name in ("attempt", "max_retries")}
    reason = update.get("reason")
    return {
        "phase": "api_retry",
        **{name: count for name, count in counts.items() if type(count) is int},
        "message": reason if isinstance(reason, str) else "",
    }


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
    for text in (read(output), _failure_text(output), _GROK_PLAIN_TEXTS.get(kind)):
        if isinstance(text, str):
            return text
    return None


def _failure_text(output: Mapping[str, Any]) -> str | None:
    """The reason of a failure, which is named by its kind, as in ``{"NotFound": "..."}``."""
    reasons = (
        value
        for key, value in output.items()
        if isinstance(value, str) and (key[:1].isupper() or key == "error")
    )
    return next(reasons, None)


def _command_text(output: Mapping[str, Any]) -> object:
    """A failed command's output with the exit code before it, which the content never names."""
    return output.get("output_for_prompt") if exit_code(output) else ""


def _line(*fields: object, lead: str = "", end: str = "") -> str | None:
    """The fields that are there, with ``lead`` before and ``end`` after them."""
    there = ": ".join(field for field in fields if isinstance(field, str) and field)
    return f"{lead}{there}{end}" if there else None


def _task_text(output: Mapping[str, Any]) -> str | None:
    """How the commands in the background that were asked after are doing, and their output."""
    several = _mapping(output.get("MultiResult")).get("results")
    tasks = several if isinstance(several, list) else [output.get("Result")]
    texts = []
    for task in map(_mapping, tasks):
        code = task.get("exit_code")
        states = (task.get("status"), f"exit code {code}" if type(code) is int else None)
        state = ", ".join(state for state in states if isinstance(state, str))
        # A task that does not exist has no command.
        first = _line(task.get("command") if several is not None else None, state)
        texts.append(f"{first or ''}\n{task.get('output') or ''}".strip())
    return "\n\n".join(filter(None, texts)) or None


def _schedules_text(output: Mapping[str, Any]) -> str | None:
    """The schedules, one to a line."""
    tasks = output.get("tasks")
    if not isinstance(tasks, list) or _failure_text(output) is not None:
        return None
    lines = [_line(task.get("intervalHuman"), task.get("prompt")) for task in map(_mapping, tasks)]
    return "\n".join(filter(None, lines)) or (None if tasks else "No scheduled tasks.")


#: The text of each kind of output that Grok sends without content.
_GROK_TEXTS: dict[str, Callable[[Mapping[str, Any]], object]] = {
    "Bash": _command_text,
    "ListDir": lambda output: _mapping(output.get("Content")).get("content"),
    "Todo": lambda output: _mapping(output.get("TodosUpdated")).get("summary_for_prompt"),
    "TaskOutput": _task_text,
    "KillTask": lambda output: _mapping(output.get("Result")).get("message"),
    "Monitor": lambda output: _line(output.get("taskId"), lead="Monitor ", end=" started."),
    "SchedulerCreate": lambda output: _line(
        output.get("humanSchedule"), lead="Scheduled ", end="."
    ),
    "SchedulerDelete": lambda output: output.get("message"),
    "SchedulerList": _schedules_text,
    "Workflow": lambda output: output.get("message"),
}
#: The text where the field that says more is missing.
_GROK_PLAIN_TEXTS = {
    "Monitor": "Monitor started.",
    "SchedulerCreate": "Scheduled.",
    "Workflow": "Workflow started.",
}

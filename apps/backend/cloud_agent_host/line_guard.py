"""Keep a turn running past one CLI line its parser fails on.

A parser should read any value in any field of a line, and
``tests/unit/test_malformed_runtime_lines.py`` checks that each does. This is
for the shape nobody thought of: an exception from a parser ends the turn's
stream, and the chat with it, over a line that may only have reported a tool.

It is narrow, because a turn that skips the wrong line is worse than one that
fails:

- Only a line that *only reports* is skipped: it does not end the turn, ask or
  resolve a question, answer a request, name the session, or carry any of the
  answer. Each session lists the kinds that qualify
  (``JsonResidentSession.line_only_reports``), so a kind it does not list, or
  cannot read, still fails the turn. Skipping the others could leave the turn
  waiting for ever, or completed without its answer.
- Only what turns such a line into events is covered: not reading the process,
  nor the check that ends the turn, nor anything that writes to the process.
- Only the errors that data of the wrong shape raises are caught. A dead
  process, a refused write, a cancellation and an interrupt are none of them.
- The parsers of those lines leave no state half-changed that a later line
  would misread: at worst a tool's call, a preview, or the link from a
  subagent to its call, and with it that subagent's usage, is missing.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from cloud_agent_host.harness_event import HarnessEvent
from cloud_agent_host.runtimes import RAW, raw_payload

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger("cloud_agent_host.line_guard")

#: What reading a value of the wrong type or shape raises. ``DriverError`` and
#: ``OSError`` are not among them.
_WRONG_SHAPE = (
    ArithmeticError,
    AttributeError,
    LookupError,
    RecursionError,
    TypeError,
    ValueError,
)


def events_or_raw_line(
    line: str,
    parse: Callable[[], list[HarnessEvent]],
    *,
    only_reports: Callable[[], bool],
    runtime: str,
) -> list[HarnessEvent]:
    """The events ``parse`` reads ``line`` as, or the line itself, raw, if it cannot.

    A line that does more than report (``only_reports``) raises as before.
    """
    try:
        return parse()
    except _WRONG_SHAPE as exc:
        if not only_reports():
            raise
        # The type alone: the message of an error like KeyError quotes the line.
        logger.warning(
            "an Agent CLI line could not be read; kept raw",
            extra={
                "event": "agent_line_unreadable",
                "runtime": runtime,
                "error_type": type(exc).__name__,
            },
        )
        return [HarnessEvent(RAW, raw_payload(line, reason="unreadable line"), raw_line=line)]


__all__ = ["events_or_raw_line"]

"""Keep a turn running past one CLI line its parser fails on.

Narrow on purpose, because skipping the wrong line is worse than failing the turn:

- Only a line that *only reports* is skipped (``JsonResidentSession.line_only_reports``).
  Skipping another could leave the turn waiting forever, or completed without its answer.
- Only what turns such a line into events is covered, and only the errors that data of the
  wrong shape raises: not a dead process, a refused write or a cancellation.
- The parsers of those lines leave no state half-changed that a later line would misread.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from cloud_agent_host.cli_events.harness_event import HarnessEvent
from cloud_agent_host.cli_events.normalized_event import RAW, raw_payload

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger("cloud_agent_host.line_guard")

#: What reading a value of the wrong type or shape raises; not ``DriverError`` or ``OSError``.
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
    """The events ``parse`` reads ``line`` as, or the line itself, raw, if it cannot."""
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

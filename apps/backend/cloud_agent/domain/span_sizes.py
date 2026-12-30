"""How much the input and the output of a span would add to a model's context.

The store keeps these sizes beside a span. They are derived from its texts, which are in the log
only, so a reader that adds up what a request carried needs none of them.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.storable_fields import INTEGER_MAX
from cloud_agent_shared.text_tokens import TextSize, size_of
from cloud_agent_shared.trajectory.records import Note, Open

if TYPE_CHECKING:
    from cloud_agent_shared.trajectory.records import End
    from cloud_agent_shared.trajectory.spans import Span

#: The kinds of spans that have a text.
_WITH_TEXT = frozenset({"thinking", "text", "tool", "message", "event"})


class SpanSizes:
    """The sizes that records tell of, by the number of their span."""

    def __init__(self) -> None:
        """Start with none."""
        self.inputs: dict[int, TextSize] = {}
        self.outputs: dict[int, TextSize] = {}
        #: The spans whose output is the text they grew, which is in the log.
        self.grown: dict[int, Span] = {}

    def add(self, before: Span | None, record: Open | Note | End, after: Span) -> None:
        """Take the sizes from ``record``, which made the span ``after`` of ``before``."""
        if after.kind not in _WITH_TEXT:
            return
        if before is None and isinstance(record, Open) and record.input is not None:
            called = after.name or "" if after.kind == "tool" else ""
            self.inputs[after.no] = size_of(called + _written(record.input))
        if _is_told(after) and (before is None or not _is_told(before)):
            output = None if isinstance(record, Note) else record.output
            if output is not None:
                self.outputs[after.no] = size_of(_written(output))
            elif "output_chars" in after.facts:
                told = after.facts["output_chars"], after.facts.get("output_estimate", 0)
                self.outputs[after.no] = TextSize(*(min(size, INTEGER_MAX) for size in told))
            else:
                self.grown[after.no] = after


def _is_told(span: Span) -> bool:
    """Whether the model has the span's output: a call can return and its work go on."""
    return span.state != "open" or "returned_ms" in span.facts


def _written(content: Any) -> str:
    return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)

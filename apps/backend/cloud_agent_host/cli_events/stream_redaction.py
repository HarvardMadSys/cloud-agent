"""Masking a stream's pieces, so that no two stored rows hold the halves of one secret.

Each stream has a redactor of its own, which holds back a tail that may begin a secret until
the next piece, or the stream's end, settles it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple

from cloud_agent_host.cli_events.stream_deltas import ENDED_STREAM, STREAM, with_delta
from cloud_agent_shared.event_payloads import parsed_cli_line
from cloud_agent_shared.secret_redaction import SecretRedactor

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from cloud_agent_host.cli_events.normalized_event import NormalizedEvent


class Row(NamedTuple):
    """One event to store, its payload already masked."""

    event_type: str
    payload: dict[str, Any]
    #: Of the event it came from: for held-back text, the last one that added to it.
    occurred_at: datetime | None


@dataclass
class _Stream:
    """One open stream: its redactor, and how its latest row is built around a piece."""

    redactor: SecretRedactor
    part: Any = None
    row: Callable[[str], Row] | None = None

    def tail(self) -> list[Row]:
        """The row for what the redactor still holds back, if anything."""
        held = self.redactor.flush()
        return [self.row(held)] if held and self.row is not None else []


def _native_row(event: NormalizedEvent, mark: dict[str, Any]) -> tuple[dict[str, Any], str] | None:
    """The native record a marked row stores, and its piece; ``None`` when neither copy is whole."""
    value = event.payload.get("notification")
    try:
        if not isinstance(value, dict):
            value = parsed_cli_line(event.payload["text"])
        piece = value
        for name in mark["path"]:
            piece = piece[name]
    except (LookupError, TypeError, ValueError):
        return None
    return (value, piece) if isinstance(piece, str) else None


class StreamRedactors:
    """The open streams of one attempt: answer previews and merged native deltas."""

    def __init__(self) -> None:
        self._streams: dict[tuple[str, ...], _Stream] = {}

    def add_secrets(self, secrets: Mapping[str, str]) -> None:
        """Mask ``secrets``, the whole set, from the next piece on, held-back tails included."""
        for stream in self._streams.values():
            stream.redactor = stream.redactor.continued(secrets)

    def rows(
        self, event: NormalizedEvent, redactor: SecretRedactor, secrets: Mapping[str, str]
    ) -> list[Row]:
        """The masked rows ``event`` stands for, in order; none for a piece held back whole."""
        payload = dict(event.payload)
        mark, ended = payload.pop(STREAM, None), payload.pop(ENDED_STREAM, None)
        masked = redactor.payload(payload)
        if isinstance(mark, dict):
            return self._delta(event, mark, masked, redactor, secrets)
        if isinstance(payload.get("delta"), str):
            return self._preview(event, masked, secrets)
        preview_id = payload.get("preview_id")
        if isinstance(preview_id, str):
            # Its complete message is here: a held-back tail would show as another answer.
            self._streams.pop(("preview", preview_id), None)
        return [*self._end(ended), Row(event.event_type, masked, event.occurred_at)]

    def drain(self) -> list[Row]:
        """What every open stream still holds back, at the attempt's end."""
        tails = [row for stream in self._streams.values() for row in stream.tail()]
        self._streams.clear()
        return tails

    def _preview(
        self, event: NormalizedEvent, masked: dict[str, Any], secrets: Mapping[str, str]
    ) -> list[Row]:
        """A piece of an answer's preview, or a reset, which replaces what was shown."""
        payload, reset = event.payload, event.payload.get("reset")
        preview_id = str(payload.get("preview_id") or payload.get("id") or event.event_type)
        key = ("preview", preview_id)
        if reset or key not in self._streams:
            self._streams[key] = _Stream(SecretRedactor(secrets))
        stream = self._streams[key]
        around = {name: value for name, value in masked.items() if name not in {"delta", "reset"}}
        stream.row = lambda piece: Row(
            event.event_type, {**around, "delta": piece}, event.occurred_at
        )
        piece = stream.redactor.feed(payload["delta"])
        if not (piece or reset):
            return []
        return [Row(event.event_type, {**masked, "delta": piece}, event.occurred_at)]

    def _delta(
        self,
        event: NormalizedEvent,
        mark: dict[str, Any],
        masked: dict[str, Any],
        redactor: SecretRedactor,
        secrets: Mapping[str, str],
    ) -> list[Row]:
        """A native delta's row, its record and ``text`` both rebuilt around the masked piece."""
        native = _native_row(event, mark)
        if native is None:
            # The payload bound cut a record that is not mostly its piece: masked as any row is.
            return [*self._end(mark["item"]), Row(event.event_type, masked, event.occurred_at)]
        value, piece = native
        stream = self._streams.setdefault(
            ("delta", mark["item"], mark["channel"]), _Stream(SecretRedactor(secrets))
        )
        # A new part is another text, and comes after all of the one before it.
        tail = stream.tail() if stream.part != mark["part"] else []
        stream.part = mark["part"]
        around = redactor.payload(with_delta(value, mark["path"], ""))

        def row(piece: str) -> Row:
            record = with_delta(around, mark["path"], piece)
            text = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
            native_copy = {"notification": record} if "notification" in masked else {}
            stored = {**masked, "text": redactor.text(text), **native_copy}
            return Row(event.event_type, stored, event.occurred_at)

        stream.row = row
        safe = stream.redactor.feed(piece)
        return [*tail, *([row(safe)] if safe else [])]

    def _end(self, item: Any) -> list[Row]:
        """Close the streams of ``item``, returning what they held back."""
        keys = [key for key in self._streams if key[:2] == ("delta", item)]
        return [row for key in keys for row in self._streams.pop(key).tail()]

"""A control plane on a mock wire that takes the uploads of one turn's log."""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent_host.cli_events.normalized_event import NormalizedEvent
from cloud_agent_host.cli_events.reply_preview import REPLY_PREVIEW
from cloud_agent_host.control_plane_client import ControlPlane
from cloud_agent_shared.trajectory.records import Grow, Open, read_record
from cloud_agent_shared.trajectory.spans import fold

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_shared.trajectory.records import Record
    from cloud_agent_shared.trajectory.spans import Span

#: The endpoint of an upload, as :meth:`RecordPlane.endpoints` names it.
RECORDS = "records"
WAIT_S = 5.0


class RecordPlane:
    """A control plane that notes every request, and answers with ``answer`` or a plain 201."""

    def __init__(self, answer: Callable[[httpx.Request], Any] | None = None) -> None:
        self.answer = answer or (lambda _request: None)
        self.requests: list[tuple[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.split("/", 6)[-1]
        self.requests.append((endpoint, json.loads(request.content) if request.content else None))
        answer = self.answer(request)
        return (
            answer if isinstance(answer, httpx.Response) else httpx.Response(answer or 201, json={})
        )

    def endpoints(self) -> list[str]:
        """What was asked for, in order."""
        return [endpoint for endpoint, _body in self.requests]

    def uploads(self) -> list[dict[str, Any]]:
        """The body of each upload that was sent, one sent again included."""
        return [body for endpoint, body in self.requests if endpoint == RECORDS]

    def numbers(self) -> list[int]:
        """The number of each upload that was sent."""
        return [body["number"] for body in self.uploads()]

    def news(self) -> list[dict[str, Any]]:
        """What the host said beside the records, where it said anything."""
        return [body["turn"] for body in self.uploads() if body["turn"]]

    def records(self) -> list[Record]:
        """The log, as the control plane stores it: each upload once."""
        stored = {body["number"]: body["records"] for body in self.uploads()}
        return [read_record(value) for number in sorted(stored) for value in stored[number]]

    def spans(self) -> list[Span]:
        """What the log adds up to, in order, without the attempt itself."""
        spans = fold(enumerate(self.records(), start=1))
        return [spans[no] for no in sorted(spans) if no > 0]

    def names(self) -> list[list[str | None]]:
        """The name of each event that each upload opened: what was told with :func:`part`."""
        return [
            [record["name"] for record in body["records"] if "name" in record]
            for body in self.uploads()
        ]

    def said(self, *kinds: str) -> list[str]:
        """What each span of ``kinds`` was opened with, in order."""
        return [
            record.output
            for record in self.records()
            if isinstance(record, Open) and record.kind in kinds and record.output is not None
        ]

    def pieces(self) -> list[str]:
        """What each piece of a text that was still being written added, in order."""
        return [record.text for record in self.records() if isinstance(record, Grow)]


class Held:
    """Holds the first request on the wire until the test lets it go."""

    def __init__(self, then: Callable[[httpx.Request], Any] | None = None) -> None:
        self.arrived = threading.Event()
        self.release = threading.Event()
        self.then = then or (lambda _request: None)

    def __call__(self, request: httpx.Request) -> Any:
        if not self.arrived.is_set():
            self.arrived.set()
            assert self.release.wait(WAIT_S), "the test never released the first upload"
        return self.then(request)


def client_of(
    plane: Callable[[httpx.Request], httpx.Response],
    *,
    secrets: dict[str, str] | None = None,
    runtime: str = "claude-code",
    job_id: str = "ajob_1",
) -> ControlPlane:
    """A real worker client whose only wire is ``plane``."""
    control = ControlPlane("https://control.test", "test-token", secrets=secrets, runtime=runtime)
    control.close()
    control._client = httpx.Client(timeout=30, transport=httpx.MockTransport(plane))
    control.job_id = job_id
    return control


def part(index: int) -> NormalizedEvent:
    """An event that is one record, with the name ``part <index>``."""
    return NormalizedEvent("lifecycle", {"phase": f"part {index}"})


def preview(delta: str) -> NormalizedEvent:
    """A piece of an answer that the model is writing, as an adapter tells it."""
    payload = {"protocol": REPLY_PREVIEW, "preview_id": "p", "delta": delta}
    return NormalizedEvent("raw", payload)

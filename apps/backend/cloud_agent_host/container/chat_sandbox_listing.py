"""The host's retained containers, and which of them Docker cannot read.

``docker container ls`` answers for a container that ``docker container inspect`` fails on, such as
one whose layer was damaged by a power loss. That one is reported by what ``ls`` says of it. It is
never left out silently, because a caller would take it for gone, and it does not keep the others
from being listed.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox_inspect import (
    ContainerUnreadable,
    batches,
    container_inspection,
    inspect_containers,
)
from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_GENERATION_LABEL,
    CHAT_NAMESPACE_LABEL,
    CHAT_PROBE_LABEL,
    CHAT_SANDBOX_ID_LABEL,
    CHAT_SANDBOX_LABEL,
    CHAT_SHARED_LABEL,
    ENVIRONMENT_TEST_LABEL,
    ChatSandboxSpec,
)
from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxInspection
    from cloud_agent_host.container.exact_container import ExactContainer

logger = logging.getLogger("cloud_agent_host.chat_sandbox")

#: How long one container that failed with others, or before, may take to answer on its own. A
#: healthy one takes milliseconds; the caller, a heartbeat, waits ten seconds for the listing.
SINGLE_INSPECT_TIMEOUT_S = 5.0
#: How long one listing asks about containers one by one before it gives up. What it found out is
#: kept, so the next listing gets further.
SINGLES_BUDGET_S = 30.0
#: How long an unreadable container is not asked about again. One is, per listing, at a time.
UNREADABLE_RETRY_S = 60.0

_LISTED_LABELS = {
    "namespace": CHAT_NAMESPACE_LABEL,
    "probe": CHAT_PROBE_LABEL,
    "sandbox_id": CHAT_SANDBOX_ID_LABEL,
    "generation": CHAT_GENERATION_LABEL,
}
_LISTING_FORMAT = (
    '{"id":{{json .ID}},"name":{{json .Names}}'
    + "".join(f',"{key}":{{{{json (.Label "{label}")}}}}' for key, label in _LISTED_LABELS.items())
    + "}"
)


@dataclass(frozen=True)
class UnreadableSandbox:
    """A container that exists and that could not be read or must not be used, and why.

    Its identity is what ``docker container ls`` reported, so it holds whatever the reason.
    """

    container_id: str
    name: str
    sandbox_id: str
    generation: str
    reason: str

    @property
    def identity(self) -> tuple[str, str]:
        """The group and generation its labels name, as its bridge's labels do."""
        return self.sandbox_id, self.generation


@dataclass(frozen=True)
class SandboxListing:
    """Every retained container of the host: ``readable`` with its state, or ``unreadable``."""

    readable: tuple[ChatSandboxInspection, ...] = ()
    unreadable: tuple[UnreadableSandbox, ...] = ()

    @property
    def container_ids(self) -> frozenset[str]:
        """The ids of all of them: only a container missing here is gone."""
        return frozenset(
            item.container_id for items in (self.readable, self.unreadable) for item in items
        )


@dataclass(frozen=True)
class _Failed:
    reason: str
    retry_at: float


class SandboxLister:
    """Lists this deployment's retained containers, whatever one of them does."""

    def __init__(
        self, exact: ExactContainer, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._exact = exact
        self._clock = clock
        self._lock = threading.Lock()
        #: The containers Docker failed to read, until it reads them or they are gone.
        self._failed: dict[str, _Failed] = {}
        #: When each unreadable container was last logged.
        self._reported: dict[str, float] = {}

    def read(self) -> SandboxListing:
        """List them; raises only when Docker does not answer for the host as a whole."""
        rows = {row["id"]: row for row in self._rows()}
        found, reasons = self._inspect(rows)
        readable: list[ChatSandboxInspection] = []
        for ref, raw in found:
            try:
                item = container_inspection(raw)
                # Checked only after ownership: a foreign container is not this manager's to refuse.
                if not self._owned(item):
                    continue
                self._exact.verify_mounts(item)
                if item.labels.get(CHAT_SHARED_LABEL) == "true":
                    ChatSandboxSpec.from_labels(item.labels)
            except (KeyError, SandboxError, ValueError) as exc:
                reasons[ref] = f"{type(exc).__name__}: {exc}"[:300]
            else:
                readable.append(item)
        unreadable = tuple(
            UnreadableSandbox(
                container_id=ref,
                name=rows[ref]["name"],
                sandbox_id=rows[ref]["sandbox_id"],
                generation=rows[ref]["generation"],
                reason=reason,
            )
            for ref, reason in reasons.items()
        )
        self._report(unreadable)
        return SandboxListing(readable=tuple(readable), unreadable=unreadable)

    def _owned(self, item: ChatSandboxInspection) -> bool:
        """Whether this is a retained container of this deployment, not an environment test's."""
        return item.labels.get(
            CHAT_NAMESPACE_LABEL
        ) == self._exact.backend.sandbox_namespace and not item.labels.get(ENVIRONMENT_TEST_LABEL)

    def _report(self, unreadable: tuple[UnreadableSandbox, ...]) -> None:
        """Name each unreadable container in the log, once a minute while it stays so."""
        now = self._clock()
        with self._lock:
            before = self._reported
            self._reported = {
                item.container_id: before[item.container_id]
                for item in unreadable
                if now - before.get(item.container_id, float("-inf")) < UNREADABLE_RETRY_S
            }
            due = [item for item in unreadable if item.container_id not in self._reported]
            self._reported |= {item.container_id: now for item in due}
        for item in due:
            logger.error(
                "chat sandbox container cannot be read",
                extra={
                    "event": "chat_sandbox_unreadable",
                    "container_id": item.container_id,
                    "container_name": item.name,
                    "sandbox_id": item.sandbox_id,
                    "generation": item.generation,
                    "detail": item.reason,
                },
            )

    def _rows(self) -> list[dict[str, str]]:
        """What ``ls`` reports of each container of this deployment, probes left out."""
        result = self._exact.run(
            [
                self._exact.backend.docker_binary,
                "container",
                "ls",
                "--all",
                "--no-trunc",
                "--format",
                _LISTING_FORMAT,
                "--filter",
                f"label={CHAT_SANDBOX_LABEL}=true",
            ],
            timeout=30,
        )
        if result.returncode != 0:
            raise SandboxError("chat sandbox listing failed: " + result.stderr.strip()[:300])
        rows = [_listed_row(line) for line in result.stdout.splitlines()]
        # Ownership is read from ls before inspecting: a wedged foreign Kata shim can block even
        # docker inspect. A probe belongs to the process running it and is never adopted.
        return [
            row
            for row in rows
            if row["namespace"] == self._exact.backend.sandbox_namespace and not row["probe"]
        ]

    def _inspect(
        self, rows: dict[str, dict[str, str]]
    ) -> tuple[list[tuple[str, Any]], dict[str, str]]:
        """Inspect the listed containers: what Docker found, and why it could not read the rest.

        One that went away since the listing is in neither.
        """
        run, docker = self._exact.run, self._exact.backend.docker_binary
        started = self._clock()
        with self._lock:
            self._failed = {ref: item for ref, item in self._failed.items() if ref in rows}
            failed = dict(self._failed)
        due = [ref for ref, item in failed.items() if item.retry_at <= started]
        # The one that has waited longest. Several that hang would outlast the caller together.
        singles = sorted(due, key=lambda ref: failed[ref].retry_at)[:1]
        found: dict[str, Any] = {}
        for batch in batches([ref for ref in rows if ref not in failed]):
            try:
                found |= inspect_containers(run, docker, batch, timeout=30)
            except ContainerUnreadable:
                singles += batch
        asked_from = self._clock()
        for ref in singles:
            if self._clock() - asked_from > SINGLES_BUDGET_S:
                raise SandboxError("Docker answers too slowly to list this host's sandboxes")
            try:
                found |= inspect_containers(run, docker, [ref], timeout=SINGLE_INSPECT_TIMEOUT_S)
            except ContainerUnreadable as exc:
                failed[ref] = _Failed(str(exc)[:300], self._clock() + UNREADABLE_RETRY_S)
                with self._lock:
                    self._failed[ref] = failed[ref]
            else:
                failed.pop(ref, None)
                with self._lock:
                    self._failed.pop(ref, None)
        reasons = {ref: item.reason for ref, item in failed.items()}
        return [(ref, found[ref]) for ref in rows if ref in found], reasons


def _listed_row(line: str) -> dict[str, str]:
    """One container as ``ls`` printed it; every key is there, and only an id must have a value."""
    try:
        row = json.loads(line)
        listed = {key: row[key] for key in ("id", "name", *_LISTED_LABELS)}
        if not listed["id"] or not all(isinstance(value, str) for value in listed.values()):
            raise ValueError("missing container id or invalid labels")
    except (KeyError, TypeError, ValueError) as exc:
        raise SandboxError("Docker returned an invalid chat sandbox listing") from exc
    return listed

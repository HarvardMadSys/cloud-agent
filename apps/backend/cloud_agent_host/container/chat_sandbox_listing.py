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
from dataclasses import dataclass, field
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
    EPHEMERAL_SIGN_IN_LABEL,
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
#: How long one listing asks one by one about the containers of a batch that just failed.
SINGLES_BUDGET_S = 30.0
#: How long one listing asks again about containers that failed before. A healthy one takes
#: milliseconds, so after a stall of the daemon all of them return at once, and one that hangs ends
#: the asking.
RETRIES_BUDGET_S = 5.0
#: How long after its first failure a container is asked about again; doubled for each further one
#: up to the last value, so that one that hangs seldom holds a listing up.
FIRST_RETRY_S = 5.0
LAST_RETRY_S = 60.0
#: How often an unreadable container is logged.
REPORT_INTERVAL_S = 60.0

_LISTED_LABELS = {
    "namespace": CHAT_NAMESPACE_LABEL,
    "probe": CHAT_PROBE_LABEL,
    "sandbox_id": CHAT_SANDBOX_ID_LABEL,
    "generation": CHAT_GENERATION_LABEL,
    "environment_test": ENVIRONMENT_TEST_LABEL,
    "subscription_sign_in": EPHEMERAL_SIGN_IN_LABEL,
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
    #: How long it was not asked about after this failure.
    held_s: float


@dataclass
class _Singles:
    """What Docker answered about containers asked about one by one."""

    found: dict[str, Any] = field(default_factory=dict)
    #: Why it could not read each of these.
    failed: dict[str, str] = field(default_factory=dict)
    #: Those the time did not suffice for.
    unasked: list[str] = field(default_factory=list)
    #: Whether the daemon answered for any of them, an error about it included.
    answered: bool = False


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
        found, reasons, proved = self._inspect(rows)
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
        if not proved:
            raise SandboxError("Docker answers for none of this host's sandboxes")
        return SandboxListing(readable=tuple(readable), unreadable=unreadable)

    def _owned(self, item: ChatSandboxInspection) -> bool:
        """Whether this is a retained container of this deployment, not a disposable run's."""
        return (
            item.labels.get(CHAT_NAMESPACE_LABEL) == self._exact.backend.sandbox_namespace
            and not item.labels.get(ENVIRONMENT_TEST_LABEL)
            and not item.labels.get(EPHEMERAL_SIGN_IN_LABEL)
        )

    def _report(self, unreadable: tuple[UnreadableSandbox, ...]) -> None:
        """Name each unreadable container in the log, once a minute while it stays so."""
        now = self._clock()
        with self._lock:
            before = self._reported
            self._reported = {
                item.container_id: before[item.container_id]
                for item in unreadable
                if now - before.get(item.container_id, float("-inf")) < REPORT_INTERVAL_S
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
        """What ``ls`` reports of each retained container of this deployment.

        Probes, environment tests and sign-ins are left out: they belong to the process running
        them and are never adopted.
        """
        return [
            row
            for row in self._owned_rows(f"{CHAT_SANDBOX_LABEL}=true")
            if not row["probe"] and not row["environment_test"] and not row["subscription_sign_in"]
        ]

    def ephemeral_sign_ins(self) -> dict[str, str]:
        """The session id of each sign-in container of this deployment, by its container id."""
        return {
            row["id"]: row["subscription_sign_in"]
            for row in self._owned_rows(EPHEMERAL_SIGN_IN_LABEL)
            if row["subscription_sign_in"]
        }

    def _owned_rows(self, label: str) -> list[dict[str, str]]:
        """What ``ls`` reports of each of this deployment's containers that has ``label``."""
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
                f"label={label}",
            ],
            timeout=30,
        )
        if result.returncode != 0:
            raise SandboxError("chat sandbox listing failed: " + result.stderr.strip()[:300])
        rows = [_listed_row(line) for line in result.stdout.splitlines()]
        # Ownership is read from ls before inspecting: a wedged foreign Kata shim can block even
        # docker inspect.
        return [row for row in rows if row["namespace"] == self._exact.backend.sandbox_namespace]

    def _inspect(
        self, rows: dict[str, dict[str, str]]
    ) -> tuple[list[tuple[str, Any]], dict[str, str], bool]:
        """Inspect the listed containers: what Docker found, and why it could not read the rest.

        One that went away since the listing is in neither. Last, whether this says anything about
        the host: not if Docker answered for none and there was no time to ask about them all. What
        was asked is remembered all the same, so the next listing goes on with the others.
        """
        with self._lock:
            self._failed = {ref: item for ref, item in self._failed.items() if ref in rows}
            before = dict(self._failed)
        started = self._clock()
        # The ones that failed least often first, and of those the one that has waited longest.
        due = sorted(
            (ref for ref, item in before.items() if item.retry_at <= started),
            key=lambda ref: (before[ref].held_s, before[ref].retry_at),
        )
        found, singles, answered = self._inspect_batches([ref for ref in rows if ref not in before])
        first = self._inspect_singles(singles, SINGLES_BUDGET_S)
        again = self._inspect_singles(due, RETRIES_BUDGET_S)
        answered |= first.answered or again.answered
        never_asked = first.unasked + [ref for ref in again.unasked if not before[ref].held_s]
        last = _Singles()
        if never_asked and not answered:
            # The ones that hang may come first in the listing, and the healthy ones after them.
            last = self._inspect_singles(never_asked[-1:], SINGLE_INSPECT_TIMEOUT_S)
            answered = last.answered
            first.unasked = [ref for ref in first.unasked if ref != never_asked[-1]]
            again.unasked = [ref for ref in again.unasked if ref != never_asked[-1]]
            never_asked.pop()
        found |= first.found | again.found | last.found
        # From this listing's own answers and what it started from, never from what another one
        # running beside it notes meanwhile: a container in neither result is taken for gone.
        asked_again = set(due) - set(again.unasked)
        reasons = (
            {ref: item.reason for ref, item in before.items() if ref not in asked_again}
            | first.failed
            | again.failed
            | last.failed
            | dict.fromkeys(first.unasked, "Docker was too slow to be asked about it")
        )
        self._note(
            reasons,
            asked={*first.failed, *again.failed, *last.failed},
            unasked=first.unasked,
            found=found,
        )
        inspected = [(ref, found[ref]) for ref in rows if ref in found]
        return inspected, reasons, answered or not never_asked

    def _inspect_batches(self, refs: list[str]) -> tuple[dict[str, Any], list[str], bool]:
        """What Docker found of ``refs``, the refs of each batch it failed, and if it answered."""
        found: dict[str, Any] = {}
        singles: list[str] = []
        answered = False
        for batch in batches(refs):
            try:
                found |= inspect_containers(
                    self._exact.run, self._exact.backend.docker_binary, batch, timeout=30
                )
                answered = True
            except ContainerUnreadable as exc:
                singles += batch
                answered |= exc.answered
        return found, singles, answered

    def _inspect_singles(self, refs: list[str], budget_s: float) -> _Singles:
        """Ask about ``refs`` one by one until ``budget_s`` is used up."""
        result = _Singles()
        asked_from = self._clock()
        for index, ref in enumerate(refs):
            if self._clock() - asked_from >= budget_s:
                result.unasked = refs[index:]
                break
            try:
                result.found |= inspect_containers(
                    self._exact.run,
                    self._exact.backend.docker_binary,
                    [ref],
                    timeout=SINGLE_INSPECT_TIMEOUT_S,
                )
                result.answered = True
            except ContainerUnreadable as exc:
                result.failed[ref] = str(exc)[:300]
                result.answered |= exc.answered
        return result

    def _note(
        self,
        reasons: dict[str, str],
        *,
        asked: set[str],
        unasked: list[str],
        found: dict[str, Any],
    ) -> None:
        """Keep each failure for the next listing, and when it is to ask again."""
        now = self._clock()
        with self._lock:
            for ref in asked:
                before = self._failed.get(ref)
                held_s = min(max(FIRST_RETRY_S, 2 * before.held_s if before else 0.0), LAST_RETRY_S)
                self._failed[ref] = _Failed(reasons[ref], now + held_s, held_s)
            for ref in unasked:
                self._failed[ref] = _Failed(reasons[ref], now, 0.0)
            for ref in found:
                self._failed.pop(ref, None)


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

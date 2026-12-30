"""Attempt-scoped HTTP client for the worker's control-plane endpoints."""

from __future__ import annotations

import base64
import json
import math
import random
import threading
import time
from typing import TYPE_CHECKING, Any, NamedTuple

import httpx

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.control_plane_answers import (
    NotTheControlPlane,
    raise_for_another_refusal,
)
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.measurement_delivery import DELIVERY_TIMEOUT_S
from cloud_agent_host.normalized_event import (
    NormalizedEvent,  # noqa: TC001 — Public method introspection.
)
from cloud_agent_host.observe.tool_windows import MAX_TOOL_NAME
from cloud_agent_host.ordered_sender import OrderedSender
from cloud_agent_host.shared_client import SharedClient
from cloud_agent_host.stream_redaction import StreamRedactors
from cloud_agent_host.turn_log import TurnLog
from cloud_agent_shared.secret_redaction import SecretRedactor, merged_secrets
from cloud_agent_shared.shared_protocol import ABANDON_DETAIL_MAX_CHARS
from cloud_agent_shared.storable_text import storable_json

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from cloud_agent_host.ordered_sender import Batch

# Heartbeats must answer before the lease runs out.
_HEARTBEAT_TIMEOUT_S = 10.0
# A missed wake-up is recovered by the owner view's polling.
_QUESTION_HINT_TIMEOUT_S = 2.0
_ATTACHMENT_TIMEOUT_S = 120.0
#: How long a control plane that answers renewals may refuse an upload: a turn the
#: platform cannot record must not run on unseen.
_UPLOAD_RETRY_BUDGET_S = 60.0
#: The least a try is given, however little is left of the lease.
_UPLOAD_LAST_TRY_S = 1.0
#: What Cloudflare answers itself when it gets no good answer from the control plane.
EDGE_FAILURE_STATUSES = frozenset({520, 521, 522, 523, 524})
_UPLOAD_RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504}) | EDGE_FAILURE_STATUSES
#: A backed-off retry waits 1, 2, 4, then 8 seconds between tries.
_RETRY_FIRST_DELAY_S = 1.0
_RETRY_MAX_DELAY_S = 8.0
#: The longest ``Retry-After`` of a 429 that is waited out.
_RATE_LIMIT_MAX_WAIT_S = 30.0
#: How long before the end of its time a request gets its last try, when a 429 asks to wait past it.
_LAST_TRY_LEAD_S = 5.0
#: How often a pause between two tries looks for a reason to end.
_PAUSE_POLL_S = 0.1
_JSON_CONTENT = {"Content-Type": "application/json"}
#: The control plane's uvicorn closes a connection after five idle seconds, and a
#: request sent as it closes is lost: this side lets go a second earlier.
_CONTROL_PLANE_LIMITS = httpx.Limits(
    max_connections=100, max_keepalive_connections=20, keepalive_expiry=4.0
)

logger = get_logger(__name__)


def worker_client(**kwargs: Any) -> httpx.Client:
    """The client of a turn or a run, to which a proxy's refusal is an outage and not an end.

    A 401, 403 or 404 is read whole to tell whose it is, also when the answer is streamed.
    """
    return keepalive_client(event_hooks={"response": [raise_for_another_refusal]}, **kwargs)


def keepalive_client(**kwargs: Any) -> httpx.Client:
    """A client for the host's control-plane calls that keeps its connection."""
    return SharedClient(limits=_CONTROL_PLANE_LIMITS, **kwargs)


def _fenced(response: httpx.Response) -> httpx.Response:
    """The response, unless it says the lease was lost (409) or is another error."""
    if response.status_code == 409:
        raise LeaseLost(response.text[:200])
    response.raise_for_status()
    return response


def _answers_stop(response: httpx.Response) -> bool:
    """Whether a stored upload's answer says the owner asked the turn to stop."""
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("cancel_requested") is True


def _log_control_failure(operation: str, job_id: str, exc: Exception) -> None:
    """Log a control call's failure, without tokens or response bodies."""
    status: int | None = None
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
    elif isinstance(exc, NotTheControlPlane):
        status = exc.status_code
    logger.warning(
        "agent_control_failure operation=%s job_id=%s error_type=%s status_code=%s",
        operation,
        job_id,
        type(exc).__name__,
        status,
    )


def retry_after_seconds(response: httpx.Response) -> float | None:
    """A ``Retry-After`` given in seconds; the HTTP-date form is not used here."""
    raw = (response.headers.get("Retry-After") or "").strip()
    try:
        seconds = float(raw)
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _rate_limit_wait(exc: Exception) -> float:
    """How long a 429 asks to wait, within ``_RATE_LIMIT_MAX_WAIT_S``; 0 for anything else."""
    if not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code != 429:
        return 0.0
    return min(retry_after_seconds(exc.response) or 0.0, _RATE_LIMIT_MAX_WAIT_S)


def pause_unless(seconds: float, stopped: Callable[[], bool]) -> bool:
    """Sleep ``seconds``, or less if ``stopped`` turns true; whether it stayed false."""
    deadline = time.monotonic() + seconds
    while not stopped():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(remaining, _PAUSE_POLL_S))
    return False


def _sleep(delay: float, _exc: Exception) -> bool:
    time.sleep(delay)
    return True


def retry_with_backoff[Answer](
    operation: str,
    job_id: str,
    call: Callable[[], Answer],
    *,
    statuses: frozenset[int],
    give_up_at: Callable[[], float],
    give_up: Callable[[Exception], bool] = lambda _exc: False,
    pause: Callable[[float, Exception], bool] = _sleep,
    spread: bool = False,
) -> Answer:
    """Call until it succeeds, backing off between tries, or raise why it did not.

    A transport failure, or an answer whose status is in ``statuses``, is retried;
    any other answer is raised at once. A 429 is waited out for as long as its
    ``Retry-After`` asks, when that is longer; one that asks for more than is left gets
    a last try shortly before the end. ``spread`` shortens each backoff at random, and
    adds it to what a 429 asks for. ``give_up_at`` is read at the first retried
    failure, and no wait runs past the time it returns. ``give_up`` is asked about
    each retried failure, and ``pause`` waits between tries: either may raise its
    own error, and ``give_up`` returning ``True`` or ``pause`` returning ``False``
    raises this failure.
    """
    deadline: float | None = None
    delay = _RETRY_FIRST_DELAY_S
    while True:
        try:
            return call()
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in statuses:
                raise
            if give_up(exc):
                raise
            if deadline is None:
                deadline = give_up_at()
            backoff = delay * random.uniform(0.5, 1.0) if spread else delay
            asked = _rate_limit_wait(exc)
            wait = asked + backoff if spread and asked else max(asked, backoff)
            left = deadline - time.monotonic()
            if wait > left:
                wait = left - _LAST_TRY_LEAD_S
                if not asked or wait <= 0:
                    raise
            _log_control_failure(operation, job_id, exc)
            if not pause(wait, exc):
                raise
        delay = min(delay * 2, _RETRY_MAX_DELAY_S)


class RestorePoint(NamedTuple):
    """The point that puts a turn's files back to before it, or why it has none."""

    point: str | None
    reason: str | None
    #: Restores of these files whose end the control plane may not know.
    restores: Sequence[dict[str, Any]] = ()
    #: The time that ``restores`` cover, if the host can tell.
    heard: dict[str, Any] | None = None


class ControlPlane:
    """Thin client for the worker endpoints, using the capability token."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 30.0,
        secrets: Mapping[str, str] | None = None,
        runtime: str = "",
    ) -> None:
        """A client for one attempt of a turn that ``runtime`` runs.

        It holds ``token``, and masks ``secrets`` in whatever it sends.
        """
        self._base = base_url.rstrip("/")
        self._client = worker_client(timeout=timeout, headers={"Authorization": f"Bearer {token}"})
        self._secret_values: dict[str, str] = merged_secrets(secrets or {})
        self._redactor = SecretRedactor(self._secret_values)
        self._streams = StreamRedactors()
        self._log = TurnLog(runtime)
        # The redactors' state, the log and the queue share one order under this.
        self._appending = threading.Lock()
        self._sender = OrderedSender(self._upload)
        self._upload_given_up = False
        # When the lease ends as far as this side knows, and when its last renewal was answered.
        self._lease: tuple[float, float] | None = None
        self._timeout_s = timeout
        self._cancel_requested = False
        #: Whether the control plane may have admitted the turn, whose prompt may then be sent.
        self.admission_asked = False

    @property
    def lease_lost(self) -> bool:
        """Whether an upload, which nobody waits for, was refused for a lost lease."""
        return self._sender.lease_lost

    @property
    def cancel_requested(self) -> bool:
        """Whether an upload's answer said the owner asked to stop, usually before a heartbeat."""
        return self._cancel_requested

    @property
    def redactor(self) -> SecretRedactor:
        """What masks this attempt's posts. Read it at each use: ``add_secrets`` replaces it.

        Cut text with its ``head`` or ``tail``, not a slice, which could keep part of a value.
        """
        return self._redactor

    def add_secrets(self, values: Mapping[str, str]) -> None:
        """Mask ``values`` too, from the next write on, open streams' held-back tails included."""
        with self._appending:
            merged = merged_secrets(self._secret_values, values)
            if merged == self._secret_values:
                return
            self._secret_values = merged
            self._redactor = SecretRedactor(merged)
            self._streams.add_secrets(merged)

    def close(self) -> None:
        """Stop the sender, dropping what is still queued, and release the connections.

        A renewal or an upload that is still under way keeps its connection until it ends.
        """
        self._sender.close()
        self._client.close()

    def _url(self, path: str) -> str:
        return f"{self._base}/v1/agent/worker/jobs/{self.job_id}/{path}"

    def _post(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        body = self._redactor.payload(payload or {})
        response = _fenced(
            self._client.post(
                self._url(path),
                # A reason quoting sandbox output can hold half a surrogate pair or a NUL.
                json=storable_json(body),
                timeout=self._client.timeout if timeout is None else timeout,
            )
        )
        return response.json() if response.content else {}

    def record_measurement(self, job_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Post one measurement and return its status and body.

        Nothing is raised on the control plane's own non-2xx: a 409 here is a measurement
        conflict, not a lost lease. A proxy's refusal is raised, and sent again like an outage.
        """
        response = self._client.post(
            f"{self._base}/v1/agent/worker/jobs/{job_id}/measurements",
            json=self._redactor.payload(body),
            timeout=DELIVERY_TIMEOUT_S,
        )
        try:
            parsed = response.json() if response.content else {}
        except ValueError:
            parsed = {}
        return response.status_code, parsed if isinstance(parsed, dict) else {}

    def append_event(
        self, event: NormalizedEvent, *, news: Mapping[str, Any] | None = None
    ) -> None:
        """Redact one normalized event, read it as records and queue them for the ordered sender.

        ``news`` is what the control plane is to act on (``WorkerTurnNews``). It is told beside the
        records, since what an agent did can be made up, and this only by the host.

        Everything that depends on order happens on the caller's thread; the call waits
        only while the sender's queue is full. What made the sender give up is raised
        here by the next append, whose records are still queued first unless the lease was
        lost: they are often the ending turn's error, delivered by the finish that follows.
        """
        with self._appending:
            masked = storable_json(self._redactor.payload(dict(news))) if news else None
            self._sender.put(self._records_of(event), masked)

    def append_quietly(self, event: NormalizedEvent) -> None:
        """Queue one event that keeps its place among the others and that nothing waits for.

        It brings about no upload before a prompt: it goes with the next one, or by itself after a
        while. It never raises what stopped the sender.
        """
        with self._appending:
            self._sender.put_quietly(self._records_of(event))

    def _records_of(self, event: NormalizedEvent) -> list[bytes]:
        """The masked records of ``event``; the caller holds ``_appending``."""
        rows = self._streams.rows(event, self._redactor, self._secret_values)
        return [record for row in rows for record in self._log.event(row)]

    def flush(self) -> None:
        """Wait until what is queued is stored, or raise what made the sender give up.

        Those of :meth:`append_quietly` are not waited for.
        """
        self._sender.flush()

    def _drain(self) -> None:
        """Deliver everything queued ahead of a write that ends the attempt.

        What each open stream's redactor holds back is queued first. A drain that was
        given up on does not stop the ending write: a lost record must not strand
        the attempt as running. A lost lease is final.
        """
        try:
            with self._appending:
                held = self._streams.drain()
                self._sender.put([record for row in held for record in self._log.event(row)])
            self._sender.flush(quiet=True)
        except LeaseLost:
            raise
        except Exception as exc:
            _log_control_failure("record_drain", self.job_id, exc)

    def _upload(self, batch: Batch, stopped: Callable[[], bool]) -> None:
        """Store one batch of encoded records, or raise why it was not stored.

        Retried with backoff for as long as the lease holds while nothing answers: the control
        plane stores each upload once, by its number. Once a renewal is answered, the control
        plane is there, and an upload that still fails gets ``_UPLOAD_RETRY_BUDGET_S`` more. The
        uploads after one that was given up on, and any before the first renewal, have that time
        from their start.

        Raises:
            LeaseLost: The lease was refused, or ran out without an answer.
        """
        url = self._url("records")
        news = json.dumps(batch.news, ensure_ascii=False).encode()
        content = b'{"number":%d,"records":[%b],"turn":%b}' % (
            batch.number,
            b",".join(batch.records),
            news,
        )
        began = time.monotonic()
        short = self._lease is None or self._upload_given_up
        refused_since = began if short else math.inf

        def lease_left() -> float:
            return math.inf if self._lease is None else self._lease[0] - time.monotonic()

        def post() -> None:
            # A try that outlasted the lease would hold up the turn that has to stop with it.
            timeout = min(self._timeout_s, max(_UPLOAD_LAST_TRY_S, lease_left()))
            response = _fenced(
                self._client.post(url, content=content, headers=_JSON_CONTENT, timeout=timeout)
            )
            if _answers_stop(response):
                self._cancel_requested = True

        def time_left() -> float:
            nonlocal refused_since
            now = time.monotonic()
            if self._lease is not None and not short:
                renewed_at = self._lease[1]
                if renewed_at <= began or now - renewed_at >= _UPLOAD_RETRY_BUDGET_S:
                    refused_since = math.inf  # nothing answers, or no longer
                else:
                    refused_since = min(refused_since, renewed_at)
            return refused_since + _UPLOAD_RETRY_BUDGET_S - now

        def give_up(exc: Exception) -> bool:
            if stopped():
                return True
            if lease_left() <= 0:
                raise LeaseLost("the lease ran out before the records were stored") from exc
            return time_left() <= 0

        def pause(delay: float, _exc: Exception) -> bool:
            return pause_unless(min(delay, lease_left(), time_left()), stopped)

        try:
            retry_with_backoff(
                "record_retry",
                self.job_id,
                post,
                statuses=_UPLOAD_RETRY_STATUSES,
                give_up_at=lambda: math.inf,
                give_up=give_up,
                pause=pause,
            )
        except Exception:
            self._upload_given_up = True
            raise
        self._upload_given_up = False

    def _get(self, path: str, *, timeout: float | None = None) -> dict[str, Any]:
        response = _fenced(
            self._client.get(
                self._url(path), timeout=self._client.timeout if timeout is None else timeout
            )
        )
        return response.json()

    def list_attachments(self) -> list[dict[str, Any]]:
        """Every upload in this conversation, without the bytes."""
        return list(self._get("attachments")["attachments"])

    def read_attachment(self, attachment_id: int) -> tuple[str, bytes]:
        """One upload's path and bytes."""
        body = self._get(f"attachments/{attachment_id}", timeout=_ATTACHMENT_TIMEOUT_S)
        return str(body["path"]), base64.b64decode(body["content_base64"])

    def heartbeat(self, ttl: float) -> dict[str, Any]:
        """Renew the lease and learn whether cancellation is pending."""
        asked_at = time.monotonic()
        reply = self._post("heartbeat", {"lease_ttl_seconds": ttl}, timeout=_HEARTBEAT_TIMEOUT_S)
        self._lease = (asked_at + ttl, time.monotonic())
        return reply

    def _post_best_effort(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> None:
        """Post an observability write that may not fail the turn; its failure is logged.

        A lost lease is still raised: every later write would be refused too.
        """
        try:
            self._post(path, payload, timeout=timeout)
        except LeaseLost:
            raise
        except Exception as exc:
            _log_control_failure(path, self.job_id, exc)

    def report_continuity(self, mode: str | None, context_status: str) -> None:
        """Record this attempt's continuity rung, ``None`` for a new context. Best-effort."""
        self._post_best_effort("continuity", {"mode": mode, "context_status": context_status})

    def report_question_change(self) -> None:
        """Wake the owner's question reader; polling recovers a dropped hint."""
        self._post_best_effort("questions:changed", {}, timeout=_QUESTION_HINT_TIMEOUT_S)

    def report_environment_snapshot(
        self, *, snapshot_id: str | None, outcome: str, base_sha: str | None
    ) -> None:
        """Say what a new workspace did with its installation snapshot. Best-effort."""
        self._post_best_effort(
            "environment-snapshot",
            {"snapshot_id": snapshot_id, "outcome": outcome, "base_sha": base_sha},
        )

    def report_resources(self, report: dict[str, Any]) -> None:
        """Log what the sandbox measured of the turn, its calls and its processes.

        Calls come with more of their name than is kept, so that the cut splits no value.
        """
        with self._appending:
            redactor = self._redactor
            calls = [
                {**call, "tool_name": redactor.head(call["tool_name"], MAX_TOOL_NAME)}
                for call in report.get("tool_calls") or ()
            ]
            masked = redactor.payload({**report, "tool_calls": calls})
            self._sender.put_quietly(self._log.resources(masked))

    def report_turn_resources(self, summary: dict[str, Any]) -> None:
        """Log what the turn's part of the shared sandbox used so far. The last one counts."""
        with self._appending:
            masked = self._redactor.payload(summary)
            self._sender.put_quietly(self._log.member_window(masked))

    def reserve_chat_sandbox(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Reserve immutable thread/container identity under this attempt fence."""
        return self._post("sandbox/reserve", payload)

    def mark_chat_sandbox_running(
        self,
        *,
        sandbox_generation: int,
        activation_generation: int,
        container_id: str,
        context_status: str,
    ) -> dict[str, Any]:
        """Record that Docker started the reserved activation."""
        return self._post(
            "sandbox/running",
            {
                "sandbox_generation": sandbox_generation,
                "activation_generation": activation_generation,
                "container_id": container_id,
                "context_status": context_status,
            },
        )

    def record_chat_process(
        self,
        *,
        sandbox_generation: int,
        activation_generation: int,
        residency_generation: int,
        process_generation: int,
        continuity: tuple[str | None, str],
    ) -> None:
        """Record a CLI process rotation inside the same chat container.

        ``continuity`` (the rung and context status of ``report_continuity``) is reported
        on a thread beside the record, to save its round trip; both have landed when this
        returns. The record's own failure is raised ahead of a lease the report found lost.
        """
        body = {
            "sandbox_generation": sandbox_generation,
            "activation_generation": activation_generation,
            "residency_generation": residency_generation,
            "process_generation": process_generation,
        }
        lost: list[LeaseLost] = []
        reporter = threading.Thread(
            target=self._report_continuity_into,
            args=(*continuity, lost),
            name="continuity-report",
            daemon=True,
        )
        try:
            reporter.start()
        except RuntimeError:  # The host is out of threads: report in turn.
            self._post("sandbox/process", body)
            self._report_continuity_into(*continuity, lost)
        else:
            try:
                self._post("sandbox/process", body)
            finally:
                reporter.join()
        if lost:
            raise lost[0]

    def _report_continuity_into(
        self, mode: str | None, context_status: str, lost: list[LeaseLost]
    ) -> None:
        try:
            self.report_continuity(mode, context_status)
        except LeaseLost as exc:
            lost.append(exc)

    def establish_shared_residency(self, *, sandbox_id: str) -> dict[str, Any]:
        """Obtain the member-scoped renewable credential owned by the sandbox manager."""
        return self._post(
            "sandbox/residency",
            {"sandbox_id": sandbox_id},
        )

    def admit_chat_turn(
        self,
        *,
        sandbox_generation: int,
        activation_generation: int,
        residency_generation: int,
        restore_point: RestorePoint | None = None,
    ) -> None:
        """Reserve this job before its prompt may reach Agent CLI stdin.

        ``restore_point`` is what its files were before it, where points are made at all.
        """
        self.admission_asked = True
        self._post(
            "sandbox/admit",
            {
                "sandbox_generation": sandbox_generation,
                "activation_generation": activation_generation,
                "residency_generation": residency_generation,
                **(
                    {
                        "files_point": restore_point.point,
                        "files_point_reason": restore_point.reason,
                        "files_restores": list(restore_point.restores),
                        "files_restores_heard": restore_point.heard,
                    }
                    if restore_point is not None
                    else {}
                ),
            },
            timeout=10.0,
        )

    def settle_chat_sandbox(
        self,
        *,
        sandbox_generation: int,
        activation_generation: int,
        residency_generation: int,
        context_status: str,
        native_session_id: str | None,
        idle_timeout_seconds: float,
        base_sha: str | None,
        final_state: str,
        final_detail: str,
        repository_bases: dict[str, str] | None = None,
        prompt_lost: bool = False,
    ) -> dict[str, Any]:
        """Persist a native context boundary before the host starts its idle timer.

        The turn ends with ``final_state`` and ``final_detail`` if this attempt never gets to its
        finish. An older control plane does not read them, and fails the turn then.
        """
        return self._post(
            "sandbox/settle",
            {
                "sandbox_generation": sandbox_generation,
                "activation_generation": activation_generation,
                "residency_generation": residency_generation,
                "context_status": context_status,
                "native_session_id": native_session_id,
                "base_sha": base_sha,
                "uploads": self._sender.uploads,
                **({"repository_bases": repository_bases} if repository_bases else {}),
                "idle_timeout_seconds": idle_timeout_seconds,
                "prompt_lost": prompt_lost,
                "outcome": {"state": final_state, "detail": final_detail},
            },
            timeout=10.0,
        )

    def keep_subscription_login(
        self,
        *,
        runtime: str,
        content: str,
        base_digest: str | None,
        signed_in_at: int | None,
        timeout_s: float = 10.0,
    ) -> bool:
        """Give the control plane a chat's changed login for its owner; whether it is kept.

        ``signed_in_at`` is when a new sign-in was made, ``None`` for a refresh.
        ``content`` is the login file in base64. It skips the redactor, which masks the
        claim's kept sign-in. ``False`` when another chat's newer change won, or the
        deployment stopped keeping the sign-in.
        """
        response = _fenced(
            self._client.post(
                self._url("subscription-login"),
                json={
                    "runtime": runtime,
                    "content": content,
                    "base_digest": base_digest,
                    "signed_in_at": signed_in_at,
                },
                timeout=timeout_s,
            )
        )
        return response.json()["kept"]

    def import_native_memories(
        self, *, runtime: str, notes: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Give the control plane the notes the chat's CLI keeps, to import as memory.

        A note that holds any of the claim's secrets is not sent: masked, it could pass the
        control plane's bound and hold back every other note. ``{}`` when none is left.
        """
        redactor = self._redactor
        clean = [note for note in notes if redactor.payload(note) == note]
        if not clean:
            return {}
        return self._post("native-memories", {"runtime": runtime, "notes": clean}, timeout=10.0)

    def abandon_chat_sandbox(
        self,
        *,
        sandbox_generation: int,
        activation_generation: int,
        lost: bool,
        detail: str | None,
        idle_timeout_seconds: float,
        unused_start_seq: int | None = None,
        checkpoint_valid: bool | None = None,
        interrupted: bool = False,
        native_session_id: str | None = None,
    ) -> dict[str, Any]:
        """Release a failed activation without claiming context continuity.

        ``interrupted`` says that the agent can go on from its saved session. An older control plane
        does not read it and gives the chat up. ``native_session_id`` names that session for a chat
        no turn of which has settled. Without ``lost``, no prompt was sent, and whether the turn was
        admitted is not known.
        The control plane refuses the whole release for a longer reason than its limit.
        """
        return self._post(
            "sandbox/abandon",
            {
                "sandbox_generation": sandbox_generation,
                "activation_generation": activation_generation,
                "lost": lost,
                **({"interrupted": True} if interrupted else {}),
                **({"native_session_id": native_session_id} if native_session_id else {}),
                "checkpoint_valid": checkpoint_valid,
                # The start fence under which the sandbox manager was never asked for anything.
                **({"unused_start_seq": unused_start_seq} if unused_start_seq else {}),
                "detail": (
                    None
                    if detail is None
                    else self._redactor.head(detail, ABANDON_DETAIL_MAX_CHARS)
                ),
                "idle_timeout_seconds": idle_timeout_seconds,
            },
        )

    def forget_unused_sandbox(
        self, *, sandbox_id: str, sandbox_generation: int, activation_generation: int
    ) -> bool:
        """Have the record of a new chat's released sandbox removed, which this server never made.

        ``True``: there is none, so another server may take the chat. An older control plane does
        not know the request.
        """
        answer = self._post(
            "sandbox/forget",
            {
                "sandbox_id": sandbox_id,
                "sandbox_generation": sandbox_generation,
                "activation_generation": activation_generation,
            },
        )
        return answer.get("forgotten") is True

    def start_failed(self, reason: str) -> bool:
        """Say why this turn did not start; whether it goes back to the queue or fails.

        The control plane decides, and :meth:`release_turn` or :meth:`finish` carries it out.
        """
        answer = self._post("start-failed", {"reason": reason})
        return bool(answer["goes_back"])

    def release_turn(self, reason: str, *, retry_after_s: float | None = None) -> None:
        """Hand this never-admitted turn back to the queue without spending an attempt.

        No host claims it for as long as the control plane decides. One of the release before has
        to be told ``retry_after_s`` for a sandbox manager that is away.
        """
        self._drain()
        wait = {} if retry_after_s is None else {"retry_after_seconds": retry_after_s}
        self._post("release", {"reason": reason, **wait})

    def suspend_terminals(self, phase: str) -> None:
        """Freeze owner PTYs before workspace preparation.

        The endpoint adds to the turn's log itself, so what is queued is stored first.
        """
        self.flush()
        self._post("terminals/suspend", {"phase": phase})

    def resume_terminals(self) -> None:
        """Resume retained PTYs and publish readiness, after what was queued before it."""
        self.flush()
        self._post("terminals/resume")

    def finish(
        self,
        state: str,
        detail: str | None = None,
        base_sha: str | None = None,
        *,
        repository_bases: dict[str, str] | None = None,
    ) -> None:
        """Drive the fenced terminal transition, after the attempt's records.

        ``base_sha`` is the commit the agent worked from, which follow-up turns start at.
        """
        self._drain()
        self._post(
            "finish",
            {
                "state": state,
                "detail": detail,
                "base_sha": base_sha,
                "uploads": self._sender.uploads,
                **({"repository_bases": repository_bases} if repository_bases else {}),
            },
        )

    job_id: str = ""

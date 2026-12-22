"""Attempt-scoped HTTP client for worker control-plane endpoints.

The runner constructs this client at its orchestration boundary. This module
owns request payloads, fencing responses, event delivery and replay, and
request deadlines; lease renewal and turn scheduling remain in the runner. It
also builds every client the host keeps for the control plane
(:func:`keepalive_client`), so each lets an idle connection go before the
control plane does.
"""

from __future__ import annotations

import base64
import json
import threading
import time
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.event_sender import OrderedSender
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.measurement_delivery import DELIVERY_TIMEOUT_S
from cloud_agent_host.runtimes import NormalizedEvent  # noqa: TC001 — Public method introspection.
from cloud_agent_shared.event_payloads import (
    NUMBER_NOTICE,
    flattened_event_payload,
    needs_flattening,
)
from cloud_agent_shared.secret_redaction import SecretRedactor, merged_secrets
from cloud_agent_shared.shared_protocol import ABANDON_DETAIL_MAX_CHARS
from cloud_agent_shared.storable_text import storable_json

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

# Heartbeats must answer before ordinary lifecycle requests consume the lease.
_HEARTBEAT_TIMEOUT_S = 10.0
# Owner question views poll every two seconds while active and every twelve in
# the background; a missed wake-up is recovered by those reads.
_QUESTION_HINT_TIMEOUT_S = 2.0
# Attachments may need longer than the client's default deadline for transfer.
_ATTACHMENT_TIMEOUT_S = 120.0
#: How long one event upload keeps retrying an unreachable control plane, and
#: the backoff ceiling between tries. Half the default lease: long enough to
#: ride out a control-plane container being recreated, short enough that a
#: turn the platform cannot record is not left running unseen.
_EVENT_RETRY_BUDGET_S = 60.0
_EVENT_RETRY_MAX_DELAY_S = 8.0
_EVENT_RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
_JSON_CONTENT = {"Content-Type": "application/json"}
#: The control plane's uvicorn closes a connection after five idle seconds
#: (``--timeout-keep-alive`` at its default, which
#: ``deploy/control-plane/Dockerfile`` leaves), and a request sent on a
#: connection as the server closes it is lost with it. Kept a second shorter,
#: it is always this side that lets a connection go. The sizes are httpx's own.
_CONTROL_PLANE_LIMITS = httpx.Limits(
    max_connections=100, max_keepalive_connections=20, keepalive_expiry=4.0
)

logger = get_logger(__name__)


def keepalive_client(**kwargs: Any) -> httpx.Client:
    """A client for the host's control-plane calls that keeps its connection."""
    return httpx.Client(limits=_CONTROL_PLANE_LIMITS, **kwargs)


def _event_json(event_type: str, payload: Any, event_seq: int) -> bytes:
    r"""One event as an upload carries it, encoded the way httpx encodes JSON.

    Encoded where it is reported, so an event that cannot be sent fails the
    append that reported it, and the sender only joins what is encoded. The
    payload has been redacted by then, so this is where it is flattened to the
    depth the control plane stores (:func:`flattened_event_payload`).

    Tool output can hold half a surrogate pair, which UTF-8 cannot encode, or a
    NUL, which the control plane cannot store, and both are replaced
    (:func:`storable_json`). The encoder escapes every NUL as ``\u0000`` and
    leaves a surrogate for UTF-8 to refuse, so a payload is first encoded as it
    is, and copied, replaced or flattened, and encoded again, only when its
    text shows it must be.
    """
    body = {"event_type": event_type, "payload": payload, "event_seq": event_seq}
    try:
        text = _upload_json(body)
        if "\\u0000" not in text and not needs_flattening(payload, text):
            return text.encode("utf-8")
    # RecursionError: nested past what the encoder reads; ValueError, a
    # surrogate, or a number the encoder refuses; TypeError, a value it cannot
    # encode. Each is encoded below as before, after flattening, which may
    # keep such a value as text.
    except (RecursionError, TypeError, ValueError):
        pass
    body = storable_json({**body, "payload": flattened_event_payload(payload)})
    try:
        return _upload_json(body).encode("utf-8")
    except ValueError:
        # NaN or an infinite number, which JSON cannot write but a CLI line can
        # hold, as the frame it came in did: each becomes a notice.
        text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        body = json.loads(text, parse_constant=lambda _number: NUMBER_NOTICE)
        return _upload_json(body).encode("utf-8")


def _upload_json(body: dict[str, Any]) -> str:
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _answers_stop(response: httpx.Response) -> bool:
    """Whether a stored upload's answer says the owner asked the turn to stop.

    Only an explicit ``true`` is a Stop. A body that is not a JSON object says
    nothing, and the turn learns of a Stop from its next heartbeat instead.
    """
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("cancel_requested") is True


def _log_control_failure(operation: str, job_id: str, exc: Exception) -> None:
    """Keep a diagnosable failure without logging tokens or arbitrary response bodies.

    One ``agent_control_failure`` record, for the runner's control calls and
    for the retries this client makes itself.
    """
    status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
    logger.warning(
        "agent_control_failure operation=%s job_id=%s error_type=%s status_code=%s",
        operation,
        job_id,
        type(exc).__name__,
        status,
    )


def _first_refusal(exc: Exception) -> str | None:
    """Name the first field a 422 refused, as ``location:type``.

    Only the location and the error type are kept: FastAPI also echoes the
    refused input, which is not this log's to keep.
    """
    if not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code != 422:
        return None
    try:
        first = exc.response.json()["detail"][0]
        return f"{'.'.join(str(part) for part in first['loc'])}:{first['type']}"
    except (ValueError, LookupError, TypeError):
        return None


class ControlPlane:
    """Thin client for the worker endpoints, using the capability token."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 30.0,
        secrets: Mapping[str, str] | None = None,
    ) -> None:
        """A client for one attempt, holding ``token``.

        ``secrets`` are the values every upload masks from its first write,
        usually the claim's (``claim_secret_values``); :meth:`add_secrets`
        adds more later.
        """
        self._base = base_url.rstrip("/")
        self._client = keepalive_client(
            timeout=timeout, headers={"Authorization": f"Bearer {token}"}
        )
        # This client serves exactly one attempt (one claim, one token), so a
        # plain counter is the whole numbering scheme. It makes each upload
        # idempotent server-side, which is what licenses the retry below.
        self._event_seq = 0
        # In the form add_secrets keeps: no empty value, none twice.
        self._secret_values: dict[str, str] = merged_secrets(secrets or {})
        self._redactor = SecretRedactor(self._secret_values)
        self._preview_redactors: dict[str, SecretRedactor] = {}
        self._preview_contexts: dict[str, tuple[str, dict[str, Any]]] = {}
        # One appending thread at a time: the numbers, the redactors' state and
        # the queue's order are only the same order while it holds this.
        self._appending = threading.Lock()
        self._events = OrderedSender(self._deliver_events)
        # Set by the sender once an upload's answer carries the owner's Stop.
        self._cancel_requested = False

    @property
    def lease_lost(self) -> bool:
        """Whether an event upload was refused for a lost lease.

        Uploads are not waited for, so the turn loop reads this beside the
        heartbeat's own flag, and a lost lease ends the turn there.
        """
        return self._events.lease_lost

    @property
    def cancel_requested(self) -> bool:
        """Whether an event upload's answer said the owner asked this turn to stop.

        Events are uploaded every few hundred milliseconds while the turn's
        output flows, so this usually brings a Stop long before the next
        heartbeat, which reads it beside its own flag
        (:attr:`~cloud_agent_host.service.attempt_lease.Heartbeater.cancel_requested`).
        Once set it stays set: a later answer without it takes nothing back.
        """
        return self._cancel_requested

    @property
    def redactor(self) -> SecretRedactor:
        """What masks this attempt's posts, for text cut before it is posted.

        A cut keeps no part of a value only once the text is masked, so text
        that is cut takes its limit from :meth:`SecretRedactor.head` or
        :meth:`SecretRedactor.tail` rather than a slice. Read it at each use:
        :meth:`add_secrets` replaces it.
        """
        return self._redactor

    def add_secrets(self, values: Mapping[str, str]) -> None:
        """Mask ``values`` too, from the next write on.

        Nothing already masked is lost (``merged_secrets``). Every open
        preview is rebuilt from the new set as a reset would rebuild it, but
        keeps the tail it holds back, so a value that tail begins is still
        masked once the rest of it arrives.
        """
        with self._appending:
            merged = merged_secrets(self._secret_values, values)
            if merged == self._secret_values:
                return
            self._secret_values = merged
            self._redactor = SecretRedactor(merged)
            for stream_id, redactor in tuple(self._preview_redactors.items()):
                self._preview_redactors[stream_id] = redactor.continued(merged)

    def close(self) -> None:
        """Stop the event sender and release the HTTP connection pool.

        Whatever events are still queued are dropped: ``finish`` delivers a
        turn's events, so what remains belongs to an attempt that lost its
        lease or never ended, and cannot be recorded now.
        """
        self._events.close()
        self._client.close()

    def _post(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        body = self._redactor.payload(payload or {})
        response = self._client.post(
            f"{self._base}{path}",
            # A reason quoting what the sandbox printed can hold half a
            # surrogate pair, which httpx cannot encode as UTF-8, or a NUL,
            # which the control plane cannot store.
            json=storable_json(body),
            timeout=self._client.timeout if timeout is None else timeout,
        )
        if response.status_code == 409:
            raise LeaseLost(response.text[:200])
        response.raise_for_status()
        return response.json() if response.content else {}

    def record_measurement(self, job_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Post one measurement and return its status and body.

        Returns the answer rather than raising on a non-2xx, because delivery
        decides what a status means: a 409 here is a *measurement* conflict,
        not a lost lease, and the shared ``_post`` would raise ``LeaseLost``
        for it and end a turn that had already succeeded.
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

    def append_event(self, event: NormalizedEvent) -> None:
        """Number, redact and queue one normalized event for the ordered sender.

        Everything that depends on order happens here, on the caller's thread:
        the secret redaction, a preview's redactor (which carries state from
        one delta to the next), the number and the encoding. The call returns
        once the event is queued, so a slow or restarting control plane no
        longer holds up the turn's stream; it waits only while the sender holds
        its fill. What made the sender give up is raised here, by the next
        append after it: a lost lease, or a control plane that refused an
        upload or stayed unreachable for the whole retry budget. Unless the
        lease was lost, that append's event is queued first: it is often the
        error the ending turn reports, once, and the finish that follows
        delivers it to a control plane that is back.
        """
        reported = event.payload if isinstance(event.payload, dict) else {}
        with self._appending:
            payload = self._redactor.payload(event.payload)
            if isinstance(reported.get("delta"), str):
                if not self._redact_delta(event, payload):
                    return
            elif isinstance(reported.get("preview_id"), str):
                self._end_preview(reported["preview_id"])
            self._event_seq += 1
            self._events.put(_event_json(event.event_type, payload, self._event_seq))

    def _redact_delta(self, event: NormalizedEvent, payload: dict[str, Any]) -> bool:
        """Mask a streamed piece with its stream's redactor; whether it is worth sending.

        The redactor holds back a tail that might begin a secret until the next
        piece shows it does not. A piece it held back whole carries nothing,
        and is not sent: it would only show as an empty answer. A reset is
        sent all the same, since it replaces what was shown.
        """
        delta: str = event.payload["delta"]
        stream_id = str(
            event.payload.get("preview_id") or event.payload.get("id") or event.event_type
        )
        if event.payload.get("reset") or stream_id not in self._preview_redactors:
            self._preview_redactors[stream_id] = SecretRedactor(self._secret_values)
        payload["delta"] = self._preview_redactors[stream_id].feed(delta)
        self._preview_contexts[stream_id] = (
            event.event_type,
            {k: v for k, v in payload.items() if k not in {"delta", "reset"}},
        )
        return bool(payload["delta"] or event.payload.get("reset"))

    def _end_preview(self, preview_id: str) -> None:
        """Forget a preview once its complete message is reported.

        The complete message carries the whole answer and takes the preview's
        place, so the tail the preview's redactor still holds back is dropped
        rather than sent when the attempt ends. Sent then, it followed the
        turn's result with no preview left to extend, and the transcript showed
        it as an answer of its own, such as "a" or "am", the start of a
        residency credential.
        """
        self._preview_redactors.pop(preview_id, None)
        self._preview_contexts.pop(preview_id, None)

    def flush(self) -> None:
        """Wait until every queued event is stored, or raise what stopped one.

        Raises what the next append would: a lost lease, or what made the
        sender give up.
        """
        self._events.flush()

    def _drain_events(self) -> None:
        """Deliver every queued event ahead of a write that ends the attempt.

        What the redactor of each preview not yet completed still holds back
        is queued first, so an answer cut off mid-stream, such as a stopped
        turn's, keeps its last characters. The ending write is attempted even
        when the drain was given up on, as it was when each event was posted on
        its own: an event the control plane could not record must not strand
        the attempt as running. A lost lease is final.
        """
        try:
            with self._appending:
                for stream_id, redactor in tuple(self._preview_redactors.items()):
                    final = redactor.flush()
                    if final:
                        event_type, payload = self._preview_contexts[stream_id]
                        self._event_seq += 1
                        self._events.put(
                            _event_json(event_type, {**payload, "delta": final}, self._event_seq)
                        )
                self._preview_redactors.clear()
                self._preview_contexts.clear()
            self.flush()
        except LeaseLost:
            raise
        except Exception as exc:
            _log_control_failure("event_drain", self.job_id, exc)

    def _deliver_events(self, batch: list[bytes], stopped: Callable[[], bool]) -> None:
        """Store one batch of encoded events in order, or raise why it was not stored."""
        self._upload("events:batch", b'{"events":[' + b",".join(batch) + b"]}", stopped)

    def _upload(self, endpoint: str, content: bytes, stopped: Callable[[], bool]) -> None:
        """Post encoded events, retrying with backoff since replay is safe.

        The retry exists *because of* ``event_seq``: before it, a response
        lost on the wire left the runner unable to tell "never stored" from
        "stored, answer dropped", and re-sending risked a duplicate row in the
        owner's stream. With the number attached, the server answers a replay
        with the already-stored id, so a batch is sent again whole.

        One immediate retry was not enough: a control plane being recreated by
        a deploy refuses connections, or its proxy answers 502, for longer
        than that, and the escaping error ended an otherwise healthy turn and
        marked its native context lost. Transport errors and transient statuses
        are retried for a bounded time instead, well inside the lease the
        heartbeat keeps renewing meanwhile; a lost lease (409) is not retried,
        and neither is anything once the client is closed.

        A stored upload's answer also says whether the owner has asked the
        turn to stop, which is kept for :attr:`cancel_requested`.
        """
        url = f"{self._base}/v1/agent/worker/jobs/{self.job_id}/{endpoint}"
        give_up_at = time.monotonic() + _EVENT_RETRY_BUDGET_S
        delay = 1.0
        while True:
            try:
                response = self._client.post(url, content=content, headers=_JSON_CONTENT)
                if response.status_code == 409:
                    raise LeaseLost(response.text[:200])
                response.raise_for_status()
                if _answers_stop(response):
                    self._cancel_requested = True
                return
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                if (
                    (
                        isinstance(exc, httpx.HTTPStatusError)
                        and exc.response.status_code not in _EVENT_RETRY_STATUSES
                    )
                    or time.monotonic() + delay > give_up_at
                    or stopped()
                ):
                    raise
                _log_control_failure("event_retry", self.job_id, exc)
            time.sleep(delay)
            delay = min(delay * 2, _EVENT_RETRY_MAX_DELAY_S)

    def _get(self, path: str, *, timeout: float | None = None) -> dict[str, Any]:
        """Read from the worker surface, with the same fencing as a write."""
        response = self._client.get(
            f"{self._base}{path}",
            timeout=self._client.timeout if timeout is None else timeout,
        )
        if response.status_code == 409:
            raise LeaseLost(response.text[:200])
        response.raise_for_status()
        return response.json() if response.content else {}

    def list_attachments(self) -> list[dict[str, Any]]:
        """Every upload in this conversation, without the bytes."""
        body = self._get(f"/v1/agent/worker/jobs/{self.job_id}/attachments")
        return list(body.get("attachments") or [])

    def read_attachment(self, attachment_id: int) -> tuple[str, bytes]:
        """One upload's path and bytes."""
        body = self._get(
            f"/v1/agent/worker/jobs/{self.job_id}/attachments/{attachment_id}",
            timeout=_ATTACHMENT_TIMEOUT_S,
        )
        return str(body["path"]), base64.b64decode(body["content_base64"])

    def heartbeat(self, ttl: float) -> dict[str, Any]:
        """Renew the lease and learn whether cancellation is pending."""
        return self._post(
            f"/v1/agent/worker/jobs/{self.job_id}/heartbeat",
            {"lease_ttl_seconds": ttl},
            timeout=_HEARTBEAT_TIMEOUT_S,
        )

    def _post_best_effort(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Exception | None:
        """Post an observability write that may not fail the turn.

        Any failure is swallowed and returned, so a caller that wants to say
        more about it can; a lost lease is still raised, since every later
        write of the attempt would be refused too.
        """
        try:
            self._post(path, payload, timeout=timeout)
        except LeaseLost:
            raise
        except Exception as exc:
            return exc
        return None

    def report_continuity(self, mode: str, *, context_status: str | None = None) -> None:
        """Record this attempt's continuity rung. Best-effort observability."""
        body = {"mode": mode}
        if context_status is not None:
            body["context_status"] = context_status
        self._post_best_effort(f"/v1/agent/worker/jobs/{self.job_id}/continuity", body)

    def report_question_change(self, job_id: str) -> None:
        """Wake the owner's question reader; polling recovers a dropped hint."""
        self._post_best_effort(
            f"/v1/agent/worker/jobs/{job_id}/questions:changed",
            {},
            timeout=_QUESTION_HINT_TIMEOUT_S,
        )

    def report_environment_snapshot(
        self, *, snapshot_id: str | None, outcome: str, base_sha: str | None
    ) -> None:
        """Say what a new workspace did with its installation snapshot. Best-effort.

        A snapshot only saves time, so neither its accounting nor the build a
        missing one queues may fail the turn.
        """
        self._post_best_effort(
            f"/v1/agent/worker/jobs/{self.job_id}/environment-snapshot",
            {"snapshot_id": snapshot_id, "outcome": outcome, "base_sha": base_sha},
        )

    def report_context_status(self, context_status: str) -> None:
        """Record NEW/LIVE/RESTORED/LOST without inventing a continuity rung."""
        self._post_best_effort(
            f"/v1/agent/worker/jobs/{self.job_id}/continuity",
            {"context_status": context_status},
        )

    def report_resources(self, rollup: dict[str, Any]) -> None:
        """Report one closed attempt's resource and timing telemetry. Best-effort.

        Swallowed like every other observability write: a turn that ran must
        not fail because the platform could not record its telemetry. A failure
        is logged, though: the route takes only the shared-member shape and
        refuses an unknown field, so a report that drifted from it loses the
        attempt's resource row, and the log says which field.
        """
        exc = self._post_best_effort(f"/v1/agent/worker/jobs/{self.job_id}/resources", rollup)
        if exc is None:
            return
        _log_control_failure("report_resources", self.job_id, exc)
        refused = _first_refusal(exc)
        if refused is not None:
            logger.warning("agent_resources_refused job_id=%s first_error=%s", self.job_id, refused)

    def report_turn_resources(self, payload: dict[str, Any]) -> None:
        """Report one cumulative whole-turn member execution snapshot.

        The same method serves a running ``collecting`` checkpoint and the
        closing ``final`` snapshot: the body carries its own state and
        ``report_seq``, and the endpoint treats a resend at the same sequence
        as the same report. Swallowed like every other observability write --
        a turn that ran must not fail because the platform could not record
        its telemetry -- with the loss of the lease still fatal.

        There is deliberately no retry here. The payload is a cumulative
        snapshot with a monotonic ``report_seq``, so a checkpoint lost to a
        transport error is superseded by the next one: retrying would upload
        a stale picture while the current one is already being assembled.
        """
        self._post_best_effort(f"/v1/agent/worker/jobs/{self.job_id}/turn-resources", payload)

    def reserve_chat_sandbox(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Reserve immutable thread/container identity under this attempt fence."""
        return self._post(
            f"/v1/agent/worker/jobs/{self.job_id}/sandbox/reserve",
            payload,
        )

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
            f"/v1/agent/worker/jobs/{self.job_id}/sandbox/running",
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
        continuity: tuple[str | None, str] | None = None,
    ) -> None:
        """Record a CLI process rotation inside the same chat container.

        ``continuity`` is the turn's continuity report: its rung, or ``None``
        for a new context, and its context status. It is sent on a thread of
        its own beside the record. The report is best-effort, neither endpoint
        reads what the other writes, and the turn used to wait out its round
        trip after the record's. Both have landed when this returns, so what
        the turn sends next still follows the report. The record's own failure
        is raised first, as when the report was sent only once the record had
        succeeded; then a lost lease the report met, where the turn has always
        learned of it.
        """
        path = f"/v1/agent/worker/jobs/{self.job_id}/sandbox/process"
        body = {
            "sandbox_generation": sandbox_generation,
            "activation_generation": activation_generation,
            "residency_generation": residency_generation,
            "process_generation": process_generation,
        }
        if continuity is None:
            self._post(path, body)
            return
        lost: list[LeaseLost] = []
        reporter = threading.Thread(
            target=self._report_continuity_into,
            args=(continuity, lost),
            name="continuity-report",
            daemon=True,
        )
        try:
            reporter.start()
        except RuntimeError:
            # A process out of threads sends it after the record, as before.
            self._post(path, body)
            self._report_continuity_into(continuity, lost)
        else:
            try:
                self._post(path, body)
            finally:
                reporter.join()
        if lost:
            raise lost[0]

    def _report_continuity_into(
        self, continuity: tuple[str | None, str], lost: list[LeaseLost]
    ) -> None:
        """Send one continuity report, keeping a lost lease for the caller to raise."""
        mode, context_status = continuity
        try:
            if mode is None:
                self.report_context_status(context_status)
            else:
                self.report_continuity(mode, context_status=context_status)
        except LeaseLost as exc:
            lost.append(exc)

    def establish_shared_residency(
        self,
        *,
        sandbox_id: str,
        runtime_id: str,
        runtime_version: str | None,
    ) -> dict[str, Any]:
        """Obtain the member-scoped renewable credential owned by the sandbox manager."""
        return self._post(
            f"/v1/agent/worker/jobs/{self.job_id}/sandbox/residency",
            {
                "sandbox_id": sandbox_id,
                "runtime_id": runtime_id,
                "runtime_version": runtime_version,
            },
        )

    def admit_chat_turn(
        self,
        *,
        sandbox_generation: int,
        activation_generation: int,
        residency_generation: int,
    ) -> None:
        """Reserve this job before its prompt may reach Agent CLI stdin."""
        self._post(
            f"/v1/agent/worker/jobs/{self.job_id}/sandbox/admit",
            {
                "sandbox_generation": sandbox_generation,
                "activation_generation": activation_generation,
                "residency_generation": residency_generation,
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
        base_sha: str | None = None,
    ) -> dict[str, Any]:
        """Persist a native context boundary before the host starts its idle timer."""
        return self._post(
            f"/v1/agent/worker/jobs/{self.job_id}/sandbox/settle",
            {
                "sandbox_generation": sandbox_generation,
                "activation_generation": activation_generation,
                "residency_generation": residency_generation,
                "context_status": context_status,
                "native_session_id": native_session_id,
                "base_sha": base_sha,
                "idle_timeout_seconds": idle_timeout_seconds,
            },
            timeout=10.0,
        )

    def keep_subscription_login(
        self, *, runtime: str, content: str, base_digest: str | None
    ) -> bool:
        """Give the control plane a chat's changed login for its owner; whether it is kept.

        ``content`` is the login file in base64: the owner's credential, sent
        as it is rather than through the redactor that masks the claim's
        secrets in everything else this client sends, since the kept sign-in
        a claim carried is one of them. Another chat's newer change, or a
        deployment that stopped keeping the sign-in, is ``False``; a 409 is a
        lost lease, as on every worker call.
        """
        response = self._client.post(
            f"{self._base}/v1/agent/worker/jobs/{self.job_id}/subscription-login",
            json={"runtime": runtime, "content": content, "base_digest": base_digest},
            timeout=10.0,
        )
        if response.status_code == 409:
            raise LeaseLost(response.text[:200])
        response.raise_for_status()
        body = response.json() if response.content else {}
        return isinstance(body, dict) and body.get("kept") is True

    def import_native_memories(
        self, *, runtime: str, notes: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Give the control plane the notes the chat's CLI keeps, to import as memory.

        A note that holds any of the claim's secrets is not sent: masked, it
        could pass the bound the control plane holds each note to, and refused,
        it would hold back every other note with it. The rest go through the
        redactor unchanged. ``{}`` when none is left to send; a 409 is a lost
        lease, as on every worker call.
        """
        redactor = self._redactor
        clean = [note for note in notes if redactor.payload(note) == note]
        if not clean:
            return {}
        return self._post(
            f"/v1/agent/worker/jobs/{self.job_id}/native-memories",
            {"runtime": runtime, "notes": clean},
            timeout=10.0,
        )

    def abandon_chat_sandbox(
        self,
        *,
        sandbox_generation: int,
        activation_generation: int,
        lost: bool,
        detail: str | None,
        idle_timeout_seconds: float,
    ) -> dict[str, Any]:
        """Release a failed activation without claiming context continuity.

        The reason is kept to what the control plane accepts, since it refuses
        the whole release for a longer one, and is masked before it is cut.
        """
        return self._post(
            f"/v1/agent/worker/jobs/{self.job_id}/sandbox/abandon",
            {
                "sandbox_generation": sandbox_generation,
                "activation_generation": activation_generation,
                "lost": lost,
                "detail": (
                    None
                    if detail is None
                    else self._redactor.head(detail, ABANDON_DETAIL_MAX_CHARS)
                ),
                "idle_timeout_seconds": idle_timeout_seconds,
            },
        )

    def release_turn(self, reason: str) -> bool:
        """Hand this never-admitted turn back to the queue without spending an attempt.

        The control plane refuses once the turn was admitted, so ``False`` is
        never a reason to retry: the lease decides, as it always would. The
        release ends the attempt, so the events it queued are delivered first.
        """
        try:
            self._drain_events()
            self._post(f"/v1/agent/worker/jobs/{self.job_id}/release", {"reason": reason})
        except Exception as exc:
            _log_control_failure("release", self.job_id, exc)
            return False
        return True

    def suspend_terminals(self, phase: str) -> None:
        """Freeze owner PTYs before workspace preparation or group snapshot capture.

        The endpoint writes its own lifecycle event, so the events this attempt
        queued before it are stored first, in the order they happened.
        """
        self.flush()
        self._post(
            f"/v1/agent/worker/jobs/{self.job_id}/terminals/suspend",
            {"phase": phase},
        )

    def resume_terminals(self) -> None:
        """Resume retained PTYs and publish readiness for this attempt.

        After the events queued before it, as :meth:`suspend_terminals` is.
        """
        self.flush()
        self._post(f"/v1/agent/worker/jobs/{self.job_id}/terminals/resume")

    def finish(self, state: str, detail: str | None = None, base_sha: str | None = None) -> None:
        """Drive the fenced terminal transition, after the attempt's events.

        ``base_sha`` reports the commit the agent actually worked from. A job
        may be submitted without one, and the conversation's follow-up turns
        start from that commit — so the runner, which resolves it when it
        checks the repository out, is the component that knows.

        Every event the attempt reported is delivered first, so the error a
        failing turn reported is stored ahead of the turn's end.
        """
        self._drain_events()
        self._post(
            f"/v1/agent/worker/jobs/{self.job_id}/finish",
            {"state": state, "detail": detail, "base_sha": base_sha},
        )

    job_id: str = ""

"""Synchronous runner client for the host's private Sandbox Manager."""

from __future__ import annotations

import contextlib
import json
import os
import threading
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import quote

import httpx
from pydantic import ValidationError

from cloud_agent_host.bounded_output import MAX_PROTOCOL_LINE_BYTES, protocol_lines
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.manager_api.models import SharedTurnRequest, SharedUnusedRequest
from cloud_agent_host.session_lifecycle import (
    CHECKPOINT_VALID_HEADER,
    CONFLICT_HEADER,
    CONFLICTS,
    CONTAINER_ACTION_HEADER,
    CONTAINER_ACTIONS,
    LISTED_MODELS_HEADER,
    LOADING_ACQUIRE_TIMEOUT_S,
    MANAGER_NOT_READY,
    MANAGER_STOPPING,
    OWNER_READABLE_HEADER,
    SIGN_IN_REQUIRED_HEADER,
    STAGES_HEADER,
    resident_start_timeout_s,
)
from cloud_agent_host.shared_client import SharedClient
from cloud_agent_shared import log_context
from cloud_agent_shared.contract.call import REFUSAL_HEADER, NoFields
from cloud_agent_shared.contract.manager_host import (
    APPLY_ARCHIVE_SETTINGS,
    APPLY_HOST_SETTINGS,
    APPLY_PROFILING_POLICY,
    CONFIRM_INCIDENTS,
    READ_INVENTORY,
    ArchiveSettingsPush,
    HostSettingsPush,
    IncidentsStored,
    InventoryRequest,
    ListedSandbox,
    ProfilingPolicyPush,
)
from cloud_agent_shared.contract.manager_members import (
    ABANDON,
    ACTIVATION_UNKNOWN,
    FORGET_INSTALLATION,
    INTERRUPT,
    KEPT_LOGIN,
    NATIVE_MEMORIES,
    POINT_BEFORE_RUN,
    RESIDENCY_LOST,
    SIGN_IN_WAIT,
    STOP_IDLE,
    SharedAbandonRequest,
    SharedIdleStopRequest,
    SharedKeptLoginRequest,
    SharedLeaseRequest,
    SharedNativeMemoriesRequest,
    SharedResidencyLostRequest,
    SharedRestorePointRequest,
)
from cloud_agent_shared.contract.manager_snapshots import (
    CAPTURE_SNAPSHOT,
    DELETE_SNAPSHOTS,
    SNAPSHOT_IMAGES,
    EnvironmentSnapshotCaptureRequest,
    EnvironmentSnapshotDeleteRequest,
    EnvironmentSnapshotDeletion,
)
from cloud_agent_shared.environment import environment_payload
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.host_loops import HostLoopReport, read_loop_report
from cloud_agent_shared.subscription_models import listed_models

if TYPE_CHECKING:
    import builtins
    from collections.abc import Iterator

    from pydantic import BaseModel

    from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
    from cloud_agent_host.resident_transport import ResidentLaunch
    from cloud_agent_shared.contract.call import Call, Refusal

logger = get_logger("cloud_agent_host.runner")


@dataclass
class SharedTurnStream:
    """One sandbox-manager-owned resident turn streamed as bounded NDJSON frames."""

    _response: httpx.Response

    def frames(self) -> Iterator[dict[str, Any]]:
        """Yield validated object frames until result/error."""
        # A frame holds the normalized content of a CLI record, JSON-escaped.
        for line in protocol_lines(
            self._response.iter_text(), max_bytes=MAX_PROTOCOL_LINE_BYTES * 4
        ):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise SandboxManagerError(502, "shared turn returned invalid JSON") from exc
            if not isinstance(value, dict):
                raise SandboxManagerError(502, "shared turn returned an invalid frame")
            yield value

    def close(self) -> None:
        """Release the streaming HTTP response."""
        self._response.close()


#: How long a request with minutes to wait for its answer has to reach the sandbox manager, which
#: is on the same host.
_CONNECT_TIMEOUT_S = 10.0
#: How long the sandbox manager has to say that it serves chats.
_READY_TIMEOUT_S = 5.0
#: How long a turn waits for its full sandbox to stop.
_FULL_STOP_TIMEOUT_S = 60.0


@dataclass
class SandboxManagerError(RuntimeError):
    """Bounded failure returned by the private host lifecycle service."""

    status_code: int
    message: str
    #: Which refusal a 409 is, as its :data:`CONFLICT_HEADER` names it, from a route that answers no
    #: :class:`.Call` yet.
    conflict: str | None = None
    #: What a refused acquire had done to the container by then.
    container_action: str | None = None
    #: The models a failed resident start's CLI had listed on its owner's sign-in.
    listed_models: tuple[str, ...] = ()
    #: The request was sent and no answer came in time, so it may still be carried out.
    timed_out: bool = False
    #: The sandbox manager says that ``message`` is written for the chat's owner.
    owner_readable: bool = False
    #: Whether the stored checkpoint is what its record says, once a failed restore had read it.
    checkpoint_valid: bool | None = None
    #: On a resident start its owner has to sign in for: the sign-ins finished before it.
    sign_ins: int | None = None
    #: Which of its call's own refusals the answer named; ``None`` for any other failure.
    refusal: Refusal | None = None
    #: The stages that a failed acquire or resident start had, as its result tells them.
    startup_stages: tuple[dict[str, Any], ...] = ()

    def __str__(self) -> str:
        return self.message

    @property
    def not_served(self) -> bool:
        """The manager was not reached, its connection broke, or it says that it serves no chat."""
        if isinstance(self.__cause__, httpx.TransportError):
            return not self.timed_out
        return self.status_code == 503 and self.message in (MANAGER_NOT_READY, MANAGER_STOPPING)

    @property
    def not_begun(self) -> bool:
        """The manager did nothing of the request: it was not reached, or serves no chat."""
        if isinstance(self.__cause__, (httpx.ConnectError, httpx.ConnectTimeout)):
            return True
        return self.__cause__ is None and self.not_served

    @property
    def activation_unknown(self) -> bool:
        """The manager restarted since the activation, and serves chats but does not know it."""
        return self.refusal == ACTIVATION_UNKNOWN or self.conflict == ACTIVATION_UNKNOWN.code

    @property
    def never_sent(self) -> bool:
        """The connection was refused, so the manager heard nothing of the request."""
        return isinstance(self.__cause__, httpx.ConnectError)


#: Where a FastAPI validation error says a field came from; dropped from the field path.
_REQUEST_PARTS = frozenset({"body", "query", "path", "header", "cookie"})


def _validation_problems(detail: Any) -> str:
    """Name the fields a FastAPI validation error rejected, never their values.

    The value may be a credential, and this text becomes an event the chat's owner reads.
    """
    if not isinstance(detail, list):
        return ""
    problems: list[str] = []
    for item in detail[:3]:
        if not isinstance(item, dict):
            continue
        location = item.get("loc")
        parts = location if isinstance(location, list) else []
        if parts and parts[0] in _REQUEST_PARTS:
            parts = parts[1:]
        field_path = ".".join(str(part) for part in parts)
        message = str(item.get("msg") or "is invalid")[:200]
        problems.append(f"{field_path}: {message}" if field_path else message)
    return "; ".join(problems)


def _error_detail(response: httpx.Response, refused: str) -> str:
    """The sandbox manager's own reason for an error response, or the most a caller can say."""
    try:
        body = response.json()
    except ValueError:
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, str) and detail:
        return detail
    reason = f"{refused}: HTTP {response.status_code} {response.reason_phrase}".rstrip()
    problems = _validation_problems(detail)
    return f"{reason} ({problems})" if problems else reason


def _conflict(response: httpx.Response) -> str | None:
    """The kind of conflict a 409 names, when it names one this client knows."""
    if response.status_code != 409:
        return None
    kind = response.headers.get(CONFLICT_HEADER)
    return kind if kind in CONFLICTS else None


def _container_action(response: httpx.Response) -> str | None:
    """What a refused acquire's 409 says it did to the container, when it says so."""
    if response.status_code != 409:
        return None
    action = response.headers.get(CONTAINER_ACTION_HEADER)
    return action if action in CONTAINER_ACTIONS else None


def _listed_models(response: httpx.Response) -> tuple[str, ...]:
    """The model ids a failed resident start names, if it names any."""
    return listed_models(response.headers.get(LISTED_MODELS_HEADER, "").split(","))


def _owner_readable(response: httpx.Response) -> bool:
    """Whether an error answer's detail is written for the chat's owner."""
    return response.headers.get(OWNER_READABLE_HEADER) == "1"


def _sign_ins(response: httpx.Response) -> int | None:
    """The sign-ins finished before a resident start that needs one; ``None`` for any other."""
    value = response.headers.get(SIGN_IN_REQUIRED_HEADER, "")
    return int(value) if value.isdecimal() else None


def _startup_stages(response: httpx.Response) -> tuple[dict[str, Any], ...]:
    """The stages a call that failed says it had; none if they do not read."""
    try:
        told = json.loads(response.headers.get(STAGES_HEADER, "[]"))
    except ValueError:
        return ()
    return tuple(told) if isinstance(told, list) else ()


def _body(model: BaseModel) -> dict[str, Any]:
    """The JSON body ``model``, built with ``model_construct``, describes.

    The sandbox manager validates it against this same model. A warning about a field of another
    type would quote its value.
    """
    return model.model_dump(mode="json", warnings=False)


def _usable_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The listed ``rows`` that a :class:`ListedSandbox` takes; the others are logged by field."""
    kept: list[dict[str, Any]] = []
    for row in rows:
        try:
            kept.append(ListedSandbox.model_validate(row).model_dump(exclude_unset=True))
        except ValidationError as exc:
            # Never the value, which the error's own text quotes.
            wrong = exc.errors(include_input=False, include_url=False, include_context=False)
            logger.warning(
                "sandbox_inventory_row_dropped",
                extra={
                    "event": "sandbox_inventory_row_dropped",
                    "sandbox_id": str(row.get("sandbox_id"))[:128],
                    "wrong": [f"{'.'.join(map(str, e['loc']))}:{e['type']}" for e in wrong[:5]],
                },
            )
    return kept


def _group_identity(
    spec: ChatSandboxSpec,
    *,
    members: builtins.list[dict[str, Any]],
    expected_container_id: str | None,
) -> dict[str, Any]:
    """The wire identity of the group ``spec`` describes: a ``SharedGroupIdentity``."""
    return {
        "sandbox_id": spec.sandbox_id,
        "generation": spec.generation,
        "origin_thread_id": spec.thread_id,
        "runtime_id": spec.runtime_id,
        "runtime_version": spec.runtime_version,
        "sandbox_image_digest": spec.sandbox_image_digest,
        "expected_container_id": expected_container_id,
        "resident_slot_capacity": spec.resident_slot_capacity,
        "memory_limit": spec.memory_limit,
        "cpu_limit": spec.cpu_limit,
        "disk_limit_mib": spec.disk_limit_mib,
        "stop_timeout_s": spec.stop_timeout_s,
        "members": members,
    }


#: The sandbox manager's uvicorn closes a connection after five idle seconds, losing a request
#: sent as it closes; this side lets go a second sooner. The sizes are httpx's own.
_SANDBOX_MANAGER_LIMITS = httpx.Limits(
    max_connections=100, max_keepalive_connections=20, keepalive_expiry=4.0
)


#: What the client's own errors call the part of the manager that holds the shared sandboxes.
_SUPERVISOR = "shared Session Supervisor"


def _name_its_work(request: httpx.Request) -> None:
    """Give the sandbox manager the ids of the work this request belongs to, for its log."""
    request.headers.update(log_context.request_headers())


class HostObservation(NamedTuple):
    """What the sandbox manager says of its host."""

    sandboxes: list[dict[str, Any]]
    #: Empty from a sandbox manager that does not report its loops.
    loops: HostLoopReport


class SandboxManagerClient:
    """Use the sandbox manager credential without ever exposing it to a chat container."""

    def __init__(self, base_url: str, token: str, *, timeout: float = 60) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = SharedClient(
            timeout=timeout,
            headers={"X-Agent-Workspace-Token": token},
            limits=_SANDBOX_MANAGER_LIMITS,
            event_hooks={"request": [_name_its_work]},
        )

    def ready(self) -> bool:
        """Whether the sandbox manager answers and serves chats; a refusal is an answer."""
        try:
            response = self._client.get(f"{self._base_url}/health", timeout=_READY_TIMEOUT_S)
        except httpx.HTTPError:
            return False
        if response.is_error:
            return response.status_code != 503
        try:
            archives = response.json().get("sandbox_archives") or {}
            return archives.get("supervisor_ready") is not False
        except (AttributeError, ValueError):
            return True

    def prepare_environment(
        self,
        thread_id: str,
        environment: Any,
        *,
        activation_owner: str | None = None,
        cancelled: Any = None,
    ) -> dict[str, Any]:
        """Prepare the exact bound workspace once its sandbox manager answers."""
        health = self._client.get(f"{self._base_url}/health")
        health.raise_for_status()
        environment_url = f"{self._base_url}/workspaces/{quote(thread_id, safe='')}/environment"
        stop = threading.Event()

        def monitor() -> None:
            while not stop.wait(0.5):
                if cancelled is not None and cancelled():
                    with contextlib.suppress(Exception):
                        self._client.post(
                            f"{environment_url}/cancel",
                            params={"activation_owner": activation_owner},
                            timeout=10,
                        )
                    return

        watcher = threading.Thread(target=monitor, daemon=True)
        watcher.start()
        try:
            response = self._client.post(
                f"{environment_url}/prepare",
                json={
                    "environment": environment_payload(environment),
                    "activation_owner": activation_owner,
                },
                timeout=1050,
            )
        finally:
            stop.set()
            watcher.join(timeout=11)
        if response.is_error:
            raise SandboxManagerError(
                response.status_code,
                _error_detail(response, "Environment preparation failed"),
                owner_readable=_owner_readable(response),
            )
        return response.json()

    def sync_ssh_access(
        self, thread_id: str, access: Any, *, starting: bool = False
    ) -> dict[str, Any]:
        """Converge this member's group to the claim's SSH state before the agent runs.

        ``starting``: this member's turn starts with these keys, which its runner masks.
        """
        return self._request_object(
            "PUT",
            f"/workspaces/{quote(thread_id, safe='')}/ssh-access",
            payload={"access": access.model_dump(mode="json"), "starting": starting},
            timeout=120,
            refused="SSH access could not be applied",
        )

    def close(self) -> None:
        """Close the reusable private HTTP connection pool."""
        self._client.close()

    def _request_object(
        self,
        method: str,
        path: str,
        *,
        refused: str,
        payload: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        service: str = "sandbox manager",
        call: Call[Any, Any] | None = None,
    ) -> dict[str, Any]:
        """Run one ordinary request and return its JSON object.

        ``call`` is the shared declaration of the request, once it has one.
        """
        invalid = f"{service} returned invalid data"
        try:
            response = self._client.request(
                method,
                f"{self._base_url}{path}",
                params=params,
                json=payload,
                timeout=self._client.timeout if timeout is None else timeout,
            )
        except (httpx.ReadTimeout, httpx.WriteTimeout) as exc:
            raise SandboxManagerError(
                503, f"{service} did not answer in time", timed_out=True
            ) from exc
        except httpx.HTTPError as exc:
            raise SandboxManagerError(503, f"{service} is unavailable") from exc
        if response.is_error:
            raise SandboxManagerError(
                response.status_code,
                _error_detail(response, refused),
                conflict=_conflict(response),
                container_action=_container_action(response),
                listed_models=_listed_models(response),
                owner_readable=_owner_readable(response),
                checkpoint_valid={"1": True, "0": False}.get(
                    response.headers.get(CHECKPOINT_VALID_HEADER, "")
                ),
                sign_ins=_sign_ins(response),
                refusal=None
                if call is None
                else call.refusal(response.status_code, response.headers.get(REFUSAL_HEADER)),
                startup_stages=_startup_stages(response),
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise SandboxManagerError(502, invalid) from exc
        if not isinstance(body, dict):
            raise SandboxManagerError(502, invalid)
        return body

    def _send[Request: BaseModel, Answer: BaseModel](
        self,
        call: Call[Request, Answer],
        request: Request,
        *,
        timeout: float | httpx.Timeout | None = None,
        service: str = "sandbox manager",
        refused: str | None = None,
        **path_values: str,
    ) -> Answer:
        """Send ``request`` as ``call`` says, and read the answer as its type.

        ``timeout`` is the caller's own, for one that has less time than the call allows. ``refused``
        introduces a refusal that brings no sentence.
        """
        body = self._ask(
            call, request, timeout=timeout, service=service, refused=refused, **path_values
        )
        try:
            return call.answer.model_validate(body)
        except ValidationError:
            # Its text quotes the answer, which can hold a credential.
            raise SandboxManagerError(502, f"{service} returned invalid data") from None

    def _ask[Request: BaseModel](
        self,
        call: Call[Request, Any],
        request: Request,
        *,
        timeout: float | httpx.Timeout | None = None,
        service: str = "sandbox manager",
        refused: str | None = None,
        **path_values: str,
    ) -> dict[str, Any]:
        """The JSON object that answers ``request``, which its caller has yet to validate."""
        path = call.url_path(**path_values)
        return self._request_object(
            call.method,
            path,
            params=call.query(request),
            payload=call.body(request),
            timeout=call.timeout_s if timeout is None else timeout,
            refused=refused or f"{service} refused {path}",
            service=service,
            call=call,
        )

    def send_step[Request: BaseModel, Answer: BaseModel](
        self,
        call: Call[Request, Answer],
        thread_id: str,
        request: Request,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Send one step of a member; the fields that the manager answered with."""
        step = call.path.rpartition("/")[2]
        answer = self._send(
            call,
            request,
            timeout=timeout,
            service=_SUPERVISOR,
            refused=f"{_SUPERVISOR} rejected the lifecycle transition ({step})",
            thread_id=thread_id,
        )
        return answer.model_dump(exclude_unset=True)

    def _shared_request(
        self,
        thread_id: str,
        suffix: str,
        payload: dict[str, Any],
        *,
        timeout: float | httpx.Timeout | None = None,
    ) -> dict[str, Any]:
        return self._request_object(
            "POST",
            f"/shared-sandboxes/{quote(thread_id, safe='')}/{suffix}",
            payload=payload,
            timeout=timeout,
            service=_SUPERVISOR,
            refused=f"{_SUPERVISOR} rejected the lifecycle transition ({suffix})",
        )

    def apply_profiling_policy(self, policy: dict[str, Any]) -> dict[str, Any]:
        """Hand the sandbox manager one profiling policy and read back what it applied."""
        applied = self._send(
            APPLY_PROFILING_POLICY,
            ProfilingPolicyPush.model_construct(**policy),
            refused="sandbox manager rejected the profiling policy",
        )
        return applied.model_dump(exclude_unset=True)

    def apply_host_settings(self, settings: dict[str, int]) -> dict[str, Any]:
        """Hand the sandbox manager the whole set of admin settings and read what it applies.

        A setting absent from it returns the sandbox manager to its own value.
        """
        applied = self._send(
            APPLY_HOST_SETTINGS,
            HostSettingsPush.model_construct(settings=settings),
            refused="sandbox manager rejected the runtime settings",
        )
        return applied.model_dump(exclude_unset=True)

    def apply_sandbox_archive_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Relay one complete DB archive policy, without credentials, and read its revision.

        Re-sending an equal revision repairs a sandbox manager that restarted.
        """
        status = self._send(
            APPLY_ARCHIVE_SETTINGS,
            ArchiveSettingsPush.model_construct(settings=settings),
            refused="sandbox manager rejected sandbox archive settings",
        )
        return status.model_dump(exclude_unset=True)

    def list(self) -> builtins.list[dict[str, Any]]:
        """Observe every retained container owned by this host's sandbox manager."""
        return self.observe().sandboxes

    def observe(self) -> HostObservation:
        """Every retained container, as :meth:`list`, and how the sandbox manager's loops do.

        A row that breaks its type is left out, for that sandbox alone to go unobserved: a refused
        listing would stop the idle stops, checkpoints and incidents of the whole host. So is a
        loop or an age that :func:`read_loop_report` does not take.
        """
        service = "chat Session Supervisor"
        body = self._ask(
            READ_INVENTORY,
            InventoryRequest.model_construct(),
            service=service,
            refused=f"{service} rejected the lifecycle observation",
        )
        rows = body.get("sandboxes")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise SandboxManagerError(502, f"{service} returned invalid data")
        return HostObservation(_usable_rows(rows), read_loop_report(body.get("loops")))

    def confirm_incidents(self, confirmed: dict[str, builtins.list[str]]) -> None:
        """Tell the sandbox manager which incident rows the control plane stored."""
        self._send(
            CONFIRM_INCIDENTS,
            IncidentsStored.model_construct(confirmed=confirmed),
            service="chat Session Supervisor",
            refused="chat Session Supervisor rejected the incident confirmation",
        )

    def acquire_shared(
        self,
        spec: ChatSandboxSpec,
        *,
        thread_id: str,
        activation_generation: int,
        owner: str,
        has_settled_context: bool,
        members: builtins.list[dict[str, Any]],
        expected_container_id: str | None = None,
        profiling: dict[str, Any] | None = None,
        start_seq: int | None = None,
        restore: dict[str, Any] | None = None,
        environment_snapshot: dict[str, Any] | None = None,
        conflict_wait_s: float | None = None,
    ) -> dict[str, Any]:
        """Lease one member without excluding turns on sibling members.

        An acquire that loads a checkpoint or an installation snapshot is waited for past the
        sandbox manager's own deadline for the load, so the answer says how it ended.
        """
        loads = restore is not None or environment_snapshot is not None
        return self._shared_request(
            thread_id,
            "acquire",
            {
                **_group_identity(
                    spec, members=members, expected_container_id=expected_container_id
                ),
                "owner": owner,
                "activation_generation": activation_generation,
                "has_settled_context": has_settled_context,
                "profiling": profiling,
                "start_seq": start_seq,
                "restore": restore,
                "environment_snapshot": environment_snapshot,
                **({"conflict_wait_s": conflict_wait_s} if conflict_wait_s is not None else {}),
            },
            timeout=(
                httpx.Timeout(
                    LOADING_ACQUIRE_TIMEOUT_S, connect=_CONNECT_TIMEOUT_S, pool=_CONNECT_TIMEOUT_S
                )
                if loads
                else None
            ),
        )

    def capture_environment_snapshot(
        self,
        *,
        run_id: str,
        lease_generation: int,
        container_id: str,
        sandbox_image_digest: str | None,
        owner: str,
        snapshot_id: str,
    ) -> dict[str, Any]:
        """Have the sandbox manager commit and upload a stopped environment run's container."""
        receipt = self._send(
            CAPTURE_SNAPSHOT,
            EnvironmentSnapshotCaptureRequest.model_construct(
                run_id=run_id,
                lease_generation=lease_generation,
                container_id=container_id,
                sandbox_image_digest=sandbox_image_digest,
                owner=owner,
                snapshot_id=snapshot_id,
            ),
        )
        return receipt.model_dump(exclude_unset=True)

    def delete_environment_snapshots(
        self, snapshots: builtins.list[dict[str, Any]]
    ) -> builtins.list[str]:
        """Drop retired snapshots here; return those whose stored object was deleted.

        ``snapshots`` are rows of the control plane's answer, whose release can be a newer one: a
        field this one does not know is left out. The sandbox manager refuses a row that lacks one
        it needs or is no object.
        """
        named = [
            EnvironmentSnapshotDeletion.model_construct(**row) if isinstance(row, dict) else row
            for row in snapshots
        ]
        return self._send(
            DELETE_SNAPSHOTS, EnvironmentSnapshotDeleteRequest.model_construct(snapshots=named)
        ).deleted

    def environment_snapshot_images(self) -> builtins.list[str]:
        """The snapshot ids of the installation snapshot images on this host."""
        return self._send(SNAPSHOT_IMAGES, NoFields()).snapshot_ids

    def ensure_shared_resident(
        self,
        thread_id: str,
        *,
        token: str,
        launch: ResidentLaunch,
        profiling: dict[str, Any] | None = None,
        borrow_only: bool = False,
    ) -> dict[str, Any]:
        """Open or reuse one member's supervisor-owned live process.

        ``borrow_only`` is a probe's: reuse the live process or refuse.
        """
        return self._shared_request(
            thread_id,
            "resident",
            {
                "token": token,
                "borrow_only": borrow_only,
                "launch": {
                    **asdict(launch),
                    "environment": launch.environment.model_dump(mode="json")
                    if launch.environment
                    else None,
                    "sandbox_mcp_servers": [
                        server.model_dump(mode="json") for server in launch.sandbox_mcp_servers
                    ],
                    "kept_login": launch.kept_login.model_dump(mode="json")
                    if launch.kept_login
                    else None,
                },
                "profiling": profiling,
            },
            timeout=resident_start_timeout_s(plugins=bool(launch.plugins)),
        )

    def capture_initial_archive(
        self,
        spec: ChatSandboxSpec,
        *,
        thread_id: str,
        token: str,
        members: builtins.list[dict[str, Any]],
        expected_container_id: str,
        preparation_id: str,
        base_sha: str,
    ) -> dict[str, Any]:
        """Persist the prepared pre-prompt workspace exactly once."""
        return self._shared_request(
            thread_id,
            "archive-initial",
            {
                **_group_identity(
                    spec, members=members, expected_container_id=expected_container_id
                ),
                "token": token,
                "preparation_id": preparation_id,
                "base_sha": base_sha,
            },
            timeout=900.0,
        )

    def initial_archive_status(
        self,
        spec: ChatSandboxSpec,
        *,
        thread_id: str,
        token: str,
        members: builtins.list[dict[str, Any]],
        expected_container_id: str,
        preparation_id: str,
    ) -> dict[str, Any]:
        """Resolve a crash-committed baseline before any workspace reset."""
        return self._shared_request(
            thread_id,
            "archive-initial/status",
            {
                **_group_identity(
                    spec, members=members, expected_container_id=expected_container_id
                ),
                "token": token,
                "preparation_id": preparation_id,
            },
            timeout=900.0,
        )

    def forget_installation(self, thread_id: str, *, token: str) -> None:
        """Let the install script run again in the workspace that this member empties next."""
        self.send_step(
            FORGET_INSTALLATION, thread_id, SharedLeaseRequest.model_construct(token=token)
        )

    def start_shared_turn(
        self,
        thread_id: str,
        *,
        token: str,
        prompt: str,
        prompt_lead: tuple[int, int] = (0, 0),
        model: str,
        reasoning_effort: str | None,
        read_timeout_s: float,
    ) -> SharedTurnStream:
        """Start one resident turn and return its framed response stream."""
        path = f"/shared-sandboxes/{quote(thread_id, safe='')}/turn"
        # A CLI may be silent throughout model thinking or a tool call; the runner's own
        # execution and interrupt budget bounds that wait.
        stream_timeout = httpx.Timeout(self._client.timeout)
        stream_timeout.read = read_timeout_s
        try:
            request = self._client.build_request(
                "POST",
                f"{self._base_url}{path}",
                json=_body(
                    SharedTurnRequest.model_construct(
                        token=token,
                        prompt=prompt,
                        prompt_lead=prompt_lead,
                        model=model,
                        reasoning_effort=reasoning_effort,
                    )
                ),
                timeout=stream_timeout,
            )
            response = self._client.send(request, stream=True)
        except httpx.HTTPError as exc:
            raise SandboxManagerError(503, "shared Session Supervisor is unavailable") from exc
        if response.is_error:
            response.read()
            detail = _error_detail(response, "shared Session Supervisor rejected the turn")
            status_code = response.status_code
            response.close()
            raise SandboxManagerError(status_code, detail, owner_readable=_owner_readable(response))
        return SharedTurnStream(response)

    def interrupt_shared(self, thread_id: str, *, token: str) -> None:
        """Interrupt one exact member turn."""
        self.send_step(INTERRUPT, thread_id, SharedLeaseRequest.model_construct(token=token))

    def shared_residency_lost(self, thread_id: str, *, generation: int) -> dict[str, Any]:
        """Close the exact member process whose renewable grant was rejected."""
        return self.send_step(
            RESIDENCY_LOST,
            thread_id,
            SharedResidencyLostRequest.model_construct(generation=generation),
        )

    def restore_point(
        self,
        thread_id: str,
        *,
        token: str,
        changed: bool,
        most_points: int,
        asked_until: int,
        unanswered: bool,
    ) -> dict[str, Any]:
        """The ``point`` of the workspace before the member's next prompt, or a ``reason``."""
        return self.send_step(
            POINT_BEFORE_RUN,
            thread_id,
            SharedRestorePointRequest.model_construct(
                token=token,
                changed=changed,
                most_points=most_points,
                asked_until=asked_until,
                unanswered=unanswered,
            ),
        )

    def sign_in_wait(self, thread_id: str, *, token: str) -> dict[str, Any]:
        """``sign_ins`` the member's terminals finished, and whether its owner ``stopped`` it."""
        return self.send_step(
            SIGN_IN_WAIT, thread_id, SharedLeaseRequest.model_construct(token=token)
        )

    def capture_kept_login(
        self, thread_id: str, *, token: str, timeout_s: float | None = None
    ) -> dict[str, Any]:
        """The member's login, when it changed since its marker: the owner's credential.

        ``{"changed": False}``, or ``changed`` with the file in base64
        (``content``), its ``digest``, the copy it changed from (``base``) and the ``marker``
        that the chat holds now.
        """
        return self.send_step(
            KEPT_LOGIN,
            thread_id,
            SharedKeptLoginRequest.model_construct(token=token, mark=None),
            timeout=timeout_s,
        )

    def mark_kept_login(
        self, thread_id: str, *, token: str, digest: str, over: str, timeout_s: float | None = None
    ) -> None:
        """Record ``digest`` as the login the member last gave, in place of the marker ``over``."""
        self.send_step(
            KEPT_LOGIN,
            thread_id,
            SharedKeptLoginRequest.model_construct(token=token, mark=digest, over=over),
            timeout=timeout_s,
        )

    def capture_native_memories(self, thread_id: str, *, token: str) -> dict[str, Any]:
        """The notes the member's CLI keeps in the sandbox: ``{"notes": [{name, content}]}``."""
        return self.send_step(
            NATIVE_MEMORIES, thread_id, SharedNativeMemoriesRequest.model_construct(token=token)
        )

    def abandon_shared(
        self, thread_id: str, *, token: str, lost: bool, interrupted_job_id: str | None = None
    ) -> dict[str, Any]:
        """Release one failed member without stopping healthy siblings."""
        return self.send_step(
            ABANDON,
            thread_id,
            SharedAbandonRequest.model_construct(
                token=token, lost=lost, interrupted_job_id=interrupted_job_id
            ),
        )

    def stop_shared_idle(
        self,
        thread_id: str,
        *,
        generation: int,
        activation_generation: int,
        reason: str,
        member_activation_generations: dict[str, int] | None,
    ) -> dict[str, Any]:
        """Apply a group- and activation-fenced shared idle stop."""
        return self.send_step(
            STOP_IDLE,
            thread_id,
            SharedIdleStopRequest.model_construct(
                generation=generation,
                activation_generation=activation_generation,
                reason=reason,
                member_activation_generations=member_activation_generations,
            ),
        )

    def stop_full_sandbox(
        self, thread_id: str, *, generation: int, activation_generation: int
    ) -> dict[str, Any]:
        """Stop a sandbox without a process left, whatever its terminals run.

        One that a turn or a workspace operation is using is refused.
        """
        return self.send_step(
            STOP_IDLE,
            thread_id,
            SharedIdleStopRequest.model_construct(
                generation=generation, activation_generation=activation_generation, reason="full"
            ),
            # The caller's turn waits for it. The manager goes on without the caller.
            timeout=_FULL_STOP_TIMEOUT_S,
        )

    def require_unmade_sandbox(self, thread_id: str, *, sandbox_id: str) -> None:
        """Raise unless this host has no container of a chat's sandbox and makes none."""
        body = SharedUnusedRequest.model_construct(sandbox_id=sandbox_id)
        self._shared_request(thread_id, "unused", _body(body), timeout=60.0)


def sandbox_manager_from_env(*, timeout: float = 180) -> SandboxManagerClient:
    """A client for this host's sandbox manager, at the address and token it was started with."""
    url = (os.environ.get("AGENT_SANDBOX_MANAGER_URL") or "").strip()
    token = (os.environ.get("AGENT_SANDBOX_MANAGER_TOKEN") or "").strip()
    if not url or not token:
        raise SandboxError(
            "restartable chat execution needs AGENT_SANDBOX_MANAGER_URL and "
            "AGENT_SANDBOX_MANAGER_TOKEN"
        )
    return SandboxManagerClient(url, token, timeout=timeout)

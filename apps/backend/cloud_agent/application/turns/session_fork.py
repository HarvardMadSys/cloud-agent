"""A native Fork: the anchor's eligibility, prepare, materialize and finalize."""

from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, NoReturn

from cloud_agent.application.models.model_connections import (
    access_for_job,
    connection_residency_credential,
    unusable_error,
)
from cloud_agent.application.residency import free_deleted_places, residency_ttl_s
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.execution import SUCCEEDED, TERMINAL_STATES
from cloud_agent.domain.model_connections import ModelConnectionUnusable
from cloud_agent.domain.session_fork import ForkRefusalCode, ForkRefused
from cloud_agent.environments.environments import (
    EnvironmentAccessRevoked,
    EnvironmentEncryptionError,
    EnvironmentNotFound,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_commands import (
    fork_session,
    fork_timeout_s,
    prepare_environment,
    register_group,
)
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerError,
    identity_from_row,
)
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_job
from cloud_agent_shared.contract.call import Unread
from cloud_agent_shared.contract.manager_environment import PREPARATION_S
from cloud_agent_shared.contract.manager_sessions import (
    END_FORK,
    END_FORK_S,
    REGISTRATION_S,
    ForkOver,
    SharedForkCopy,
    SharedForkEndRequest,
    SharedForkPrompt,
    SharedForkRequest,
)
from cloud_agent_shared.environment import environment_payload
from cloud_agent_shared.fork_prompt import fork_prompt
from cloud_agent_shared.interrupted_runs import NumberedTurns
from cloud_agent_shared.log_context import bind
from cloud_agent_shared.runtime_catalog import runtime_forks, runtimes_with
from cloud_agent_shared.sandbox_manager_wire import member_manifest
from cloud_agent_shared.storable_text import storable_text
from cloud_agent_shared.subscriptions import is_subscription_source

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.domain.execution import JobRow
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
    from cloud_agent.storage.assembly import Storage
    from cloud_agent_shared.environment import BoundEnvironment


#: The routes' logger name, which the deployment's log pipeline selects on.
logger = get_logger("cloud_agent.api.routes")


#: Why a Fork failed whose answer from the host was lost.
_UNANSWERED = "The chat's sandbox did not answer, so the Fork was ended. Try again."

#: What the owner reads, also on a new Fork, until the host has confirmed that such a Fork is over
#: or the reaper has failed it. The times are the reaper's: `STALL_S` of `fork_queue`, or what
#: is left of the lease below, which is longer for a chat with plugins.
_GIVEN_UP = (
    "The chat's sandbox did not answer, so the Fork was given up. New messages and Forks of this "
    "chat wait until it is over, at most about 15 minutes, or 25 if the chat has plugins."
)

#: Of a Fork that a request works on, or worked on when the control plane stopped.
_STILL_MADE = (
    "A Fork of this chat is still being made. If it was interrupted, the chat is free again within "
    "about 15 minutes, or 25 if it has plugins."
)

# Past the host request's deadline, so a second API worker cannot take over while the
# first records its receipt.
_LEASE_MARGIN_S = 30.0


def _recorded_group(operation: dict[str, Any]) -> dict[str, Any]:
    """The group as this Fork recorded it, not whatever the group holds now.

    Its container is required: the host reads a null one as no expectation, and would
    skip its check or create a container.
    """
    if not operation.get("container_id"):
        raise KeyError("container_id")
    return {**operation, "generation": operation["sandbox_generation"]}


def _copy_to(operation: dict[str, Any]) -> SharedForkCopy | None:
    """The sandbox the host makes for the child, unless it shares its source's."""
    if operation["own_sandbox_id"] is None:
        return None
    return SharedForkCopy.model_construct(
        sandbox_id=operation["own_sandbox_id"],
        # The one start that preparation counted.
        start_seq=1,
        point=operation["files_point"],
    )


class ForkHostFailed(Exception):
    """The retaining host failed a request the Fork made; ``failure`` is its answer."""

    def __init__(self, failure: SandboxManagerError) -> None:
        super().__init__(failure.message)
        self.failure = failure


class _HeldByAnotherRequest(Refused):
    """Another request works on this Fork, so this one neither goes on nor ends it."""

    def __init__(self) -> None:
        super().__init__(
            "conflict",
            "fork_in_progress",
            _STILL_MADE,
            retry_after_seconds=2,
        )


def _fence_changed() -> Refused:
    return Refused(
        "conflict", "fork_fence_changed", "The source session changed before Fork could start."
    )


def _credential_refused(exc: Exception) -> Refused | Unavailable:
    if isinstance(exc, ModelConnectionUnusable):
        return unusable_error(exc, kind="conflict")
    return Unavailable("model_connections_unconfigured", "Model connection keys cannot be read.")


async def _fork_source_job(job_store: Storage, operation: dict[str, Any]) -> dict[str, Any]:
    """The anchor turn, refused if it runs on a connection that can no longer serve it."""
    source_job: dict[str, Any] = operation.get("source_job") or {}
    try:
        await access_for_job(job_store, source_job)
    except (ModelConnectionUnusable, CredentialCipherError) as exc:
        raise _credential_refused(exc) from None
    return source_job


async def _fork_credentials(
    job_store: Storage,
    source_job: dict[str, Any],
    residencies: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Each member's own launch fields: its credential and where it runs."""
    source_access = await connection_residency_credential(
        job_store, source_job, row=residencies["source"]
    )
    target_access = await connection_residency_credential(
        job_store, source_job, row=residencies["target"]
    )
    if source_access.revision != target_access.revision:
        raise ModelConnectionUnusable("changed")
    return (
        {"credential": source_access.api_key, **source_access.launch_fields()},
        {"credential": target_access.api_key, **target_access.launch_fields()},
    )


async def _coordinate(
    job_store: Storage,
    operation_id: str,
    coordinator_token: str,
    *,
    host_timeout_s: float,
) -> None:
    """Hold the operation for one host request, or refuse while another request holds it."""
    claimed = await job_store.session_fork.claim_session_fork_materialization(
        operation_id=operation_id,
        coordinator_token=coordinator_token,
        lease_seconds=host_timeout_s + _LEASE_MARGIN_S,
    )
    if not claimed:
        raise _HeldByAnotherRequest


async def _required_environment(
    job_store: Storage, source_job: dict[str, Any]
) -> BoundEnvironment | None:
    """The source's environment, or ``None`` when it has nothing to prepare."""
    if not source_job.get("environment_binding_id"):
        return None
    try:
        environment = await job_store.environments.get_environment_binding(
            source_job["user_id"], source_job["environment_binding_id"]
        )
    except (EnvironmentEncryptionError, EnvironmentNotFound) as exc:
        raise Unavailable(
            "environment_unavailable", "This chat's environment could not be read."
        ) from exc
    return environment if environment.required else None


async def _count_start(job_store: Storage, operation: dict[str, Any]) -> int:
    """Count one start of the source's container, and return the fence its host requests name.

    Counted only for the host and the generation the registration named.
    """
    fenced = await job_store.sandbox.fence_workspace_start(
        thread_id=str(operation["source_thread_id"]),
        host=str(operation["host"]),
        generation=int(operation["sandbox_generation"]),
    )
    # Only a checkpoint holds a cold or restoring group: its next turn restores it elsewhere.
    if fenced is None or fenced[0] in {"cold", "restoring"} or fenced[1] is None:
        raise _fence_changed()
    return fenced[1]


async def _ready_host(
    job_store: Storage,
    sandbox_manager: SandboxManagerClient,
    operation: dict[str, Any],
    environment: BoundEnvironment | None,
    coordinator_token: str,
) -> dict[str, Any]:
    """Have the source's host ready to fork, before any residency is minted.

    Returns the operation with the start fence the Fork must name. Every request of a Fork, a
    repeated one too, counts a start of its own, and only once it holds the operation and the host
    has answered it. Counted while another request works on the Fork, it would leave the checkpoint
    of that request's run one behind the group. Counted for a host that is down, it would drop the
    restore point another host can take the chat from.
    """
    operation_id = str(operation["id"])
    await _coordinate(job_store, operation_id, coordinator_token, host_timeout_s=REGISTRATION_S)
    try:
        await register_group(sandbox_manager, _recorded_group(operation))
        start_seq = await _count_start(job_store, operation)
        if environment is not None:
            # Scripts can run for minutes. The operation is held meanwhile, so a repeated request
            # neither prepares beside this one nor fails the Fork under it.
            await _coordinate(
                job_store,
                operation_id,
                coordinator_token,
                host_timeout_s=PREPARATION_S,
            )
            await prepare_environment(
                sandbox_manager.with_start_seq(start_seq),
                str(operation["source_thread_id"]),
                environment,
                reading=Unread,
            )
    except (SandboxManagerError, Refused) as exc:
        await job_store.session_fork.release_session_fork_materialization(
            operation_id=operation_id, coordinator_token=coordinator_token
        )
        if isinstance(exc, SandboxManagerError):
            raise ForkHostFailed(exc) from exc
        raise
    return {**operation, "start_seq": start_seq}


async def _end_on_host(
    job_store: Storage,
    sandbox_manager: SandboxManagerClient,
    operation: dict[str, Any],
    coordinator_token: str,
    failure: Exception,
) -> None:
    """Fail the Fork for good with ``failure``, if its host ends it.

    The status of a host's answer does not say that the Fork is over: an earlier request of it,
    whose answer was lost, may still run there. Only the host can say so, and then keeps every
    later request of it from running. Without that answer the Fork stays in progress.

    Raises:
        Refused: the recorded failure, once the host has ended the Fork.
    """
    operation_id = str(operation["id"])
    reason = storable_text(str(failure))
    # The host closes an idle child. Once another request has taken the Fork over, that child may
    # be the chat its owner was given.
    if not await job_store.session_fork.claim_session_fork_materialization(
        operation_id=operation_id,
        coordinator_token=coordinator_token,
        lease_seconds=END_FORK_S + _LEASE_MARGIN_S,
        ending=True,
    ):
        return
    try:
        fork = await sandbox_manager.send(
            END_FORK,
            SharedForkEndRequest.model_construct(
                operation_id=operation_id, target_thread_id=str(operation["target_thread_id"])
            ),
            reading=ForkOver,
            thread_id=str(operation["source_thread_id"]),
        )
    except SandboxManagerError as exc:
        if not exc.answered:
            # The host may have ended it, so no later request goes on with the Fork.
            await job_store.session_fork.note_session_fork_failure(
                operation_id=operation_id, coordinator_token=coordinator_token, error=reason
            )
        return
    if fork.ended is True and await job_store.session_fork.fail_ended_session_fork(
        operation_id=operation_id, coordinator_token=coordinator_token, error=reason
    ):
        raise _recorded_failure(reason) from failure


async def _give_up(
    job_store: Storage,
    sandbox_manager: SandboxManagerClient,
    operation: dict[str, Any],
    coordinator_token: str,
    reason: str,
) -> NoReturn:
    """Refuse a Fork whose recorded failure is ``reason``, and end it on its host.

    No request goes on with a Fork that has a recorded failure. Its host closes the child, if it
    made one, and the owner forks again. Until the host has confirmed the end, the source chat
    waits and `end_given_up_forks` asks again. The reaper fails a Fork whose host never does.

    Raises:
        Refused: always.
    """
    await _end_on_host(
        job_store, sandbox_manager, operation, coordinator_token, _recorded_failure(reason)
    )
    raise _recorded_failure(_GIVEN_UP)


async def end_given_up_forks(job_store: Storage) -> None:
    """Ask the hosts to end the Forks that were given up without their word on it."""
    operations = await job_store.session_fork.given_up_session_forks()
    await asyncio.gather(*(_end_given_up_fork(job_store, operation) for operation in operations))


async def _end_given_up_fork(job_store: Storage, operation: dict[str, Any]) -> None:
    with bind(job_id=operation.get("source_job_id"), thread_id=operation.get("source_thread_id")):
        operation_id = str(operation["id"])
        try:
            sandbox_manager = await sandbox_manager_for_job(
                job_store.host_pool, str(operation["source_job_id"])
            )
            if sandbox_manager is None:
                return
            await _give_up(
                job_store,
                sandbox_manager,
                operation,
                secrets.token_urlsafe(32),
                str(operation["last_error"]),
            )
        except Refused:
            logger.info(
                "agent_given_up_fork_asked",
                extra={"event": "agent_given_up_fork_asked", "operation_id": operation_id},
            )
        except Exception:
            logger.warning(
                "agent_given_up_fork_failed",
                extra={"event": "agent_given_up_fork_failed", "operation_id": operation_id},
                exc_info=True,
            )


#: The agents whose own histories the host always counts before it forks one.
_COUNTED_RUNTIMES = runtimes_with(lambda entry: entry.fork_counts_history)


def _numbers_to_count(operation: dict[str, Any]) -> NumberedTurns | None:
    """What the host compares the source's history with, or ``None`` to take it as it is.

    A run that was cut short has a number, though its prompt may not have reached the history.
    """
    interrupted = (operation.get("interrupted_to", 0), operation.get("interrupted_after", 0))
    if operation.get("interrupted_run") or operation["runtime_id"] in _COUNTED_RUNTIMES:
        return NumberedTurns(int(operation["latest_native_turn_no"]), *interrupted)
    return None


def _prompt_to_find(operation: dict[str, Any]) -> SharedForkPrompt | None:
    """The prompt that Claude's history is searched for; no other agent is asked to.

    Claude's can hold a message twice that was sent into a run, or have no user record of a slash
    command, so a count does not find a turn there. None as well if the text cannot be compared.
    """
    if operation["runtime_id"] != "claude-code":
        return None
    prompt = fork_prompt(
        str(operation["source_job"]["task_prompt"]),
        int(operation["prompt_nth"]),
        int(operation["prompt_of"]),
        int(operation["prompt_interrupted_to"]),
        int(operation["prompt_interrupted_after"]),
    )
    return prompt and SharedForkPrompt.model_construct(**prompt._asdict())


def _fork_request(
    operation: dict[str, Any],
    members: list[dict[str, Any]],
    *,
    source_launch: dict[str, Any],
    target_launch: dict[str, Any],
) -> SharedForkRequest:
    """What the host is asked to fork: the operation, and each member's launch."""
    numbered = _numbers_to_count(operation)
    return SharedForkRequest.model_construct(
        **identity_from_row(_recorded_group(operation), members=members),
        operation_id=str(operation["id"]),
        source_native_session_id=str(operation["source_native_session_id"]),
        source_native_turn_no=int(operation["source_native_turn_no"]),
        latest_native_turn_no=numbered and numbered.latest,
        interrupted_to=numbered.interrupted_to if numbered else 0,
        interrupted_after=numbered.interrupted_after if numbered else 0,
        prompt=_prompt_to_find(operation),
        target_thread_id=str(operation["target_thread_id"]),
        target_slot_id=int(operation["target_resident_slot_id"]),
        source_launch=source_launch,
        target_launch=target_launch,
        copy_to=_copy_to(operation),
    )


async def materialize_session_fork(
    operation: dict[str, Any],
    *,
    job_id: str,
    job_store: Storage,
) -> dict[str, Any]:
    """Drive a PREPARING fork operation to MATERIALIZED and return it so, or refuse it.

    Raises:
        Refused: an incomplete manifest, a fork already being materialized, a
            changed fence, or a connection that cannot serve it.
        Unavailable: an unreachable host, unreadable connection keys or
            environment, or a receipt that does not match.
        EnvironmentAccessRevoked: the owner left the team whose environment it uses.
        ForkHostFailed: the retaining host's own failure to register the group, to
            prepare the environment or to fork.
    """
    operation_id = str(operation["id"])

    async def release_failed_fork_residencies(rows: dict[str, Any]) -> None:
        for role in ("source", "target"):
            residency = rows[role]
            await job_store.residency.release_residency(
                thread_id=str(residency["thread_id"]),
                generation=int(residency["generation"]),
                host=str(operation["host"]),
            )

    sandbox_manager = await sandbox_manager_for_job(job_store.host_pool, job_id)
    if sandbox_manager is None:
        raise Unavailable(
            "sandbox_host_unavailable",
            "The host retaining this chat is not reachable for native Fork.",
        )
    coordinator_token = secrets.token_urlsafe(32)
    if operation.get("last_error"):
        # An earlier request gave the Fork up, and its host has not confirmed the end.
        await _give_up(
            job_store,
            sandbox_manager,
            operation,
            coordinator_token,
            str(operation["last_error"]),
        )
    # Validate every immutable host input before rotating either residency.
    source_job = await _fork_source_job(job_store, operation)
    source_thread_id = str(operation["source_thread_id"])
    members = member_manifest(operation.get("group_members") or [])
    source_member = next(
        (member for member in members if member["thread_id"] == source_thread_id),
        None,
    )
    if source_member is None or operation.get("resident_slot_id") is None:
        raise Refused(
            "conflict", "native_context_unavailable", "The shared sandbox manifest is incomplete."
        )
    launch_common: dict[str, Any] = {
        "runtime_id": str(operation["runtime_id"]),
        "runtime_version": operation.get("runtime_version"),
        "model": str(source_job.get("model") or ""),
        "reasoning_effort": source_job.get("reasoning_effort"),
        "plugins": source_job.get("plugins") or [],
        # A later turn with MCP servers restarts the member with its credential.
        "mcp_server_ids": [],
        "mcp_base_url": "",
        "mcp_credential": "",
    }
    environment = await _required_environment(job_store, source_job)
    if environment is not None:
        launch_common["environment"] = environment_payload(environment)
    operation = await _ready_host(
        job_store, sandbox_manager, operation, environment, coordinator_token
    )
    await _coordinate(
        job_store,
        operation_id,
        coordinator_token,
        host_timeout_s=fork_timeout_s(
            plugins=bool(source_job.get("plugins")),
            own_files=operation["own_sandbox_id"] is not None,
        ),
    )
    residencies = await job_store.session_fork.establish_session_fork_residencies(
        operation_id=operation_id,
        coordinator_token=coordinator_token,
        ttl_seconds=residency_ttl_s(),
    )
    if residencies is None:
        await job_store.session_fork.release_session_fork_materialization(
            operation_id=operation_id,
            coordinator_token=coordinator_token,
        )
        raise _fence_changed()
    try:
        source_fields, target_fields = await _fork_credentials(job_store, source_job, residencies)
    except (ModelConnectionUnusable, CredentialCipherError) as exc:
        refusal = _credential_refused(exc)
        await _end_on_host(job_store, sandbox_manager, operation, coordinator_token, refusal)
        await release_failed_fork_residencies(residencies)
        await job_store.session_fork.release_session_fork_materialization(
            operation_id=operation_id,
            coordinator_token=coordinator_token,
        )
        raise refusal from None

    source_member["residency_generation"] = int(residencies["source"]["generation"])
    source_member["resident_state"] = "restarting"
    try:
        receipt = await fork_session(
            sandbox_manager,
            source_thread_id,
            _fork_request(
                operation,
                members,
                source_launch={
                    **launch_common,
                    "native_session_id": str(operation["source_native_session_id"]),
                    **source_fields,
                    "slot_id": int(operation["resident_slot_id"]),
                    "residency_generation": int(residencies["source"]["generation"]),
                },
                target_launch={
                    **launch_common,
                    "native_session_id": None,
                    **target_fields,
                    "slot_id": int(operation["target_resident_slot_id"]),
                    "residency_generation": int(residencies["target"]["generation"]),
                },
            ),
            plugins=bool(launch_common["plugins"]),
        )
    except SandboxManagerError as exc:
        if not exc.answered:
            if not await job_store.session_fork.note_session_fork_failure(
                operation_id=operation_id, coordinator_token=coordinator_token, error=_UNANSWERED
            ):
                raise _HeldByAnotherRequest from exc
            await _give_up(job_store, sandbox_manager, operation, coordinator_token, _UNANSWERED)
        failure = ForkHostFailed(exc)
        await _end_on_host(job_store, sandbox_manager, operation, coordinator_token, failure)
        # PREPARING is kept: an earlier request may still fork, and a retry with the same key
        # finds the child it made.
        raise failure from exc
    # The host may have made the child also without a readable receipt. A retry with the same key
    # finds it.
    materialized = receipt and await job_store.session_fork.record_session_fork_materialized(
        operation_id=operation_id,
        coordinator_token=coordinator_token,
        receipt=receipt,
    )
    if materialized is None:
        raise Unavailable(
            "invalid_native_fork_receipt",
            "The sandbox host returned a mismatched native Fork receipt.",
        )
    return materialized


#: The store's refusals of ``prepare_session_fork``, in the owner's words: its
#: code, then the wire's ``error.type`` and message. Every one is a conflict.
_PREPARE_REFUSALS: dict[ForkRefusalCode, tuple[str, str]] = {
    "session_archived": (
        "session_archived",
        "This conversation is archived. Restore it before creating a side chat.",
    ),
    "idempotency_conflict": (
        "idempotency_conflict",
        "This Idempotency-Key was already used for a different fork source.",
    ),
    "anchor_not_settled": (
        "historical_snapshot_unavailable",
        "Native Fork requires a successfully completed assistant turn.",
    ),
    "no_sandbox_group": (
        "native_fork_unavailable",
        "This chat has no sandbox to fork.",
    ),
    "native_fork_unavailable": (
        "native_fork_unavailable",
        "This retained sandbox version cannot fork from a historical turn.",
    ),
    "sandbox_not_ready": (
        "native_context_unavailable",
        "This chat's retained native context is not safe to fork.",
    ),
    "host_removed": (
        "native_context_unavailable",
        "This chat's sandbox is on a server that has been removed.",
    ),
    "source_busy": (
        "sandbox_busy",
        "This chat is currently running a turn; retry after it settles.",
    ),
    "workspace_busy": (
        "workspace_busy",
        "Another chat is working in this sandbox, so its files cannot be copied now. "
        "Try again when it has finished.",
    ),
    "workspace_copy_unavailable": (
        "workspace_copy_unavailable",
        "This chat's server cannot take a copy of its files now. Try again later, or start a "
        "new chat in the same workspace.",
    ),
    "fork_in_progress": ("fork_in_progress", _STILL_MADE),
    "fork_given_up": ("fork_in_progress", _GIVEN_UP),
    "resident_capacity_exhausted": (
        "resident_capacity_exhausted",
        "This task's workspace already has as many chats as it can hold, side chats included. "
        "Delete one under Side chats in the workspace panel, or another chat that shares the "
        "workspace, or start a new task.",
    ),
    "native_context_unavailable": (
        "native_context_unavailable",
        "This chat has no settled native session to fork.",
    ),
    "runtime_mismatch": (
        "native_fork_unavailable",
        "The retained runtime no longer matches this chat.",
    ),
    "resource_admission_blocked": (
        "native_fork_unavailable",
        "The retained native session cannot be forked now.",
    ),
}


def refuse_ineligible_anchor(job: JobRow) -> None:
    """Refuse a Fork anchor that is not a settled success in a shared-native sandbox."""
    if not runtime_forks(str(job.get("runtime") or "")):
        raise Refused("conflict", "fork_unsupported", "This chat's agent cannot be forked.")
    if is_subscription_source(job.get("model_connection_id")):
        # The child is a new chat, which needs its own sign-in before its CLI can start.
        raise Refused(
            "conflict",
            "fork_unsupported",
            "A turn on your own subscription cannot be forked yet.",
        )
    if job["state"] not in TERMINAL_STATES:
        raise Refused(
            "conflict",
            "not_settled",
            "This turn is still active; wait for it to settle before forking it.",
        )
    if job["state"] != SUCCEEDED:
        raise Refused(
            "conflict",
            "anchor_not_settled",
            "Only a successfully settled turn can be used as a Fork anchor.",
        )
    if job.get("thread_sandbox") is None:
        raise Refused(
            "conflict",
            "native_context_unavailable",
            "This historical chat has no shared native-session sandbox.",
        )


async def _prepared_operation(
    job_store: Storage,
    *,
    job_id: str,
    user_id: str,
    idempotency_key: str | None,
    side_chat: bool,
    rewind: bool,
    own_workspace: bool,
) -> dict[str, Any]:
    """The store's operation for this Fork, or its refusal in the owner's words."""
    prepare = partial(
        job_store.session_fork.prepare_session_fork,
        source_job_id=job_id,
        user_id=user_id,
        idempotency_key=idempotency_key or f"generated:{secrets.token_urlsafe(24)}",
        side_chat=side_chat,
        rewind=rewind,
        own_workspace=own_workspace,
    )
    try:
        try:
            operation = await prepare()
        except ForkRefused as refused:
            if refused.code != "resident_capacity_exhausted" or not await free_deleted_places(
                job_store, job_id=job_id
            ):
                raise
            operation = await prepare()
    except ForkRefused as refused:
        error_type, message = _PREPARE_REFUSALS[refused.code]
        raise Refused("conflict", error_type, message) from refused
    if operation is None:
        raise Refused("not_found", "not_found", f"No such agent job: {job_id}")
    if operation["state"] == "failed":
        raise _recorded_failure(
            str(operation.get("last_error") or "Native Fork could not complete.")
        )
    return operation


def _recorded_failure(message: str) -> Refused:
    """The answer for a Fork that failed for good; the web app then starts a new one."""
    return Refused("conflict", "native_fork_failed", message)


async def _materialize_or_fail(
    job_store: Storage, operation: dict[str, Any], *, job_id: str
) -> dict[str, Any]:
    """Materialize the operation; one refused before the host could fork is failed at once.

    A Fork in progress holds back its source chat's next turn and its deletion, so it must not
    stay in progress when nothing works on it and its host has nothing to recover.
    """
    try:
        return await materialize_session_fork(operation, job_id=job_id, job_store=job_store)
    except _HeldByAnotherRequest:
        raise
    except (Refused, Unavailable, ForkHostFailed, EnvironmentAccessRevoked) as failure:
        reason = storable_text(str(failure))
        if await job_store.session_fork.fail_unstarted_session_fork(
            operation_id=str(operation["id"]), error=reason
        ):
            raise _recorded_failure(reason) from failure
        raise


@dataclass(frozen=True)
class ForkedTurn:
    """The new chat's last turn, and which files it has."""

    job: JobRow
    #: A copy of the files as the forked turn left them (``then``), or as they were at the Fork
    #: (``now``). None if the chat shares its source's files.
    files: Literal["then", "now"] | None


async def fork_settled_turn(
    job_store: Storage,
    job: JobRow,
    *,
    job_id: str,
    user_id: str,
    idempotency_key: str | None,
    side_chat: bool,
    rewind: bool = False,
    own_workspace: bool = False,
    started: Callable[[], None] | None = None,
) -> ForkedTurn:
    """Fork the owner's settled turn ``job`` (``job_id``) into a new chat.

    With ``own_workspace`` the chat gets a sandbox of its own, with a copy of the files as they
    were after the turn; otherwise it shares its source's. A retry with the same idempotency key
    returns the same child. ``rewind`` titles the child as an Edit & rewind rather than a Fork.
    ``started`` is called once the store has accepted the Fork and the host is to make it, which
    can take minutes.

    Raises:
        Refused: an ineligible anchor, a store refusal, a failed operation,
            a failure before the host could fork, or a fence that changed
            before finalization.
        Unavailable: as `materialize_session_fork`.
        ForkHostFailed: the retaining host's own failure of the fork request.
    """
    refuse_ineligible_anchor(job)
    operation = await _prepared_operation(
        job_store,
        job_id=job_id,
        user_id=user_id,
        idempotency_key=idempotency_key,
        side_chat=side_chat,
        rewind=rewind,
        own_workspace=own_workspace,
    )
    operation_id = str(operation["id"])
    if operation["state"] == "preparing":
        # Later states need no host: a retry must finalize the same child even when the
        # retaining host has since become unreachable.
        if started is not None:
            started()
        operation = await _materialize_or_fail(job_store, operation, job_id=job_id)

    forked = await job_store.session_fork.finalize_session_fork(operation_id=operation_id)
    if forked is None:
        raise Refused(
            "conflict",
            "native_fork_fence_changed",
            "The source chat changed before native Fork finalization.",
        )
    files = _copied_files(operation)
    logger.info(
        "agent_job_forked",
        extra={
            "event": "agent_job_forked",
            "job_id": forked["id"],
            "thread_id": forked.get("thread_id"),
            "source_job_id": job_id,
            "sandbox_clone": files is not None,
            "side_chat": operation.get("target_side_chat_of") is not None,
            "workspace_shared": files is None,
            "fork_files": files,
            "fork_operation_id": operation_id,
        },
    )
    return ForkedTurn(forked, files)


def _copied_files(operation: dict[str, Any]) -> Literal["then", "now"] | None:
    """Which files a materialized Fork's chat has a copy of, by the host's receipt."""
    copy = operation["host_receipt"].get("copy")
    if copy is None:
        return None
    return "then" if copy["files"] == "point" else "now"

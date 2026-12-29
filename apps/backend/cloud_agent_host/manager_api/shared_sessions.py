"""The shared chat sessions' lifecycle: leases, residents, questions, Fork and listing."""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import asdict
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import HTTPException, Query, Request

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.manager_api.calls import _Underway
from cloud_agent_host.manager_api.context import (
    fork_error_detail,
    shared_manifest,
    shared_spec,
    supervised,
    supervisor_error,
    terminal_error_detail,
    with_stages,
    workspace_error_detail,
)
from cloud_agent_host.manager_api.models import (  # noqa: TC001 — FastAPI resolves the request models.
    SharedForkEndRequest,
    SharedForkRequest,
    SharedInputRequest,
    SharedNewSignInRequest,
    SharedQuestionAnswerRequest,
    SharedStopTurnRequest,
)
from cloud_agent_host.manager_api.routing import route, serves
from cloud_agent_host.manager_api.turn_suspensions import TurnSuspension, TurnSuspensions
from cloud_agent_host.refused_call import Refused
from cloud_agent_host.resident_launch_config import resident_launch
from cloud_agent_host.session_lifecycle import (
    CONFLICT_WAIT_S,
    SessionBusy,
    SessionLeaseLost,
    conflict_refusal,
)
from cloud_agent_host.supervisor.workspace_copy import CopyRequest
from cloud_agent_shared.contract.call import Done
from cloud_agent_shared.contract.manager_host import (
    READ_INVENTORY,
    AsideContainer,
    Inventory,
    InventoryRequest,
    ListedMember,
    ListedSandbox,
    UnreadableContainer,
)
from cloud_agent_shared.contract.manager_members import (
    ABANDON,
    FORGET_INSTALLATION,
    INTERRUPT,
    KEPT_LOGIN,
    NATIVE_MEMORIES,
    POINT_BEFORE_RUN,
    REQUIRE_UNMADE,
    RESIDENCY_LOST,
    RESUME_FOR_TURN,
    SANDBOX_MADE,
    SETTLE,
    SIGN_IN_WAIT,
    STOP_IDLE,
    SUSPEND_FOR_TURN,
    ChangedLogin,
    MemberState,
    NativeNote,
    NativeNotes,
    PointBeforeRun,
    SharedAbandonRequest,
    SharedIdleStopRequest,
    SharedKeptLoginRequest,
    SharedLeaseRequest,
    SharedNativeMemoriesRequest,
    SharedResidencyLostRequest,
    SharedRestorePointRequest,
    SharedSettleRequest,
    SharedSuspensionRequest,
    SharedUnusedRequest,
    SignInWait,
)
from cloud_agent_shared.contract.manager_start import (
    ACQUIRE,
    OPEN_RESIDENT,
    MemberLease,
    OpenResident,
    SharedResidentLaunchRequest,
    SharedSandboxAcquireRequest,
    SharedSandboxIdentityRequest,
)
from cloud_agent_shared.fork_prompt import ForkPrompt
from cloud_agent_shared.host_loops import SANDBOX_MANAGER_LOOPS
from cloud_agent_shared.interrupted_runs import NumberedTurns
from cloud_agent_shared.kept_logins import encode_login
from cloud_agent_shared.log_context import carry
from cloud_agent_shared.sandbox_manager_wire import member_manifest
from cloud_agent_shared.secret_redaction import merged_secrets
from cloud_agent_shared.trajectory.stages import StageLog

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from cloud_agent_host.manager_api.context import ManagerContext
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionLease
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
    from cloud_agent_host.supervisor.turn_leases import TurnLeases

logger = get_logger("cloud_agent_host.sandbox_manager")


def _listed(row: dict[str, Any]) -> ListedSandbox:
    members = [ListedMember.model_construct(**member) for member in row["members"]]
    return ListedSandbox.model_construct(**{**row, "members": members})


class SharedSessionRoutes:
    """One member's lease and resident process, and the group's observation."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context
        self._acquiring = _Underway()
        self._suspensions = TurnSuspensions(context.terminals)

    @serves(ACQUIRE)
    async def acquire_shared_chat_sandbox(
        self, thread_id: str, body: SharedSandboxAcquireRequest, request: Request
    ) -> MemberLease:
        """Lease one member while preserving sibling concurrency.

        The answer also says which ``startup_stages`` this had, and so does a refusal.
        """
        stages = StageLog()
        with with_stages(stages):
            lease = await self._acquire(thread_id, body, stages)
        if await request.is_disconnected():
            # The runner stopped waiting, and never asks again for the same attempt. Kept, the
            # lease would hold the chat busy and its container running.
            logger.warning("shared_acquire_unanswered thread_id=%s owner=%s", thread_id, body.owner)
            await self._context.endpoint_calls.run_on(
                None, self._context.supervisor.release_unanswered, thread_id, lease.token
            )
        return MemberLease.model_construct(**asdict(lease), startup_stages=stages.told())

    async def _acquire(
        self, thread_id: str, body: SharedSandboxAcquireRequest, stages: StageLog
    ) -> SharedSessionLease:
        # A caller's budget runs while its call is queued, so its wait is counted from here.
        arrived = time.monotonic()
        owner = self._context.require_shared_supervisor()
        # Loading an image waits for the archive service's one capture slot.
        loads_image = body.restore is not None or body.environment_snapshot is not None
        try:
            return await self._context.endpoint_calls.run_on(
                self._context.archive_pool if loads_image else self._context.container_pool,
                self._acquiring.tracked(thread_id, owner.acquire),
                shared_spec(body),
                thread_id=thread_id,
                owner=body.owner,
                activation_generation=body.activation_generation,
                has_settled_context=body.has_settled_context,
                manifest=shared_manifest(body.members),
                expected_container_id=body.expected_container_id,
                profiling=body.profiling,
                start_seq=body.start_seq,
                restore=None if body.restore is None else body.restore.require_supported(),
                environment_snapshot=body.environment_snapshot,
                wait_until=(
                    None
                    if body.conflict_wait_s is None
                    else arrived + min(body.conflict_wait_s, CONFLICT_WAIT_S)
                ),
                stages=stages,
            )
        except (SandboxError, ValueError) as exc:
            if isinstance(exc, (SessionBusy, SessionLeaseLost)):
                # The runner logs only the kind of conflict.
                logger.warning(
                    "shared_acquire_conflict thread_id=%s owner=%s conflict=%s "
                    "container_action=%s conflict_wait_s=%s detail=%s",
                    thread_id,
                    body.owner,
                    conflict_refusal(exc).code,
                    exc.container_action or "unknown",
                    "default" if body.conflict_wait_s is None else f"{body.conflict_wait_s:.2f}",
                    str(exc)[:300],
                )
            raise supervisor_error(exc) from exc

    @route("POST", "/shared-sandboxes/{thread_id}/register")
    async def register_shared_chat_sandbox(
        self, thread_id: str, body: SharedSandboxIdentityRequest
    ) -> dict[str, Any]:
        """Restore DB-owned member aliases without waking the container."""
        # Each of an owner's workspace requests sends one first, and it waits while the group
        # starts or stops. A further one waits for it, but no longer than it would alone.
        wait_until = time.monotonic() + CONFLICT_WAIT_S
        owner = self._context.require_shared_supervisor()
        if thread_id != body.origin_thread_id:
            raise HTTPException(status_code=422, detail="shared registration must name the origin")
        # The control plane passes a failure on to the owner.
        with supervised(SandboxError, ValueError, safe_detail=workspace_error_detail):
            descriptors = await self._context.ordered_step(
                f"register {body.sandbox_id}",
                owner.register_manifest,
                shared_spec(body),
                shared_manifest(body.members),
                expected_container_id=body.expected_container_id,
                wait_until=wait_until,
            )
        return {
            "ok": True,
            "sandbox_id": body.sandbox_id,
            "member_count": len(descriptors),
        }

    @serves(FORGET_INSTALLATION)
    async def forget_shared_installation(self, thread_id: str, body: SharedLeaseRequest) -> Done:
        """Let the install script run again in the workspace that a leased member empties next."""
        await self._context.supervisor_call(
            lambda owner: owner.forget_installation(
                thread_id, self._context.environment_preparation, activation_owner=body.token
            ),
            SandboxError,
            executor=self._context.container_pool,
        )
        return Done.model_construct(ok=True)

    @serves(OPEN_RESIDENT)
    async def ensure_shared_resident(
        self, thread_id: str, body: SharedResidentLaunchRequest
    ) -> OpenResident:
        """Open or reuse one member's resident process.

        A probe's answer also carries ``launch_secrets``, what its turn masks for that process.
        Every answer says which ``startup_stages`` this had, also that to a call that failed,
        except for a runtime's own refusal and an unexpected error.
        """
        stages = StageLog()

        def ensure(owner: SharedChatSessionSupervisor) -> OpenResident:
            descriptor = owner.ensure_resident(
                thread_id,
                body.token,
                resident_launch(thread_id, body.launch),
                profiling=body.profiling,
                borrow_only=body.borrow_only,
                stages=stages,
            )
            answer = OpenResident.model_construct(
                **asdict(descriptor), startup_stages=stages.told()
            )
            if body.borrow_only:
                answer.launch_secrets = owner.borrowed_secrets(thread_id, body.token)
            return answer

        with with_stages(stages):
            return await self._context.supervisor_call(
                ensure,
                DriverError,
                SandboxError,
                ValueError,
                executor=self._context.container_pool,
            )

    @serves(POINT_BEFORE_RUN)
    async def shared_restore_point(
        self, thread_id: str, body: SharedRestorePointRequest
    ) -> PointBeforeRun:
        """The ``point`` that puts the files back to before the leased member's next prompt.

        Without one, ``reason`` says why there is none; the run goes ahead either way.
        """
        said = await self._context.supervisor_call(
            lambda owner: owner.history.point_for_run(
                thread_id,
                body.token,
                changed=body.changed,
                most_points=body.most_points,
                asked_until=body.asked_until,
                unanswered=body.unanswered,
            ),
            SandboxError,
            executor=self._context.preparation_pool,
        )
        return PointBeforeRun.model_construct(**said)

    @serves(INTERRUPT)
    async def interrupt_shared_turn(self, thread_id: str, body: SharedLeaseRequest) -> Done:
        """Interrupt one exact member turn."""
        await self._context.supervisor_call(
            lambda owner: owner.interrupt(thread_id, body.token), SandboxError
        )
        return Done.model_construct(ok=True)

    @route("POST", "/shared-sandboxes/{thread_id}/stop-turn")
    async def stop_shared_turn(self, thread_id: str, body: SharedStopTurnRequest) -> dict[str, Any]:
        """Interrupt the turn of the attempt the owner's Stop names, at once.

        The runner hears of a Stop only with its next upload or heartbeat. ``interrupted`` is
        False when that attempt runs no turn here.
        """
        interrupted = await self._context.supervisor_call(
            lambda supervisor: supervisor.stop_turn(thread_id, owner=body.owner),
            DriverError,
            SandboxError,
        )
        return {"interrupted": interrupted}

    @serves(SIGN_IN_WAIT)
    async def shared_sign_in_wait(self, thread_id: str, body: SharedLeaseRequest) -> SignInWait:
        """Tell a turn that waits for its owner's sign-in whether one ended, or a Stop came."""
        said = await self._context.supervisor_call(
            lambda supervisor: supervisor.sign_in_wait(thread_id, body.token), SandboxError
        )
        return SignInWait.model_construct(**said)

    @route("POST", "/shared-sandboxes/{thread_id}/input")
    async def inject_shared_input(self, thread_id: str, body: SharedInputRequest) -> dict[str, Any]:
        """Give the member's turn a message for the model's next step, or say why not.

        A refusal is an answer: the message stays waiting and goes when the turn ends.
        """
        outcome = await self._context.supervisor_call(
            lambda supervisor: supervisor.inject_input(
                thread_id, owner=body.owner, message_id=body.message_id, text=body.text
            ),
            SandboxError,
        )
        return {"accepted": outcome.accepted, "reason": outcome.reason}

    @route("GET", "/shared-sandboxes/{thread_id}/questions")
    async def pending_shared_questions(
        self,
        thread_id: str,
        owner: str = Query(..., min_length=1, max_length=128),
    ) -> dict[str, Any]:
        """List native questions raised by the named running attempt."""
        questions = await self._context.supervisor_call(
            lambda supervisor: supervisor.pending_questions(thread_id, owner=owner),
            SandboxError,
            DriverError,
        )
        return {"questions": questions}

    @route("POST", "/shared-sandboxes/{thread_id}/questions")
    async def answer_shared_question(
        self, thread_id: str, body: SharedQuestionAnswerRequest
    ) -> dict[str, Any]:
        """Deliver a response only to the native request that raised it."""
        outcome = await self._context.supervisor_call(
            lambda supervisor: supervisor.answer_question(
                thread_id,
                owner=body.owner,
                request_id=body.request_id,
                answers=body.answers,
                reject=body.reject,
            ),
            SandboxError,
            DriverError,
        )
        return {"accepted": outcome.accepted, "reason": outcome.reason}

    @serves(RESIDENCY_LOST)
    async def shared_residency_lost(
        self, thread_id: str, body: SharedResidencyLostRequest
    ) -> MemberState:
        """Close the exact member process whose renewable grant was rejected.

        404 for a chat this manager has no member of.
        """
        self._context.retained_owner(thread_id)
        descriptor = await self._context.supervisor_call(
            lambda owner: owner.residency_lost(thread_id, generation=body.generation),
            SandboxError,
            executor=self._context.container_pool,
        )
        return MemberState.model_construct(**asdict(descriptor))

    @serves(SETTLE)
    async def settle_shared_chat_sandbox(
        self, thread_id: str, body: SharedSettleRequest
    ) -> MemberState:
        """Release a successful member activation while keeping its process."""
        async with self._resuming_terminals_after(thread_id, body.token):
            descriptor = await self._context.supervisor_call(
                lambda owner: owner.settle(
                    thread_id, body.token, job_id=body.job_id, context_status=body.context_status
                ),
                DriverError,
                SandboxError,
                ValueError,
                executor=self._context.container_pool,
            )
        return MemberState.model_construct(**asdict(descriptor))

    @serves(KEPT_LOGIN)
    async def shared_kept_login(self, thread_id: str, body: SharedKeptLoginRequest) -> ChangedLogin:
        """Copy a leased member's changed login out, or mark the copy that was kept.

        The answer carries the owner's credential, for the turn that holds the lease.
        """
        copy = await self._context.supervisor_call(
            lambda owner: owner.kept_login(thread_id, body.token, mark=body.mark, over=body.over),
            SandboxError,
            ValueError,
            executor=self._context.preparation_pool,
        )
        if copy is None:
            return ChangedLogin.model_construct(changed=False)
        return ChangedLogin.model_construct(
            changed=True,
            content=encode_login(copy.data),
            digest=copy.digest,
            base=copy.base,
            signed_in_at=copy.signed_in_at,
            marker=copy.marker,
        )

    @route("POST", "/shared-sandboxes/{thread_id}/new-sign-in")
    async def shared_new_sign_in(
        self, thread_id: str, body: SharedNewSignInRequest
    ) -> dict[str, Any]:
        """Take the sign-in the owner just made in a member's Terminal.

        The answer carries the owner's credential, for the control plane alone.
        """
        owner = self._context.require_shared_supervisor()
        with supervised(SandboxError, ValueError, safe_detail=terminal_error_detail):
            copy = await self._context.owner_request(
                thread_id,
                owner.new_sign_in,
                thread_id,
                runtime_id=body.runtime_id,
                slot_id=body.slot_id,
            )
        if copy is None:
            return {"changed": False}
        return {
            "changed": True,
            "content": encode_login(copy.data),
            "signed_in_at": copy.signed_in_at,
        }

    @serves(NATIVE_MEMORIES)
    async def shared_native_memories(
        self, thread_id: str, body: SharedNativeMemoriesRequest
    ) -> NativeNotes:
        """Read the notes a leased member's CLI keeps in the sandbox, as the member."""
        notes = await self._context.supervisor_call(
            lambda owner: owner.native_memories(thread_id, body.token),
            SandboxError,
            ValueError,
            executor=self._context.preparation_pool,
        )
        return NativeNotes.model_construct(
            notes=[NativeNote.model_construct(**note.model_dump()) for note in notes]
        )

    @serves(ABANDON)
    async def abandon_shared_chat_sandbox(
        self, thread_id: str, body: SharedAbandonRequest
    ) -> MemberState:
        """Release one failed member without stopping healthy siblings."""
        async with self._resuming_terminals_after(thread_id, body.token):
            descriptor = await self._context.supervisor_call(
                lambda owner: owner.abandon(
                    thread_id,
                    body.token,
                    lost=body.lost,
                    interrupted_job_id=body.interrupted_job_id,
                ),
                SandboxError,
                executor=self._context.container_pool,
            )
        return MemberState.model_construct(**asdict(descriptor))

    @serves(SUSPEND_FOR_TURN)
    async def suspend_terminals(self, thread_id: str, body: SharedSuspensionRequest) -> Done:
        """Freeze the group's terminals while a leased member's turn prepares the workspace."""
        await self._suspension_step(self._suspensions.suspend, thread_id, body)
        return Done.model_construct(ok=True)

    @serves(RESUME_FOR_TURN)
    async def resume_terminals(self, thread_id: str, body: SharedSuspensionRequest) -> Done:
        """End the suspension of a leased member's turn, and what older turns left behind."""
        async with self._resuming_terminals_after(thread_id, body.token):
            await self._suspension_step(self._suspensions.resume, thread_id, body)
        return Done.model_construct(ok=True)

    async def _suspension_step(
        self,
        step: Callable[[TurnSuspension, TurnLeases], None],
        thread_id: str,
        body: SharedSuspensionRequest,
    ) -> None:
        origin = await self._context.supervisor_call(
            lambda owner: owner.turn_leases.origin(thread_id, body.token), SandboxError
        )
        turn = TurnSuspension(thread_id, body.token, body.job_id, origin)
        with supervised(SandboxError):
            await self._context.ordered_step(origin, step, turn, self._turn_leases)

    @contextlib.asynccontextmanager
    async def _resuming_terminals_after(self, thread_id: str, token: str) -> AsyncIterator[None]:
        """End the turn's suspension after a request that says the turn is done, or a refusal.

        The supervisor refuses it if it has ended the lease by itself. The terminals fail no
        request: what cannot be resumed now is left to the chat's next turn and to the control
        plane's replay.
        """
        try:
            yield
        finally:
            for turn in self._suspensions.of_chat(thread_id):
                if turn.token == token:
                    await self._resume_after(turn)

    async def _resume_after(self, turn: TurnSuspension) -> None:
        try:
            await self._context.ordered_step(
                turn.origin, self._suspensions.resume_after, turn, self._turn_leases
            )
        except HTTPException as exc:
            logger.warning(
                "shared_terminals_left_suspended thread_id=%s job_id=%s detail=%s",
                turn.thread_id,
                turn.job_id,
                exc.detail,
            )

    @property
    def _turn_leases(self) -> TurnLeases:
        return self._context.require_shared_supervisor().turn_leases

    @route("GET", "/shared-sandboxes/{thread_id}")
    async def shared_chat_sandbox_status(self, thread_id: str) -> dict[str, Any]:
        """Describe one member and its group."""
        owner = self._context.require_shared_supervisor()
        with supervised(SandboxError):
            descriptor = await self._context.joined_reads.read(
                f"status {thread_id}", self._context.container_pool, owner.status, thread_id
            )
        return asdict(descriptor)

    @serves(STOP_IDLE)
    async def stop_idle_shared_chat_sandbox(
        self, thread_id: str, body: SharedIdleStopRequest
    ) -> MemberState:
        """Apply a group- and activation-fenced stop."""
        descriptor = await self._context.supervisor_call(
            lambda owner: owner.stop_in_turn(
                thread_id,
                generation=body.generation,
                activation_generation=body.activation_generation,
                reason=body.reason,
                member_activation_generations=body.member_activation_generations,
            ),
            SandboxError,
            ValueError,
            executor=self._context.stop_pool,
        )
        return MemberState.model_construct(**asdict(descriptor))

    @serves(REQUIRE_UNMADE)
    async def require_unmade_sandbox(self, thread_id: str, body: SharedUnusedRequest) -> Done:
        """Say that this host has no container of a sandbox and makes none; busy otherwise."""
        # A request whose caller gave up may still wait for its thread here.
        if thread_id in self._acquiring or not await self._context.supervisor_call(
            lambda owner: owner.admin_deletion_target_absent(
                thread_id, sandbox_id=body.sandbox_id, container_id=None
            ),
            SandboxError,
            executor=self._context.container_pool,
        ):
            raise Refused(SANDBOX_MADE, "the sandbox was made, or still may be")
        return Done.model_construct(ok=True)

    @route("POST", "/shared-sandboxes/{thread_id}/fork")
    async def fork_shared_chat_session(
        self, thread_id: str, body: SharedForkRequest
    ) -> dict[str, Any]:
        """Fork one member's native session into a new chat, in this sandbox or one of its own."""

        def hidden_detail(exc: Exception) -> str | None:
            secrets = merged_secrets(body.source_launch.secrets(), body.target_launch.secrets())
            return fork_error_detail(exc, secrets_by_name=secrets)

        # Fork itself installs the target's native identity: registering its placeholder first
        # would occupy it with None, or overwrite a child recovered after a lost receipt.
        source_members = [
            member for member in body.members if member.thread_id != body.target_thread_id
        ]
        translated = (DriverError, SandboxError, ValueError)
        await self._context.supervisor_call(
            lambda owner: owner.register_manifest(
                shared_spec(body),
                shared_manifest(source_members),
                expected_container_id=body.expected_container_id,
            ),
            *translated,
            safe_detail=hidden_detail,
            executor=self._context.preparation_pool,
        )
        result = await self._context.supervisor_call(
            lambda owner: owner.fork_native(
                thread_id,
                start_seq=body.start_seq,
                operation_id=body.operation_id,
                source_native_session_id=body.source_native_session_id,
                source_native_turn_no=body.source_native_turn_no,
                prompt=None if body.prompt is None else ForkPrompt(**body.prompt.model_dump()),
                numbered=None
                if body.latest_native_turn_no is None
                else NumberedTurns(
                    body.latest_native_turn_no, body.interrupted_to, body.interrupted_after
                ),
                target_thread_id=body.target_thread_id,
                target_slot_id=body.target_slot_id,
                source_launch=resident_launch(thread_id, body.source_launch),
                target_launch=resident_launch(body.target_thread_id, body.target_launch),
                copy=None if body.copy_to is None else CopyRequest(**body.copy_to.model_dump()),
            ),
            *translated,
            safe_detail=hidden_detail,
            executor=self._context.preparation_pool,
        )
        return asdict(result)

    @route("POST", "/shared-sandboxes/{thread_id}/fork/end")
    async def end_shared_chat_fork(
        self, thread_id: str, body: SharedForkEndRequest
    ) -> dict[str, Any]:
        """End one failed Fork of this member, unless a request of it still runs."""
        ended = await self._context.supervisor_call(
            lambda owner: owner.end_fork(
                body.operation_id,
                source_thread_id=thread_id,
                target_thread_id=body.target_thread_id,
            ),
            SandboxError,
            executor=self._context.container_pool,
        )
        return {"ended": ended}

    @serves(READ_INVENTORY)
    async def list_chat_sandboxes(self, query: Annotated[InventoryRequest, Query()]) -> Inventory:
        """Return Docker-observed state for all groups or one member's group.

        A member query inspects only its known group, without host reconciliation, and names nothing
        in ``unreadable``. The full one names there every container that could not be read: one of a
        known group is in ``sandboxes`` too, as last observed, and any other is only there.
        ``aside`` names the containers whose files a move set aside, which Docker does not have.
        """
        pool, thread_id = self._context.container_pool, query.thread_id
        if thread_id is None:
            shared_descriptors, unreadable = await self._context.supervisor_call(
                lambda owner: owner.inventory(background_recovery=True),
                SandboxError,
                executor=pool,
            )
        else:
            owner = self._context.require_shared_supervisor()
            with supervised(SandboxError):
                shared_descriptors = await self._context.joined_reads.read(
                    f"list {thread_id}", pool, owner.list_for_thread, thread_id
                )
            unreadable = ()
        rows: list[dict[str, Any]] = []
        shared_groups: dict[str, list[dict[str, Any]]] = {}
        for descriptor in shared_descriptors:
            shared_groups.setdefault(descriptor.sandbox_id, []).append(asdict(descriptor))
        for members in shared_groups.values():
            origin = dict(
                next(
                    (row for row in members if row["thread_id"] == row["origin_thread_id"]),
                    members[0],
                )
            )
            # The whole shared container's, including terminals opened by a fork.
            origin["terminal_count"] = sum(row["terminal_count"] for row in members)
            origin["members"] = member_manifest(members)
            rows.append(origin)
        resource_collector = self._context.resource_collector
        if resource_collector is not None and thread_id is None:
            # Performs no Docker stats I/O; a partial listing must not evict other targets.
            resource_collector.sync_targets(rows)
        self._context.incidents.annotate(rows, shared_groups, complete=thread_id is None)
        checkpoints = self._context.checkpoint_store
        for row in rows:
            row["resource_usage"] = (
                None
                if resource_collector is None or not row["running"]
                else resource_collector.latest(row["container_id"])
            )
            # Repeated on every beat: the control plane records it idempotently.
            receipt = None if checkpoints is None else checkpoints.latest(row["sandbox_id"])
            row["checkpoint"] = None if receipt is None else receipt.as_dict()
        aside = (
            await asyncio.get_running_loop().run_in_executor(
                pool, carry(self._context.deletion_backup.aside.rows)
            )
            if thread_id is None
            else []
        )
        return Inventory.model_construct(
            sandboxes=[_listed(row) for row in rows],
            unreadable=[UnreadableContainer.model_construct(**asdict(item)) for item in unreadable],
            aside=[AsideContainer.model_construct(**item) for item in aside],
            loops=self._context.loops.report(SANDBOX_MANAGER_LOOPS),
        )

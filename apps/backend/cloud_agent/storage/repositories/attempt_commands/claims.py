"""Claiming a queued turn for a host, and releasing a claim."""

from __future__ import annotations

import asyncio
import math
import time
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, NamedTuple
from weakref import WeakValueDictionary

import asyncpg

from cloud_agent.domain.execution import RUNNING, ClaimRow
from cloud_agent.domain.execution_profiles import (
    KATA_RUNTIME,
    ExecutionProfile,
    compatible_shared_sandbox_followup_attested,
    shared_sandbox_claim_attested,
)
from cloud_agent.domain.host_pool import CLAIMABLE_STATUSES, HOST_ONLINE
from cloud_agent.domain.runtimes import resolve_runtime_version
from cloud_agent.domain.sandbox_group import GroupState
from cloud_agent.sandbox_archive.sandbox_archive_credentials import stored_archive_policy
from cloud_agent.storage._sql.advisory import LOCK_KEY_SQL
from cloud_agent.storage._sql.compute_admission import host_compute_admission, lock_compute_topology
from cloud_agent.storage._sql.environment_runs import env_run_blocks_host
from cloud_agent.storage._sql.host_slots import slots_beside_turns
from cloud_agent.storage._sql.hosts import (
    DELETED_GROUP_STATES_SQL,
    SILENT_HOST_GROUP_SQL,
    host_claim_ceiling,
    host_slots_exhausted,
    take_silent_host_group,
)
from cloud_agent.storage._sql.jobs import (
    QUALIFIED_JOB_COLUMNS,
    runnable_queued_turn,
)
from cloud_agent.storage._sql.rows import job_row_to_dict, load_json
from cloud_agent.storage._sql.runner_policy import lock_runner_policy
from cloud_agent.storage._sql.sandbox import (
    THREAD_SANDBOX_CLAIM_SOURCE,
    THREAD_SANDBOX_SOURCE,
    restore_claim_due,
    restore_host_due,
)
from cloud_agent.storage._sql.sandbox_transitions import (
    CLAIM_COLD_GROUP_FOR_RESTORE_SQL,
    SET_RESTORE_ATTEMPT_SQL,
)
from cloud_agent.storage._sql.turn_caps import (
    effective_running_cap,
    owner_has_running_place,
    owners_at_running_cap,
)
from cloud_agent.storage._sql.turn_ledger import (
    ContextFoundLost,
    HandedBack,
    end_attempt,
    end_turns,
)
from cloud_agent.storage._sql.turn_tries import unserved_sql
from cloud_agent.storage.repositories.attempt_commands._common import AttemptCommandsBase
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicyError
from cloud_agent_shared.shared_protocol import SHARED_SANDBOX_CAPABILITY
from cloud_agent_shared.trajectory.events.reader import LOG_VERSION

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

#: How long a claim waits for its turn's conversation at one ask, in milliseconds. The claim
#: holds the turn by then, out of the lock order, so it waits only briefly.
CLAIM_CONVERSATION_WAIT_MS = 200

#: How much of the server's ``deadlock_timeout``, from the turn's selection, a claim may
#: still wait for the conversation. An owner holding it can only start waiting for the turn
#: after that selection, so the claim gives up before the owner looks for a deadlock.
CLAIM_CONVERSATION_BUDGET_SHARE = 0.8

#: How many eligible turns one claim tries, so a conversation held for long (its erasure, a
#: large Fork) does not keep its host from the rest of the queue.
CLAIM_CANDIDATES = 3

#: The advisory lock on an owner with a cap on running turns, so that two claims never both
#: count the same free place.
_OWNER_CLAIM_LOCK_KEY = "cloud-agent:running-turns:{owner}"

#: How long one claim goes on trying, in milliseconds, when it found only turns of owners
#: other claims are starting turns for. About a host's poll interval: its waiters hold no
#: connection.
CLAIM_OWNER_WAIT_MS = 5000

#: How long the one waiter that does hold a pool connection waits at one ask, in milliseconds.
CLAIM_OWNER_LOCK_WAIT_MS = 500

#: ``NO KEY``, so a foreign-key check of the conversation never waits for it.
_TAKE_CONVERSATION_SQL = "SELECT TRUE FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE"
_SET_LOCK_TIMEOUT_SQL = "SELECT set_config('lock_timeout', $1, true)"
_CLAIM_SETTINGS_SQL = (
    "SELECT current_setting('lock_timeout') AS lock_timeout, "
    "EXTRACT(EPOCH FROM current_setting('deadlock_timeout')::interval)::float8 AS deadlock_s"
)
#: Whether a claim may take a retained turn's group; ``FOR SHARE``, or ``FOR UPDATE`` for a
#: group it rehomes, is added.
_CLAIMABLE_GROUP_SQL = (
    f"SELECT (state IN ({GroupState.PROVISIONING.sql}, {GroupState.STARTING.sql}, "
    f"{GroupState.RUNNING.sql}, {GroupState.STOPPED.sql}) "
    f"OR ($2 AND state = {GroupState.COLD.sql} AND restore_checkpoint_id IS NOT NULL AND "
    f"{restore_claim_due('restore_attempts', 'last_activity_at')})) "
    "AND stop_requested_at IS NULL "
    f"AND deletion_state NOT IN {DELETED_GROUP_STATES_SQL} "
    "FROM agent_sandboxes "
    "WHERE id = $1 "
)


async def _take_conversation(conn: Any, thread_id: str, *, selected_at: float) -> bool:
    """Lock a claimed turn's conversation, waiting no longer than its budget allows.

    ``selected_at`` is the :func:`time.monotonic` time the turn was selected. With less than a
    millisecond left the conversation is only asked for: a ``lock_timeout`` of zero means no
    limit. The savepoint undoes a wait that runs out, and its shorter ``lock_timeout``.
    """
    try:
        async with conn.transaction():
            settings = await conn.fetchrow(_CLAIM_SETTINGS_SQL)
            budget_s = CLAIM_CONVERSATION_BUDGET_SHARE * settings["deadlock_s"]
            left_ms = (selected_at + budget_s - time.monotonic()) * 1000
            if left_ms < 1:
                held = await conn.fetchval(_TAKE_CONVERSATION_SQL + " SKIP LOCKED", thread_id)
            else:
                wait_ms = min(CLAIM_CONVERSATION_WAIT_MS, int(left_ms))
                await conn.execute(_SET_LOCK_TIMEOUT_SQL, f"{wait_ms}ms")
                held = await conn.fetchval(_TAKE_CONVERSATION_SQL, thread_id)
                await conn.execute(_SET_LOCK_TIMEOUT_SQL, settings["lock_timeout"])
    except asyncpg.LockNotAvailableError:
        return False
    return bool(held)


class _Pick(NamedTuple):
    """A selected turn whose conversation, and group if it has one, a claim holds."""

    job_row: Any
    thread_sandbox: Any
    #: Whether the claim makes its host the group's new owner.
    rehomes: bool
    #: Whether the group is first taken from a Host silent for a long time.
    take_silent: bool


async def _pick_turn(
    conn: Any,
    args: tuple[Any, ...],
    *,
    host: str,
    max_running_turns_per_user: int,
    running_turn_exceptions: bool,
    busy_owners: list[str],
) -> _Pick | None:
    """Select the oldest eligible turn whose conversation this claim can take.

    Each candidate is selected and its locks taken in a savepoint, and nothing is written: one
    passed over is rolled back, which lets its turn, group and owner's lock go before the next
    is selected. Owners another claim is starting a turn for are added to ``busy_owners``.
    """
    passed_over: list[str] = []
    passed_owners: list[str] = []
    selection = _SELECT_TURN_SQL
    args = (*args, passed_over)
    if max_running_turns_per_user or running_turn_exceptions:
        selection = _SELECT_TURN_UNDER_CAP_SQL
        args = (*args, passed_owners, max_running_turns_per_user)
    for _ in range(CLAIM_CANDIDATES):
        try:
            async with conn.transaction():
                return await _try_candidate(
                    conn,
                    selection,
                    args,
                    host=host,
                    max_running_turns_per_user=max_running_turns_per_user,
                )
        except _ConversationBusyError as busy:
            passed_over.append(busy.thread_id)
        except _OwnerWithoutPlaceError as without:
            passed_owners.append(without.owner)
            if without.busy and without.owner not in busy_owners:
                busy_owners.append(without.owner)
    return None


#: This process's claims waiting for an owner: one waits in Postgres, the others here,
#: without a connection.
_OWNER_QUEUES: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


@asynccontextmanager
async def _owner_queue(owner: str, *, until: float) -> AsyncIterator[bool]:
    """This claim's place among this process's claims for ``owner``; ``False`` after ``until``."""
    queue = _OWNER_QUEUES.get(owner)
    if queue is None:
        _OWNER_QUEUES[owner] = queue = asyncio.Lock()
    try:
        await asyncio.wait_for(queue.acquire(), max(0.0, until - time.monotonic()))
    except TimeoutError:
        yield False
        return
    try:
        yield True
    finally:
        queue.release()


async def _wait_for_owner(conn: Any, owner: str, *, until: float) -> bool:
    """Take ``owner``'s lock once the claim ahead lets it go, or ``False`` after a while.

    The first statements of a transaction that holds no other lock, so nothing waits for this
    claim meanwhile.
    """
    left_ms = math.ceil((until - time.monotonic()) * 1000)
    # At least 1: a ``lock_timeout`` of 0 would wait without end.
    wait_ms = max(1, min(CLAIM_OWNER_LOCK_WAIT_MS, left_ms))
    try:
        async with conn.transaction():
            before = await conn.fetchval("SELECT current_setting('lock_timeout')")
            await conn.execute(_SET_LOCK_TIMEOUT_SQL, f"{wait_ms}ms")
            await conn.execute(
                f"SELECT pg_advisory_xact_lock({LOCK_KEY_SQL})",
                _OWNER_CLAIM_LOCK_KEY.format(owner=owner),
            )
            await conn.execute(_SET_LOCK_TIMEOUT_SQL, before)
    except asyncpg.LockNotAvailableError:
        return False
    return True


class _ConversationBusyError(Exception):
    """A candidate whose conversation stayed busy, to pass over: a signal, not a failure."""

    def __init__(self, thread_id: str) -> None:
        super().__init__(thread_id)
        self.thread_id = thread_id


class _OwnerWithoutPlaceError(Exception):
    """A candidate whose owner may not start another turn now: a signal, not a failure."""

    def __init__(self, owner: str, *, busy: bool) -> None:
        super().__init__(owner)
        self.owner = owner
        #: Another claim is starting a turn of this owner; otherwise the owner is at the cap.
        self.busy = busy


async def _take_owner_place(conn: Any, owner: str, *, default_cap: int) -> None:
    """Hold one of ``owner``'s places for this claim until it commits.

    Raises :class:`_OwnerWithoutPlaceError` when the owner has none, or another claim is
    taking one. Two hosts' claims can both see the last free place; the lock lets one count at
    a time, in a statement after it, so READ COMMITTED sees the turn its last holder started.
    It is only tried: the claim takes it out of the lock order.
    """
    if not await conn.fetchval(
        f"SELECT pg_try_advisory_xact_lock({LOCK_KEY_SQL})",
        _OWNER_CLAIM_LOCK_KEY.format(owner=owner),
    ):
        raise _OwnerWithoutPlaceError(owner, busy=True)
    if not await owner_has_running_place(conn, owner, default=default_cap):
        raise _OwnerWithoutPlaceError(owner, busy=False)


async def _try_candidate(
    conn: Any,
    selection: str,
    args: tuple[Any, ...],
    *,
    host: str,
    max_running_turns_per_user: int,
) -> _Pick | None:
    """Select one turn and take its conversation, its group and its owner's place.

    Raises for a turn to pass over; ``None`` when no turn is eligible or the turn's group
    cannot be claimed.
    """
    job_row = await conn.fetchrow(selection, *args)
    if job_row is None:
        return None
    selected_at = time.monotonic()
    thread_sandbox = load_json(job_row["thread_sandbox"])
    held = await _take_conversation(conn, job_row["thread_id"], selected_at=selected_at)
    retained = thread_sandbox is not None
    restore = retained and thread_sandbox.get("state") == "cold"
    # Only the silent-Host branch admits a stopped group on another host.
    take_silent = (
        retained and thread_sandbox.get("state") == "stopped" and thread_sandbox.get("host") != host
    )
    if retained:
        # Serialized with an administrative stop: a claim committed first is visible to its
        # busy check, a stop committed first leaves this job queued. Of two siblings
        # rehoming one group only the first moves it.
        claimable = await conn.fetchval(
            _CLAIMABLE_GROUP_SQL + ("FOR UPDATE" if restore or take_silent else "FOR SHARE"),
            thread_sandbox["sandbox_id"],
            restore,
        )
        if not claimable:
            return None
        # Asked for once more under the group's lock, within what is left of the budget: a
        # cold group's deletion (``_discard_cold_group``) holds the conversations while it
        # waits for the group, and gives way to a claim that holds one of their turns.
        held = held or await _take_conversation(conn, job_row["thread_id"], selected_at=selected_at)
    if not held:
        raise _ConversationBusyError(job_row["thread_id"])
    # NULL for an owner without a limit, whose claims must not wait for each other.
    if job_row.get("owner_running_cap") is not None:
        await _take_owner_place(conn, job_row["user_id"], default_cap=max_running_turns_per_user)
    return _Pick(job_row, thread_sandbox, restore or take_silent, take_silent)


class _ClaimAttestation(NamedTuple):
    """What the claiming replica says about itself, with malformed values set aside."""

    sandbox_runtime: Any
    sandbox_image_digest: Any
    runtime_versions: dict[str, Any]
    runtime_versions_available: dict[str, Any]
    archive_revision: Any
    host_kernel: Any
    guest_kernel: Any
    #: Whether this replica may create a group.
    creates_groups: bool
    #: Whether it may continue a group it already owns.
    serves_followups: bool
    #: Whether its host has no room for another container.
    storage_low: bool
    #: The release this control plane runs, or None where it was not deployed as one.
    deployment_sha: str | None


def _parse_attestation(
    attestation: dict[str, Any], *, expected_deployment_sha: str | None
) -> _ClaimAttestation:
    """Read one claim's attestation; reads nothing else."""
    sandbox_runtime = attestation.get("sandbox_runtime")
    sandbox_image_digest = attestation.get("sandbox_image_digest")
    runtime_versions = attestation.get("runtime_versions")
    if not isinstance(runtime_versions, dict):
        runtime_versions = {}
    # From this replica, not the host's row, which during a rollout may describe another.
    runtime_versions_available = attestation.get("runtime_versions_available")
    if not isinstance(runtime_versions_available, dict):
        runtime_versions_available = {}
    archive_revision = attestation.get("sandbox_archive_settings_applied_revision")
    host_kernel = attestation.get("host_kernel")
    guest_kernel = attestation.get("guest_kernel")
    return _ClaimAttestation(
        sandbox_runtime=sandbox_runtime,
        sandbox_image_digest=sandbox_image_digest,
        runtime_versions=runtime_versions,
        runtime_versions_available=runtime_versions_available,
        archive_revision=archive_revision,
        host_kernel=host_kernel,
        guest_kernel=guest_kernel,
        creates_groups=shared_sandbox_claim_attested(
            attestation,
            expected_deployment_sha=expected_deployment_sha,
        ),
        serves_followups=compatible_shared_sandbox_followup_attested(attestation),
        storage_low=attestation.get("storage_low") is True,
        deployment_sha=expected_deployment_sha,
    )


class _Gate(NamedTuple):
    """What the policy and the host's row let this claim take."""

    #: The host proved the Kata boundary untrusted work needs.
    secure: bool
    #: Placement and compute admission let the host take a chat with no group yet.
    takes_new_chats: bool
    #: The host may rebuild a group from its checkpoint.
    restores: bool
    archive_required: bool
    archive_revision: int
    #: The runtime versions an operator selected.
    selected_versions: dict[str, Any]


async def _restore_fits(conn: Any, host: str, host_row: Any) -> bool:
    """Whether the host may start another restore beside those it is running.

    A restore holds its turn's slot for minutes before the turn starts. After a host is lost
    many are due at once, and they are the oldest turns, so without this limit they would hold
    every slot of the hosts that are left. Half of the slots may, and always one.
    """
    ceiling = host_claim_ceiling(host_row["slots_total"], host_row["slots_desired"])
    if ceiling is None:
        return True
    restoring = await conn.fetchval(
        f"""
        SELECT COUNT(*) FROM agent_sandboxes g
        JOIN agent_attempts a ON a.id = g.restore_attempt_id
        WHERE g.host = $1 AND g.state = {GroupState.RESTORING.sql}
          AND a.status = 'running'
        """,
        host,
    )
    return bool(restoring < max(1, ceiling // 2))


async def _claim_gate(
    conn: Any, *, host: str, credential_hash: str, attestation: _ClaimAttestation
) -> _Gate | None:
    """Take the policy lock, shared, and decide what this host may claim; ``None`` for nothing."""
    await lock_runner_policy(conn)
    policy = await conn.fetchrow(
        """
        SELECT active_host, runtime_versions, sandbox_archive_settings,
               sandbox_archive_revision
        FROM agent_runner_policy WHERE id
        """
    )
    await lock_compute_topology(conn)
    resource_new, resource_claims = await host_compute_admission(conn, host)
    if not resource_claims:
        return None
    # A new chat and a restore each need a container. Refused here and not by the host after
    # the claim, so the turns of the groups it holds are found behind them.
    resource_new = resource_new and not attestation.storage_low
    active_host = None if policy is None else policy["active_host"]
    selected_versions = {} if policy is None else load_json(policy["runtime_versions"]) or {}
    pin_allows_new_sandbox = resource_new and (active_host is None or host == active_host)
    host_row = await conn.fetchrow(
        "SELECT status, capabilities, slots_total, slots_used, slots_desired, "
        "sandbox_archive_settings_applied_revision, "
        "(credential_hash IS NOT NULL AND credential_hash = $2) "
        "AS credential_matches "
        "FROM agent_runner_hosts WHERE host = $1",
        host,
        credential_hash,
    )
    # Locks nothing: the slot UPDATE, after the turn's group, is the decision point.
    if host_row is None or host_row["status"] not in CLAIMABLE_STATUSES:
        return None
    if host_slots_exhausted(host_row):
        return None
    capabilities = load_json(host_row["capabilities"]) or []
    try:
        archive_policy = stored_archive_policy(policy)
    except SandboxArchivePolicyError:
        return None
    archive_required = archive_policy.enabled
    archive_revision = archive_policy.revision
    if archive_required and (
        host_row["sandbox_archive_settings_applied_revision"] != archive_revision
        or isinstance(attestation.archive_revision, bool)
        or not isinstance(attestation.archive_revision, int)
        or attestation.archive_revision != archive_revision
    ):
        return None
    # A cold group lives only in its checkpoint, so its host must be able to download it, and
    # must still take new groups. The host's row must say so too: during a rollout it
    # describes whichever replica beat last.
    restore_capable = bool(
        resource_new and archive_required and SHARED_SANDBOX_CAPABILITY in capabilities
    ) and await _restore_fits(conn, host, host_row)
    credential_matches = bool(host_row["credential_matches"])
    secure_attestation = bool(
        credential_matches
        and attestation.sandbox_runtime == KATA_RUNTIME
        and isinstance(attestation.host_kernel, str)
        and bool(attestation.host_kernel.strip())
        and isinstance(attestation.guest_kernel, str)
        and bool(attestation.guest_kernel.strip())
        and attestation.host_kernel.strip() != attestation.guest_kernel.strip()
    )
    return _Gate(
        secure=secure_attestation,
        takes_new_chats=pin_allows_new_sandbox,
        restores=restore_capable,
        archive_required=archive_required,
        archive_revision=archive_revision,
        selected_versions=selected_versions,
    )


_RESTORE_HOST_DUE_SQL = restore_host_due(
    host="$1",
    last_host="s.host",
    attempts="s.restore_attempts",
    failed_at="s.group_last_activity_at",
)


def _select_turn_sql(*, owner_column: str = "", owner_condition: str = "") -> str:
    """SQL: the oldest queued turn this host may take, locked ``SKIP LOCKED``.

    Parameters: the host, whether it is secure, whether its replica creates groups, whether it
    takes new chats, whether it serves follow-ups, whether it restores, and the conversations
    this claim passed over.
    """
    return f"""
    SELECT {QUALIFIED_JOB_COLUMNS},
           -- Read for the turn handed out, not for each queued turn before it.
           (
               SELECT to_jsonb(s) FROM {THREAD_SANDBOX_SOURCE}
               WHERE s.thread_id = j.thread_id
           ) AS thread_sandbox,
           t.title_source, t.title{owner_column}
    FROM agent_jobs j
    JOIN agent_threads t ON t.id = j.thread_id
    LEFT JOIN {THREAD_SANDBOX_CLAIM_SOURCE} ON s.thread_id = j.thread_id
    WHERE {runnable_queued_turn("j")}
      AND j.thread_id <> ALL($7::text[]){owner_condition}
      AND (
            t.execution_profile = '{ExecutionProfile.TRUSTED_V1.value}'
            OR (
                t.execution_profile = '{ExecutionProfile.UNTRUSTED_KATA_V1.value}'
                AND $2::boolean
            )
      )
      AND (
            (
                s.thread_id IS NULL AND $4::boolean AND $3::boolean
                AND NOT EXISTS (
                    SELECT 1 FROM agent_jobs parent
                    WHERE parent.id = j.parent_job_id
                      AND parent.state = 'succeeded'
                )
            )
            OR (
                s.host = $1
                AND $5::boolean
                AND NOT EXISTS (
                    SELECT 1 FROM agent_sandboxes deleting
                    WHERE deleting.id = s.sandbox_id
                      AND deleting.deletion_state IN {DELETED_GROUP_STATES_SQL}
                )
                AND s.fork_operation_id IS NULL
                AND s.context_status <> 'lost'
                AND s.native_state <> 'lost'
                AND s.state IN (
                    {GroupState.PROVISIONING.sql}, {GroupState.STARTING.sql},
                    {GroupState.RUNNING.sql}, {GroupState.STOPPED.sql}
                )
            )
            OR (
                -- A group held only by its checkpoint, which any restore-capable
                -- host may take: never the host it left while that one still names
                -- its container (a Host moving out, or its name enrolled again). A
                -- failed restore has no container and may be retried where it ran,
                -- once other hosts had their turn.
                s.state = {GroupState.COLD.sql}
                AND (s.container_id IS NULL OR s.host IS DISTINCT FROM $1)
                AND $6::boolean
                AND $5::boolean
                AND {restore_claim_due("s.restore_attempts", "s.group_last_activity_at")}
                AND {_RESTORE_HOST_DUE_SQL}
                AND NOT EXISTS (
                    SELECT 1 FROM agent_sandboxes deleting
                    WHERE deleting.id = s.sandbox_id
                      AND deleting.deletion_state IN {DELETED_GROUP_STATES_SQL}
                )
                AND s.fork_operation_id IS NULL
                AND s.context_status <> 'lost'
                AND s.native_state <> 'lost'
            )
            OR (
                -- A stopped group of a long-silent Host, held by its checkpoint: left
                -- until a host takes it, so a Host that returns continues with it.
                s.state = {GroupState.STOPPED.sql}
                AND s.host IS DISTINCT FROM $1
                AND $6::boolean
                AND $5::boolean
                AND s.fork_operation_id IS NULL
                AND s.context_status <> 'lost'
                AND s.native_state <> 'lost'
                AND EXISTS (
                    SELECT 1 FROM agent_sandboxes g
                    WHERE g.id = s.sandbox_id AND {SILENT_HOST_GROUP_SQL}
                )
            )
      )
    ORDER BY j.created_at
    LIMIT 1
    FOR UPDATE OF j SKIP LOCKED
"""


_SELECT_TURN_SQL = _select_turn_sql()

#: The same while running turns are capped. Two more parameters: the owners this claim passed
#: over, and the deployment's cap. The owners at their cap are read once per statement, and
#: left out here: with few candidates per claim, one owner's queue would hide everyone else's.
_SELECT_TURN_UNDER_CAP_SQL = _select_turn_sql(
    owner_column=f""",
           {effective_running_cap("j.user_id", "$9")} AS owner_running_cap""",
    owner_condition=f"""
      AND j.user_id <> ALL($8::text[])
      AND j.user_id <> ALL(ARRAY({owners_at_running_cap("$9")}
      ))""",
)


async def _take_host_slot(
    conn: Any, pick: _Pick, *, host: str, credential_hash: str, gate: _Gate
) -> bool:
    """Take one of the host's slots for the picked turn, and its group if it moves here.

    ``False``, with nothing written, when the group or the slot is no longer there to take.
    """
    handover = None
    if pick.take_silent:
        # A savepoint: a claim that then finds no slot leaves the group with its Host.
        handover = conn.transaction()
        await handover.start()
        if not await take_silent_host_group(
            conn, sandbox_id=pick.thread_sandbox["sandbox_id"], claimant=host
        ):
            await handover.rollback()
            return False
    # After the group, as finishing or reaping a member takes them. In a statement of its own:
    # claiming an environment run or holding a sign-in's slot locks this row without writing it,
    # and a count that began while waiting for the row would miss it.
    host_row = await conn.fetchrow(
        "SELECT slots_total, slots_desired FROM agent_runner_hosts WHERE host = $1 FOR UPDATE",
        host,
    )
    # Counted again under the lock: other claims of this host may have started restores since
    # the gate. This turn stays queued, and the host's next claim passes over it.
    fits = host_row is not None and (not pick.rehomes or await _restore_fits(conn, host, host_row))
    took_slot = fits and await conn.fetchval(
        f"""
        UPDATE agent_runner_hosts
        SET slots_used = slots_used + 1
        WHERE host = $1
          AND status = '{HOST_ONLINE}'
          AND (slots_total IS NULL OR slots_used + {slots_beside_turns("$1")} < slots_total)
          AND (slots_desired IS NULL OR slots_used + {slots_beside_turns("$1")} < slots_desired)
          AND NOT EXISTS (SELECT 1 FROM agent_environment_runs er
              WHERE er.host=$1 AND {env_run_blocks_host("er")})
          AND credential_hash = $2
          AND ($3::boolean OR sandbox_archive_settings_applied_revision = $4)
        RETURNING slots_used
        """,
        host,
        credential_hash,
        not gate.archive_required,
        gate.archive_revision,
    )
    if not took_slot:
        if handover is not None:
            await handover.rollback()
        return False
    if handover is not None:
        await handover.commit()
    if pick.rehomes:
        # The fence that makes this host the group's only owner: a new generation, so
        # anything the previous host still holds is refused.
        await conn.execute(
            CLAIM_COLD_GROUP_FOR_RESTORE_SQL,
            pick.thread_sandbox["sandbox_id"],
            host,
        )
    return True


async def _start_attempt(
    conn: Any,
    pick: _Pick,
    request: _ClaimRequest,
    *,
    gate: _Gate,
) -> tuple[Any, Any]:
    """Create the turn's next fenced attempt and mark the turn running.

    Returns its row, and the sandbox, read again when this claim moved the group here.
    """
    job_row, thread_sandbox = pick.job_row, pick.thread_sandbox
    host, attestation = request.host, request.attestation
    job_id = job_row["id"]
    next_no = await conn.fetchval(
        "SELECT COALESCE(MAX(attempt_no), 0) + 1 FROM agent_attempts WHERE job_id = $1",
        job_id,
    )
    if thread_sandbox is None:
        # Read inside the claim: the answer must be the one the attempt is stamped with.
        thread_version = await conn.fetchval(
            """
            SELECT a.runtime_version
            FROM agent_attempts a
            WHERE a.thread_id = $1 AND a.runtime_version IS NOT NULL
            ORDER BY a.started_at DESC
            LIMIT 1
            """,
            job_row["thread_id"],
        )
        runtime_version = resolve_runtime_version(
            runtime=job_row["runtime"],
            thread_version=thread_version,
            selected=gate.selected_versions,
            available=attestation.runtime_versions_available,
            host_default=attestation.runtime_versions,
        )
        attempt_image_digest = attestation.sandbox_image_digest
    else:
        # A retained chat runs in its existing container, so it keeps that container's image
        # and CLI version. A NULL version is that image's default, not today's selection.
        runtime_version = thread_sandbox.get("runtime_version")
        attempt_image_digest = thread_sandbox.get("sandbox_image_digest")
    attempt = await conn.fetchrow(
        f"""
        INSERT INTO agent_attempts
            (job_id, thread_id, attempt_no, lease_owner, lease_generation,
             lease_expires_at, base_sha, host_id,
             sandbox_runtime, sandbox_image_digest, runtime_version,
             host_kernel, guest_kernel, deployment_sha, log_version, uploads)
        VALUES ($1, $13, $2, $3, $4, clock_timestamp() + make_interval(secs => $5), $6, $7,
                $8, $9, $10, $11, $12, $14, {LOG_VERSION}, $15)
        RETURNING id, attempt_no, lease_generation,
                  sandbox_runtime, sandbox_image_digest, runtime_version,
                  {unserved_sql("agent_attempts")}
        """,
        job_id,
        next_no,
        request.worker_id,
        next_no,
        request.lease_ttl_seconds,
        job_row["base_sha"],
        host,
        attestation.sandbox_runtime,
        attempt_image_digest,
        runtime_version,
        attestation.host_kernel,
        attestation.guest_kernel,
        job_row["thread_id"],
        attestation.deployment_sha,
        0 if request.writes_records else None,
    )
    await conn.execute(
        "UPDATE agent_jobs SET state = 'running', current_attempt_id = $2, "
        "claim_retry_at = NULL, "
        "updated_at = NOW() WHERE id = $1",
        job_id,
        attempt["id"],
    )
    if pick.rehomes:
        # However this attempt ends before the recreated container is
        # confirmed, ``release_restore`` finds the group by it.
        await conn.execute(
            SET_RESTORE_ATTEMPT_SQL,
            thread_sandbox["sandbox_id"],
            attempt["id"],
        )
        thread_sandbox = load_json(
            await conn.fetchval(
                f"SELECT to_jsonb(s) FROM {THREAD_SANDBOX_SOURCE} WHERE s.thread_id = $1",
                job_row["thread_id"],
            )
        )
    # Not charged to the goal here: the spend is derived (``ROUNDS_USED_SQL``), and a counter
    # on ``agent_threads`` would be written against the lock order.
    return attempt, thread_sandbox


def _claim_payload(job_row: Any, attempt: Any, thread_sandbox: Any) -> ClaimRow:
    """The claimed turn as the runner receives it."""
    return {
        **job_row_to_dict(job_row),
        "state": RUNNING,
        "current_attempt_id": attempt["id"],
        "thread_sandbox": thread_sandbox,
        "attempt_id": attempt["id"],
        "attempt_no": attempt["attempt_no"],
        "unserved_attempts": attempt["unserved_attempts"],
        "unserved_seconds": attempt["unserved_seconds"],
        "lease_generation": attempt["lease_generation"],
        # The stamp as written: a heartbeat can move the host's row after this attempt starts.
        "sandbox_runtime": attempt["sandbox_runtime"],
        "sandbox_image_digest": attempt["sandbox_image_digest"],
        "runtime_version": attempt["runtime_version"],
    }


class _ClaimRequest(NamedTuple):
    """One host's request for a turn."""

    worker_id: str
    lease_ttl_seconds: float
    host: str
    credential_hash: str
    attestation: _ClaimAttestation
    #: The deployment's cap, ``0`` for no limit.
    max_running_turns_per_user: int
    #: Whether an account may have a cap of its own.
    running_turn_exceptions: bool
    #: Whether the host tells of the turn in records.
    writes_records: bool


async def _try_claim(
    pool: Any,
    request: _ClaimRequest,
    *,
    busy_owners: list[str],
    until: float,
    after_owner: str | None = None,
) -> ClaimRow | None:
    """Claim a turn in one transaction, or ``None`` when there is none for this host.

    ``busy_owners`` gets the owners passed over because another claim was starting a turn of
    theirs. With ``after_owner``, the transaction first waits for that owner's lock and then
    holds it.
    """
    host = request.host
    attestation = request.attestation
    async with pool.acquire() as conn, conn.transaction():
        if after_owner is not None and not await _wait_for_owner(conn, after_owner, until=until):
            busy_owners.append(after_owner)
            return None
        gate = await _claim_gate(
            conn, host=host, credential_hash=request.credential_hash, attestation=attestation
        )
        if gate is None:
            return None
        pick = await _pick_turn(
            conn,
            (
                host,
                gate.secure,
                attestation.creates_groups,
                gate.takes_new_chats,
                attestation.serves_followups,
                gate.restores,
            ),
            host=host,
            max_running_turns_per_user=request.max_running_turns_per_user,
            running_turn_exceptions=request.running_turn_exceptions,
            busy_owners=busy_owners,
        )
        if pick is None:
            return None
        if not await _take_host_slot(
            conn, pick, host=host, credential_hash=request.credential_hash, gate=gate
        ):
            return None
        attempt, thread_sandbox = await _start_attempt(conn, pick, request, gate=gate)
    return _claim_payload(pick.job_row, attempt, thread_sandbox)


class ClaimsMixin(AttemptCommandsBase):
    """Claim turns and release claims."""

    async def sweep_queued_follow_ups(self) -> None:
        """Fail queued follow-ups whose chat lost its sandbox.

        Claiming already excludes these rows. This periodic safety net gives
        them a terminal answer using the partial queued indexes, without a
        cleanup scan on every claim poll: the turns a Fork sibling had queued
        when a writer for another chat lost the group they share.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await end_turns(conn, ContextFoundLost())

    async def claim_job(
        self,
        *,
        worker_id: str,
        lease_ttl_seconds: float,
        host: str,
        host_credential_hash: str,
        claim_attestation: dict[str, Any] | None = None,
        expected_deployment_sha: str | None = None,
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
        writes_records: bool = False,
    ) -> ClaimRow | None:
        """Claim the oldest queued job, creating a new fenced attempt.

        Returns the job extended with its new attempt, or ``None`` when the queue
        is empty. Concurrent workers are safe via ``FOR UPDATE SKIP LOCKED``. A turn whose
        conversation stays busy is passed over for the next eligible one, at
        most ``CLAIM_CANDIDATES`` in one call.

        A queued follow-up becomes eligible only after every earlier turn in
        its thread is terminal. Checking all unfinished earlier turns also
        prevents a cancelled intermediate turn from letting its descendants
        overtake an active ancestor. The indexed eligibility check precedes
        the limit, so a blocked thread cannot hide runnable work behind it.

        The caller is always an enrolled host whose exact credential hash is
        re-checked while its capacity slot is taken. An operator pin chooses
        the host for chats that do not have a sandbox yet. A retained chat is
        instead hard-pinned to the host that owns its Docker writable layer;
        without portable storage, sending that follow-up to the newly selected
        host would be data loss disguised as failover.

        The policy lock is the first statement of the *claiming* transaction
        and is held shared to its end, so the policy read after it cannot be
        overtaken by a switch committing between the check and the dequeue. The
        same query uses that decision to exclude new chats from the old host
        while still admitting only retained groups whose immutable ``host`` is
        that old host.

        **The pool gate sits after the pin and answers the same way.**
        A reported host must be ``online`` and have a free slot under the lower
        of its reported executor count and the size an operator asked for. Both
        refusals return ``None`` — the same "nothing for you" a drained or
        unpinned runner already gets — because a runner has no useful different
        behaviour for "the queue is empty" and "the queue has work you cannot
        run". Capacity and capability are operator-visible on the admin
        surface, which is where the question is answerable.

        Every profile requires a shared-live capability attestation from the
        exact claiming replica. New groups require the completed target
        deployment; a replica of the previous generation may claim only an
        existing group on its owning host. ``untrusted-kata-v1`` additionally
        requires the Kata runtime plus unequal host/guest kernels. The mutable
        heartbeat row is not evidence for a particular replica during a
        rolling deploy.

        ``max_running_turns_per_user`` is how many turns of one owner may run
        at once, ``0`` for no limit; the caller reads it from the
        ``turns.max_running_per_user`` setting. An account's own cap replaces
        it (:mod:`cloud_agent.storage._sql.turn_caps`).
        ``running_turn_exceptions`` says whether any account may have one:
        while it is false and the deployment has no cap, the claim looks at no
        cap at all. The turns of an owner at the cap are skipped and stay
        queued until one of the owner's running turns ends. The cap is only
        read here, so lowering it stops nothing.

        ``writes_records`` says that the host tells of the turn in records
        (:meth:`store_upload`), and otherwise it does so in events.
        """
        attestation = _parse_attestation(
            claim_attestation or {}, expected_deployment_sha=expected_deployment_sha
        )
        if not host or not host_credential_hash or not attestation.serves_followups:
            return None
        request = _ClaimRequest(
            worker_id=worker_id,
            lease_ttl_seconds=lease_ttl_seconds,
            host=host,
            credential_hash=host_credential_hash,
            attestation=attestation,
            max_running_turns_per_user=max_running_turns_per_user,
            running_turn_exceptions=running_turn_exceptions,
            writes_records=writes_records,
        )
        busy_owners: list[str] = []
        until = time.monotonic() + CLAIM_OWNER_WAIT_MS / 1000
        claim = await _try_claim(self._pool, request, busy_owners=busy_owners, until=until)
        # Nothing announces a turn passed over for a busy owner again, so try once more in a
        # new transaction instead of leaving it to a host's next poll.
        while claim is None and busy_owners and time.monotonic() < until:
            owner = busy_owners.pop(0)
            # With other owners to try, no longer in line for this one than one ask.
            in_line_until = until
            if busy_owners:
                in_line_until = min(until, time.monotonic() + CLAIM_OWNER_LOCK_WAIT_MS / 1000)
            async with _owner_queue(owner, until=in_line_until) as next_in_line:
                if next_in_line:
                    claim = await _try_claim(
                        self._pool,
                        request,
                        busy_owners=busy_owners,
                        until=until,
                        after_owner=owner,
                    )
                else:
                    busy_owners.append(owner)
        return claim

    async def release_claim(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int | None = None,
        reason: str = "credential_unavailable",
        retry_after_seconds: float | None = None,
    ) -> bool:
        """Hand a just-claimed job back to the queue without spending a retry.

        For the case where the claim was made and the turn then provably never
        began — the platform could not mint the repository credential, or the
        host could not start the process that would have run it. The job never
        got its turn, so making it pay for the attempt is wrong twice over: it
        waits out a lease it will never use, and after ``max_attempts`` such
        failures the reaper fails it outright. A brief GitHub outage would
        terminally fail every queued private-repo job without an agent ever
        starting.

        **Only before execution, and the database is what decides that.** A
        turn whose prompt reached the CLI is not releasable here at any
        caller's request: an admitted turn that is replayed is a second
        execution of the same instruction, which is the outcome the retained
        session rules exist to prevent. The membership's ``admitted_job_id`` is
        that proof, checked in the statement rather than by the caller, so a
        host that is wrong about what its child did cannot requeue work that
        ran. A caller whose turn has been admitted gets ``False`` and the lease
        decides, exactly as it would have.

        The attempt row stays, marked ``aborted`` with the reason, and a control
        event gives it too: history is append-only, and "this one never started"
        is exactly the kind of thing an operator later needs to see. It simply
        does not count — see the retry budget in :meth:`reap_expired`.

        No host claims the job for as long as
        :func:`~cloud_agent.domain.turn_endings.wait_before_retry` says for ``reason``, so later
        queued jobs run while this job's dependency recovers. ``retry_after_seconds`` is what a
        host of an earlier release asks for instead. Raises ``ValueError`` when it is not finite
        and nonnegative.
        """
        if retry_after_seconds is not None and not 0 <= retry_after_seconds < math.inf:
            raise ValueError("claim retry delay must be finite and nonnegative")
        async with self._pool.acquire() as conn, conn.transaction():
            if not await self._lock_live_attempt(conn, attempt_id, lease_generation):
                return False
            ended = await end_attempt(
                conn, HandedBack(attempt_id, reason, retry_after_seconds=retry_after_seconds)
            )
            if ended is None:
                return False
        await self._wakes.committed(job_events=(ended.job_id,))
        return True

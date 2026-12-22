"""Claiming a queued turn for a host, and releasing a claim."""

from __future__ import annotations

import asyncio
import math
import time
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, NamedTuple
from weakref import WeakValueDictionary

import asyncpg

from cloud_agent.domain.execution import (
    ATTEMPT_ABORTED,
    CANCELLED,
    EVENT_ATTEMPT_ABORTED,
    FAILED,
    QUEUED,
    RUNNING,
)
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
from cloud_agent.storage._sql.environment_runs import env_run_blocks_host, env_runs_holding_slots
from cloud_agent.storage._sql.events import insert_event
from cloud_agent.storage._sql.goals import goal_after_terminal
from cloud_agent.storage._sql.hosts import (
    DELETED_GROUP_STATES_SQL,
    SILENT_HOST_GROUP_SQL,
    host_slots_exhausted,
    release_host_slot,
    take_silent_host_group,
)
from cloud_agent.storage._sql.jobs import (
    QUALIFIED_JOB_COLUMNS,
    fail_discontinuous_follow_ups,
    fail_unrunnable_follow_ups,
    lock_conversation_by_job,
    runnable_queued_turn,
)
from cloud_agent.storage._sql.rows import job_row_to_dict, load_json
from cloud_agent.storage._sql.runner_policy import lock_runner_policy
from cloud_agent.storage._sql.sandbox import (
    THREAD_SANDBOX_CLAIM_SOURCE,
    THREAD_SANDBOX_SOURCE,
    release_restore,
    restore_claim_due,
)
from cloud_agent.storage._sql.sandbox_transitions import (
    CLAIM_COLD_GROUP_FOR_RESTORE_SQL,
    RELEASE_CLAIM_MEMBERS_SQL,
    SET_RESTORE_ATTEMPT_SQL,
)
from cloud_agent.storage._sql.turn_caps import (
    effective_running_cap,
    owner_has_running_place,
    owners_at_running_cap,
)
from cloud_agent.storage.repositories.attempt_commands._common import AttemptCommandsBase
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicyError
from cloud_agent_shared.sandbox_restore import (
    MAX_RESTORE_ATTEMPTS,
    RESTORE_FAILED_RELEASE_REASON,
)
from cloud_agent_shared.shared_protocol import SHARED_SANDBOX_CAPABILITY

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

#: How long a claim waits for its turn's conversation at one ask, in
#: milliseconds. Starting the turn writes the conversation's activity time,
#: through a trigger, and a conversation comes before its turns, so a claim,
#: which holds the turn by then, waits for the conversation only briefly. A
#: writer that moves the conversation holds it for milliseconds.
CLAIM_CONVERSATION_WAIT_MS = 200

#: How much of the server's ``deadlock_timeout``, from the turn's selection, a
#: claim may still wait for the turn's conversation. An owner who holds the
#: conversation and asks for that turn can only start waiting for it after the
#: claim selected it, so the owner looks for a deadlock ``deadlock_timeout``
#: after the selection at the earliest. Every wait of the claim for the
#: conversation ends within this share of it, however long the claim waited
#: for its group in between, and the rest covers the round trips around a
#: wait: the claim has given up before the owner looks, and the owner's write
#: goes on without an error.
CLAIM_CONVERSATION_BUDGET_SHARE = 0.8

#: How many eligible turns one claim tries, oldest first, before it answers
#: that it found nothing: a turn whose conversation stays busy is passed over
#: for the next, so a conversation held for long (its erasure, a large Fork's
#: finalization) does not keep its host from the rest of the queue.
CLAIM_CANDIDATES = 3

#: The advisory lock a claim takes for a turn's owner who has a cap on running
#: turns, so that two claims for one owner never both count the same free place.
_OWNER_CLAIM_LOCK_KEY = "cloud-agent:running-turns:{owner}"

#: How long one claim goes on trying, in milliseconds, when it found nothing but
#: turns of owners other claims are starting turns for. Claims of one owner
#: start their turns one after another, each in a few statements. The claims of
#: one process wait for each other without a connection, so this may be as long
#: as a host waits before its next poll, which is what a claim that gives up
#: leaves the turn to.
CLAIM_OWNER_WAIT_MS = 5000

#: How long the one of them that waits in Postgres does so at one ask, in
#: milliseconds: it keeps one of the pool's few connections.
CLAIM_OWNER_LOCK_WAIT_MS = 500

#: ``NO KEY``, so a foreign-key check of the conversation never waits for it.
_TAKE_CONVERSATION_SQL = "SELECT TRUE FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE"
_SET_LOCK_TIMEOUT_SQL = "SELECT set_config('lock_timeout', $1, true)"
#: The caller's ``lock_timeout``, to put back, and the server's
#: ``deadlock_timeout`` in seconds, which the budget is a share of.
_CLAIM_SETTINGS_SQL = (
    "SELECT current_setting('lock_timeout') AS lock_timeout, "
    "EXTRACT(EPOCH FROM current_setting('deadlock_timeout')::interval)::float8 AS deadlock_s"
)
#: Whether a claim may take a retained turn's group, which it locks: ``FOR
#: SHARE``, or ``FOR UPDATE`` for a group it rehomes, is added.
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

    ``selected_at`` is the :func:`time.monotonic` time the turn was selected,
    which the budget, :data:`CLAIM_CONVERSATION_BUDGET_SHARE` of the server's
    ``deadlock_timeout``, runs from. One wait lasts at most
    :data:`CLAIM_CONVERSATION_WAIT_MS`; with less than a millisecond left the
    conversation is only asked for, since a ``lock_timeout`` of zero means no
    limit at all. It runs in a savepoint, so a wait that runs out undoes only
    itself, and with it the shorter ``lock_timeout``; one that succeeds puts
    the caller's back.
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

    The selection locks one turn ``SKIP LOCKED``, passing over the
    conversations this claim names. While running turns are capped, by the
    deployment or for one account, it also passes over the owners at their
    cap, and those another claim is starting a
    turn for (:func:`_take_owner_place`), which are added to ``busy_owners``.
    Each candidate is selected, and its conversation and group taken, in a
    savepoint, and nothing is written here: a candidate whose conversation
    stays busy, or whose owner has no place, is rolled back, which lets its
    turn, its group and its owner's lock go at once, and the next is selected,
    at most :data:`CLAIM_CANDIDATES` in all. Each has its own budget, from its
    own selection: an owner can wait for a turn only once it is selected, and
    a turn passed over is let go before the next is selected.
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
            # A savepoint per candidate: one passed over is rolled back,
            # however it ends, and one taken is kept.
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


#: The claims of this process that wait for an owner, by owner: one waits on a
#: connection, in Postgres, and the others here, for it to be done. An entry
#: goes with the last claim that uses it.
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

    The first statements of a transaction, which holds no other lock yet, so
    nothing can wait for this claim meanwhile. ``until`` is when the claim gives up.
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
        #: Another claim is starting a turn of this owner, who may have places
        #: left. Otherwise the owner is at the cap.
        self.busy = busy


async def _take_owner_place(conn: Any, owner: str, *, default_cap: int) -> None:
    """Hold one of ``owner``'s places for this claim until it commits.

    Raises :class:`_OwnerWithoutPlaceError` when the owner has none, or another
    claim is taking one.

    The selection already skipped the owners at the cap, but claims on two
    hosts can both see the last free place. The lock lets one of them count at
    a time. Its holder commits the turn it started before the lock goes, and
    the count is a statement of its own, after the lock, so under READ
    COMMITTED it sees that turn. It counts against the owner's effective cap,
    read again with the count. The lock is only tried here, never waited for: a
    claim takes it after its turn, out of the lock order.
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

    Raises :class:`_ConversationBusyError` or :class:`_OwnerWithoutPlaceError`
    for a turn to pass over. ``None`` when no turn is eligible, or the turn's
    group cannot be claimed. Nothing is written here.
    """
    job_row = await conn.fetchrow(selection, *args)
    if job_row is None:
        return None
    selected_at = time.monotonic()
    thread_sandbox = load_json(job_row["thread_sandbox"])
    held = await _take_conversation(conn, job_row["thread_id"], selected_at=selected_at)
    retained = isinstance(thread_sandbox, dict)
    restore = retained and thread_sandbox.get("state") == "cold"
    # Only the silent-Host branch admits a stopped group on another host.
    take_silent = (
        retained and thread_sandbox.get("state") == "stopped" and thread_sandbox.get("host") != host
    )
    if retained:
        # Serialize a retained claim with an administrative stop. A claim
        # committed first is visible to the stop's busy check; a stop
        # committed first leaves this job queued. A cold group is locked
        # for the rehome after this, so of two siblings claiming it only
        # the first moves it.
        claimable = await conn.fetchval(
            _CLAIMABLE_GROUP_SQL + ("FOR UPDATE" if restore or take_silent else "FOR SHARE"),
            thread_sandbox["sandbox_id"],
            restore,
        )
        if not claimable:
            return None
        # A conversation that stayed busy is asked for once more once the
        # group is held, within what is left of the budget, and without
        # waiting once it is spent. A cold group's deletion holds the
        # conversations while it waits for the group, and gives way to a
        # claim that holds one of their queued turns
        # (``_discard_cold_group``): the claim keeps the turn until then.
        held = held or await _take_conversation(conn, job_row["thread_id"], selected_at=selected_at)
    if not held:
        raise _ConversationBusyError(job_row["thread_id"])
    # Selected only while turns are capped, and NULL for an owner without a
    # limit, whose claims must neither hold nor wait for each other.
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


def _parse_attestation(
    attestation: dict[str, Any], *, expected_deployment_sha: str | None
) -> _ClaimAttestation:
    """Read one claim's attestation; reads nothing else."""
    sandbox_runtime = attestation.get("sandbox_runtime")
    sandbox_image_digest = attestation.get("sandbox_image_digest")
    runtime_versions = attestation.get("runtime_versions")
    if not isinstance(runtime_versions, dict):
        runtime_versions = {}
    # The menu, from the same place and for the same reason as the default
    # beside it: the attestation is *this replica's* image, and the
    # heartbeat row is not evidence about it during a rolling deployment.
    # A selection is only honoured when the machine about to run it says it
    # can.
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


async def _claim_gate(
    conn: Any, *, host: str, credential_hash: str, attestation: _ClaimAttestation
) -> _Gate | None:
    """Take the policy lock and decide what this host may claim, or ``None`` for nothing.

    The first statements of the claiming transaction. The policy lock is held
    shared to its end.
    """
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
    # This read only chooses which profile may be considered, so it
    # locks nothing: the row is locked after the turn's group, below.
    # The slot UPDATE there is the decision point and closes concurrent
    # drain, revocation, and re-enrollment races.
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
    # A cold group lives only in its checkpoint, which this replica's
    # sandbox manager must be able to download (archives on) and turn
    # back into the group (every shared-live replica restores, and this
    # one attested the contract). The host row must say so too: during
    # a rolling deploy the row describes whichever replica beat last.
    # Restoring creates the group's only container here, so the machine
    # must also still take new groups: not one whose lease is about to
    # end, or that a hold keeps empty.
    restore_capable = bool(
        resource_new and archive_required and SHARED_SANDBOX_CAPABILITY in capabilities
    )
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


def _select_turn_sql(*, owner_column: str = "", owner_condition: str = "") -> str:
    """SQL: the oldest queued turn this host may take, locked ``SKIP LOCKED``.

    Parameters: the host, whether it is secure, whether its replica creates
    groups, whether it takes new chats, whether it serves follow-ups, whether
    it restores, and the conversations this claim passed over.
    ``owner_column`` adds what is read of the turn's owner, and
    ``owner_condition`` what is asked of them.
    """
    return f"""
    SELECT {QUALIFIED_JOB_COLUMNS},
           -- Read for the turn this hands out, once every condition
           -- below has passed, not for each queued turn before it.
           (
               SELECT to_jsonb(s) FROM {THREAD_SANDBOX_SOURCE}
               WHERE s.thread_id = j.thread_id
           ) AS thread_sandbox,
           t.title_source, t.title{owner_column}
    FROM agent_jobs j
    JOIN agent_threads t ON t.id = j.thread_id
    LEFT JOIN {THREAD_SANDBOX_CLAIM_SOURCE} ON s.thread_id = j.thread_id
    -- An automatic round is re-checked against the goal it was
    -- created for here, immediately before it is handed out.
    WHERE {runnable_queued_turn("j")}
      -- The conversations this claim passed over as busy.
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
                -- A group whose host is gone, held by its
                -- checkpoint: any restore-capable host may take
                -- it, and the claim below rehomes it. Never the
                -- host it left while that one still names its
                -- container: a Host moving out, or the same name
                -- enrolled again, holds it under the group's
                -- stable name. A failed restore has no container
                -- and may be retried where it ran, after the wait
                -- that follows each failed try.
                s.state = {GroupState.COLD.sql}
                AND (s.container_id IS NULL OR s.host IS DISTINCT FROM $1)
                AND $6::boolean
                AND $5::boolean
                AND s.restore_attempts < {MAX_RESTORE_ATTEMPTS}
                AND {restore_claim_due("s.restore_attempts", "s.group_last_activity_at")}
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
                -- A stopped group of a Host silent for a long
                -- time, held by its checkpoint: a restore-capable
                -- host may take it, and the claim below hands it
                -- over and rehomes it. Until then it stays, so a
                -- Host that returns continues with it.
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

#: The same while running turns are capped, by the deployment or for one
#: account. Two more parameters: the owners this claim passed over, and the
#: deployment's cap. The owners at their cap are read
#: once per statement, not for each queued turn: one owner may have thousands
#: queued. A claim tries only :data:`CLAIM_CANDIDATES` turns, so they are left
#: out here rather than after the selection, where one owner's turns would
#: hide everyone else's.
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

    ``False`` when the group or the slot is no longer there to take; nothing
    is written then.
    """
    handover = None
    if pick.take_silent:
        # A savepoint, so a claim that then finds no slot leaves the
        # group with its silent Host instead of cold.
        handover = conn.transaction()
        await handover.start()
        if not await take_silent_host_group(
            conn, sandbox_id=pick.thread_sandbox["sandbox_id"], claimant=host
        ):
            await handover.rollback()
            return False
    # The host row after the group, as finishing or reaping a member
    # takes them: that writes the group and then gives its slot back,
    # so a claim holding the row while it waited for the group
    # deadlocked with it. Locked in a statement of its own, before the
    # slot UPDATE counts this host's environment runs: claiming one
    # locks this row without writing it, and a count that began while
    # it waited would miss the run.
    await conn.execute("SELECT host FROM agent_runner_hosts WHERE host = $1 FOR UPDATE", host)
    # The atomic half of the slot claim. Under READ COMMITTED two
    # claims hitting the same host row serialize and the loser
    # re-evaluates capacity against the winner's committed value.
    took_slot = await conn.fetchval(
        f"""
        UPDATE agent_runner_hosts
        SET slots_used = slots_used + 1
        WHERE host = $1
          AND status = '{HOST_ONLINE}'
          AND (slots_total IS NULL OR slots_used + {env_runs_holding_slots("$1")} < slots_total)
          AND (slots_desired IS NULL OR slots_used + {env_runs_holding_slots("$1")} < slots_desired)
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
    if took_slot is None:
        if handover is not None:
            await handover.rollback()
        return False
    if handover is not None:
        await handover.commit()
    if pick.rehomes:
        # The fence that makes this host the group's only owner: a new
        # generation, no container yet, and the checkpoint kept as the
        # source. Anything the previous host still holds names the old
        # generation and is refused from here on.
        await conn.execute(
            CLAIM_COLD_GROUP_FOR_RESTORE_SQL,
            pick.thread_sandbox["sandbox_id"],
            host,
        )
    return True


async def _start_attempt(
    conn: Any,
    pick: _Pick,
    *,
    worker_id: str,
    lease_ttl_seconds: float,
    host: str,
    attestation: _ClaimAttestation,
    gate: _Gate,
) -> tuple[Any, Any]:
    """Create the turn's next fenced attempt and mark the turn running.

    Returns the attempt's row and the sandbox the runner is handed, read again
    when this claim moved the group here.
    """
    job_row, thread_sandbox = pick.job_row, pick.thread_sandbox
    job_id = job_row["id"]
    next_no = await conn.fetchval(
        "SELECT COALESCE(MAX(attempt_no), 0) + 1 FROM agent_attempts WHERE job_id = $1",
        job_id,
    )
    # A thread keeps the version it started on; see
    # ``resolve_runtime_version``. Read here, inside the claim, because
    # the answer must be the one the attempt is stamped with — the
    # TOCTOU that stamping exists to close.
    thread_version = None
    if job_row["thread_id"]:
        thread_version = await conn.fetchval(
            """
            SELECT a.runtime_version
            FROM agent_attempts a
            JOIN agent_jobs j ON j.id = a.job_id
            WHERE j.thread_id = $1 AND a.runtime_version IS NOT NULL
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
    if isinstance(thread_sandbox, dict):
        # A retained chat executes in the already-created container,
        # not in the runner replica's current image. A rolling image
        # upgrade must therefore keep stamping the immutable image and
        # CLI version that this exact writable layer actually uses.
        # This also preserves an explicit NULL version: it means the
        # old container's image default, not today's selected version.
        runtime_version = thread_sandbox.get("runtime_version")
        attempt_image_digest = thread_sandbox.get("sandbox_image_digest")
    attempt = await conn.fetchrow(
        """
        INSERT INTO agent_attempts
            (job_id, thread_id, attempt_no, lease_owner, lease_generation,
             lease_expires_at, base_sha, host_id,
             sandbox_runtime, sandbox_image_digest, runtime_version,
             host_kernel, guest_kernel)
        VALUES ($1, $13, $2, $3, $4, clock_timestamp() + make_interval(secs => $5), $6, $7,
                $8, $9, $10, $11, $12)
        RETURNING id, attempt_no, lease_generation,
                  sandbox_runtime, sandbox_image_digest, runtime_version
        """,
        job_id,
        next_no,
        worker_id,
        next_no,
        lease_ttl_seconds,
        job_row["base_sha"],
        host,
        attestation.sandbox_runtime,
        attempt_image_digest,
        runtime_version,
        attestation.host_kernel,
        attestation.guest_kernel,
        job_row["thread_id"],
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
    # Nothing is charged here. What this goal has spent is *derived*
    # from the rounds that have actually started — see
    # ``storage._sql.goals.ROUNDS_USED_SQL`` — so a round costs
    # nothing until this INSERT runs and costs once however often it is
    # retried. Keeping a counter here meant this statement also had to
    # update ``agent_threads`` while already holding this job's row
    # lock, which is the reverse of the thread-before-job order the
    # rest of the repository takes and deadlocked against pausing or
    # messaging at exactly the moment a runner claimed a round. (The
    # job update above does write the conversation, through the
    # activity trigger, but the claim took the conversation before
    # it, and waited for it only briefly.)
    return attempt, thread_sandbox


def _claim_payload(job_row: Any, attempt: Any, thread_sandbox: Any) -> dict[str, Any]:
    """The claimed turn as the runner receives it."""
    claim = job_row_to_dict(job_row)
    claim["state"] = RUNNING
    claim["current_attempt_id"] = attempt["id"]
    claim["attempt_id"] = attempt["id"]
    claim["attempt_no"] = attempt["attempt_no"]
    claim["lease_generation"] = attempt["lease_generation"]
    # The stamp as written, not as the host row reads later: a rolling
    # upgrade heartbeat can move that row after this attempt starts.
    claim["sandbox_runtime"] = attempt["sandbox_runtime"]
    claim["sandbox_image_digest"] = attempt["sandbox_image_digest"]
    claim["runtime_version"] = attempt["runtime_version"]
    # The runner receives the exact retained ownership row so it can ask
    # this host's supervisor to start the recorded container.
    claim["thread_sandbox"] = thread_sandbox
    return claim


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


async def _try_claim(
    pool: Any,
    request: _ClaimRequest,
    *,
    busy_owners: list[str],
    until: float,
    after_owner: str | None = None,
) -> dict[str, Any] | None:
    """Claim a turn in one transaction, or ``None`` when there is none for this host.

    ``busy_owners`` gets the owners passed over because another claim was
    starting a turn of theirs. With ``after_owner``, the transaction first
    waits for the claim ahead of it for that owner, and holds the owner's lock
    from then on, so that no other claim is in its way. An owner still busy
    after that wait goes to the end of ``busy_owners``. ``until`` is when the
    claim gives up.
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
        attempt, thread_sandbox = await _start_attempt(
            conn,
            pick,
            worker_id=request.worker_id,
            lease_ttl_seconds=request.lease_ttl_seconds,
            host=host,
            attestation=attestation,
            gate=gate,
        )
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
            await fail_discontinuous_follow_ups(conn)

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
    ) -> dict[str, Any] | None:
        """Claim the oldest queued job, creating a new fenced attempt.

        Returns the job dict extended with ``attempt_id``, ``attempt_no`` and
        ``lease_generation``, or ``None`` when the queue is empty. Concurrent
        workers are safe via ``FOR UPDATE SKIP LOCKED``. A turn whose
        conversation stays busy is passed over for the next eligible one, at
        most :data:`CLAIM_CANDIDATES` in one call (:func:`_pick_turn`).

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
        queued until one of the owner's running turns ends. The cap is only read here, so lowering it stops nothing.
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
        )
        busy_owners: list[str] = []
        until = time.monotonic() + CLAIM_OWNER_WAIT_MS / 1000
        claim = await _try_claim(self._pool, request, busy_owners=busy_owners, until=until)
        # A turn left behind only because another claim was starting one of the
        # same owner's would wait for a host's next poll: nothing announces it
        # again, and the owner may have places left. Tried again in a new
        # transaction, so the claim waits holding nothing.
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
        retry_after_seconds: float = 0,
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

        The attempt row stays, marked ``aborted``, with a control event saying
        why: history is append-only, and "this one never started" is exactly
        the kind of thing an operator later needs to see. It simply does not
        count — see the retry budget in :meth:`reap_expired`.

        ``retry_after_seconds`` delays eligibility after transient failures,
        allowing later queued jobs to run while this job's dependency recovers.
        Raises ``ValueError`` when the delay is not finite and nonnegative.
        """
        if not math.isfinite(retry_after_seconds) or retry_after_seconds < 0:
            raise ValueError("claim retry delay must be finite and nonnegative")
        async with self._pool.acquire() as conn, conn.transaction():
            if not await self._lock_live_attempt(conn, attempt_id, lease_generation):
                return False
            released_row = await conn.fetchrow(
                """
                UPDATE agent_attempts
                SET status = $2, finished_at = NOW()
                WHERE id = $1 AND status = 'running'
                  AND ($3::bigint IS NULL OR lease_generation = $3)
                  AND lease_expires_at > clock_timestamp()
                  AND NOT EXISTS (
                        SELECT 1 FROM agent_thread_sandbox_memberships m
                        WHERE m.admitted_job_id = agent_attempts.job_id
                  )
                RETURNING job_id, host_id
                """,
                attempt_id,
                ATTEMPT_ABORTED,
                lease_generation,
            )
            if released_row is None:
                return False
            released = released_row["job_id"]
            # Attempt taken, conversation next, job last — the same order
            # ``transition`` keeps. A release that lands on ``cancelled``
            # pauses an automatic round's goal, which writes the conversation.
            await lock_conversation_by_job(conn, job_id=released)
            # The store's own answer, not the caller's. `agent_job_events.job_id`
            # has no foreign key, so a mismatched (job_id, attempt_id) pair would
            # write a control event into a different job's stream — potentially a
            # different tenant's. The attempt's row is locked above, as every
            # writer of its events locks it first: the batch insert
            # (``_sql/events.py``) relies on that.
            await insert_event(
                conn,
                job_id=released,
                attempt_id=attempt_id,
                event_type=EVENT_ATTEMPT_ABORTED,
                payload={"reason": reason},
            )
            # Fenced on this attempt still being the current one, so a job that
            # has since moved on is never dragged back to `queued`.
            #
            # An owner who cancelled while we held the claim gets `cancelled`,
            # not `queued`. Requeueing them was a dead end: `claim_job` skips
            # queued rows with `cancel_requested`, and the reaper only reaches
            # jobs with a *running* attempt — which this no longer has — so the
            # job sat in `queued` that nothing could ever move again.
            released_state = await conn.fetchval(
                """
                UPDATE agent_jobs
                SET state = CASE WHEN cancel_requested THEN 'cancelled' ELSE 'queued' END,
                    terminal_resume_pending = cancel_requested,
                    -- Cleared only on the way back to the queue. A cancelled
                    -- turn keeps whatever it reported, because that is the
                    -- answer it ended on; the next attempt has to give its own.
                    goal_report_parse = CASE WHEN cancel_requested
                                             THEN goal_report_parse END,
                    goal_report_outcome = CASE WHEN cancel_requested
                                               THEN goal_report_outcome END,
                    current_attempt_id = NULL,
                    claim_retry_at = CASE WHEN cancel_requested OR $3::double precision = 0 THEN NULL
                                         ELSE clock_timestamp() + make_interval(secs => $3) END,
                    updated_at = NOW()
                WHERE id = $1 AND current_attempt_id = $2 AND state = 'running'
                RETURNING state
                """,
                released,
                attempt_id,
                retry_after_seconds,
            )
            # A member this attempt reserved is released with it, as an
            # abandoned activation is. Nothing else clears it once the attempt
            # stops running, and a member still naming the attempt refused
            # every later reservation of its chat and kept its group busy. A
            # group this attempt was restoring is left to the restore release
            # below, which reads this reservation to tell whether it began.
            await conn.execute(
                RELEASE_CLAIM_MEMBERS_SQL,
                attempt_id,
            )
            # All close-attempt paths take locks in attempt -> job -> host
            # order. Previously transition took job -> attempt while this path
            # took attempt -> host -> job, so concurrent finishes and aborts
            # could form a cycle across two jobs. Hung off the guarded attempt
            # UPDATE above, this still runs once and cannot double-count even
            # when the job UPDATE changed no row.
            await release_host_slot(conn, released_row["host_id"])
            # A restore handed back before its container was confirmed leaves
            # the group to its checkpoint for the next claim. It spends one of
            # the group's attempts only if it may have begun: its host reserved
            # the group, or says the restore failed. A claim handed back before
            # that never reached the checkpoint, and counts as no failure.
            restored_state = await release_restore(
                conn,
                attempt_id,
                f"sandbox restore released: {reason}",
                reported_failed=reason == RESTORE_FAILED_RELEASE_REASON,
            )
            if restored_state == "lost":
                # The attempts ran out: this turn and those queued behind it
                # can never run, including the one just put back.
                thread_id = await conn.fetchval(
                    "SELECT thread_id FROM agent_jobs WHERE id = $1", released
                )
                await fail_unrunnable_follow_ups(
                    conn,
                    thread_id=thread_id,
                    detail="not run because the sandbox could not be restored",
                )
                if released_state == QUEUED:
                    # An automatic round failed with them stops its goal now,
                    # as the reaper's does when the attempts run out under it.
                    # Left active with nothing to run, the goal waited for the
                    # stall sweep to pause it as a failure nobody could explain.
                    await goal_after_terminal(
                        conn,
                        job_id=released,
                        thread_id=thread_id,
                        state=FAILED,
                        detail="the automatic round could not run: "
                        "its sandbox could not be restored",
                    )
            if released_state == CANCELLED:
                # The owner's Stop ended the turn before it began, as a cancel
                # in the queue does, and an automatic round stops its goal
                # with it. Left active with nothing to run, the goal was armed
                # again by the scheduling sweep, which queued another round.
                await goal_after_terminal(
                    conn,
                    job_id=released,
                    thread_id=await conn.fetchval(
                        "SELECT thread_id FROM agent_jobs WHERE id = $1", released
                    ),
                    state=CANCELLED,
                    detail="the automatic round was cancelled before it ran",
                )
                # A cancelled parent is a turn boundary like any other
                # terminal outcome: fail any child that cannot preserve
                # continuity in this transaction.
                await fail_discontinuous_follow_ups(conn, parent_job_id=released)
        # Committed: the job's streams read the control event.
        await self._wakes.committed(job_events=(released,))
        return True

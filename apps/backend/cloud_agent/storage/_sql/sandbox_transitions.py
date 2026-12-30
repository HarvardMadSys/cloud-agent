"""The statements repositories write ``agent_sandboxes`` and memberships with.

Each section is named after the module that executes its statements, under the
locks it takes and in the transaction it owns. The ``state`` and
``deletion_state`` changes they make are recorded in
``domain/sandbox_group.py``. The ``_sql`` helpers these are composed from
(``hosts.py``, ``sandbox.py``, ``sandbox_observations.py``) keep their own.
"""

from __future__ import annotations

from cloud_agent.domain.metrics import BackgroundQueue
from cloud_agent.domain.sandbox_deletion import (
    DELETION_RETRY_MAX_ATTEMPTS,
    DELETION_RETRY_WINDOW_SECONDS,
)
from cloud_agent.domain.sandbox_group import DeletionState, GroupState, sql_list
from cloud_agent.storage._sql.accounts import local_access_ended
from cloud_agent.storage._sql.fences import LIVE_ATTEMPT, leased_attempt_sql
from cloud_agent.storage._sql.hosts import UNDELETED_GROUP_SQL
from cloud_agent.storage._sql.mcp_residency import mint_residency_sql
from cloud_agent.storage._sql.queue_figures import queue_figures_sql
from cloud_agent.storage._sql.sandbox import (
    FENCE_START_SQL,
    checkpoint_given_up,
    checkpoint_invalid_reports,
    group_has_live_peer,
    group_is_quiet,
    member_turn_running,
    quiet_idle_deadline,
)
from cloud_agent_shared.interrupted_runs import MAX_INTERRUPTED_IN_A_ROW, RUN_INTERRUPTED

#: A beat extends nothing for a local owner whose access has ended; the host
#: then closes the member, whether or not the termination pass reached it.
_OWNER_ACCESS_ENDED = local_access_ended(
    "(SELECT t.user_id FROM agent_threads t WHERE t.id = m.thread_id)"
)

#: What a ``resident_state`` CASE ends with for a member whose process is gone:
#: one that recorded a native session can restart it.
_CLOSED_RESIDENT_STATE = """WHEN m.native_session_id IS NULL
                          OR m.native_session_id !~ '[^[:space:]]' THEN 'stopped'
                        ELSE 'restarting'"""


def _keeps_container(member: str) -> str:
    """SQL: whether group ``g`` keeps its container when ``member``'s turn ends unadmitted.

    Another member with a context keeps it. So does this member, whose context such
    a turn leaves as it was, once the container was reported running: the host keeps
    it up too, and the chat's next message can be claimed at once. A group still
    ``starting`` may hold a stopped container, so it goes to ``stopping``, and the
    host's next beat records whether the container runs.
    """
    return f"""(
        {group_has_live_peer("g", excluding=member)}
        OR (g.state = {GroupState.RUNNING.sql} AND {group_has_live_peer("g")})
    )"""


# -- repositories/sandbox/ ----------------------------------------------------

SET_ADMIN_ARCHIVED_GROUP_SQL = (
    "UPDATE agent_sandboxes "
    "SET archived_at = CASE WHEN $2 THEN NOW() ELSE NULL END, updated_at = NOW() "
    "WHERE id = $1"
)

#: ``$2`` gives up the archive: the host's discard drops what the request had it pack.
RESUME_ADMIN_DELETION_SQL = """
                    UPDATE agent_sandboxes
                    SET deletion_discard = deletion_discard OR $2,
                        deletion_cleanup_required = deletion_cleanup_required AND NOT $2,
                        deletion_cleanup_archive_key =
                            CASE WHEN NOT $2 THEN deletion_cleanup_archive_key END,
                        deletion_retry_started_at = NOW(),
                        deletion_retry_count = 0,
                        deletion_retry_exhausted_at = NULL, deletion_retry_at = NOW(),
                        deletion_error = NULL, deletion_claim_token = NULL,
                        deletion_claim_expires_at = NULL, updated_at = NOW()
                    WHERE id = $1
                    """

MEMBERS_CONFIRMED_STOPPED_SQL = """
                    UPDATE agent_thread_sandbox_memberships
                    SET resident_state = CASE
                            WHEN native_state = 'lost' THEN 'lost' ELSE 'stopped' END,
                        updated_at = NOW()
                    WHERE sandbox_id = $1
                    """

REQUEST_ADMIN_DELETION_SQL = f"""
                UPDATE agent_sandboxes
                SET state = CASE WHEN $3 THEN {GroupState.STOPPED.sql} ELSE state END,
                    idle_deadline = CASE WHEN $3 THEN NULL ELSE idle_deadline END,
                    stop_requested_at = CASE WHEN $3 THEN NULL ELSE stop_requested_at END,
                    resource_snapshot = CASE WHEN $3 THEN NULL ELSE resource_snapshot END,
                    resource_sampled_at = CASE WHEN $3 THEN NULL ELSE resource_sampled_at END,
                    resource_received_at = CASE WHEN $3 THEN NULL ELSE resource_received_at END,
                    terminal_count = CASE WHEN $3 THEN NULL ELSE terminal_count END,
                    terminal_count_observed_at = CASE WHEN $3 THEN NULL ELSE terminal_count_observed_at END,
                    deletion_state = {DeletionState.PENDING.sql}, deletion_request_id = $2,
                    deletion_requested_at = NOW(), deletion_retry_at = NOW(),
                    deletion_retry_started_at = NOW(), deletion_retry_count = 0,
                    deletion_retry_exhausted_at = NULL,
                    deletion_generation = generation, deletion_container_id = container_id,
                    deletion_last_activity_at = last_activity_at,
                    deletion_claim_token = NULL, deletion_claim_expires_at = NULL,
                    deletion_cleanup_required = FALSE, deletion_cleanup_archive_key = NULL,
                    deletion_discard = $4,
                    deletion_archive_key = NULL, deletion_archive_version_id = NULL,
                    deletion_sha256 = NULL, deletion_composite_sha256 = NULL,
                    deletion_size_bytes = NULL, deletion_error = NULL,
                    updated_at = NOW()
                WHERE id = $1
                """

EXHAUST_SPENT_DELETIONS_SQL = f"""
                WITH spent AS (
                    SELECT * FROM agent_sandboxes
                    WHERE deletion_state IN {sql_list(DeletionState.PENDING, DeletionState.ARCHIVED)}
                      AND deletion_retry_exhausted_at IS NULL
                      AND (
                          deletion_retry_count >= $1
                          OR deletion_retry_count > 0 AND (
                              deletion_retry_started_at IS NULL
                              OR deletion_retry_started_at <= clock_timestamp()
                                  - make_interval(secs => $2)
                          )
                      )
                      AND (deletion_claim_expires_at IS NULL
                           OR deletion_claim_expires_at <= clock_timestamp())
                    ORDER BY deletion_requested_at, id
                    FOR UPDATE SKIP LOCKED
                    LIMIT $3
                )
                UPDATE agent_sandboxes g
                SET deletion_retry_exhausted_at = NOW(), deletion_retry_at = NULL,
                    deletion_claim_token = NULL, deletion_claim_expires_at = NULL,
                    deletion_error = 'Automatic deletion retries stopped. An administrator can resume this request.',
                    updated_at = NOW()
                FROM spent s WHERE g.id = s.id
                RETURNING g.*
                """

#: The deletion requests that are not over.
_OPEN_DELETION_SQL = f"deletion_state IN {sql_list(DeletionState.PENDING, DeletionState.ARCHIVED)}"


def _deletion_still_tried_sql(attempts: str, window: str) -> str:
    """Of an open request: tries and time are left, and the sandbox is still the reviewed one."""
    return f"""deletion_retry_exhausted_at IS NULL
                      AND deletion_retry_count < {attempts}
                      AND (deletion_retry_count = 0
                           OR deletion_retry_started_at > clock_timestamp()
                               - make_interval(secs => {window}))
                      AND generation = deletion_generation
                      AND container_id IS NOT DISTINCT FROM deletion_container_id
                      AND last_activity_at = deletion_last_activity_at"""


_DELETION_RETRY_DUE_SQL = "(deletion_retry_at IS NULL OR deletion_retry_at <= NOW())"
_DELETION_UNCLAIMED_SQL = (
    "(deletion_claim_expires_at IS NULL OR deletion_claim_expires_at <= clock_timestamp())"
)

#: The first claim opens the retry window: the request may have waited long behind others.
CLAIM_DUE_DELETION_SQL = f"""
                WITH due AS (
                    SELECT id FROM agent_sandboxes
                    WHERE {_OPEN_DELETION_SQL}
                      AND {_deletion_still_tried_sql("$3", "$4")}
                      AND {_DELETION_RETRY_DUE_SQL}
                      AND {_DELETION_UNCLAIMED_SQL}
                      AND ($5::boolean IS NULL OR $5 = (
                          deletion_state = {DeletionState.PENDING.sql}
                          AND NOT deletion_discard AND NOT deletion_cleanup_required))
                    ORDER BY deletion_retry_at, deletion_requested_at, id
                    FOR UPDATE SKIP LOCKED LIMIT 1
                )
                UPDATE agent_sandboxes g
                SET deletion_claim_token = $1,
                    deletion_claim_expires_at = clock_timestamp() + make_interval(secs => $2),
                    deletion_retry_started_at = CASE WHEN deletion_retry_count = 0
                        THEN NOW() ELSE deletion_retry_started_at END,
                    deletion_retry_count = deletion_retry_count + 1,
                    updated_at = NOW()
                FROM due WHERE g.id = due.id
                RETURNING g.id, g.user_id, g.origin_thread_id, g.host, g.generation,
                          g.container_id, g.last_activity_at, g.deletion_request_id,
                          g.deletion_state, g.deletion_discard, g.deletion_claim_token,
                          g.deletion_cleanup_required, g.deletion_cleanup_archive_key,
                          g.deletion_archive_key, g.deletion_archive_version_id,
                          g.deletion_sha256, g.deletion_composite_sha256,
                          g.deletion_size_bytes, g.deletion_retry_count,
                          g.deletion_retry_started_at
                """

_DELETION_STILL_TRIED_SQL = _deletion_still_tried_sql(
    str(DELETION_RETRY_MAX_ATTEMPTS), str(DELETION_RETRY_WINDOW_SECONDS)
)

#: Given up are the failed requests, and the open ones that no claim takes any more. An
#: administrator resumes them or asks again. The sweep of deleted chats does so for some.
DELETION_FIGURES_SQL = queue_figures_sql(
    BackgroundQueue.SANDBOX_DELETIONS,
    f"""
    SELECT CASE WHEN {_DELETION_RETRY_DUE_SQL}
                THEN GREATEST(COALESCE(deletion_retry_at, deletion_requested_at),
                              deletion_claim_expires_at)
           END AS due_since,
           ({_DELETION_STILL_TRIED_SQL}) IS NOT TRUE AS given_up
    FROM agent_sandboxes
    WHERE {_OPEN_DELETION_SQL} AND {_DELETION_UNCLAIMED_SQL}
    UNION ALL
    SELECT NULL, TRUE FROM agent_sandboxes WHERE deletion_state = {DeletionState.FAILED.sql}
    """,
)

RECORD_ADMIN_SANDBOX_ARCHIVE_GROUP_SQL = f"""
                UPDATE agent_sandboxes
                SET deletion_state = {DeletionState.ARCHIVED.sql}, deletion_archive_key = $2,
                    deletion_sha256 = $3, deletion_size_bytes = $4,
                    deletion_archive_version_id = $5, deletion_composite_sha256 = $6,
                    deletion_error = NULL, updated_at = NOW()
                WHERE id = $1
                """

RENEW_ADMIN_SANDBOX_DELETION_CLAIM_GROUP_SQL = (
    "UPDATE agent_sandboxes "
    "SET deletion_claim_expires_at=clock_timestamp()+make_interval(secs => $2), "
    "deletion_cleanup_required=deletion_cleanup_required OR $3, "
    "deletion_cleanup_archive_key=CASE WHEN $3 "
    "THEN COALESCE(deletion_cleanup_archive_key,$4) "
    "ELSE deletion_cleanup_archive_key END WHERE id=$1"
)

COMPLETE_ADMIN_DELETION_SQL = f"""
                UPDATE agent_sandboxes
                SET state = {GroupState.LOST.sql}, deletion_state = {DeletionState.DELETED.sql}, deleted_at = NOW(),
                    archived_at = COALESCE(archived_at, NOW()), deletion_error = NULL,
                    idle_deadline = NULL, stop_requested_at = NULL,
                    deletion_retry_at = NULL, deletion_claim_expires_at = NULL,
                    deletion_retry_exhausted_at = NULL,
                    resource_snapshot = NULL, resource_sampled_at = NULL,
                    resource_received_at = NULL, terminal_count = NULL,
                    terminal_count_observed_at = NULL, updated_at = NOW()
                WHERE id = $1
                """

LOSE_GROUP_MEMBERS_SQL = """
                UPDATE agent_thread_sandbox_memberships
                SET native_state = 'lost', context_status = 'lost', resident_state = 'lost',
                    updated_at = NOW()
                WHERE sandbox_id = $1
                """

FAIL_ADMIN_SANDBOX_DELETION_GROUP_SQL = """
                UPDATE agent_sandboxes
                SET deletion_state = CASE WHEN $2 OR $5 THEN deletion_state ELSE 'failed' END,
                    deletion_retry_exhausted_at = CASE WHEN $5 THEN NOW() ELSE NULL END,
                    deletion_error = $3, deletion_claim_token = NULL,
                    deletion_claim_expires_at = NULL,
                    deletion_retry_at = CASE WHEN $2
                        THEN clock_timestamp() + make_interval(secs => $4) END,
                    updated_at = NOW()
                WHERE id = $1
                RETURNING deletion_retry_at
                """

#: An administrator has a lost group wait in its checkpoint again, as after its first hand-over:
#: the failed restores and the reports against the checkpoint are forgotten.
RETURN_LOST_GROUP_TO_CHECKPOINT_SQL = f"""
                UPDATE agent_sandboxes
                SET state = {GroupState.COLD.sql}, restore_attempts = 0,
                    restore_attempt_id = NULL, checkpoint_invalid_reports = '{{}}',
                    last_activity_at = NOW(), last_error = NULL, updated_at = NOW()
                WHERE id = $1 AND state = {GroupState.LOST.sql}
                """

RECORD_TERMINAL_OBSERVATION_GROUP_SQL = f"""
                    UPDATE agent_sandboxes
                    SET terminal_count = $5, terminal_count_observed_at = NOW()
                    WHERE id = $1 AND host = $2 AND generation = $3
                      AND container_id = $4 AND state = {GroupState.RUNNING.sql}
                    RETURNING TRUE
                    """

REQUEST_GROUP_STOP_SQL = (
    f"UPDATE agent_sandboxes SET state = {GroupState.STOPPING.sql}, "
    "stop_requested_at = NOW(), idle_deadline = NULL, updated_at = NOW() WHERE id = $1"
)

MARK_THREAD_SANDBOX_RUNNING_GROUP_AND_MEMBERS_SQL = f"""
                WITH updated_group AS (
                    UPDATE agent_sandboxes g
                    SET state = {GroupState.RUNNING.sql}, container_id = $6, archived_at = NULL,
                        restore_checkpoint_id = NULL, restore_attempts = 0,
                        checkpoint_invalid_reports = '{{}}', restore_attempt_id = NULL,
                        last_activity_at = NOW(), updated_at = NOW()
                    FROM agent_thread_sandbox_memberships m
                    JOIN agent_attempts a ON a.id = m.active_attempt_id
                    JOIN agent_jobs j ON j.id = a.job_id
                    WHERE m.thread_id = $1 AND g.id = m.sandbox_id
                      AND g.generation = $4 AND g.stop_requested_at IS NULL
                      AND {UNDELETED_GROUP_SQL}
                      AND m.activation_generation = $5
                      AND m.active_attempt_id = $2
                      AND (g.container_id IS NULL OR g.container_id = $6)
                      AND {leased_attempt_sql("$2", "$3")}
                      AND j.current_attempt_id = a.id AND j.thread_id = m.thread_id
                    RETURNING g.id
                )
                UPDATE agent_thread_sandbox_memberships m
                SET context_status = $7,
                    resident_state = CASE
                        WHEN m.resident_state = 'live' THEN 'live' ELSE 'starting' END,
                    updated_at = NOW()
                FROM updated_group u
                WHERE m.thread_id = $1 AND m.sandbox_id = u.id
                RETURNING m.thread_id
                """

RECORD_THREAD_SANDBOX_PROCESS_MEMBERS_SQL = f"""
                UPDATE agent_thread_sandbox_memberships m
                SET process_generation = $7, resident_state = 'live', updated_at = NOW()
                FROM agent_sandboxes g, agent_attempts a
                WHERE m.thread_id = $1 AND g.id = m.sandbox_id
                  AND g.generation = $4 AND g.stop_requested_at IS NULL
                  AND {UNDELETED_GROUP_SQL}
                  AND m.activation_generation = $5
                  AND m.residency_generation = $6 AND m.residency_status = 'hot'
                  AND m.residency_lease_expires_at > clock_timestamp()
                  AND m.active_attempt_id = $2
                  AND m.process_generation <= $7
                  AND m.native_state <> 'lost' AND m.context_status <> 'lost'
                  AND (
                      m.process_generation < $7
                      OR m.resident_state IN ('starting', 'restarting', 'live')
                  )
                  AND {leased_attempt_sql("$2", "$3")}
                RETURNING m.thread_id
                """

RECORD_SHARED_THREAD_RESIDENCY_MEMBERS_SQL = f"""
                UPDATE agent_thread_sandbox_memberships m
                SET resident_state = CASE
                        WHEN resident_state = 'live' THEN 'live' ELSE 'starting' END,
                    updated_at = NOW()
                FROM agent_sandboxes g, agent_attempts a
                WHERE m.thread_id = $1 AND m.sandbox_id = $4
                  AND g.id = m.sandbox_id
                  AND m.residency_generation = $5 AND m.residency_status = 'hot'
                  AND m.residency_lease_expires_at > clock_timestamp()
                  AND m.active_attempt_id = $2
                  AND {leased_attempt_sql("$2", "$3")}
                RETURNING m.thread_id
                """

ADMIT_THREAD_SANDBOX_TURN_MEMBERS_SQL = f"""
                UPDATE agent_thread_sandbox_memberships m
                SET admitted_job_id = $7,
                    admitted_at = COALESCE(m.admitted_at, NOW()),
                    updated_at = NOW()
                FROM agent_sandboxes g, agent_attempts a, agent_jobs j, agent_threads t
                WHERE m.thread_id = $1 AND g.id = m.sandbox_id
                  AND t.id = m.thread_id AND t.deleted_at IS NULL
                  AND g.generation = $4 AND g.stop_requested_at IS NULL
                  AND {UNDELETED_GROUP_SQL}
                  AND m.activation_generation = $5
                  AND m.residency_generation = $6 AND m.residency_status = 'hot'
                  AND m.residency_lease_expires_at > clock_timestamp()
                  AND m.active_attempt_id = $2
                  AND {leased_attempt_sql("$2", "$3")}
                  AND j.id = $7 AND j.current_attempt_id = a.id
                  AND j.thread_id = m.thread_id AND j.state = 'running'
                  AND (m.admitted_job_id IS NULL OR m.admitted_job_id = $7)
                RETURNING m.thread_id
                """

ADMIT_THREAD_SANDBOX_TURN_GROUP_SQL = """
                UPDATE agent_sandboxes g
                SET idle_deadline = NULL, last_activity_at = NOW(), updated_at = NOW()
                FROM agent_thread_sandbox_memberships m
                WHERE m.thread_id = $1 AND g.id = m.sandbox_id
                """

SETTLE_THREAD_SANDBOX_MEMBERS_SQL = f"""
                UPDATE agent_thread_sandbox_memberships m
                SET active_attempt_id = NULL, last_settled_job_id = $7,
                    context_status = $8,
                    native_session_id = COALESCE($9, m.native_session_id),
                    native_state = 'ready', resident_state = 'live',
                    last_error = NULL, updated_at = NOW()
                FROM agent_sandboxes g, agent_attempts a
                WHERE m.thread_id = $1 AND g.id = m.sandbox_id
                  AND g.generation = $4
                  AND m.activation_generation = $5
                  AND m.residency_generation = $6 AND m.residency_status = 'hot'
                  AND m.residency_lease_expires_at > clock_timestamp()
                  AND m.active_attempt_id = $2
                  AND m.admitted_job_id = $7
                  AND {leased_attempt_sql("$2", "$3")}
                  AND a.job_id = $7
                RETURNING m.sandbox_id
                """

#: Ends an admitted turn whose agent was cut short, in a chat that has a saved session: the one
#: an earlier turn left, or for the first turn ``$7``. The turn is recorded as settled: the
#: reaper then never queues it again.
INTERRUPT_THREAD_SANDBOX_MEMBERS_SQL = f"""
                UPDATE agent_thread_sandbox_memberships m
                SET active_attempt_id = NULL, last_settled_job_id = a.job_id,
                    context_status = 'restored', resident_state = 'restarting',
                    native_session_id = COALESCE(m.native_session_id, $7), native_state = 'ready',
                    last_error = $6, updated_at = NOW()
                FROM agent_sandboxes g, agent_attempts a
                WHERE m.thread_id = $1 AND g.id = m.sandbox_id
                  AND g.generation = $4 AND g.container_id IS NOT NULL
                  AND {UNDELETED_GROUP_SQL}
                  AND g.state IN {sql_list(GroupState.RUNNING, GroupState.STARTING, GroupState.STOPPING, GroupState.STOPPED)}
                  AND m.activation_generation = $5
                  AND m.active_attempt_id = $2
                  AND m.admitted_job_id = a.job_id
                  AND (
                        (m.last_settled_job_id IS NOT NULL AND m.native_state = 'ready'
                         AND m.native_session_id ~ '[^[:space:]]')
                        OR (m.last_settled_job_id IS NULL AND m.native_state = 'new'
                            AND m.native_session_id IS NULL AND $7::text ~ '[^[:space:]]')
                  )
                  AND m.context_status <> 'lost'
                  AND {leased_attempt_sql("$2", "$3")}
                  AND (
                      SELECT COUNT(*) FILTER (
                          WHERE POSITION('{RUN_INTERRUPTED}' IN COALESCE(latest.detail, '')) > 0
                      )
                      FROM (
                          SELECT j.detail FROM agent_jobs j
                          WHERE j.thread_id = $1 AND j.id <> a.job_id
                            AND j.native_turn_no IS NOT NULL
                          ORDER BY j.turn_no DESC LIMIT {MAX_INTERRUPTED_IN_A_ROW}
                      ) latest
                  ) < {MAX_INTERRUPTED_IN_A_ROW}
                RETURNING m.sandbox_id, a.job_id
                """

SETTLE_THREAD_SANDBOX_GROUP_SQL = f"""
                    UPDATE agent_sandboxes g
                    SET state = {GroupState.RUNNING.sql}, last_activity_at = NOW(),
                        idle_timeout_seconds = $2,
                        idle_deadline = {quiet_idle_deadline("g", "$2")},
                        workspace_epoch = workspace_epoch + 1,
                        published_base_sha = COALESCE(g.published_base_sha, $3),
                        updated_at = NOW()
                    WHERE g.id = $1
                    RETURNING g.workspace_epoch, g.published_base_sha
                    """

#: Whether recorded checkpoint ``c`` ended the last run of group ``g``: the
#: group is stopped, in the container it was taken from, no request that may
#: start that container has been fenced since, and no beat has reported it
#: started again (``SUPERSEDE_CHECKPOINTS_SQL``). A checkpoint without a
#: ``start_seq`` never matches.
CHECKPOINT_ENDED_RUN_SQL = f"""(
    g.id = c.sandbox_id AND g.host = c.host AND g.generation = c.generation
    AND g.container_id = c.container_id AND g.start_seq = c.start_seq
    AND g.state = {GroupState.STOPPED.sql} AND c.state <> 'superseded'
)"""

#: Makes checkpoint ``$2`` the restore point of group ``$1``. Only a checkpoint
#: just recorded (``$3``) replaces another.
RECORD_SANDBOX_CHECKPOINT_GROUP_SQL = f"""
                    UPDATE agent_sandboxes g
                    SET restore_checkpoint_id = c.id, updated_at = NOW()
                    FROM agent_sandbox_checkpoints c
                    WHERE g.id = $1 AND c.id = $2 AND {CHECKPOINT_ENDED_RUN_SQL}
                      AND ($3::boolean OR g.restore_checkpoint_id IS NULL)
                    RETURNING g.id
                    """

ABANDON_THREAD_SANDBOX_MEMBERS_SQL = f"""
                UPDATE agent_thread_sandbox_memberships m
                SET active_attempt_id = NULL,
                    context_status = CASE WHEN $6 THEN 'lost' ELSE m.context_status END,
                    native_state = CASE WHEN $6 THEN 'lost' ELSE m.native_state END,
                    resident_state = CASE
                        WHEN $6 THEN 'lost'
                        {_CLOSED_RESIDENT_STATE}
                    END,
                    last_error = $7, updated_at = NOW()
                FROM agent_sandboxes g, agent_attempts a
                WHERE m.thread_id = $1 AND g.id = m.sandbox_id
                  AND g.generation = $4
                  AND m.activation_generation = $5
                  AND m.active_attempt_id = $2
                  AND (
                        ($6 AND (m.admitted_job_id IS NULL OR m.admitted_job_id = a.job_id))
                        OR (NOT $6 AND m.admitted_job_id IS NULL)
                  )
                  AND a.id = $2 AND a.lease_generation = $3
                RETURNING m.sandbox_id
                """

_INVALID_REPORTS_AFTER_ABANDON = checkpoint_invalid_reports(
    "g", valid=f"(CASE WHEN g.state = {GroupState.RESTORING.sql} THEN $6::boolean END)"
)

ABANDON_THREAD_SANDBOX_GROUP_SQL = f"""
                UPDATE agent_sandboxes g
                SET state = CASE
                        -- A failed restore leaves the group in its checkpoint,
                        -- for another claim, unless that is invalid ($6).
                        WHEN g.state = {GroupState.RESTORING.sql}
                         AND ($3 OR (NOT $6::boolean AND {checkpoint_given_up("g")}))
                        THEN {GroupState.LOST.sql}
                        WHEN g.state = {GroupState.RESTORING.sql} THEN {GroupState.COLD.sql}
                        WHEN $3 AND g.container_id IS NULL THEN {GroupState.LOST.sql}
                        WHEN g.container_id IS NULL THEN {GroupState.PROVISIONING.sql}
                        -- Its host reported the container stopped since the turn began. As a rule
                        -- it is not recorded while a turn runs, so this is only a safeguard.
                        WHEN NOT $3 AND g.state = {GroupState.STOPPED.sql} THEN g.state
                        WHEN g.active_operation_count > 0 OR {member_turn_running("g")} THEN {GroupState.RUNNING.sql}
                        WHEN {_keeps_container("$5")} THEN {GroupState.RUNNING.sql}
                        ELSE {GroupState.STOPPING.sql}
                    END,
                    -- The count of a start its host was never asked for ($7), unless another
                    -- request counted one since.
                    start_seq = CASE
                        WHEN g.container_id IS NOT NULL AND g.start_seq = $7::bigint
                        THEN g.start_seq - 1 ELSE g.start_seq
                    END,
                    last_activity_at = NOW(),
                    idle_timeout_seconds = $2,
                    idle_deadline = CASE
                        WHEN NOT $3 AND g.state = {GroupState.STOPPED.sql} THEN NULL
                        WHEN g.container_id IS NOT NULL
                         AND {group_is_quiet("g")}
                         AND {_keeps_container("$5")}
                        THEN clock_timestamp() + make_interval(secs => $2)
                        ELSE NULL
                    END,
                    restore_attempt_id = CASE
                        WHEN g.state = {GroupState.RESTORING.sql} THEN NULL ELSE g.restore_attempt_id
                    END,
                    checkpoint_invalid_reports = {_INVALID_REPORTS_AFTER_ABANDON},
                    last_error = CASE
                        WHEN $3 OR g.state = {GroupState.RESTORING.sql} THEN $4 ELSE g.last_error
                    END,
                    updated_at = NOW()
                WHERE g.id = $1
                RETURNING g.state
                """

#: Take chat ``$1`` out of group ``$2``, which it alone was in and no turn has ever used. The
#: caller holds both rows. A container on record may hold files, and its host may still have it.
#: What the deletion of the group would silently delete too keeps it, each table named here.
FORGET_UNUSED_MEMBER_SQL = f"""
                DELETE FROM agent_thread_sandbox_memberships m
                USING agent_sandboxes g
                WHERE m.thread_id = $1 AND m.sandbox_id = $2 AND g.id = m.sandbox_id
                  AND g.generation = $3 AND m.activation_generation = $4
                  AND g.container_id IS NULL
                  AND g.origin_thread_id = m.thread_id AND g.restore_checkpoint_id IS NULL
                  AND g.active_operation_count = 0 AND g.stop_requested_at IS NULL
                  AND g.deletion_state = {DeletionState.NONE.sql}
                  AND m.native_state = 'new' AND m.context_status = 'new'
                  AND m.active_attempt_id IS NULL AND m.admitted_job_id IS NULL
                  AND m.last_settled_job_id IS NULL AND m.residency_generation = 0
                  AND m.forked_from_thread_id IS NULL AND m.fork_operation_id IS NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM agent_sandbox_checkpoints c WHERE c.sandbox_id = g.id
                      UNION ALL
                      SELECT 1 FROM agent_sandbox_usage_days d WHERE d.sandbox_id = g.id
                      UNION ALL
                      SELECT 1 FROM agent_superseded_container_removals r WHERE r.sandbox_id = g.id
                      UNION ALL
                      SELECT 1 FROM agent_sandbox_deletion_attempts a WHERE a.sandbox_id = g.id
                      UNION ALL
                      SELECT 1 FROM agent_file_restores f WHERE f.sandbox_id = g.id
                  )
                RETURNING m.thread_id
                """

INSERT_SANDBOX_GROUP_SQL = """
                INSERT INTO agent_sandboxes (
                    id, origin_thread_id, user_id, host, container_name,
                    runtime_id, runtime_version, sandbox_image_digest,
                    execution_profile, resident_slot_capacity, memory_limit,
                    cpu_limit, stop_timeout_seconds, fork_helper_version, disk_limit_mib
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
                """

INSERT_SANDBOX_MEMBERSHIP_SQL = """
                INSERT INTO agent_thread_sandbox_memberships (
                    thread_id, user_id, sandbox_id, resident_slot_id
                ) VALUES ($1, $2, $3, 0)
                """

RESERVE_ACTIVATE_MEMBER_SQL = """
            UPDATE agent_thread_sandbox_memberships
            SET active_attempt_id = $2, activation_generation = $3,
                context_status = $4, resident_state = CASE
                    WHEN resident_state = 'live' THEN resident_state ELSE 'starting' END,
                last_error = NULL, updated_at = NOW()
            WHERE thread_id = $1
            """

RESERVE_ACTIVATE_GROUP_SQL = f"""
            UPDATE agent_sandboxes
            SET state = CASE
                    WHEN state IN {sql_list(GroupState.RUNNING, GroupState.RESTORING)} THEN state
                    ELSE {GroupState.STARTING.sql}
                END,
                {FENCE_START_SQL},
                idle_deadline = NULL, archived_at = NULL,
                last_activity_at = NOW(), updated_at = NOW()
            WHERE id = $1
            """

STOP_ORPHANED_PROVISIONING_GROUP_SQL = f"""
                    UPDATE agent_sandboxes
                    SET state = CASE WHEN $2 THEN {GroupState.STOPPING.sql} ELSE {GroupState.STOPPED.sql} END,
                        idle_deadline = NULL, updated_at = NOW()
                    WHERE id = $1
                    RETURNING state
                    """

STOP_LOST_ONLY_GROUP_SQL = f"""
                    UPDATE agent_sandboxes
                    SET state = CASE
                            WHEN state = {GroupState.LOST.sql} THEN state
                            ELSE {GroupState.STOPPING.sql}
                        END,
                        idle_deadline = NULL, updated_at = NOW()
                    WHERE id = $1
                      AND (state NOT IN {sql_list(GroupState.LOST, GroupState.STOPPING)}
                           OR idle_deadline IS NOT NULL)
                    RETURNING state
                    """

CLEAR_RESOURCE_SAMPLE_SQL = """
                UPDATE agent_sandboxes
                SET resource_snapshot = NULL, resource_sampled_at = NULL,
                    resource_received_at = NULL
                WHERE id = ANY($1::text[])
                """


# -- repositories/session_fork.py ---------------------------------------------

PREPARE_SESSION_FORK_MEMBERS_SQL = """
                UPDATE agent_thread_sandbox_memberships
                SET resident_slot_id = NULL, updated_at = NOW()
                WHERE thread_id IN (
                    SELECT m.thread_id
                    FROM agent_thread_sandbox_memberships m
                    JOIN agent_threads t ON t.id = m.thread_id
                    WHERE m.sandbox_id = $1
                      AND m.resident_slot_id IS NOT NULL
                      AND t.deleted_at IS NOT NULL
                      AND m.resident_state IN ('stopped', 'lost')
                      AND m.residency_status = 'none'
                      AND m.active_attempt_id IS NULL
                      AND m.fork_operation_id IS NULL
                    FOR UPDATE OF m SKIP LOCKED
                )
                """

PREPARE_SESSION_FORK_MEMBERS_2_SQL = """
                INSERT INTO agent_thread_sandbox_memberships (
                    thread_id, user_id, sandbox_id, resident_slot_id,
                    forked_from_thread_id, fork_anchor_job_id, fork_operation_id
                ) VALUES ($1, $2, $3, $4, $5, $6, $7)
                """

#: The sandbox ``$2`` of its own that a Fork of chat ``$3`` gets, like the source's ``$1`` and on its
#: host. Its first start is counted here: the host starts it once, for the Fork.
PREPARE_SESSION_FORK_OWN_GROUP_SQL = """
                INSERT INTO agent_sandboxes (
                    id, origin_thread_id, container_name, start_seq, active_operation_count,
                    user_id, host, runtime_id, runtime_version, sandbox_image_digest,
                    execution_profile, resident_slot_capacity, memory_limit, cpu_limit,
                    stop_timeout_seconds, fork_helper_version, disk_limit_mib,
                    idle_timeout_seconds, workspace_epoch, published_base_sha
                )
                SELECT $2, $3, $4, 1, 1,
                       user_id, host, runtime_id, runtime_version, sandbox_image_digest,
                       execution_profile, resident_slot_capacity, memory_limit, cpu_limit,
                       stop_timeout_seconds, fork_helper_version, disk_limit_mib,
                       idle_timeout_seconds, workspace_epoch, published_base_sha
                FROM agent_sandboxes WHERE id = $1
                """

PREPARE_SESSION_FORK_MEMBERS_3_SQL = """
                UPDATE agent_thread_sandbox_memberships
                SET native_state = 'fork_preparing', fork_operation_id = $2,
                    updated_at = NOW()
                WHERE thread_id = $1
                """

#: Counts no start: the Fork does, once the group's host has answered it. Until then the restore
#: point stays, and the open operation keeps the group from being handed over.
PREPARE_SESSION_FORK_GROUP_SQL = """
                UPDATE agent_sandboxes
                SET active_operation_count = active_operation_count + 1,
                    idle_deadline = NULL, archived_at = NULL,
                    last_activity_at = NOW(), updated_at = NOW()
                WHERE id = $1
                """

ESTABLISH_SESSION_FORK_RESIDENCIES_MEMBERS_SQL = f"""
                    UPDATE agent_thread_sandbox_memberships m
                    SET {mint_residency_sql("$3")},
                        updated_at = NOW()
                    FROM agent_sandboxes g
                    WHERE m.thread_id = $1 AND m.sandbox_id = $2
                      AND g.id = m.sandbox_id AND g.generation = $4
                    RETURNING m.residency_generation AS generation
                    """

ESTABLISH_SESSION_FORK_RESIDENCIES_MEMBERS_2_SQL = """
                UPDATE agent_thread_sandbox_memberships
                SET resident_state = 'restarting', updated_at = NOW()
                WHERE thread_id = $1 AND residency_generation = $2
                  AND fork_operation_id = $3
                """

RECORD_SESSION_FORK_MATERIALIZED_MEMBERS_SQL = """
                UPDATE agent_thread_sandbox_memberships
                SET process_generation = $2, residency_generation = $3,
                    resident_state = 'live', updated_at = NOW()
                WHERE thread_id = $1 AND fork_operation_id = $4
                """

RECORD_SESSION_FORK_MATERIALIZED_GROUP_SQL = f"""
                UPDATE agent_sandboxes
                SET state = {GroupState.RUNNING.sql}, archived_at = NULL,
                    last_activity_at = NOW(), updated_at = NOW()
                WHERE id = $1 AND generation = $2 AND container_id = $3
                """

#: The container of a Fork's own sandbox. A report of the host may have named an earlier one, which
#: a repeated request replaced.
RECORD_SESSION_FORK_OWN_GROUP_SQL = f"""
                UPDATE agent_sandboxes
                SET state = {GroupState.RUNNING.sql}, container_id = $2,
                    last_activity_at = NOW(), updated_at = NOW()
                WHERE id = $1 AND deletion_state = {DeletionState.NONE.sql}
                RETURNING id
                """

FINALIZE_SESSION_FORK_MEMBERS_SQL = """
                    UPDATE agent_thread_sandbox_memberships
                    SET native_session_id = $3, native_state = 'ready',
                        context_status = 'live', process_generation = $4,
                        residency_generation = $5, resident_state = 'live',
                        resident_slot_id = $6, last_settled_job_id = $7,
                        fork_operation_id = NULL, last_error = NULL,
                        updated_at = NOW()
                    WHERE thread_id = $1 AND sandbox_id = $2 AND fork_operation_id = $8
                    """

FINALIZE_SESSION_FORK_MEMBERS_2_SQL = """
                    UPDATE agent_thread_sandbox_memberships
                    SET native_state = 'ready', fork_operation_id = NULL,
                        process_generation = $2, residency_generation = $3,
                        resident_state = 'live', updated_at = NOW()
                    WHERE thread_id = $1 AND fork_operation_id = $4
                    """

FINALIZE_SESSION_FORK_GROUP_SQL = f"""
                    UPDATE agent_sandboxes g
                    SET active_operation_count = GREATEST(active_operation_count - 1, 0),
                        last_activity_at = NOW(),
                        idle_deadline = {quiet_idle_deadline("g", "idle_timeout_seconds", operations=1)},
                        updated_at = NOW()
                    WHERE g.id = $1
                    """

REAP_STALLED_SESSION_FORKS_SOURCE_SQL = f"""
                    UPDATE agent_thread_sandbox_memberships m
                    SET native_state = CASE
                            WHEN context_status = 'lost' THEN 'lost' ELSE 'ready' END,
                        fork_operation_id = NULL,
                        resident_state = CASE
                            WHEN context_status = 'lost' THEN 'lost'
                            {_CLOSED_RESIDENT_STATE}
                        END,
                        last_error = $3, updated_at = NOW()
                    WHERE thread_id = $1 AND fork_operation_id = $2
                    """

#: As above for a Fork that never reached the source's process, whose state stays as it is.
FAIL_UNSTARTED_SESSION_FORK_SOURCE_SQL = """
                    UPDATE agent_thread_sandbox_memberships
                    SET native_state = CASE
                            WHEN context_status = 'lost' THEN 'lost' ELSE 'ready' END,
                        fork_operation_id = NULL, last_error = $3, updated_at = NOW()
                    WHERE thread_id = $1 AND fork_operation_id = $2
                    """

REAP_STALLED_SESSION_FORKS_GROUP_SQL = f"""
                    UPDATE agent_sandboxes g
                    SET active_operation_count = GREATEST(active_operation_count - 1, 0),
                        idle_deadline = {quiet_idle_deadline("g", "idle_timeout_seconds", operations=1)},
                        updated_at = NOW()
                    WHERE id = $1
                    """

#: The own sandbox of a failed Fork. ``$2``: its host has removed it. Otherwise the host may still
#: hold a container, which its next report then names. The sweep of deleted chats' sandboxes
#: finishes the row either way.
END_SESSION_FORK_OWN_GROUP_SQL = f"""
                    UPDATE agent_sandboxes
                    SET state = CASE WHEN $2::boolean THEN {GroupState.LOST.sql}
                                     ELSE {GroupState.PROVISIONING.sql} END,
                        container_id = NULL, idle_deadline = NULL, updated_at = NOW()
                    WHERE id = $1
                    """

REAP_STALLED_SESSION_FORKS_TARGET_SQL = """
                    UPDATE agent_thread_sandbox_memberships
                    SET resident_slot_id = NULL, native_state = 'lost',
                        context_status = 'lost', resident_state = 'lost',
                        fork_operation_id = NULL, last_error = $3, updated_at = NOW()
                    WHERE thread_id = $1 AND fork_operation_id = $2
                    """


# -- repositories/attempt_commands/ -------------------------------------------

CLAIM_COLD_GROUP_FOR_RESTORE_SQL = f"""
                    UPDATE agent_sandboxes
                    SET state = {GroupState.RESTORING.sql}, host = $2, generation = generation + 1,
                        container_id = NULL, restore_attempts = restore_attempts + 1,
                        -- A run the release before recorded set only the attempts to 0.
                        checkpoint_invalid_reports = CASE WHEN restore_attempts = 0
                            THEN '{{}}' ELSE checkpoint_invalid_reports END,
                        idle_deadline = NULL, last_error = NULL, updated_at = NOW()
                    WHERE id = $1 AND state = {GroupState.COLD.sql}
                    """

SET_RESTORE_ATTEMPT_SQL = "UPDATE agent_sandboxes SET restore_attempt_id = $2 WHERE id = $1"

RELEASE_CLAIM_MEMBERS_SQL = f"""
                UPDATE agent_thread_sandbox_memberships m
                SET active_attempt_id = NULL,
                    resident_state = CASE
                        {_CLOSED_RESIDENT_STATE}
                    END,
                    updated_at = NOW()
                FROM agent_sandboxes g
                WHERE m.thread_id = $2 AND m.active_attempt_id = $1 AND g.id = m.sandbox_id
                  AND g.restore_attempt_id IS DISTINCT FROM $1
                """

TRANSITION_MEMBERS_SQL = f"""
                        UPDATE agent_thread_sandbox_memberships m
                        SET context_status = CASE
                                WHEN m.last_settled_job_id IS DISTINCT FROM $1
                                     AND (
                                        m.admitted_job_id = $1
                                        OR g.container_id IS NULL
                                     ) THEN 'lost'
                                ELSE m.context_status
                            END,
                            native_state = CASE
                                WHEN m.last_settled_job_id IS DISTINCT FROM $1
                                     AND (
                                        m.admitted_job_id = $1
                                        OR g.container_id IS NULL
                                     ) THEN 'lost'
                                ELSE m.native_state
                            END,
                            resident_state = CASE
                                WHEN m.last_settled_job_id = $1 THEN m.resident_state
                                WHEN m.admitted_job_id = $1 OR g.container_id IS NULL
                                    THEN 'lost'
                                {_CLOSED_RESIDENT_STATE}
                            END,
                            active_attempt_id = CASE
                                WHEN m.active_attempt_id = $2 THEN NULL
                                ELSE m.active_attempt_id
                            END,
                            admitted_job_id = CASE
                                WHEN m.admitted_job_id = $1 THEN NULL
                                ELSE m.admitted_job_id
                            END,
                            admitted_at = CASE
                                WHEN m.admitted_job_id = $1 THEN NULL
                                ELSE m.admitted_at
                            END,
                            last_error = CASE
                                WHEN m.last_settled_job_id = $1 THEN m.last_error
                                ELSE COALESCE($4, 'retained turn ended before settlement')
                            END,
                            updated_at = NOW()
                        FROM agent_sandboxes g
                        WHERE m.thread_id = $3 AND g.id = m.sandbox_id
                          AND (
                                m.active_attempt_id = $2
                                OR m.admitted_job_id = $1
                          )
                        RETURNING m.context_status, m.sandbox_id,
                                  m.last_settled_job_id = $1 AS settled
                        """

TRANSITION_GROUP_SQL = f"""
                            UPDATE agent_sandboxes g
                            SET state = CASE
                                    WHEN $3 AND g.container_id IS NULL THEN {GroupState.LOST.sql}
                                    -- Its host reported the container stopped before this end.
                                    WHEN NOT $3 AND g.state = {GroupState.STOPPED.sql} THEN g.state
                                    WHEN $2 THEN {GroupState.RUNNING.sql}
                                    WHEN g.active_operation_count > 0 OR {member_turn_running("g")} THEN {GroupState.RUNNING.sql}
                                    WHEN {_keeps_container("$4")} THEN {GroupState.RUNNING.sql}
                                    ELSE {GroupState.STOPPING.sql}
                                END,
                                last_activity_at = NOW(),
                                idle_deadline = CASE
                                    WHEN NOT $3 AND g.state = {GroupState.STOPPED.sql} THEN NULL
                                    WHEN ($2 OR {_keeps_container("$4")})
                                     AND {group_is_quiet("g")}
                                    THEN COALESCE(
                                        g.idle_deadline,
                                        clock_timestamp() + make_interval(secs => g.idle_timeout_seconds)
                                    )
                                    ELSE NULL
                                END,
                                updated_at = NOW()
                            WHERE g.id = $1
                            """

#: Takes the turn ``$1`` and its attempt ``$2`` off a membership, leaving any
#: other turn or attempt it names. Shared by the two reaper statements below.
_END_MEMBER_TURN = """active_attempt_id = CASE
                        WHEN active_attempt_id = $2 THEN NULL
                        ELSE active_attempt_id
                    END,
                    admitted_job_id = CASE
                        WHEN admitted_job_id = $1 THEN NULL
                        ELSE admitted_job_id
                    END,
                    admitted_at = CASE
                        WHEN admitted_job_id = $1 THEN NULL
                        ELSE admitted_at
                    END,"""

REAP_ATTEMPT_MEMBERS_SQL = f"""
                UPDATE agent_thread_sandbox_memberships
                SET native_state = 'lost', context_status = 'lost',
                    resident_state = 'lost',
                    {_END_MEMBER_TURN}
                    last_error = CASE
                        WHEN admitted_job_id = $1
                            THEN 'attempt lease expired after prompt admission'
                        ELSE 'retained activation lease expired'
                    END,
                    updated_at = NOW()
                WHERE thread_id = $3 AND sandbox_id = $4
                  AND last_settled_job_id IS DISTINCT FROM $1
                  AND (active_attempt_id = $2 OR admitted_job_id = $1)
                RETURNING residency_generation
                """

REAP_ATTEMPT_GROUP_SQL = f"""
                    UPDATE agent_sandboxes g
                    SET state = CASE
                            WHEN g.container_id IS NULL THEN {GroupState.LOST.sql}
                            WHEN g.active_operation_count > 0 OR {member_turn_running("g")} THEN {GroupState.RUNNING.sql}
                            WHEN {group_has_live_peer("g")} THEN {GroupState.RUNNING.sql}
                            ELSE {GroupState.STOPPING.sql}
                        END,
                        last_activity_at = NOW(),
                        idle_deadline = CASE
                            WHEN g.container_id IS NOT NULL
                             AND {group_is_quiet("g")}
                             AND {group_has_live_peer("g")}
                            THEN clock_timestamp() + make_interval(
                                secs => g.idle_timeout_seconds
                            )
                            ELSE NULL
                        END,
                        updated_at = NOW()
                    WHERE g.id = $1
                    """

REAP_SETTLED_ATTEMPT_MEMBERS_SQL = f"""
                UPDATE agent_thread_sandbox_memberships
                SET {_END_MEMBER_TURN}
                    last_error = 'job finalization expired after context settlement',
                    updated_at = NOW()
                WHERE thread_id = $3
                  AND last_settled_job_id = $1
                """


# -- repositories/residency.py ------------------------------------------------

#: The attempt ``$3`` under lease
#: generation ``$5`` must be :data:`~cloud_agent.storage._sql.fences.LIVE_ATTEMPT`,
#: the fence every relay reads: a turn that was stopped, or whose host was
#: removed, mints no residency, and so is handed no key.
ESTABLISH_RESIDENCY_MEMBERS_SQL = f"""
                UPDATE agent_thread_sandbox_memberships AS m
                SET {mint_residency_sql("$2")},
                    updated_at = NOW()
                FROM agent_jobs j, agent_attempts a, agent_sandboxes g, agent_threads t
                WHERE m.thread_id = $1 AND m.active_attempt_id = $3
                  AND t.id = m.thread_id AND t.deleted_at IS NULL
                  AND g.id = m.sandbox_id AND g.host = $4
                  AND ($6::text IS NULL OR m.sandbox_id = $6)
                  AND j.thread_id = m.thread_id
                  AND a.id = $3 AND a.lease_generation = $5
                  AND a.job_id = j.id AND a.host_id = $4
                  AND {LIVE_ATTEMPT}
                  AND NOT {local_access_ended("j.user_id")}
                RETURNING m.thread_id, m.sandbox_id,
                          m.residency_generation AS generation,
                          m.residency_status AS status,
                          m.residency_lease_expires_at AS lease_expires_at,
                          m.residency_established_at AS established_at,
                          m.residency_last_active_at AS last_active_at
                """

#: Ends the residencies of a beat whose conversations are archived, once no turn or Fork uses
#: them: the owner is done with such a conversation, so its agent's process ends, and with it the
#: commands the agent left in the background. The beat then finds nothing to extend and reports
#: the residency lost. The generation moves on and the process is recorded as closed, so that a
#: turn sent right after a restore starts a new one and never borrows the one the host is closing.
RELEASE_ARCHIVED_MEMBERS_SQL = f"""
                    UPDATE agent_thread_sandbox_memberships m
                    SET residency_status = 'none',
                        residency_generation = m.residency_generation + 1,
                        residency_last_active_at = NOW(),
                        resident_state = CASE
                            WHEN m.native_state = 'lost' OR m.context_status = 'lost' THEN 'lost'
                            {_CLOSED_RESIDENT_STATE}
                        END,
                        updated_at = NOW()
                    FROM unnest($1::text[], $2::bigint[]) AS beat(thread_id, generation),
                         agent_sandboxes g, agent_threads t
                    WHERE m.thread_id = beat.thread_id
                      AND m.residency_generation = beat.generation
                      AND m.residency_status = 'hot'
                      AND m.active_attempt_id IS NULL AND m.fork_operation_id IS NULL
                      AND g.id = m.sandbox_id AND ($3::text IS NULL OR g.host = $3)
                      AND t.id = m.thread_id AND t.archived_at IS NOT NULL
                    """

#: A mark (:mod:`cloud_agent.storage._sql.residency_ends`) counts only for the generation it was
#: made for, so one left behind never ends the process that came after it.
_MARKED = """(m.residency_ends_at IS NOT NULL
                       AND m.residency_ends_generation IS NOT DISTINCT FROM m.residency_generation)"""


def _marked_until(seconds: str) -> str:
    """SQL: when a marked residency ends. An earlier mark keeps its time."""
    return f"""CASE WHEN {_MARKED} THEN m.residency_ends_at
                             ELSE clock_timestamp() + make_interval(secs => {seconds}) END"""


#: An admitted turn whose owner's access ended is still extended, so that it can be stopped at its
#: own boundary. The beat marks its residency itself: the change that ends it may not come.
EXTEND_MEMBERS_SQL = f"""
                    UPDATE agent_thread_sandbox_memberships m
                    SET residency_lease_expires_at =
                            clock_timestamp() + make_interval(secs => $3),
                        residency_ends_at = CASE
                            WHEN {_OWNER_ACCESS_ENDED} THEN {_marked_until("$5")}
                            ELSE m.residency_ends_at END,
                        residency_ends_generation = CASE
                            WHEN {_OWNER_ACCESS_ENDED} THEN m.residency_generation
                            ELSE m.residency_ends_generation END,
                        residency_last_active_at = NOW()
                    FROM unnest($1::text[], $2::bigint[]) AS beat(thread_id, generation),
                         agent_sandboxes g
                    WHERE m.thread_id = beat.thread_id
                      AND m.residency_generation = beat.generation
                      AND m.residency_status = 'hot'
                      AND m.residency_lease_expires_at > clock_timestamp()
                      AND g.id = m.sandbox_id AND ($4::text IS NULL OR g.host = $4)
                      AND (NOT {_MARKED} OR m.residency_ends_at > clock_timestamp())
                      AND (NOT {_OWNER_ACCESS_ENDED}
                           OR (m.active_attempt_id IS NOT NULL AND m.admitted_job_id IS NOT NULL))
                    RETURNING m.thread_id, m.residency_generation
                    """

RELEASE_RESIDENCY_MEMBERS_SQL = """
                UPDATE agent_thread_sandbox_memberships m
                SET residency_status = 'none', residency_last_active_at = NOW()
                FROM agent_sandboxes g
                WHERE m.thread_id = $1 AND m.residency_generation = $2
                  AND m.residency_status <> 'none'
                  AND g.id = m.sandbox_id AND ($3::text IS NULL OR g.host = $3)
                RETURNING m.thread_id, m.residency_generation AS generation, g.host
                """

RELEASE_SHARED_RESIDENCY_IF_QUIESCENT_MEMBERS_SQL = """
                UPDATE agent_thread_sandbox_memberships m
                SET residency_status = 'none', residency_last_active_at = NOW()
                FROM agent_sandboxes g
                WHERE m.thread_id = $1 AND m.residency_generation = $2
                  AND m.sandbox_id = $4 AND g.id = m.sandbox_id AND g.host = $3
                  AND m.residency_status <> 'none'
                  AND m.process_generation <= $5
                  AND m.resident_state IN ('stopped', 'lost')
                  AND m.active_attempt_id IS NULL
                  AND g.active_operation_count = 0
                RETURNING m.thread_id
                """

#: The page is cut before the groups are joined: joined first, the planner may
#: read every group, since it cannot estimate a comparison with
#: ``clock_timestamp()``. No index orders the hot set by expiry, because a
#: renewal that changed an indexed column could not update in place.
REAP_EXPIRED_RESIDENCIES_MEMBERS_SQL = """
                WITH expired AS (
                    SELECT m.thread_id, m.sandbox_id
                    FROM agent_thread_sandbox_memberships m
                    WHERE m.residency_status = 'hot'
                      AND m.residency_lease_expires_at <= clock_timestamp()
                    ORDER BY m.residency_lease_expires_at, m.thread_id
                    LIMIT $1
                    FOR UPDATE OF m SKIP LOCKED
                )
                UPDATE agent_thread_sandbox_memberships m
                SET residency_status = 'none'
                FROM expired
                JOIN agent_sandboxes g ON g.id = expired.sandbox_id
                WHERE m.thread_id = expired.thread_id
                RETURNING m.thread_id, m.residency_generation AS generation, g.host
                """


# -- repositories/compute/move_out.py -----------------------------------------

LOSE_RECLAIMED_GROUP_SQL = f"""UPDATE agent_sandboxes
                   SET state={GroupState.LOST.sql}, idle_deadline=NULL, stop_requested_at=NULL,
                       last_error='the server holding this sandbox was reclaimed by its provider',
                       updated_at=NOW() WHERE id=$1"""

# -- repositories/residency.py and _sql/residency_ends.py -----------------------


def _bound_to_a_stale(bindings: str, connection_column: str, connections: str) -> str:
    """Membership ``m``'s process runs on an older state of a connection, or on a dead one.

    ``$2`` names one connection, or is null for all of them.
    """
    return f"""EXISTS (
        SELECT 1 FROM {bindings} b
        WHERE b.thread_id = m.thread_id AND b.residency_generation = m.residency_generation
          AND ($2::text IS NULL OR b.{connection_column} = $2)
          AND NOT EXISTS (
              SELECT 1 FROM {connections} c
              WHERE c.id = b.{connection_column} AND c.deleted_at IS NULL AND c.enabled
                AND c.credential_revision = b.credential_revision
          )
    )"""


_STALE = f"""({
    _bound_to_a_stale(
        "agent_model_connection_residencies", "connection_id", "agent_model_connections"
    )
} OR {
    _bound_to_a_stale(
        "agent_operator_connection_residencies",
        "operator_connection_id",
        "agent_operator_model_connections",
    )
})"""

#: The chats whose residency ``$2`` left behind and nobody has ended yet: the next ``$1`` after
#: ``$3``.
STALE_THREADS_SQL = f"""
                SELECT m.thread_id FROM agent_thread_sandbox_memberships m
                WHERE m.residency_status = 'hot' AND NOT {_MARKED} AND {_STALE}
                  AND m.thread_id > $3
                ORDER BY m.thread_id
                LIMIT $1
                """


def _mark_members(which: str) -> str:
    """Mark the residencies of admitted turns; a second change gives none of them longer."""
    return f"""
                UPDATE agent_thread_sandbox_memberships m
                SET residency_ends_at = {_marked_until("$3")},
                    residency_ends_generation = m.residency_generation
                FROM agent_jobs j, agent_sandboxes g
                WHERE m.thread_id = ANY($1::text[]) AND m.residency_status = 'hot'
                  AND g.id = m.sandbox_id
                  AND j.id = m.admitted_job_id AND j.state = 'running'
                  AND j.current_attempt_id = m.active_attempt_id
                  AND {which}
                RETURNING m.thread_id, j.id AS job_id, m.active_attempt_id AS attempt_id, g.host
                """


def _release_unmarked(which: str) -> str:
    """Release the residencies that are not marked: the ones that serve no admitted turn."""
    return f"""
                UPDATE agent_thread_sandbox_memberships m
                SET residency_status = 'none', residency_last_active_at = NOW()
                FROM agent_sandboxes g
                WHERE m.thread_id = ANY($1::text[]) AND m.residency_status = 'hot'
                  AND NOT {_MARKED} AND g.id = m.sandbox_id
                  AND {which}
                RETURNING m.thread_id, m.residency_generation AS generation, g.host
                """


#: ``$2`` is null: every residency of these chats, whatever it runs on.
_ANY = "$2::text IS NULL"
MARK_MEMBERS_SQL = _mark_members(_ANY)
MARK_STALE_MEMBERS_SQL = _mark_members(_STALE)
RELEASE_MEMBERS_SQL = _release_unmarked(_ANY)
RELEASE_STALE_MEMBERS_SQL = _release_unmarked(_STALE)

#: Releases marked residencies whose turn has ended or whose time is over. The generation moves
#: on, so that the chat's next turn starts a new process and never borrows this one.
RELEASE_DUE_MEMBERS_SQL = f"""
                WITH due AS (
                    SELECT m.thread_id FROM agent_thread_sandbox_memberships m
                    WHERE {_MARKED} AND m.residency_status = 'hot'
                      AND ($1::text IS NULL OR m.thread_id = $1)
                      AND (m.active_attempt_id IS NULL
                           OR m.residency_ends_at <= clock_timestamp())
                    ORDER BY m.thread_id
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE agent_thread_sandbox_memberships m
                SET residency_status = 'none',
                    residency_generation = m.residency_generation + 1,
                    residency_last_active_at = NOW(),
                    resident_state = CASE
                        WHEN m.active_attempt_id IS NOT NULL OR m.resident_state <> 'live'
                            THEN m.resident_state
                        {_CLOSED_RESIDENT_STATE}
                    END,
                    updated_at = NOW()
                FROM due WHERE m.thread_id = due.thread_id
                """

#: Whether the marked residency is over: released, or followed by another.
_MARKED_ONE_ENDED = """(m.residency_status = 'none'
                       OR m.residency_ends_generation <> m.residency_generation)"""

#: The processes of marked residencies that are over, which their hosts still have to close.
PROCESSES_TO_CLOSE_SQL = f"""
                SELECT m.thread_id, m.residency_ends_generation AS generation, g.host
                FROM agent_thread_sandbox_memberships m
                JOIN agent_sandboxes g ON g.id = m.sandbox_id
                WHERE m.residency_ends_at IS NOT NULL AND {_MARKED_ONE_ENDED}
                  AND ($1::text IS NULL OR m.thread_id = $1)
                """

CLEAR_MARKS_MEMBERS_SQL = f"""
                UPDATE agent_thread_sandbox_memberships m
                SET residency_ends_at = NULL, residency_ends_generation = NULL
                FROM unnest($1::text[], $2::bigint[]) AS closed(thread_id, generation)
                WHERE m.thread_id = closed.thread_id
                  AND m.residency_ends_generation = closed.generation AND {_MARKED_ONE_ENDED}
                """

#: The deleted chats that still have a place in the sandbox of turn ``$1``, which nothing works in.
DELETED_MEMBERS_SQL = """
                SELECT m.thread_id, m.residency_generation AS generation, g.host
                FROM agent_jobs j
                JOIN agent_thread_sandbox_memberships own ON own.thread_id = j.thread_id
                JOIN agent_sandboxes g ON g.id = own.sandbox_id
                JOIN agent_thread_sandbox_memberships m ON m.sandbox_id = g.id
                JOIN agent_threads t ON t.id = m.thread_id
                WHERE j.id = $1 AND t.deleted_at IS NOT NULL
                  AND m.resident_slot_id IS NOT NULL
                  AND m.resident_state NOT IN ('stopped', 'lost')
                  AND m.residency_status = 'none'
                  AND m.active_attempt_id IS NULL
                ORDER BY m.thread_id
                """

#: The host has no process of residency ``$2`` of deleted chat ``$1`` any more.
DELETED_MEMBER_CLOSED_SQL = """
                UPDATE agent_thread_sandbox_memberships m
                SET resident_state = 'stopped', updated_at = NOW()
                FROM agent_threads t
                WHERE m.thread_id = $1 AND m.residency_generation = $2
                  AND t.id = m.thread_id AND t.deleted_at IS NOT NULL
                  AND m.resident_state NOT IN ('stopped', 'lost')
                  AND m.residency_status = 'none'
                  AND m.active_attempt_id IS NULL
                """

STOPPING_TURNS_SQL = f"""
                SELECT m.thread_id, m.active_attempt_id AS attempt_id, g.host
                FROM agent_thread_sandbox_memberships m
                JOIN agent_sandboxes g ON g.id = m.sandbox_id
                WHERE {_MARKED} AND m.residency_ends_at > clock_timestamp()
                  AND m.residency_status = 'hot'
                  AND m.active_attempt_id IS NOT NULL
                """

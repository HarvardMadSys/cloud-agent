"""Sandboxes, their events, checkpoints and deletions, forks and memberships.

Part of revision ``0141_schema_baseline``, which runs these statements in
order. A database at that revision already holds them, so they are never
edited: a change to the schema is a new revision.
"""

#: The sandboxes tables, each followed by its indexes.
STATEMENTS: tuple[str, ...] = (
    r"""
    CREATE TABLE agent_sandboxes (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        origin_thread_id TEXT NOT NULL,
        generation BIGINT DEFAULT 1 NOT NULL,
        host TEXT NOT NULL,
        container_id TEXT,
        container_name TEXT NOT NULL,
        runtime_id TEXT NOT NULL,
        runtime_version TEXT,
        sandbox_image_digest TEXT,
        execution_profile TEXT NOT NULL,
        memory_limit TEXT DEFAULT '4g' NOT NULL,
        cpu_limit TEXT DEFAULT '2' NOT NULL,
        stop_timeout_seconds INTEGER DEFAULT 10 NOT NULL,
        state TEXT DEFAULT 'provisioning' NOT NULL,
        last_activity_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        idle_deadline TIMESTAMPTZ,
        idle_timeout_seconds DOUBLE PRECISION DEFAULT 1800 NOT NULL,
        active_operation_count INTEGER DEFAULT 0 NOT NULL,
        resident_slot_capacity INTEGER DEFAULT 8 NOT NULL,
        workspace_epoch BIGINT DEFAULT 0 NOT NULL,
        published_base_sha TEXT,
        last_error TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        fork_helper_version TEXT,
        resource_snapshot JSONB,
        resource_sampled_at TIMESTAMPTZ,
        resource_received_at TIMESTAMPTZ,
        terminal_count INTEGER,
        terminal_count_observed_at TIMESTAMPTZ,
        stop_requested_at TIMESTAMPTZ,
        disk_limit_mib INTEGER DEFAULT 0 NOT NULL,
        archived_at TIMESTAMPTZ,
        deletion_state TEXT DEFAULT 'none' NOT NULL,
        deletion_request_id TEXT,
        deletion_requested_at TIMESTAMPTZ,
        deletion_generation BIGINT,
        deletion_container_id TEXT,
        deletion_last_activity_at TIMESTAMPTZ,
        deletion_claim_token TEXT,
        deletion_claim_expires_at TIMESTAMPTZ,
        deletion_retry_at TIMESTAMPTZ,
        deletion_cleanup_required BOOLEAN DEFAULT false NOT NULL,
        deletion_cleanup_archive_key TEXT,
        deletion_archive_key TEXT,
        deletion_archive_version_id TEXT,
        deletion_sha256 TEXT,
        deletion_size_bytes BIGINT,
        deletion_error TEXT,
        deleted_at TIMESTAMPTZ,
        deletion_discard BOOLEAN DEFAULT false NOT NULL,
        start_seq BIGINT DEFAULT 0 NOT NULL,
        restore_checkpoint_id TEXT,
        restore_attempts INTEGER DEFAULT 0 NOT NULL,
        restore_attempt_id BIGINT,
        deletion_retry_started_at TIMESTAMPTZ,
        deletion_retry_count INTEGER DEFAULT 0 NOT NULL,
        deletion_retry_exhausted_at TIMESTAMPTZ,
        CONSTRAINT agent_sandboxes_active_operation_count_check CHECK (active_operation_count >= 0),
        CONSTRAINT agent_sandboxes_deletion_retry_count_check CHECK (deletion_retry_count BETWEEN 0 AND 8),
        CONSTRAINT agent_sandboxes_deletion_sha256_check CHECK (deletion_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT agent_sandboxes_deletion_size_bytes_check CHECK (deletion_size_bytes > 0),
        CONSTRAINT agent_sandboxes_deletion_state_check CHECK (deletion_state IN ('none', 'pending', 'archived', 'deleted', 'failed')),
        CONSTRAINT agent_sandboxes_disk_limit_mib_check CHECK (disk_limit_mib BETWEEN 0 AND 16777216),
        CONSTRAINT agent_sandboxes_execution_profile_check CHECK (execution_profile IN ('trusted-v1', 'untrusted-kata-v1')),
        CONSTRAINT agent_sandboxes_fork_helper_version_check CHECK ((fork_helper_version IS NULL) OR (length(fork_helper_version) BETWEEN 1 AND 32)),
        CONSTRAINT agent_sandboxes_generation_check CHECK (generation > 0),
        CONSTRAINT agent_sandboxes_idle_timeout_seconds_check CHECK (idle_timeout_seconds > (0)::double precision),
        CONSTRAINT agent_sandboxes_resident_slot_capacity_check CHECK (resident_slot_capacity BETWEEN 2 AND 128),
        CONSTRAINT agent_sandboxes_restore_attempts_check CHECK (restore_attempts >= 0),
        CONSTRAINT agent_sandboxes_start_seq_check CHECK (start_seq >= 0),
        CONSTRAINT agent_sandboxes_state_check CHECK (state IN ('provisioning', 'starting', 'running', 'stopping', 'stopped', 'lost', 'cold', 'restoring')),
        CONSTRAINT agent_sandboxes_stop_timeout_seconds_check CHECK (stop_timeout_seconds BETWEEN 1 AND 300),
        CONSTRAINT agent_sandboxes_terminal_count_check CHECK (terminal_count >= 0),
        CONSTRAINT agent_sandboxes_workspace_epoch_check CHECK (workspace_epoch >= 0),
        CONSTRAINT ck_agent_sandbox_deletion_receipt CHECK (
    CASE
        WHEN (deletion_state = 'archived') THEN ((NOT deletion_discard) AND (deletion_archive_key IS NOT NULL) AND (deletion_sha256 IS NOT NULL) AND (deletion_size_bytes IS NOT NULL))
        WHEN ((deletion_state = 'deleted') AND deletion_discard) THEN ((deletion_archive_key IS NULL) AND (deletion_sha256 IS NULL) AND (deletion_size_bytes IS NULL))
        WHEN (deletion_state = 'deleted') THEN ((deletion_archive_key IS NOT NULL) AND (deletion_sha256 IS NOT NULL) AND (deletion_size_bytes IS NOT NULL))
        ELSE true
    END),
        CONSTRAINT ck_agent_sandboxes_restore_source CHECK ((state <> ALL (ARRAY['cold', 'restoring'])) OR (restore_checkpoint_id IS NOT NULL)),
        CONSTRAINT sandbox_resource_snapshot_object CHECK ((resource_snapshot IS NULL) OR (jsonb_typeof(resource_snapshot) = 'object')),
        CONSTRAINT sandbox_resource_snapshot_times CHECK (((resource_snapshot IS NULL) = (resource_sampled_at IS NULL)) AND ((resource_snapshot IS NULL) = (resource_received_at IS NULL))),
        CONSTRAINT agent_sandboxes_container_id_key UNIQUE (container_id),
        CONSTRAINT agent_sandboxes_container_name_key UNIQUE (container_name),
        CONSTRAINT agent_sandboxes_deletion_request_id_key UNIQUE (deletion_request_id),
        CONSTRAINT agent_sandboxes_origin_thread_id_key UNIQUE (origin_thread_id),
        CONSTRAINT agent_sandboxes_pkey PRIMARY KEY (id),
        CONSTRAINT uq_agent_sandboxes_owner UNIQUE (id, user_id),
        CONSTRAINT agent_sandboxes_restore_attempt_id_fkey FOREIGN KEY (restore_attempt_id) REFERENCES agent_attempts(id) ON DELETE SET NULL,
        CONSTRAINT fk_agent_sandboxes_origin_thread_owner FOREIGN KEY (origin_thread_id, user_id) REFERENCES agent_threads(id, user_id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_sandboxes_deletion_due ON agent_sandboxes (deletion_retry_at, deletion_requested_at) WHERE deletion_state = ANY (ARRAY['pending', 'archived'])
    """,
    r"""
    CREATE INDEX idx_agent_sandboxes_host_state ON agent_sandboxes (host, state)
    """,
    r"""
    CREATE INDEX idx_agent_sandboxes_idle ON agent_sandboxes (idle_deadline) WHERE (state = 'running') AND (active_operation_count = 0)
    """,
    r"""
    CREATE INDEX idx_agent_sandboxes_owner ON agent_sandboxes (user_id)
    """,
    r"""
    CREATE INDEX idx_agent_sandboxes_restorable ON agent_sandboxes (state) WHERE state = ANY (ARRAY['cold', 'restoring'])
    """,
    r"""
    CREATE TABLE agent_sandbox_events (
        id BIGSERIAL,
        sandbox_id TEXT NOT NULL,
        generation BIGINT NOT NULL,
        event_type TEXT NOT NULL,
        from_state TEXT,
        to_state TEXT,
        source TEXT NOT NULL,
        actor_id TEXT,
        details JSONB DEFAULT '{}'::jsonb NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_sandbox_events_details_check CHECK (jsonb_typeof(details) = 'object'),
        CONSTRAINT agent_sandbox_events_event_type_check CHECK (char_length(event_type) BETWEEN 1 AND 128),
        CONSTRAINT agent_sandbox_events_generation_check CHECK (generation > 0),
        CONSTRAINT agent_sandbox_events_source_check CHECK (source IN ('system', 'admin', 'host', 'migration')),
        CONSTRAINT agent_sandbox_events_pkey PRIMARY KEY (id),
        CONSTRAINT agent_sandbox_events_sandbox_id_fkey FOREIGN KEY (sandbox_id) REFERENCES agent_sandboxes(id) ON DELETE RESTRICT
    )
    """,
    r"""
    CREATE INDEX idx_agent_sandbox_events_sandbox ON agent_sandbox_events (sandbox_id, id DESC)
    """,
    r"""
    CREATE UNIQUE INDEX uq_agent_sandbox_events_incident ON agent_sandbox_events (sandbox_id, ((details ->> 'incident_id'))) WHERE starts_with(event_type, 'incident.')
    """,
    r"""
    CREATE TABLE agent_sandbox_checkpoints (
        id TEXT NOT NULL,
        sandbox_id TEXT NOT NULL,
        generation BIGINT NOT NULL,
        host TEXT NOT NULL,
        container_id TEXT NOT NULL,
        base_image TEXT NOT NULL,
        runtime_id TEXT NOT NULL,
        runtime_version TEXT,
        object_key TEXT NOT NULL,
        object_version_id TEXT,
        sha256 TEXT NOT NULL,
        size_bytes BIGINT NOT NULL,
        new_layer_bytes BIGINT NOT NULL,
        layer_count INTEGER NOT NULL,
        members JSONB DEFAULT '[]'::jsonb NOT NULL,
        durations_ms JSONB DEFAULT '{}'::jsonb NOT NULL,
        format_version INTEGER NOT NULL,
        state TEXT DEFAULT 'reported' NOT NULL,
        captured_at TIMESTAMPTZ NOT NULL,
        recorded_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        start_seq BIGINT,
        CONSTRAINT agent_sandbox_checkpoints_format_version_check CHECK (format_version > 0),
        CONSTRAINT agent_sandbox_checkpoints_generation_check CHECK (generation > 0),
        CONSTRAINT agent_sandbox_checkpoints_id_check CHECK (id ~ '^[0-9a-f]{32}$'),
        CONSTRAINT agent_sandbox_checkpoints_layer_count_check CHECK (layer_count > 0),
        CONSTRAINT agent_sandbox_checkpoints_new_layer_bytes_check CHECK (new_layer_bytes >= 0),
        CONSTRAINT agent_sandbox_checkpoints_sha256_check CHECK (sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT agent_sandbox_checkpoints_size_bytes_check CHECK (size_bytes > 0),
        CONSTRAINT agent_sandbox_checkpoints_start_seq_check CHECK (start_seq >= 0),
        CONSTRAINT agent_sandbox_checkpoints_state_check CHECK (state IN ('reported', 'verified', 'superseded', 'deleted')),
        CONSTRAINT agent_sandbox_checkpoints_pkey PRIMARY KEY (id),
        CONSTRAINT agent_sandbox_checkpoints_sandbox_id_fkey FOREIGN KEY (sandbox_id) REFERENCES agent_sandboxes(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_sandbox_checkpoints_latest ON agent_sandbox_checkpoints (sandbox_id, captured_at DESC)
    """,
    r"""
    CREATE TABLE agent_sandbox_deletion_attempts (
        correlation_id UUID NOT NULL,
        sandbox_id TEXT NOT NULL,
        request_id TEXT NOT NULL,
        host_id TEXT NOT NULL,
        attempt_number INTEGER NOT NULL,
        stage TEXT NOT NULL,
        outcome TEXT NOT NULL,
        failure_code TEXT,
        sandbox_manager_status SMALLINT,
        retry_class TEXT,
        retry_scheduled BOOLEAN,
        cleanup_outcome TEXT DEFAULT 'not_required' NOT NULL,
        started_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        finished_at TIMESTAMPTZ,
        CONSTRAINT agent_sandbox_deletion_attempts_attempt_number_check CHECK (attempt_number > 0),
        CONSTRAINT agent_sandbox_deletion_attempts_check CHECK (((outcome = 'running') AND (finished_at IS NULL)) OR ((outcome <> 'running') AND (finished_at IS NOT NULL))),
        CONSTRAINT agent_sandbox_deletion_attempts_check1 CHECK ((failure_code IS NULL) = (retry_class IS NULL)),
        CONSTRAINT agent_sandbox_deletion_attempts_check2 CHECK ((outcome <> 'retrying') OR (retry_scheduled IS TRUE)),
        CONSTRAINT agent_sandbox_deletion_attempts_check3 CHECK ((outcome <> 'failed') OR (retry_scheduled IS FALSE)),
        CONSTRAINT agent_sandbox_deletion_attempts_cleanup_outcome_check CHECK (cleanup_outcome IN ('not_required', 'pending', 'acknowledged', 'unconfirmed')),
        CONSTRAINT agent_sandbox_deletion_attempts_failure_code_check CHECK ((failure_code IS NULL) OR (failure_code ~ '^[a-z][a-z0-9_]{0,63}$')),
        CONSTRAINT agent_sandbox_deletion_attempts_outcome_check CHECK (outcome IN ('running', 'retrying', 'succeeded', 'failed', 'lease_expired')),
        CONSTRAINT agent_sandbox_deletion_attempts_retry_class_check CHECK ((retry_class IS NULL) OR (retry_class IN ('transient', 'permanent', 'operator_action'))),
        CONSTRAINT agent_sandbox_deletion_attempts_sandbox_manager_status_check CHECK ((sandbox_manager_status IS NULL) OR (sandbox_manager_status BETWEEN 100 AND 599)),
        CONSTRAINT agent_sandbox_deletion_attempts_stage_check CHECK (stage IN ('sandbox_manager_resolution', 'stop_verification', 'archive_prepare', 'upload_authorization', 'archive_upload', 'archive_verification', 'durable_receipt', 'container_removal', 'database_finalization', 'discard_container_removal', 'discard_receipt_validation', 'cleanup_claim_renewal', 'cleanup_abort')),
        CONSTRAINT agent_sandbox_deletion_attempts_pkey PRIMARY KEY (correlation_id),
        CONSTRAINT agent_sandbox_deletion_attempts_request_id_attempt_number_key UNIQUE (request_id, attempt_number),
        CONSTRAINT agent_sandbox_deletion_attempts_sandbox_id_fkey FOREIGN KEY (sandbox_id) REFERENCES agent_sandboxes(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_sandbox_deletion_attempts_recent ON agent_sandbox_deletion_attempts (sandbox_id, started_at DESC)
    """,
    r"""
    CREATE TABLE agent_sandbox_usage_days (
        sandbox_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        day DATE NOT NULL,
        measured_seconds DOUBLE PRECISION DEFAULT 0 NOT NULL,
        cpu_core_seconds DOUBLE PRECISION DEFAULT 0 NOT NULL,
        memory_byte_seconds DOUBLE PRECISION DEFAULT 0 NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_sandbox_usage_days_cpu_core_seconds_check CHECK (cpu_core_seconds >= (0)::double precision),
        CONSTRAINT agent_sandbox_usage_days_measured_seconds_check CHECK (measured_seconds >= (0)::double precision),
        CONSTRAINT agent_sandbox_usage_days_memory_byte_seconds_check CHECK (memory_byte_seconds >= (0)::double precision),
        CONSTRAINT agent_sandbox_usage_days_pkey PRIMARY KEY (sandbox_id, day),
        CONSTRAINT fk_agent_sandbox_usage_days_owner FOREIGN KEY (sandbox_id, user_id) REFERENCES agent_sandboxes(id, user_id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_sandbox_usage_days_owner ON agent_sandbox_usage_days (user_id, day)
    """,
    r"""
    CREATE TABLE agent_session_forks (
        id TEXT NOT NULL,
        generation BIGINT DEFAULT 1 NOT NULL,
        user_id TEXT NOT NULL,
        idempotency_key TEXT NOT NULL,
        sandbox_id TEXT NOT NULL,
        sandbox_generation BIGINT NOT NULL,
        container_id TEXT NOT NULL,
        runtime_id TEXT NOT NULL,
        runtime_version TEXT,
        source_thread_id TEXT NOT NULL,
        source_job_id TEXT NOT NULL,
        source_native_session_id TEXT NOT NULL,
        source_activation_generation BIGINT NOT NULL,
        target_thread_id TEXT NOT NULL,
        target_native_session_id TEXT,
        target_anchor_job_id TEXT,
        target_resident_slot_id INTEGER,
        source_residency_generation BIGINT,
        target_residency_generation BIGINT,
        source_process_generation BIGINT,
        target_process_generation BIGINT,
        state TEXT DEFAULT 'preparing' NOT NULL,
        host_receipt JSONB,
        last_error TEXT,
        coordinator_token TEXT,
        coordinator_lease_expires_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        completed_at TIMESTAMPTZ,
        CONSTRAINT agent_session_forks_generation_check CHECK (generation > 0),
        CONSTRAINT agent_session_forks_sandbox_generation_check CHECK (sandbox_generation > 0),
        CONSTRAINT agent_session_forks_source_activation_generation_check CHECK (source_activation_generation >= 0),
        CONSTRAINT agent_session_forks_source_process_generation_check CHECK (source_process_generation > 0),
        CONSTRAINT agent_session_forks_source_residency_generation_check CHECK (source_residency_generation > 0),
        CONSTRAINT agent_session_forks_state_check CHECK (state IN ('preparing', 'materialized', 'ready', 'failed')),
        CONSTRAINT agent_session_forks_target_process_generation_check CHECK (target_process_generation > 0),
        CONSTRAINT agent_session_forks_target_residency_generation_check CHECK (target_residency_generation > 0),
        CONSTRAINT agent_session_forks_target_resident_slot_id_check CHECK (target_resident_slot_id >= 0),
        CONSTRAINT agent_session_forks_pkey PRIMARY KEY (id),
        CONSTRAINT agent_session_forks_target_thread_id_key UNIQUE (target_thread_id),
        CONSTRAINT uq_agent_session_forks_idempotency UNIQUE (user_id, idempotency_key),
        CONSTRAINT fk_agent_session_forks_sandbox_owner FOREIGN KEY (sandbox_id, user_id) REFERENCES agent_sandboxes(id, user_id),
        CONSTRAINT fk_agent_session_forks_source_job FOREIGN KEY (source_thread_id, source_job_id) REFERENCES agent_jobs(thread_id, id),
        CONSTRAINT fk_agent_session_forks_source_thread_owner FOREIGN KEY (source_thread_id, user_id) REFERENCES agent_threads(id, user_id),
        CONSTRAINT fk_agent_session_forks_target_anchor FOREIGN KEY (target_thread_id, target_anchor_job_id) REFERENCES agent_jobs(thread_id, id),
        CONSTRAINT fk_agent_session_forks_target_thread_owner FOREIGN KEY (target_thread_id, user_id) REFERENCES agent_threads(id, user_id)
    )
    """,
    r"""
    CREATE UNIQUE INDEX idx_agent_session_forks_source_active ON agent_session_forks (source_thread_id) WHERE state = ANY (ARRAY['preparing', 'materialized'])
    """,
    r"""
    CREATE UNIQUE INDEX idx_agent_session_forks_target_slot_active ON agent_session_forks (sandbox_id, target_resident_slot_id) WHERE state = ANY (ARRAY['preparing', 'materialized'])
    """,
    r"""
    CREATE TABLE agent_native_session_edges (
        id BIGSERIAL,
        operation_id TEXT NOT NULL,
        sandbox_id TEXT NOT NULL,
        source_thread_id TEXT NOT NULL,
        target_thread_id TEXT NOT NULL,
        source_native_session_id TEXT NOT NULL,
        target_native_session_id TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT ck_agent_native_session_edges_distinct CHECK (source_native_session_id <> target_native_session_id),
        CONSTRAINT agent_native_session_edges_operation_id_key UNIQUE (operation_id),
        CONSTRAINT agent_native_session_edges_pkey PRIMARY KEY (id),
        CONSTRAINT agent_native_session_edges_target_thread_id_key UNIQUE (target_thread_id),
        CONSTRAINT uq_agent_native_session_edges_target UNIQUE (sandbox_id, target_native_session_id),
        CONSTRAINT agent_native_session_edges_operation_id_fkey FOREIGN KEY (operation_id) REFERENCES agent_session_forks(id) ON DELETE RESTRICT,
        CONSTRAINT agent_native_session_edges_sandbox_id_fkey FOREIGN KEY (sandbox_id) REFERENCES agent_sandboxes(id) ON DELETE RESTRICT,
        CONSTRAINT agent_native_session_edges_source_thread_id_fkey FOREIGN KEY (source_thread_id) REFERENCES agent_threads(id) ON DELETE RESTRICT,
        CONSTRAINT agent_native_session_edges_target_thread_id_fkey FOREIGN KEY (target_thread_id) REFERENCES agent_threads(id) ON DELETE RESTRICT
    )
    """,
    r"""
    CREATE TABLE agent_superseded_container_removals (
        request_id TEXT NOT NULL,
        host TEXT NOT NULL,
        sandbox_id TEXT NOT NULL,
        origin_thread_id TEXT NOT NULL,
        generation BIGINT NOT NULL,
        container_id TEXT NOT NULL,
        operation_id TEXT,
        authorized_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        removed_at TIMESTAMPTZ,
        CONSTRAINT agent_superseded_container_re_host_sandbox_id_generation_co_key UNIQUE (host, sandbox_id, generation, container_id),
        CONSTRAINT agent_superseded_container_removals_pkey PRIMARY KEY (request_id),
        CONSTRAINT agent_superseded_container_removals_sandbox_id_fkey FOREIGN KEY (sandbox_id) REFERENCES agent_sandboxes(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_thread_sandbox_memberships (
        thread_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        sandbox_id TEXT NOT NULL,
        native_session_id TEXT,
        native_state TEXT DEFAULT 'new' NOT NULL,
        context_status TEXT DEFAULT 'new' NOT NULL,
        activation_generation BIGINT DEFAULT 0 NOT NULL,
        process_generation BIGINT DEFAULT 0 NOT NULL,
        residency_generation BIGINT DEFAULT 0 NOT NULL,
        resident_state TEXT DEFAULT 'stopped' NOT NULL,
        resident_slot_id INTEGER,
        active_attempt_id BIGINT,
        admitted_job_id TEXT,
        admitted_at TIMESTAMPTZ,
        last_settled_job_id TEXT,
        forked_from_thread_id TEXT,
        fork_anchor_job_id TEXT,
        fork_operation_id TEXT,
        last_error TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        residency_status TEXT DEFAULT 'none' NOT NULL,
        residency_lease_expires_at TIMESTAMPTZ,
        residency_grant_id TEXT,
        residency_binding_id TEXT,
        residency_established_at TIMESTAMPTZ,
        residency_last_active_at TIMESTAMPTZ,
        CONSTRAINT agent_thread_sandbox_memberships_activation_generation_check CHECK (activation_generation >= 0),
        CONSTRAINT agent_thread_sandbox_memberships_context_status_check CHECK (context_status IN ('new', 'live', 'restored', 'lost')),
        CONSTRAINT agent_thread_sandbox_memberships_native_state_check CHECK (native_state IN ('new', 'ready', 'fork_preparing', 'lost')),
        CONSTRAINT agent_thread_sandbox_memberships_process_generation_check CHECK (process_generation >= 0),
        CONSTRAINT agent_thread_sandbox_memberships_residency_generation_check CHECK (residency_generation >= 0),
        CONSTRAINT agent_thread_sandbox_memberships_residency_status_check CHECK (residency_status IN ('hot', 'none')),
        CONSTRAINT agent_thread_sandbox_memberships_resident_slot_id_check CHECK (resident_slot_id >= 0),
        CONSTRAINT agent_thread_sandbox_memberships_resident_state_check CHECK (resident_state IN ('stopped', 'starting', 'live', 'restarting', 'lost')),
        CONSTRAINT ck_agent_memberships_admission_stamped CHECK ((admitted_job_id IS NULL) = (admitted_at IS NULL)),
        CONSTRAINT ck_agent_memberships_fork_lineage_complete CHECK ((forked_from_thread_id IS NULL) = (fork_anchor_job_id IS NULL)),
        CONSTRAINT ck_agent_memberships_hot_residency_has_lease CHECK ((residency_status <> 'hot') OR (residency_lease_expires_at IS NOT NULL)),
        CONSTRAINT ck_agent_memberships_native_session_locator CHECK ((native_session_id IS NULL) OR (native_session_id ~ '[^[:space:]]')),
        CONSTRAINT agent_thread_sandbox_memberships_pkey PRIMARY KEY (thread_id),
        CONSTRAINT agent_thread_sandbox_memberships_fork_operation_id_fkey FOREIGN KEY (fork_operation_id) REFERENCES agent_session_forks(id),
        CONSTRAINT agent_thread_sandbox_memberships_forked_from_thread_id_fkey FOREIGN KEY (forked_from_thread_id) REFERENCES agent_threads(id),
        CONSTRAINT fk_agent_memberships_active_attempt FOREIGN KEY (thread_id, active_attempt_id) REFERENCES agent_attempts(thread_id, id),
        CONSTRAINT fk_agent_memberships_admitted_job FOREIGN KEY (thread_id, admitted_job_id) REFERENCES agent_jobs(thread_id, id),
        CONSTRAINT fk_agent_memberships_fork_anchor FOREIGN KEY (forked_from_thread_id, fork_anchor_job_id) REFERENCES agent_jobs(thread_id, id),
        CONSTRAINT fk_agent_memberships_last_settled_job FOREIGN KEY (thread_id, last_settled_job_id) REFERENCES agent_jobs(thread_id, id),
        CONSTRAINT fk_agent_memberships_sandbox_owner FOREIGN KEY (sandbox_id, user_id) REFERENCES agent_sandboxes(id, user_id) ON DELETE RESTRICT,
        CONSTRAINT fk_agent_memberships_thread_owner FOREIGN KEY (thread_id, user_id) REFERENCES agent_threads(id, user_id) ON DELETE CASCADE
    ) WITH (fillfactor='85')
    """,
    r"""
    CREATE INDEX idx_agent_memberships_hot ON agent_thread_sandbox_memberships (thread_id) WHERE residency_status = 'hot'
    """,
    r"""
    CREATE UNIQUE INDEX idx_agent_memberships_native_session ON agent_thread_sandbox_memberships (sandbox_id, native_session_id) WHERE native_session_id IS NOT NULL
    """,
    r"""
    CREATE UNIQUE INDEX idx_agent_memberships_resident_slot ON agent_thread_sandbox_memberships (sandbox_id, resident_slot_id) WHERE resident_slot_id IS NOT NULL
    """,
    r"""
    CREATE INDEX idx_agent_memberships_sandbox ON agent_thread_sandbox_memberships (sandbox_id)
    """,
)

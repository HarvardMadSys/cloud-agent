"""Admin audit and sandbox changes, notifications, measurements, profiling,
memories and skills.

Part of revision ``0141_schema_baseline``, which runs these statements in
order. A database at that revision already holds them, so they are never
edited: a change to the schema is a new revision.
"""

#: The operations tables, each followed by its indexes.
STATEMENTS: tuple[str, ...] = (
    r"""
    CREATE TABLE agent_admin_audit_log (
        id BIGSERIAL,
        action TEXT NOT NULL,
        admin_ip TEXT NOT NULL,
        target_user_id TEXT,
        details JSONB,
        success BOOLEAN DEFAULT true NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        actor_id TEXT NOT NULL,
        actor_label TEXT,
        target_type TEXT NOT NULL,
        target_id TEXT NOT NULL,
        target_label TEXT,
        subject_label TEXT,
        outcome TEXT NOT NULL,
        reason TEXT,
        correlation_id TEXT,
        actor_type TEXT GENERATED ALWAYS AS (
    CASE
        WHEN starts_with(actor_id, 'service:') THEN 'service'
        WHEN starts_with(actor_id, 'admin:') THEN 'admin'
        WHEN starts_with(actor_id, 'self:') THEN 'user'
        WHEN ((actor_id IN ('admin-token', 'deployment-bootstrap', 'first-run-setup')) OR starts_with(actor_id, 'operator:')) THEN 'break_glass'
        WHEN (actor_id IN ('anonymous', 'password-reset')) THEN 'anonymous'
        ELSE 'system'
    END) STORED,
        CONSTRAINT agent_admin_audit_log_outcome_check CHECK ((outcome IS NULL) OR (outcome IN ('applied', 'requested', 'refused', 'failed', 'replayed'))),
        CONSTRAINT agent_admin_audit_log_reason_check CHECK ((reason IS NULL) OR (length(reason) <= 2000)),
        CONSTRAINT agent_admin_audit_log_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_admin_audit_actor ON agent_admin_audit_log (actor_type, id DESC)
    """,
    r"""
    CREATE INDEX idx_agent_admin_audit_correlation ON agent_admin_audit_log (correlation_id) WHERE correlation_id IS NOT NULL
    """,
    r"""
    CREATE INDEX idx_agent_admin_audit_created ON agent_admin_audit_log (created_at DESC)
    """,
    r"""
    CREATE INDEX idx_agent_admin_audit_subject ON agent_admin_audit_log (target_user_id, id DESC) WHERE target_user_id IS NOT NULL
    """,
    r"""
    CREATE INDEX idx_agent_admin_audit_target ON agent_admin_audit_log (target_type, target_id, id DESC)
    """,
    r"""
    CREATE TABLE agent_admin_audit_outcomes (
        event_id BIGINT NOT NULL,
        outcome TEXT NOT NULL,
        reported_by TEXT NOT NULL,
        details JSONB DEFAULT '{}'::jsonb NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_admin_audit_outcomes_outcome_check CHECK (outcome IN ('applied', 'failed', 'cancelled')),
        CONSTRAINT agent_admin_audit_outcomes_pkey PRIMARY KEY (event_id),
        CONSTRAINT agent_admin_audit_outcomes_event_id_fkey FOREIGN KEY (event_id) REFERENCES agent_admin_audit_log(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_admin_audit_write_failures (
        id BIGSERIAL,
        action TEXT NOT NULL,
        actor_id TEXT,
        error TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_admin_audit_write_failures_error_check CHECK (length(error) <= 200),
        CONSTRAINT agent_admin_audit_write_failures_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_admin_audit_write_failures_created ON agent_admin_audit_write_failures (created_at)
    """,
    r"""
    CREATE TABLE agent_admin_sandbox_change_floor (
        id BOOLEAN DEFAULT true NOT NULL,
        floor_xid XID8 DEFAULT '0'::xid8 NOT NULL,
        CONSTRAINT agent_admin_sandbox_change_floor_id_check CHECK (id),
        CONSTRAINT agent_admin_sandbox_change_floor_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE TABLE agent_admin_sandbox_changes (
        kind TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        change_xid XID8 NOT NULL,
        changed_at TIMESTAMPTZ DEFAULT clock_timestamp() NOT NULL,
        CONSTRAINT agent_admin_sandbox_changes_kind_check CHECK (kind IN ('sandbox', 'host')),
        CONSTRAINT agent_admin_sandbox_changes_pkey PRIMARY KEY (kind, entity_id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_admin_sandbox_changes_age ON agent_admin_sandbox_changes (changed_at)
    """,
    r"""
    CREATE INDEX idx_agent_admin_sandbox_changes_xid ON agent_admin_sandbox_changes (change_xid, kind, entity_id)
    """,
    r"""
    CREATE TABLE agent_admin_sandbox_inventory_snapshots (
        id TEXT NOT NULL,
        scope TEXT NOT NULL,
        observed_at TIMESTAMPTZ NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        database_snapshot PG_SNAPSHOT NOT NULL,
        total_count BIGINT NOT NULL,
        CONSTRAINT agent_admin_sandbox_inventory_snapshots_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_admin_sandbox_inventory_expiry ON agent_admin_sandbox_inventory_snapshots (expires_at)
    """,
    r"""
    CREATE TABLE agent_notification_change_floors (
        user_id TEXT NOT NULL,
        floor_xid XID8 NOT NULL,
        CONSTRAINT agent_notification_change_floors_pkey PRIMARY KEY (user_id)
    )
    """,
    r"""
    CREATE TABLE agent_notification_changes (
        kind TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        change_xid XID8 NOT NULL,
        changed_at TIMESTAMPTZ NOT NULL,
        terminal BOOLEAN DEFAULT false NOT NULL,
        CONSTRAINT agent_notification_changes_kind_check CHECK (kind IN ('job', 'thread')),
        CONSTRAINT agent_notification_changes_pkey PRIMARY KEY (kind, entity_id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_notification_changes_owner_kind_xid ON agent_notification_changes (user_id, kind, change_xid, entity_id)
    """,
    r"""
    CREATE INDEX idx_agent_notification_changes_owner_recent ON agent_notification_changes (user_id, changed_at DESC, entity_id DESC) WHERE (kind = 'job') AND terminal
    """,
    r"""
    CREATE INDEX idx_agent_notification_changes_retention ON agent_notification_changes (changed_at, kind, entity_id)
    """,
    r"""
    CREATE TABLE agent_operation_measurement_counts (
        profiling_run_id TEXT NOT NULL,
        shard INTEGER NOT NULL,
        stored_count BIGINT NOT NULL,
        CONSTRAINT agent_operation_measurement_counts_shard_check CHECK (shard BETWEEN 0 AND 63),
        CONSTRAINT agent_operation_measurement_counts_stored_count_check CHECK (stored_count >= 0),
        CONSTRAINT agent_operation_measurement_counts_pkey PRIMARY KEY (profiling_run_id, shard)
    )
    """,
    r"""
    CREATE TABLE agent_operation_measurements (
        measurement_id TEXT NOT NULL,
        interaction_id TEXT NOT NULL,
        profiling_run_id TEXT NOT NULL,
        schema_version INTEGER NOT NULL,
        owner_id TEXT,
        job_id TEXT,
        thread_id TEXT,
        sandbox_id TEXT,
        host_id TEXT,
        attempt_id BIGINT,
        lease_generation INTEGER,
        operation TEXT NOT NULL,
        request_kind TEXT DEFAULT '' NOT NULL,
        boundary_version INTEGER NOT NULL,
        coverage_scope TEXT DEFAULT '' NOT NULL,
        producer TEXT NOT NULL,
        producer_instance_id TEXT DEFAULT '' NOT NULL,
        duration_us BIGINT NOT NULL,
        outcome TEXT NOT NULL,
        collection_complete BOOLEAN NOT NULL,
        end_to_end_complete BOOLEAN DEFAULT false NOT NULL,
        startup_path TEXT,
        runtime_id TEXT,
        runtime_version TEXT,
        execution_profile TEXT,
        observed_at TIMESTAMPTZ NOT NULL,
        received_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        record JSONB NOT NULL,
        payload_hash TEXT NOT NULL,
        CONSTRAINT ck_agent_operation_measurements_duration CHECK (duration_us >= 0),
        CONSTRAINT ck_agent_operation_measurements_record_object CHECK (jsonb_typeof(record) = 'object'),
        CONSTRAINT agent_operation_measurements_pkey PRIMARY KEY (measurement_id)
    )
    """,
    r"""
    CREATE INDEX ix_agent_operation_measurements_job_attempt ON agent_operation_measurements (job_id, attempt_id)
    """,
    r"""
    CREATE INDEX ix_agent_operation_measurements_run ON agent_operation_measurements (profiling_run_id, received_at, measurement_id)
    """,
    r"""
    CREATE INDEX ix_agent_operation_measurements_thread ON agent_operation_measurements (thread_id, received_at, measurement_id)
    """,
    r"""
    CREATE TABLE agent_operation_profiling_commands (
        deployment TEXT NOT NULL,
        request_id TEXT NOT NULL,
        action TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        revision BIGINT NOT NULL,
        run_id TEXT,
        status TEXT NOT NULL,
        result JSONB DEFAULT '{}'::jsonb NOT NULL,
        actor_id TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT ck_agent_operation_profiling_commands_action CHECK (action IN ('start', 'stop')),
        CONSTRAINT ck_agent_operation_profiling_commands_result_object CHECK (jsonb_typeof(result) = 'object'),
        CONSTRAINT ck_agent_operation_profiling_commands_revision CHECK (revision >= 0),
        CONSTRAINT agent_operation_profiling_commands_pkey PRIMARY KEY (deployment, request_id)
    )
    """,
    r"""
    CREATE INDEX ix_agent_operation_profiling_commands_created ON agent_operation_profiling_commands (deployment, created_at DESC)
    """,
    r"""
    CREATE TABLE agent_operation_profiling_control (
        deployment TEXT NOT NULL,
        revision BIGINT DEFAULT 0 NOT NULL,
        desired_state TEXT DEFAULT 'off' NOT NULL,
        current_run_id TEXT,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_by TEXT,
        last_stop_revision BIGINT,
        last_stopped_at TIMESTAMPTZ,
        last_stopped_run_id TEXT,
        CONSTRAINT ck_agent_operation_profiling_control_desired_state CHECK (desired_state IN ('off', 'on')),
        CONSTRAINT ck_agent_operation_profiling_control_on_has_run CHECK ((desired_state <> 'on') OR (current_run_id IS NOT NULL)),
        CONSTRAINT ck_agent_operation_profiling_control_revision CHECK (revision >= 0),
        CONSTRAINT agent_operation_profiling_control_pkey PRIMARY KEY (deployment)
    )
    """,
    r"""
    CREATE TABLE agent_operation_profiling_runs (
        run_id TEXT NOT NULL,
        operations TEXT[] NOT NULL,
        target JSONB DEFAULT '{}'::jsonb NOT NULL,
        expires_at TIMESTAMPTZ,
        config_version INTEGER DEFAULT 1 NOT NULL,
        admission_instances JSONB DEFAULT '[]'::jsonb NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        received_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        source TEXT,
        lifecycle TEXT,
        created_by TEXT,
        control_revision BIGINT,
        started_at TIMESTAMPTZ,
        stopped_at TIMESTAMPTZ,
        stop_reason TEXT,
        deployment TEXT,
        CONSTRAINT ck_agent_operation_profiling_runs_admissions CHECK (jsonb_typeof(admission_instances) = 'array'),
        CONSTRAINT ck_agent_operation_profiling_runs_lifecycle CHECK ((lifecycle IS NULL) OR (lifecycle IN ('pending', 'active', 'stopped', 'expired', 'failed'))),
        CONSTRAINT ck_agent_operation_profiling_runs_operations CHECK (cardinality(operations) > 0),
        CONSTRAINT ck_agent_operation_profiling_runs_target_object CHECK (jsonb_typeof(target) = 'object'),
        CONSTRAINT agent_operation_profiling_runs_pkey PRIMARY KEY (run_id)
    )
    """,
    r"""
    CREATE INDEX ix_agent_operation_profiling_runs_lifecycle ON agent_operation_profiling_runs (deployment, lifecycle, received_at DESC)
    """,
    r"""
    CREATE TABLE agent_memories (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        repo TEXT,
        content TEXT NOT NULL,
        description TEXT NOT NULL,
        status TEXT DEFAULT 'active' NOT NULL,
        origin TEXT NOT NULL,
        source_job_ids TEXT[] DEFAULT '{}'::text[] NOT NULL,
        superseded_by TEXT,
        version BIGINT DEFAULT 0 NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        last_used_at TIMESTAMPTZ,
        archived_at TIMESTAMPTZ,
        CONSTRAINT ck_agent_memories_archived CHECK ((status = 'archived') = (archived_at IS NOT NULL)),
        CONSTRAINT ck_agent_memories_content CHECK (char_length(content) BETWEEN 1 AND 240),
        CONSTRAINT ck_agent_memories_description CHECK (char_length(description) BETWEEN 1 AND 80),
        CONSTRAINT ck_agent_memories_origin CHECK (origin IN ('agent', 'manual')),
        CONSTRAINT ck_agent_memories_repo CHECK ((repo IS NULL) OR (repo ~ '[^[:space:]]')),
        CONSTRAINT ck_agent_memories_status CHECK (status IN ('active', 'archived')),
        CONSTRAINT ck_agent_memories_version CHECK (version >= 0),
        CONSTRAINT agent_memories_pkey PRIMARY KEY (id),
        CONSTRAINT agent_memories_superseded_by_fkey FOREIGN KEY (superseded_by) REFERENCES agent_memories(id) ON DELETE SET NULL
    )
    """,
    r"""
    CREATE INDEX idx_agent_memories_active_page ON agent_memories (user_id, COALESCE(repo, ''), created_at DESC, id) WHERE status = 'active'
    """,
    r"""
    CREATE INDEX idx_agent_memories_archive_page ON agent_memories (user_id, COALESCE(repo, ''), archived_at DESC, id DESC) WHERE status = 'archived'
    """,
    r"""
    CREATE INDEX idx_agent_memories_retention ON agent_memories (archived_at, id) WHERE status = 'archived'
    """,
    r"""
    CREATE INDEX idx_agent_memories_scope ON agent_memories (user_id, repo, status)
    """,
    r"""
    CREATE INDEX idx_agent_memories_superseded ON agent_memories (superseded_by) WHERE superseded_by IS NOT NULL
    """,
    r"""
    CREATE TABLE agent_memory_settings (
        user_id TEXT NOT NULL,
        repo TEXT DEFAULT '' NOT NULL,
        enabled BOOLEAN NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT ck_agent_memory_settings_repo CHECK ((repo = '') OR (repo ~ '[^[:space:]]')),
        CONSTRAINT agent_memory_settings_pkey PRIMARY KEY (user_id, repo)
    )
    """,
    r"""
    CREATE TABLE agent_skills (
        id BIGSERIAL,
        user_id TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        instructions TEXT NOT NULL,
        source TEXT NOT NULL,
        source_url TEXT,
        source_revision TEXT,
        default_enabled BOOLEAN DEFAULT false NOT NULL,
        revision INTEGER DEFAULT 1 NOT NULL,
        content_revision INTEGER DEFAULT 1 NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        deleted_at TIMESTAMPTZ,
        CONSTRAINT agent_skills_content_revision_check CHECK (content_revision > 0),
        CONSTRAINT agent_skills_description_check CHECK (char_length(description) BETWEEN 1 AND 1024),
        CONSTRAINT agent_skills_instructions_check CHECK (octet_length(instructions) BETWEEN 1 AND 65536),
        CONSTRAINT agent_skills_name_check CHECK (char_length(name) BETWEEN 1 AND 80),
        CONSTRAINT agent_skills_revision_check CHECK (revision > 0),
        CONSTRAINT agent_skills_source_check CHECK (source IN ('created', 'uploaded', 'github')),
        CONSTRAINT agent_skills_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE UNIQUE INDEX uq_agent_skills_owner_name ON agent_skills (user_id, lower(name)) WHERE deleted_at IS NULL
    """,
    r"""
    CREATE TABLE agent_admin_sandbox_inventory_pages (
        snapshot_id TEXT NOT NULL,
        page INTEGER NOT NULL,
        sandboxes JSONB NOT NULL,
        CONSTRAINT agent_admin_sandbox_inventory_pages_pkey PRIMARY KEY (snapshot_id, page),
        CONSTRAINT agent_admin_sandbox_inventory_pages_snapshot_id_fkey FOREIGN KEY (snapshot_id) REFERENCES agent_admin_sandbox_inventory_snapshots(id) ON DELETE CASCADE
    )
    """,
)

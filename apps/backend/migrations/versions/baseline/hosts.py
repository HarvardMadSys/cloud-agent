"""Runner hosts, their enrollment and capacity, and the runner policy.

Part of revision ``0141_schema_baseline``, which runs these statements in
order. A database at that revision already holds them, so they are never
edited: a change to the schema is a new revision.
"""

#: The hosts tables, each followed by its indexes.
STATEMENTS: tuple[str, ...] = (
    r"""
    CREATE TABLE agent_runner_hosts (
        host TEXT NOT NULL,
        last_worker_id TEXT,
        first_seen_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        last_seen_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        last_heartbeat_at TIMESTAMPTZ,
        status TEXT DEFAULT 'online' NOT NULL,
        labels JSONB DEFAULT '{}'::jsonb NOT NULL,
        capabilities JSONB DEFAULT '[]'::jsonb NOT NULL,
        slots_total INTEGER,
        slots_used INTEGER DEFAULT 0 NOT NULL,
        runner_version TEXT,
        broker_url TEXT,
        credential_hash TEXT,
        sandbox_runtime TEXT,
        sandbox_image_digest TEXT,
        runtime_versions JSONB,
        runtime_versions_available JSONB,
        capacity_snapshot JSONB,
        capacity_received_at TIMESTAMPTZ,
        capacity_sampled_at TIMESTAMPTZ,
        capacity_sample_id UUID,
        capacity_epoch UUID DEFAULT gen_random_uuid() NOT NULL,
        slots_desired INTEGER,
        launch_error TEXT,
        compute_node_id TEXT,
        settings_desired JSONB DEFAULT '{}'::jsonb NOT NULL,
        settings_applied JSONB,
        settings_local JSONB,
        settings_imported BOOLEAN DEFAULT false NOT NULL,
        settings_import_excluded TEXT[] DEFAULT '{}'::text[] NOT NULL,
        sandbox_archive_settings_applied_revision BIGINT,
        drain_fence_token UUID,
        drain_fence_status_before TEXT,
        drain_fence_active BOOLEAN DEFAULT false NOT NULL,
        drain_fence_epoch UUID DEFAULT gen_random_uuid() NOT NULL,
        removal_requested_at TIMESTAMPTZ,
        runtime_downloads JSONB,
        removal_moves_out BOOLEAN DEFAULT false NOT NULL,
        removal_leaves_unmoved BOOLEAN DEFAULT false NOT NULL,
        config_reports JSONB,
        CONSTRAINT agent_runner_hosts_launch_error_check CHECK ((launch_error IS NULL) OR (length(launch_error) <= 500)),
        CONSTRAINT agent_runner_hosts_sandbox_archive_settings_applied_revis_check CHECK (sandbox_archive_settings_applied_revision >= 0),
        CONSTRAINT agent_runner_hosts_settings_applied_check CHECK ((settings_applied IS NULL) OR (jsonb_typeof(settings_applied) = 'object')),
        CONSTRAINT agent_runner_hosts_settings_desired_check CHECK (jsonb_typeof(settings_desired) = 'object'),
        CONSTRAINT agent_runner_hosts_settings_local_check CHECK ((settings_local IS NULL) OR (jsonb_typeof(settings_local) = 'object')),
        CONSTRAINT agent_runner_hosts_slots_desired_check CHECK ((slots_desired IS NULL) OR (slots_desired > 0)),
        CONSTRAINT agent_runner_hosts_slots_total_check CHECK ((slots_total IS NULL) OR (slots_total > 0)),
        CONSTRAINT agent_runner_hosts_slots_used_check CHECK (slots_used >= 0),
        CONSTRAINT agent_runner_hosts_status_check CHECK (status IN ('enrolling', 'online', 'draining', 'disabled', 'offline')),
        CONSTRAINT ck_agent_runner_host_drain_fence CHECK (((drain_fence_token IS NULL) AND (drain_fence_status_before IS NULL) AND (NOT drain_fence_active)) OR ((drain_fence_token IS NOT NULL) AND (drain_fence_status_before IS NOT NULL) AND (drain_fence_status_before IN ('online', 'draining')) AND ((NOT drain_fence_active) OR (status = 'draining')))),
        CONSTRAINT ck_agent_runner_host_removal_draining CHECK ((removal_requested_at IS NULL) OR (status = 'draining')),
        CONSTRAINT runner_hosts_runtime_downloads_array CHECK ((runtime_downloads IS NULL) OR (jsonb_typeof(runtime_downloads) = 'array')),
        CONSTRAINT agent_runner_hosts_pkey PRIMARY KEY (host)
    )
    """,
    r"""
    CREATE INDEX idx_agent_runner_hosts_online ON agent_runner_hosts (host) WHERE status = 'online'
    """,
    r"""
    CREATE INDEX idx_runner_host_compute_node ON agent_runner_hosts (compute_node_id)
    """,
    r"""
    CREATE TABLE agent_runner_policy (
        id BOOLEAN DEFAULT true NOT NULL,
        active_host TEXT,
        runtime_versions JSONB,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        host_settings JSONB DEFAULT '{}'::jsonb NOT NULL,
        host_settings_import_excluded TEXT[] DEFAULT '{}'::text[] NOT NULL,
        compute_defaults JSONB DEFAULT '{}'::jsonb NOT NULL,
        sandbox_archive_settings JSONB DEFAULT '{"region": "", "enabled": false, "kms_key_arn": "", "max_archive_bytes": 2147483648, "multipart_part_bytes": 8388608, "expected_bucket_owner": "", "multipart_threshold_bytes": 8388608}'::jsonb NOT NULL,
        sandbox_archive_revision BIGINT DEFAULT 0 NOT NULL,
        sandbox_archive_updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        runtime_upgrades JSONB DEFAULT '{}'::jsonb NOT NULL,
        CONSTRAINT agent_runner_policy_compute_defaults_check CHECK (jsonb_typeof(compute_defaults) = 'object'),
        CONSTRAINT agent_runner_policy_host_settings_check CHECK (jsonb_typeof(host_settings) = 'object'),
        CONSTRAINT agent_runner_policy_sandbox_archive_revision_check CHECK (sandbox_archive_revision >= 0),
        CONSTRAINT agent_runner_policy_singleton CHECK (id),
        CONSTRAINT runner_policy_runtime_upgrades_object CHECK (jsonb_typeof(runtime_upgrades) = 'object'),
        CONSTRAINT runner_policy_sandbox_archive_settings_object CHECK (jsonb_typeof(sandbox_archive_settings) = 'object'),
        CONSTRAINT agent_runner_policy_pkey PRIMARY KEY (id),
        CONSTRAINT agent_runner_policy_active_host_fkey FOREIGN KEY (active_host) REFERENCES agent_runner_hosts(host) ON DELETE RESTRICT
    )
    """,
    r"""
    CREATE TABLE agent_host_enroll_tokens (
        token_hash TEXT NOT NULL,
        host TEXT NOT NULL,
        issued_by TEXT,
        expires_at TIMESTAMPTZ NOT NULL,
        consumed_at TIMESTAMPTZ,
        consumed_host TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_host_enroll_tokens_pkey PRIMARY KEY (token_hash)
    )
    """,
    r"""
    CREATE INDEX idx_agent_host_enroll_tokens_expiry ON agent_host_enroll_tokens (expires_at)
    """,
    r"""
    CREATE TABLE agent_host_admission_holds (
        host TEXT NOT NULL,
        allocation_id TEXT NOT NULL,
        purpose TEXT NOT NULL,
        source_id TEXT NOT NULL,
        scope TEXT NOT NULL,
        revision BIGINT DEFAULT 1 NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_host_admission_holds_purpose_check CHECK (purpose IN ('bootstrap', 'lease_deadline', 'retirement', 'rotation', 'autoscaling_slots', 'move_out')),
        CONSTRAINT agent_host_admission_holds_scope_check CHECK (scope IN ('new_groups', 'all_claims')),
        CONSTRAINT agent_host_admission_holds_pkey PRIMARY KEY (host, purpose, source_id),
        CONSTRAINT agent_host_admission_holds_host_fkey FOREIGN KEY (host) REFERENCES agent_runner_hosts(host) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_host_capacity_history (
        host TEXT NOT NULL,
        capacity_epoch UUID NOT NULL,
        bucket_at TIMESTAMPTZ NOT NULL,
        sampled_at TIMESTAMPTZ NOT NULL,
        recorded_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        sample_id UUID NOT NULL,
        linux_boot_id UUID,
        cpu_percent DOUBLE PRECISION,
        cpu_logical_count INTEGER,
        cpu_window_seconds DOUBLE PRECISION,
        cpu_missing_reason TEXT,
        memory_total_bytes BIGINT,
        memory_available_bytes BIGINT,
        memory_missing_reason TEXT,
        CONSTRAINT ck_agent_host_capacity_history_cpu CHECK ((cpu_percent IS NULL) OR ((cpu_percent >= (0)::double precision) AND (cpu_percent <= (100)::double precision))),
        CONSTRAINT ck_agent_host_capacity_history_cpu_count CHECK ((cpu_logical_count IS NULL) OR (cpu_logical_count > 0)),
        CONSTRAINT ck_agent_host_capacity_history_cpu_window CHECK ((cpu_window_seconds IS NULL) OR ((cpu_window_seconds > (0)::double precision) AND (cpu_window_seconds <= (90)::double precision))),
        CONSTRAINT ck_agent_host_capacity_history_memory_pair CHECK (((memory_total_bytes IS NULL) AND (memory_available_bytes IS NULL)) OR ((memory_total_bytes IS NOT NULL) AND (memory_total_bytes > 0) AND (memory_available_bytes IS NOT NULL) AND (memory_available_bytes >= 0) AND (memory_available_bytes <= memory_total_bytes))),
        CONSTRAINT ck_agent_host_capacity_history_reasons CHECK (((cpu_missing_reason IS NULL) OR (length(cpu_missing_reason) <= 64)) AND ((memory_missing_reason IS NULL) OR (length(memory_missing_reason) <= 64))),
        CONSTRAINT agent_host_capacity_history_pkey PRIMARY KEY (host, capacity_epoch, bucket_at),
        CONSTRAINT uq_agent_host_capacity_history_sample UNIQUE (host, capacity_epoch, sample_id),
        CONSTRAINT agent_host_capacity_history_host_fkey FOREIGN KEY (host) REFERENCES agent_runner_hosts(host) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_host_capacity_history_bucket ON agent_host_capacity_history (bucket_at)
    """,
    r"""
    CREATE TABLE agent_settings (
        id BOOLEAN DEFAULT true NOT NULL,
        revision BIGINT NOT NULL,
        "values" JSONB NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_settings_id_check CHECK (id),
        CONSTRAINT agent_settings_revision_check CHECK (revision >= 1),
        CONSTRAINT agent_settings_values_check CHECK (jsonb_typeof("values") = 'object'),
        CONSTRAINT agent_settings_pkey PRIMARY KEY (id)
    )
    """,
)

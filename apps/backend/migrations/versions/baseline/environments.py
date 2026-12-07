"""Environments, their versions and bindings, preparation and runs.

Part of revision ``0141_schema_baseline``, which runs these statements in
order. A database at that revision already holds them, so they are never
edited: a change to the schema is a new revision.
"""

#: The environments tables, each followed by its indexes.
STATEMENTS: tuple[str, ...] = (
    r"""
    CREATE TABLE agent_environment_snapshots (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        environment_id TEXT NOT NULL,
        revision BIGINT NOT NULL,
        setup_fingerprint TEXT NOT NULL,
        run_id TEXT,
        state TEXT DEFAULT 'queued' NOT NULL,
        base_image TEXT,
        source_sha TEXT,
        lockfiles JSONB DEFAULT '{}'::jsonb NOT NULL,
        object_key TEXT,
        object_version_id TEXT,
        sha256 TEXT,
        size_bytes BIGINT,
        new_layer_bytes BIGINT,
        host TEXT,
        durations_ms JSONB DEFAULT '{}'::jsonb NOT NULL,
        detail TEXT,
        use_count BIGINT DEFAULT 0 NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        ready_at TIMESTAMPTZ,
        last_used_at TIMESTAMPTZ,
        deleted_at TIMESTAMPTZ,
        deletion_host TEXT,
        CONSTRAINT agent_environment_snapshots_check CHECK ((state <> 'ready') OR ((object_key IS NOT NULL) AND (sha256 IS NOT NULL) AND (size_bytes IS NOT NULL) AND (base_image IS NOT NULL) AND (source_sha IS NOT NULL) AND (ready_at IS NOT NULL))),
        CONSTRAINT agent_environment_snapshots_id_check CHECK (id ~ '^[0-9a-f]{32}$'),
        CONSTRAINT agent_environment_snapshots_new_layer_bytes_check CHECK (new_layer_bytes >= 0),
        CONSTRAINT agent_environment_snapshots_revision_check CHECK (revision > 0),
        CONSTRAINT agent_environment_snapshots_setup_fingerprint_check CHECK (setup_fingerprint ~ '^[0-9a-f]{64}$'),
        CONSTRAINT agent_environment_snapshots_sha256_check CHECK (sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT agent_environment_snapshots_size_bytes_check CHECK (size_bytes > 0),
        CONSTRAINT agent_environment_snapshots_state_check CHECK (state IN ('queued', 'building', 'ready', 'failed', 'superseded', 'deleting', 'deleted')),
        CONSTRAINT agent_environment_snapshots_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE INDEX agent_environment_snapshot_cleanup ON agent_environment_snapshots (updated_at) WHERE state = ANY (ARRAY['superseded', 'deleting'])
    """,
    r"""
    CREATE INDEX agent_environment_snapshot_owner ON agent_environment_snapshots (user_id, state)
    """,
    r"""
    CREATE UNIQUE INDEX agent_environment_snapshot_pending ON agent_environment_snapshots (environment_id, setup_fingerprint) WHERE state = ANY (ARRAY['queued', 'building'])
    """,
    r"""
    CREATE INDEX agent_environment_snapshot_ready ON agent_environment_snapshots (environment_id, setup_fingerprint, base_image, ready_at) WHERE state = 'ready'
    """,
    r"""
    CREATE INDEX agent_environment_snapshot_run ON agent_environment_snapshots (run_id)
    """,
    r"""
    CREATE TABLE agent_environments (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        repo TEXT,
        name TEXT NOT NULL,
        normalized_name TEXT NOT NULL,
        revision BIGINT DEFAULT 0 NOT NULL,
        copy_request_key TEXT,
        copy_request_fingerprint TEXT,
        archived_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        team_id TEXT,
        CONSTRAINT agent_environments_revision_check CHECK (revision >= 0),
        CONSTRAINT ck_agent_environments_team_repository CHECK ((team_id IS NULL) OR (repo IS NOT NULL)),
        CONSTRAINT agent_environments_id_user_id_key UNIQUE (id, user_id),
        CONSTRAINT agent_environments_pkey PRIMARY KEY (id),
        CONSTRAINT agent_environments_user_id_copy_request_key_key UNIQUE (user_id, copy_request_key),
        CONSTRAINT agent_environments_team_id_fkey FOREIGN KEY (team_id) REFERENCES agent_teams(id)
    )
    """,
    r"""
    CREATE INDEX agent_environment_archived_gc ON agent_environments (archived_at, user_id) WHERE archived_at IS NOT NULL
    """,
    r"""
    CREATE UNIQUE INDEX agent_environment_globals ON agent_environments (user_id) WHERE repo IS NULL
    """,
    r"""
    CREATE UNIQUE INDEX agent_environment_names ON agent_environments (user_id, repo, normalized_name) WHERE (repo IS NOT NULL) AND (archived_at IS NULL) AND (team_id IS NULL)
    """,
    r"""
    CREATE UNIQUE INDEX agent_environment_team_names ON agent_environments (team_id, repo, normalized_name) WHERE (team_id IS NOT NULL) AND (archived_at IS NULL)
    """,
    r"""
    CREATE INDEX agent_environment_teams ON agent_environments (team_id, repo)
    """,
    r"""
    CREATE TABLE agent_repository_environment_defaults (
        user_id TEXT NOT NULL,
        repo TEXT NOT NULL,
        environment_id TEXT,
        revision BIGINT DEFAULT 1 NOT NULL,
        CONSTRAINT agent_repository_environment_defaults_pkey PRIMARY KEY (user_id, repo),
        CONSTRAINT agent_repository_environment_defaults_environment_id_fkey FOREIGN KEY (environment_id) REFERENCES agent_environments(id)
    )
    """,
    r"""
    CREATE TABLE agent_environment_versions (
        id TEXT NOT NULL,
        environment_id TEXT NOT NULL,
        revision BIGINT NOT NULL,
        document JSONB NOT NULL,
        changes JSONB DEFAULT '[]'::jsonb NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_environment_versions_revision_check CHECK (revision > 0),
        CONSTRAINT agent_environment_versions_environment_id_revision_key UNIQUE (environment_id, revision),
        CONSTRAINT agent_environment_versions_pkey PRIMARY KEY (id),
        CONSTRAINT agent_environment_versions_environment_id_fkey FOREIGN KEY (environment_id) REFERENCES agent_environments(id)
    )
    """,
    r"""
    CREATE TABLE agent_environment_bindings (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        repo TEXT,
        environment_version_id TEXT,
        global_version_id TEXT,
        overrides JSONB DEFAULT '[]'::jsonb NOT NULL,
        setup_override TEXT,
        has_setup_override BOOLEAN DEFAULT false NOT NULL,
        required BOOLEAN DEFAULT false NOT NULL,
        runtime_revision BIGINT DEFAULT 0 NOT NULL,
        runtime_variables JSONB,
        runtime_secret_history JSONB DEFAULT '[]'::jsonb NOT NULL,
        skip_start_after_job_id TEXT,
        skip_start_job_id TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        setup_fingerprint TEXT,
        team_id TEXT,
        team_access_generation BIGINT,
        CONSTRAINT agent_environment_bindings_setup_fingerprint_check CHECK (setup_fingerprint ~ '^[0-9a-f]{64}$'),
        CONSTRAINT ck_agent_environment_bindings_team_generation CHECK ((team_id IS NULL) = (team_access_generation IS NULL)),
        CONSTRAINT agent_environment_bindings_id_user_id_key UNIQUE (id, user_id),
        CONSTRAINT agent_environment_bindings_pkey PRIMARY KEY (id),
        CONSTRAINT agent_environment_bindings_environment_version_id_fkey FOREIGN KEY (environment_version_id) REFERENCES agent_environment_versions(id),
        CONSTRAINT agent_environment_bindings_global_version_id_fkey FOREIGN KEY (global_version_id) REFERENCES agent_environment_versions(id),
        CONSTRAINT agent_environment_bindings_team_id_fkey FOREIGN KEY (team_id) REFERENCES agent_teams(id)
    )
    """,
    r"""
    CREATE INDEX agent_environment_binding_gc ON agent_environment_bindings (user_id, created_at)
    """,
    r"""
    CREATE INDEX agent_environment_binding_global ON agent_environment_bindings (global_version_id)
    """,
    r"""
    CREATE INDEX agent_environment_binding_version ON agent_environment_bindings (environment_version_id)
    """,
    r"""
    CREATE TABLE agent_environment_preparation (
        sandbox_id TEXT NOT NULL,
        binding_id TEXT NOT NULL,
        container_id TEXT NOT NULL,
        boot_id TEXT NOT NULL,
        setup_done BOOLEAN DEFAULT false NOT NULL,
        start_done BOOLEAN DEFAULT false NOT NULL,
        steps JSONB DEFAULT '[]'::jsonb NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_environment_preparation_pkey PRIMARY KEY (sandbox_id),
        CONSTRAINT agent_environment_preparation_binding_id_fkey FOREIGN KEY (binding_id) REFERENCES agent_environment_bindings(id),
        CONSTRAINT agent_environment_preparation_sandbox_id_fkey FOREIGN KEY (sandbox_id) REFERENCES agent_sandboxes(id)
    )
    """,
    r"""
    CREATE INDEX agent_environment_preparation_binding ON agent_environment_preparation (binding_id)
    """,
    r"""
    CREATE TABLE agent_environment_runs (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        repo TEXT NOT NULL,
        base_sha TEXT NOT NULL,
        binding_id TEXT NOT NULL,
        execution_profile TEXT DEFAULT 'trusted-v1' NOT NULL,
        state TEXT DEFAULT 'queued' NOT NULL,
        host TEXT,
        lease_generation BIGINT DEFAULT 0 NOT NULL,
        lease_expires_at TIMESTAMPTZ,
        cleanup_complete BOOLEAN DEFAULT false NOT NULL,
        cancel_requested BOOLEAN DEFAULT false NOT NULL,
        image_digest TEXT,
        steps JSONB DEFAULT '[]'::jsonb NOT NULL,
        idempotency_key TEXT,
        fingerprint TEXT,
        detail TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        started_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        finished_at TIMESTAMPTZ,
        purpose TEXT DEFAULT 'test' NOT NULL,
        snapshot_id TEXT,
        CONSTRAINT agent_environment_runs_execution_profile_check CHECK (execution_profile IN ('trusted-v1', 'untrusted-kata-v1')),
        CONSTRAINT agent_environment_runs_purpose_check CHECK (purpose IN ('test', 'prebuild')),
        CONSTRAINT agent_environment_runs_state_check CHECK (state IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
        CONSTRAINT agent_environment_runs_pkey PRIMARY KEY (id),
        CONSTRAINT agent_environment_runs_user_id_idempotency_key_key UNIQUE (user_id, idempotency_key),
        CONSTRAINT agent_environment_runs_binding_id_fkey FOREIGN KEY (binding_id) REFERENCES agent_environment_bindings(id)
    )
    """,
    r"""
    CREATE UNIQUE INDEX agent_environment_active_test ON agent_environment_runs (user_id) WHERE (purpose = 'test') AND (state IN ('queued', 'running'))
    """,
    r"""
    CREATE INDEX agent_environment_host_cleanup ON agent_environment_runs (host, lease_expires_at) WHERE NOT cleanup_complete
    """,
    r"""
    CREATE INDEX agent_environment_lease_expiry ON agent_environment_runs (lease_expires_at) WHERE state = 'running'
    """,
    r"""
    CREATE INDEX agent_environment_run_binding ON agent_environment_runs (binding_id)
    """,
    r"""
    CREATE INDEX idx_agent_environment_runs_queued ON agent_environment_runs (created_at) WHERE state = 'queued'
    """,
    r"""
    CREATE TABLE agent_environment_version_variables (
        version_id TEXT NOT NULL,
        name TEXT NOT NULL,
        value_ciphertext TEXT NOT NULL,
        secret BOOLEAN NOT NULL,
        phase TEXT NOT NULL,
        value_bytes INTEGER NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_environment_version_variables_phase_check CHECK (phase IN ('setup', 'runtime', 'both')),
        CONSTRAINT agent_environment_version_variables_value_bytes_check CHECK (value_bytes BETWEEN 0 AND 32768),
        CONSTRAINT agent_environment_version_variables_pkey PRIMARY KEY (version_id, name),
        CONSTRAINT agent_environment_version_variables_version_id_fkey FOREIGN KEY (version_id) REFERENCES agent_environment_versions(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_environment_action_runs (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        binding_id TEXT NOT NULL,
        action_id TEXT NOT NULL,
        idempotency_key TEXT NOT NULL,
        terminal_id TEXT,
        state TEXT DEFAULT 'starting' NOT NULL,
        exit_code INTEGER,
        output TEXT DEFAULT '' NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_environment_action_runs_pkey PRIMARY KEY (id),
        CONSTRAINT agent_environment_action_runs_user_id_thread_id_idempotency_key UNIQUE (user_id, thread_id, idempotency_key),
        CONSTRAINT agent_environment_action_runs_binding_id_fkey FOREIGN KEY (binding_id) REFERENCES agent_environment_bindings(id),
        CONSTRAINT agent_environment_action_runs_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES agent_threads(id)
    )
    """,
    r"""
    CREATE INDEX agent_environment_action_binding ON agent_environment_action_runs (binding_id)
    """,
)

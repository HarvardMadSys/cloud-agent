"""MCP, Git host, SSH, web search and model connections.

Part of revision ``0141_schema_baseline``, which runs these statements in
order. A database at that revision already holds them, so they are never
edited: a change to the schema is a new revision.
"""

#: The connections tables, each followed by its indexes.
STATEMENTS: tuple[str, ...] = (
    r"""
    CREATE TABLE agent_mcp_catalog_snapshots (
        singleton BOOLEAN DEFAULT true NOT NULL,
        entries JSONB NOT NULL,
        synced_at TIMESTAMPTZ NOT NULL,
        registry_url TEXT,
        settings_revision BIGINT,
        generation BIGINT NOT NULL,
        CONSTRAINT agent_mcp_catalog_snapshots_check CHECK ((registry_url IS NULL) = (settings_revision IS NULL)),
        CONSTRAINT agent_mcp_catalog_snapshots_entries_check CHECK (jsonb_typeof(entries) = 'array'),
        CONSTRAINT agent_mcp_catalog_snapshots_generation_check CHECK (generation >= 0),
        CONSTRAINT agent_mcp_catalog_snapshots_registry_url_check CHECK ((registry_url IS NULL) OR (registry_url <> '')),
        CONSTRAINT agent_mcp_catalog_snapshots_settings_revision_check CHECK ((settings_revision IS NULL) OR (settings_revision >= 1)),
        CONSTRAINT agent_mcp_catalog_snapshots_singleton_check CHECK (singleton),
        CONSTRAINT agent_mcp_catalog_snapshots_pkey PRIMARY KEY (singleton)
    )
    """,
    r"""
    CREATE TABLE agent_mcp_connections (
        id BIGSERIAL,
        user_id TEXT NOT NULL,
        template TEXT,
        account_label TEXT,
        access_token_ciphertext TEXT,
        refresh_token_ciphertext TEXT,
        expires_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        label TEXT NOT NULL,
        transport TEXT DEFAULT 'streamable-http' NOT NULL,
        location TEXT DEFAULT 'remote' NOT NULL,
        url TEXT,
        launch_spec JSONB,
        auth_kind TEXT DEFAULT 'none' NOT NULL,
        auth_config JSONB DEFAULT '{}'::jsonb NOT NULL,
        status TEXT DEFAULT 'draft' NOT NULL,
        error_kind TEXT DEFAULT 'none' NOT NULL,
        error_detail TEXT,
        client_secret_ciphertext TEXT,
        issuer TEXT,
        resource TEXT,
        scopes TEXT[],
        refresh_rotates BOOLEAN DEFAULT false NOT NULL,
        token_endpoint TEXT,
        registration_endpoint TEXT,
        client_auth_method TEXT,
        registration TEXT,
        config_revision BIGINT DEFAULT 1 NOT NULL,
        authorization_epoch BIGINT DEFAULT 1 NOT NULL,
        oauth_generation BIGINT DEFAULT 0 NOT NULL,
        credential_version BIGINT DEFAULT 1 NOT NULL,
        capability_revision BIGINT DEFAULT 1 NOT NULL,
        last_checked_at TIMESTAMPTZ,
        request_timeout_s DOUBLE PRECISION,
        deleted_at TIMESTAMPTZ,
        refresh_generation BIGINT DEFAULT 0 NOT NULL,
        refresh_lease_expires_at TIMESTAMPTZ,
        enabled BOOLEAN DEFAULT true NOT NULL,
        CONSTRAINT agent_mcp_connections_auth_kind_check CHECK (auth_kind IN ('none', 'static', 'oauth')),
        CONSTRAINT agent_mcp_connections_error_kind_check CHECK (error_kind IN ('none', 'unreachable', 'blocked_target', 'needs_authorization', 'client_registration_required', 'launch_failed', 'protocol_incompatible', 'partial_capabilities')),
        CONSTRAINT agent_mcp_connections_location_check CHECK (location IN ('remote', 'sandbox')),
        CONSTRAINT agent_mcp_connections_status_check CHECK (status IN ('draft', 'active', 'error', 'disabled')),
        CONSTRAINT agent_mcp_connections_transport_check CHECK (transport IN ('streamable-http', 'stdio')),
        CONSTRAINT ck_agent_mcp_connections_refresh_generation CHECK (refresh_generation >= 0),
        CONSTRAINT agent_mcp_connections_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_mcp_connections_refresh_lease ON agent_mcp_connections (refresh_lease_expires_at) WHERE refresh_lease_expires_at IS NOT NULL
    """,
    r"""
    CREATE INDEX idx_agent_mcp_connections_user ON agent_mcp_connections (user_id) WHERE deleted_at IS NULL
    """,
    r"""
    CREATE TABLE agent_mcp_invocations (
        id BIGSERIAL,
        job_id TEXT NOT NULL,
        attempt_id BIGINT,
        lease_generation BIGINT DEFAULT 0 NOT NULL,
        thread_id TEXT NOT NULL,
        connection_id BIGINT NOT NULL,
        capability_name TEXT NOT NULL,
        capability_kind TEXT DEFAULT 'tool' NOT NULL,
        arguments_digest TEXT NOT NULL,
        arguments_ciphertext TEXT,
        status TEXT DEFAULT 'pending' NOT NULL,
        config_revision BIGINT NOT NULL,
        authorization_epoch BIGINT NOT NULL,
        capability_revision BIGINT NOT NULL,
        policy_revision BIGINT NOT NULL,
        dispatch_generation BIGINT DEFAULT 0 NOT NULL,
        decided_by TEXT,
        decided_at TIMESTAMPTZ,
        result_summary TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        always_allow_rule JSONB,
        always_allow_status TEXT,
        residency_generation BIGINT,
        CONSTRAINT agent_mcp_invocations_residency_generation_check CHECK (residency_generation > 0),
        CONSTRAINT agent_mcp_invocations_status_check CHECK (status IN ('pending', 'approved', 'denied', 'expired', 'dispatching', 'completed', 'failed', 'outcome_unknown')),
        CONSTRAINT ck_mcp_remembered_approval CHECK (((always_allow_rule IS NULL) AND (always_allow_status IS NULL)) OR ((always_allow_rule IS NOT NULL) AND (always_allow_status IS NOT NULL) AND (always_allow_status IN ('pending', 'applied', 'discarded')))),
        CONSTRAINT agent_mcp_invocations_pkey PRIMARY KEY (id),
        CONSTRAINT agent_mcp_invocations_attempt_id_fkey FOREIGN KEY (attempt_id) REFERENCES agent_attempts(id) ON DELETE SET NULL,
        CONSTRAINT agent_mcp_invocations_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES agent_mcp_connections(id) ON DELETE CASCADE,
        CONSTRAINT agent_mcp_invocations_job_id_fkey FOREIGN KEY (job_id) REFERENCES agent_jobs(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_mcp_invocations_expiry ON agent_mcp_invocations (expires_at)
    """,
    r"""
    CREATE INDEX idx_agent_mcp_invocations_job_page ON agent_mcp_invocations (job_id, id)
    """,
    r"""
    CREATE INDEX idx_agent_mcp_invocations_open ON agent_mcp_invocations (job_id, status) WHERE status = ANY (ARRAY['pending', 'approved'])
    """,
    r"""
    CREATE INDEX idx_agent_mcp_invocations_thread_page ON agent_mcp_invocations (thread_id, id)
    """,
    r"""
    CREATE INDEX idx_mcp_remembered_approvals ON agent_mcp_invocations (thread_id, connection_id) WHERE always_allow_status = 'pending'
    """,
    r"""
    CREATE TABLE agent_mcp_oauth_flows (
        state_hash TEXT NOT NULL,
        user_id TEXT NOT NULL,
        connection_id BIGINT NOT NULL,
        config_revision BIGINT NOT NULL,
        authorization_epoch BIGINT NOT NULL,
        oauth_generation BIGINT NOT NULL,
        code_verifier_ciphertext TEXT NOT NULL,
        client_id TEXT NOT NULL,
        client_secret_ciphertext TEXT,
        client_auth_method TEXT DEFAULT 'none' NOT NULL,
        registration TEXT DEFAULT 'dcr' NOT NULL,
        issuer TEXT NOT NULL,
        resource TEXT NOT NULL,
        redirect_uri TEXT NOT NULL,
        scopes TEXT[] DEFAULT '{}'::text[] NOT NULL,
        authorization_endpoint TEXT NOT NULL,
        token_endpoint TEXT NOT NULL,
        registration_endpoint TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        consumed_at TIMESTAMPTZ,
        CONSTRAINT agent_mcp_oauth_flows_pkey PRIMARY KEY (state_hash),
        CONSTRAINT agent_mcp_oauth_flows_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES agent_mcp_connections(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_mcp_oauth_flows_connection ON agent_mcp_oauth_flows (connection_id)
    """,
    r"""
    CREATE INDEX idx_agent_mcp_oauth_flows_expiry ON agent_mcp_oauth_flows (expires_at)
    """,
    r"""
    CREATE TABLE agent_mcp_thread_bindings (
        thread_id TEXT NOT NULL,
        connection_id BIGINT NOT NULL,
        alias TEXT NOT NULL,
        enabled BOOLEAN DEFAULT true NOT NULL,
        selection_pending BOOLEAN DEFAULT false NOT NULL,
        config_revision BIGINT NOT NULL,
        authorization_epoch BIGINT NOT NULL,
        capability_revision BIGINT NOT NULL,
        policy_revision BIGINT DEFAULT 1 NOT NULL,
        rules JSONB DEFAULT '{}'::jsonb NOT NULL,
        resource_rules JSONB DEFAULT '{}'::jsonb NOT NULL,
        prompt_rules JSONB DEFAULT '{}'::jsonb NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_mcp_thread_bindings_pkey PRIMARY KEY (thread_id, connection_id),
        CONSTRAINT agent_mcp_thread_bindings_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES agent_mcp_connections(id) ON DELETE CASCADE,
        CONSTRAINT agent_mcp_thread_bindings_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES agent_threads(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_mcp_thread_bindings_connection ON agent_mcp_thread_bindings (connection_id)
    """,
    r"""
    CREATE TABLE agent_mcp_transport_sessions (
        handle TEXT NOT NULL,
        connection_id BIGINT NOT NULL,
        member TEXT NOT NULL,
        job_id TEXT,
        attempt_id BIGINT,
        owner_lease_generation BIGINT DEFAULT 0 NOT NULL,
        protocol_version TEXT NOT NULL,
        upstream_session_id TEXT,
        config_revision BIGINT NOT NULL,
        authorization_epoch BIGINT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        last_used_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_mcp_transport_sessions_pkey PRIMARY KEY (handle),
        CONSTRAINT agent_mcp_transport_sessions_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES agent_mcp_connections(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_mcp_transport_sessions_member ON agent_mcp_transport_sessions (connection_id, member)
    """,
    r"""
    CREATE TABLE agent_oauth_states (
        state_hash TEXT NOT NULL,
        user_id TEXT NOT NULL,
        provider TEXT NOT NULL,
        code_verifier_ciphertext TEXT,
        expires_at TIMESTAMPTZ NOT NULL,
        consumed_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_oauth_states_provider_check CHECK (provider <> ''),
        CONSTRAINT agent_oauth_states_pkey PRIMARY KEY (state_hash)
    )
    """,
    r"""
    CREATE INDEX idx_agent_oauth_states_expiry ON agent_oauth_states (expires_at)
    """,
    r"""
    CREATE TABLE agent_github_accounts (
        user_id TEXT NOT NULL,
        github_user_id BIGINT NOT NULL,
        login TEXT NOT NULL,
        connected_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        access_token_ciphertext TEXT,
        access_expires_at TIMESTAMPTZ,
        refresh_token_ciphertext TEXT,
        refresh_expires_at TIMESTAMPTZ,
        refresh_generation BIGINT DEFAULT 0 NOT NULL,
        refresh_lease_expires_at TIMESTAMPTZ,
        CONSTRAINT agent_github_accounts_login_check CHECK (login <> ''),
        CONSTRAINT ck_agent_github_accounts_refresh_needs_access CHECK ((refresh_token_ciphertext IS NULL) OR (access_token_ciphertext IS NOT NULL)),
        CONSTRAINT agent_github_accounts_pkey PRIMARY KEY (user_id)
    )
    """,
    r"""
    CREATE TABLE agent_gitlab_connections (
        id BIGSERIAL,
        user_id TEXT NOT NULL,
        external_user_id BIGINT NOT NULL,
        username TEXT NOT NULL,
        display_name TEXT,
        web_url TEXT,
        access_token_ciphertext TEXT NOT NULL,
        refresh_token_ciphertext TEXT NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        refresh_generation INTEGER DEFAULT 0 NOT NULL,
        refresh_lease_expires_at TIMESTAMPTZ,
        CONSTRAINT ck_agent_gitlab_connections_refresh_generation CHECK (refresh_generation >= 0),
        CONSTRAINT agent_gitlab_connections_pkey PRIMARY KEY (id),
        CONSTRAINT agent_gitlab_connections_user_id_key UNIQUE (user_id)
    )
    """,
    r"""
    CREATE TABLE agent_repo_grants (
        id BIGSERIAL,
        user_id TEXT NOT NULL,
        installation_id BIGINT NOT NULL,
        account_login TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_repo_grants_pkey PRIMARY KEY (id),
        CONSTRAINT uq_agent_repo_grants_installation UNIQUE (user_id, installation_id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_repo_grants_user ON agent_repo_grants (user_id)
    """,
    r"""
    CREATE TABLE agent_ssh_servers (
        id UUID NOT NULL,
        user_id TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT DEFAULT '' NOT NULL,
        address TEXT NOT NULL,
        port INTEGER NOT NULL,
        username TEXT NOT NULL,
        pinned_ipv4 TEXT,
        host_key_type TEXT,
        host_key TEXT,
        scanned_ipv4 TEXT,
        scanned_host_keys JSONB,
        public_key TEXT NOT NULL,
        private_key_ciphertext TEXT,
        pending_public_key TEXT,
        pending_private_key_ciphertext TEXT,
        status TEXT DEFAULT 'pending' NOT NULL,
        last_check_at TIMESTAMPTZ,
        last_check_error TEXT,
        revision BIGINT DEFAULT 1 NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        archived_at TIMESTAMPTZ,
        CONSTRAINT agent_ssh_servers_address_check CHECK (char_length(address) BETWEEN 1 AND 253),
        CONSTRAINT agent_ssh_servers_description_check CHECK (char_length(description) <= 200),
        CONSTRAINT agent_ssh_servers_name_check CHECK (name ~ '^[a-z][a-z0-9-]{1,31}$'),
        CONSTRAINT agent_ssh_servers_port_check CHECK (port BETWEEN 1 AND 65535),
        CONSTRAINT agent_ssh_servers_revision_check CHECK (revision >= 1),
        CONSTRAINT agent_ssh_servers_status_check CHECK (status IN ('pending', 'ready')),
        CONSTRAINT agent_ssh_servers_username_check CHECK (char_length(username) BETWEEN 1 AND 32),
        CONSTRAINT ck_agent_ssh_servers_archived CHECK ((archived_at IS NULL) OR ((status = 'pending') AND (private_key_ciphertext IS NULL) AND (pending_private_key_ciphertext IS NULL))),
        CONSTRAINT ck_agent_ssh_servers_pending_key CHECK ((pending_public_key IS NULL) = (pending_private_key_ciphertext IS NULL)),
        CONSTRAINT ck_agent_ssh_servers_ready CHECK ((status <> 'ready') OR ((pinned_ipv4 IS NOT NULL) AND (host_key_type IS NOT NULL) AND (host_key IS NOT NULL) AND (private_key_ciphertext IS NOT NULL))),
        CONSTRAINT agent_ssh_servers_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_ssh_servers_owner ON agent_ssh_servers (user_id, created_at)
    """,
    r"""
    CREATE UNIQUE INDEX uq_agent_ssh_servers_owner_name ON agent_ssh_servers (user_id, name) WHERE archived_at IS NULL
    """,
    r"""
    CREATE TABLE agent_ssh_thread_bindings (
        thread_id TEXT NOT NULL,
        server_id UUID NOT NULL,
        enabled BOOLEAN DEFAULT true NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_ssh_thread_bindings_pkey PRIMARY KEY (thread_id, server_id),
        CONSTRAINT agent_ssh_thread_bindings_server_id_fkey FOREIGN KEY (server_id) REFERENCES agent_ssh_servers(id) ON DELETE CASCADE,
        CONSTRAINT agent_ssh_thread_bindings_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES agent_threads(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_ssh_thread_bindings_server ON agent_ssh_thread_bindings (server_id)
    """,
    r"""
    CREATE TABLE agent_web_search_admissions (
        call_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        job_id TEXT NOT NULL,
        attempt_id BIGINT NOT NULL,
        lease_generation BIGINT NOT NULL,
        admitted_at TIMESTAMPTZ DEFAULT clock_timestamp() NOT NULL,
        active_until TIMESTAMPTZ NOT NULL,
        CONSTRAINT agent_web_search_admissions_call_id_check CHECK (call_id ~ '^[0-9a-f]{32}$'),
        CONSTRAINT agent_web_search_admissions_lease_generation_check CHECK (lease_generation > 0),
        CONSTRAINT ck_agent_web_search_active_window CHECK (active_until >= admitted_at),
        CONSTRAINT agent_web_search_admissions_pkey PRIMARY KEY (call_id),
        CONSTRAINT fk_agent_web_search_attempt FOREIGN KEY (job_id, attempt_id) REFERENCES agent_attempts(job_id, id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_web_search_active ON agent_web_search_admissions (active_until)
    """,
    r"""
    CREATE INDEX idx_agent_web_search_admitted ON agent_web_search_admissions (admitted_at)
    """,
    r"""
    CREATE INDEX idx_agent_web_search_user_admitted ON agent_web_search_admissions (user_id, admitted_at)
    """,
    r"""
    CREATE TABLE agent_model_connection_checks (
        id BIGSERIAL,
        user_id TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_model_connection_checks_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_model_connection_checks_owner ON agent_model_connection_checks (user_id, created_at)
    """,
    r"""
    CREATE TABLE agent_model_connections (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        name TEXT NOT NULL,
        base_url TEXT NOT NULL,
        models TEXT[] NOT NULL,
        api_key_ciphertext TEXT,
        credential_revision BIGINT DEFAULT 1 NOT NULL,
        config_revision BIGINT DEFAULT 1 NOT NULL,
        enabled BOOLEAN DEFAULT true NOT NULL,
        model_checks JSONB DEFAULT '{}'::jsonb NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        deleted_at TIMESTAMPTZ,
        CONSTRAINT agent_model_connections_base_url_check CHECK ((char_length(base_url) BETWEEN 9 AND 512) AND (base_url ~~ 'https://%')),
        CONSTRAINT agent_model_connections_config_revision_check CHECK (config_revision >= 1),
        CONSTRAINT agent_model_connections_credential_revision_check CHECK (credential_revision >= 1),
        CONSTRAINT agent_model_connections_id_check CHECK (id ~ '^mconn_[0-9a-f]{32}$'),
        CONSTRAINT agent_model_connections_model_checks_check CHECK (jsonb_typeof(model_checks) = 'object'),
        CONSTRAINT agent_model_connections_models_check CHECK (cardinality(models) BETWEEN 1 AND 16),
        CONSTRAINT agent_model_connections_name_check CHECK ((char_length(name) BETWEEN 1 AND 64) AND (name !~ '[[:cntrl:]]')),
        CONSTRAINT ck_agent_model_connections_deleted CHECK ((deleted_at IS NULL) OR (NOT enabled)),
        CONSTRAINT ck_agent_model_connections_key CHECK ((deleted_at IS NULL) = (api_key_ciphertext IS NOT NULL)),
        CONSTRAINT agent_model_connections_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_model_connections_owner ON agent_model_connections (user_id, created_at)
    """,
    r"""
    CREATE UNIQUE INDEX uq_agent_model_connections_owner_name ON agent_model_connections (user_id, lower(name)) WHERE deleted_at IS NULL
    """,
    r"""
    CREATE TABLE agent_operator_model_connections (
        id TEXT NOT NULL,
        name TEXT NOT NULL,
        base_url TEXT NOT NULL,
        models TEXT[] NOT NULL,
        enabled BOOLEAN DEFAULT false NOT NULL,
        api_key_ciphertext TEXT,
        model_checks JSONB DEFAULT '{}'::jsonb NOT NULL,
        config_revision BIGINT DEFAULT 1 NOT NULL,
        credential_revision BIGINT DEFAULT 1 NOT NULL,
        key_refused_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        deleted_at TIMESTAMPTZ,
        CONSTRAINT agent_operator_model_connections_check CHECK ((deleted_at IS NOT NULL) OR (api_key_ciphertext IS NOT NULL)),
        CONSTRAINT agent_operator_model_connections_check1 CHECK ((deleted_at IS NULL) OR (NOT enabled)),
        CONSTRAINT agent_operator_model_connections_config_revision_check CHECK (config_revision >= 1),
        CONSTRAINT agent_operator_model_connections_credential_revision_check CHECK (credential_revision >= 1),
        CONSTRAINT agent_operator_model_connections_id_check CHECK (id ~ '^oconn_[0-9a-f]{32}$'),
        CONSTRAINT agent_operator_model_connections_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE UNIQUE INDEX uq_agent_operator_model_connections_name ON agent_operator_model_connections (lower(name)) WHERE deleted_at IS NULL
    """,
    r"""
    CREATE TABLE agent_operator_model_limits (
        operator_connection_id TEXT NOT NULL,
        model TEXT NOT NULL,
        input_price BIGINT,
        output_price BIGINT,
        cache_read_price BIGINT,
        cache_write_price BIGINT,
        CONSTRAINT agent_operator_model_limits_cache_read_price_check CHECK (cache_read_price > 0),
        CONSTRAINT agent_operator_model_limits_cache_write_price_check CHECK (cache_write_price > 0),
        CONSTRAINT agent_operator_model_limits_input_price_check CHECK (input_price >= 0),
        CONSTRAINT agent_operator_model_limits_output_price_check CHECK (output_price >= 0),
        CONSTRAINT agent_operator_model_limits_pkey PRIMARY KEY (operator_connection_id, model),
        CONSTRAINT agent_operator_model_limits_operator_connection_id_fkey FOREIGN KEY (operator_connection_id) REFERENCES agent_operator_model_connections(id)
    )
    """,
    r"""
    CREATE TABLE agent_operator_model_usage (
        operator_connection_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        model TEXT NOT NULL,
        day DATE NOT NULL,
        requests BIGINT DEFAULT 0 NOT NULL,
        cost_microusd BIGINT DEFAULT 0 NOT NULL,
        input_tokens BIGINT DEFAULT 0 NOT NULL,
        cache_read_tokens BIGINT DEFAULT 0 NOT NULL,
        cache_write_tokens BIGINT DEFAULT 0 NOT NULL,
        output_tokens BIGINT DEFAULT 0 NOT NULL,
        estimated_requests BIGINT DEFAULT 0 NOT NULL,
        CONSTRAINT agent_operator_model_usage_cache_read_tokens_check CHECK (cache_read_tokens >= 0),
        CONSTRAINT agent_operator_model_usage_cache_write_tokens_check CHECK (cache_write_tokens >= 0),
        CONSTRAINT agent_operator_model_usage_cost_microusd_check CHECK (cost_microusd >= 0),
        CONSTRAINT agent_operator_model_usage_estimated_requests_check CHECK (estimated_requests >= 0),
        CONSTRAINT agent_operator_model_usage_input_tokens_check CHECK (input_tokens >= 0),
        CONSTRAINT agent_operator_model_usage_output_tokens_check CHECK (output_tokens >= 0),
        CONSTRAINT agent_operator_model_usage_requests_check CHECK (requests >= 0),
        CONSTRAINT agent_operator_model_usage_pkey PRIMARY KEY (operator_connection_id, user_id, model, day)
    )
    """,
    r"""
    CREATE INDEX idx_agent_operator_model_usage_day ON agent_operator_model_usage (operator_connection_id, day)
    """,
    r"""
    CREATE INDEX idx_agent_operator_model_usage_user ON agent_operator_model_usage (user_id)
    """,
    r"""
    CREATE TABLE agent_mcp_capabilities (
        connection_id BIGINT NOT NULL,
        capability_revision BIGINT NOT NULL,
        config_revision BIGINT NOT NULL,
        protocol_version TEXT NOT NULL,
        server_name TEXT DEFAULT '' NOT NULL,
        server_version TEXT DEFAULT '' NOT NULL,
        tools JSONB DEFAULT '[]'::jsonb NOT NULL,
        resources JSONB DEFAULT '[]'::jsonb NOT NULL,
        resource_templates JSONB DEFAULT '[]'::jsonb NOT NULL,
        prompts JSONB DEFAULT '[]'::jsonb NOT NULL,
        support JSONB DEFAULT '{}'::jsonb NOT NULL,
        discovered_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_mcp_capabilities_pkey PRIMARY KEY (connection_id),
        CONSTRAINT agent_mcp_capabilities_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES agent_mcp_connections(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_ssh_server_events (
        id BIGSERIAL,
        user_id TEXT NOT NULL,
        server_id UUID NOT NULL,
        thread_id TEXT,
        kind TEXT NOT NULL,
        detail JSONB DEFAULT '{}'::jsonb NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_ssh_server_events_kind_check CHECK (kind IN ('created', 'updated', 'scanned', 'verified', 'check_failed', 'enabled', 'disabled', 'rekeyed', 'archived')),
        CONSTRAINT agent_ssh_server_events_pkey PRIMARY KEY (id),
        CONSTRAINT agent_ssh_server_events_server_id_fkey FOREIGN KEY (server_id) REFERENCES agent_ssh_servers(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_ssh_server_events_server ON agent_ssh_server_events (server_id, created_at)
    """,
    r"""
    CREATE TABLE agent_model_connection_residencies (
        thread_id TEXT NOT NULL,
        residency_generation BIGINT NOT NULL,
        connection_id TEXT NOT NULL,
        credential_revision BIGINT NOT NULL,
        CONSTRAINT agent_model_connection_residencies_credential_revision_check CHECK (credential_revision >= 1),
        CONSTRAINT agent_model_connection_residencies_residency_generation_check CHECK (residency_generation >= 1),
        CONSTRAINT agent_model_connection_residencies_pkey PRIMARY KEY (thread_id),
        CONSTRAINT agent_model_connection_residencies_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES agent_model_connections(id),
        CONSTRAINT agent_model_connection_residencies_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES agent_thread_sandbox_memberships(thread_id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_model_connection_residencies_connection ON agent_model_connection_residencies (connection_id)
    """,
    r"""
    CREATE TABLE agent_model_connection_scan_keys (
        id BIGSERIAL,
        sandbox_id TEXT NOT NULL,
        connection_id TEXT NOT NULL,
        credential_revision BIGINT NOT NULL,
        thread_id TEXT NOT NULL,
        key_ciphertext TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_model_connection_scan_keys_pkey PRIMARY KEY (id),
        CONSTRAINT uq_agent_model_connection_scan_keys UNIQUE (sandbox_id, connection_id, credential_revision),
        CONSTRAINT agent_model_connection_scan_keys_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES agent_model_connections(id) ON DELETE CASCADE,
        CONSTRAINT agent_model_connection_scan_keys_sandbox_id_fkey FOREIGN KEY (sandbox_id) REFERENCES agent_sandboxes(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_operator_connection_residencies (
        thread_id TEXT NOT NULL,
        residency_generation BIGINT NOT NULL,
        operator_connection_id TEXT NOT NULL,
        credential_revision BIGINT NOT NULL,
        CONSTRAINT agent_operator_connection_residencie_residency_generation_check CHECK (residency_generation >= 1),
        CONSTRAINT agent_operator_connection_residencies_credential_revision_check CHECK (credential_revision >= 1),
        CONSTRAINT agent_operator_connection_residencies_pkey PRIMARY KEY (thread_id),
        CONSTRAINT agent_operator_connection_residenci_operator_connection_id_fkey FOREIGN KEY (operator_connection_id) REFERENCES agent_operator_model_connections(id),
        CONSTRAINT agent_operator_connection_residencies_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES agent_thread_sandbox_memberships(thread_id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_operator_connection_residencies_connection ON agent_operator_connection_residencies (operator_connection_id)
    """,
)

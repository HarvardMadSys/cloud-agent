"""Compute connections, nodes and allocations, and CloudLab autoscaling.

Part of revision ``0141_schema_baseline``, which runs these statements in
order. A database at that revision already holds them, so they are never
edited: a change to the schema is a new revision.
"""

#: The compute tables, each followed by its indexes.
STATEMENTS: tuple[str, ...] = (
    r"""
    CREATE TABLE agent_compute_connections (
        id TEXT NOT NULL,
        name TEXT NOT NULL,
        provider_id TEXT NOT NULL,
        configuration JSONB DEFAULT '{}'::jsonb NOT NULL,
        secret_ciphertext TEXT NOT NULL,
        masked_summary TEXT DEFAULT '' NOT NULL,
        status TEXT DEFAULT 'unverified' NOT NULL,
        revision BIGINT DEFAULT 1 NOT NULL,
        observed_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_compute_connections_revision_check CHECK (revision > 0),
        CONSTRAINT agent_compute_connections_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE TABLE agent_compute_deployment_profiles (
        id TEXT NOT NULL,
        label TEXT NOT NULL,
        configuration JSONB NOT NULL,
        source_bundle BYTEA NOT NULL,
        source_sha256 TEXT NOT NULL,
        secret_ciphertext TEXT NOT NULL,
        revision BIGINT DEFAULT 1 NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_compute_deployment_profiles_configuration_check CHECK (jsonb_typeof(configuration) = 'object'),
        CONSTRAINT agent_compute_deployment_profiles_revision_check CHECK (revision > 0),
        CONSTRAINT agent_compute_deployment_profiles_source_sha256_check CHECK (source_sha256 ~ '^[a-f0-9]{64}$'),
        CONSTRAINT agent_compute_deployment_profiles_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE UNIQUE INDEX idx_compute_automatic_setup_slot ON agent_compute_deployment_profiles (((configuration #>> '{automatic_setup,request_id}'::text[])), ((configuration #>> '{automatic_setup,slot}'::text[]))) WHERE configuration ? 'automatic_setup'
    """,
    r"""
    CREATE TABLE agent_cloudlab_autoscaling_policy (
        id BOOLEAN DEFAULT true NOT NULL,
        enabled BOOLEAN DEFAULT false NOT NULL,
        min_hosts INTEGER DEFAULT 0 NOT NULL,
        max_hosts INTEGER DEFAULT 0 NOT NULL,
        connection_id TEXT,
        ssh_connection_id TEXT,
        configuration JSONB DEFAULT '{}'::jsonb NOT NULL,
        deployment_profiles TEXT[] DEFAULT '{}'::text[] NOT NULL,
        sandbox_storage_path TEXT,
        renewal_policy JSONB DEFAULT '{}'::jsonb NOT NULL,
        slot_policy JSONB DEFAULT '{}'::jsonb NOT NULL,
        scale_up_sustain_seconds INTEGER DEFAULT 120 NOT NULL,
        scale_down_idle_seconds INTEGER DEFAULT 3600 NOT NULL,
        cooldown_seconds INTEGER DEFAULT 600 NOT NULL,
        scale_down_enabled BOOLEAN DEFAULT false NOT NULL,
        revision BIGINT DEFAULT 0 NOT NULL,
        updated_by TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_cloudlab_autoscaling_configuration_object CHECK (jsonb_typeof(configuration) = 'object'),
        CONSTRAINT agent_cloudlab_autoscaling_host_order CHECK (min_hosts <= max_hosts),
        CONSTRAINT agent_cloudlab_autoscaling_polic_scale_up_sustain_seconds_check CHECK (scale_up_sustain_seconds BETWEEN 0 AND 86400),
        CONSTRAINT agent_cloudlab_autoscaling_policy_cooldown_seconds_check CHECK (cooldown_seconds BETWEEN 0 AND 86400),
        CONSTRAINT agent_cloudlab_autoscaling_policy_max_hosts_check CHECK (max_hosts BETWEEN 0 AND 8),
        CONSTRAINT agent_cloudlab_autoscaling_policy_min_hosts_check CHECK (min_hosts BETWEEN 0 AND 8),
        CONSTRAINT agent_cloudlab_autoscaling_policy_revision_check CHECK (revision >= 0),
        CONSTRAINT agent_cloudlab_autoscaling_policy_scale_down_idle_seconds_check CHECK (scale_down_idle_seconds BETWEEN 60 AND 604800),
        CONSTRAINT agent_cloudlab_autoscaling_policy_singleton CHECK (id),
        CONSTRAINT agent_cloudlab_autoscaling_renewal_object CHECK (jsonb_typeof(renewal_policy) = 'object'),
        CONSTRAINT agent_cloudlab_autoscaling_slot_object CHECK (jsonb_typeof(slot_policy) = 'object'),
        CONSTRAINT agent_cloudlab_autoscaling_policy_pkey PRIMARY KEY (id),
        CONSTRAINT agent_cloudlab_autoscaling_policy_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES agent_compute_connections(id) ON DELETE RESTRICT,
        CONSTRAINT agent_cloudlab_autoscaling_policy_ssh_connection_id_fkey FOREIGN KEY (ssh_connection_id) REFERENCES agent_compute_connections(id) ON DELETE RESTRICT
    )
    """,
    r"""
    CREATE TABLE agent_cloudlab_autoscaling_runtime (
        id BOOLEAN DEFAULT true NOT NULL,
        generation BIGINT DEFAULT 0 NOT NULL,
        pressure_since TIMESTAMPTZ,
        idle_since TIMESTAMPTZ,
        cooldown_until TIMESTAMPTZ,
        queue_pressure INTEGER DEFAULT 0 NOT NULL,
        slot_status JSONB DEFAULT '[]'::jsonb NOT NULL,
        last_decision JSONB DEFAULT '{}'::jsonb NOT NULL,
        last_decision_at TIMESTAMPTZ,
        blocker_code TEXT,
        blocker_message TEXT,
        observed_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_cloudlab_autoscaling_decision_object CHECK (jsonb_typeof(last_decision) = 'object'),
        CONSTRAINT agent_cloudlab_autoscaling_runtime_generation_check CHECK (generation >= 0),
        CONSTRAINT agent_cloudlab_autoscaling_runtime_queue_pressure_check CHECK (queue_pressure >= 0),
        CONSTRAINT agent_cloudlab_autoscaling_runtime_singleton CHECK (id),
        CONSTRAINT agent_cloudlab_autoscaling_slot_status_array CHECK (jsonb_typeof(slot_status) = 'array'),
        CONSTRAINT agent_cloudlab_autoscaling_runtime_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE TABLE agent_compute_allocations (
        id TEXT NOT NULL,
        name TEXT NOT NULL,
        provider_id TEXT NOT NULL,
        connection_id TEXT,
        ssh_connection_id TEXT,
        external_id TEXT,
        mode TEXT NOT NULL,
        management_mode TEXT DEFAULT 'observe' NOT NULL,
        configuration JSONB DEFAULT '{}'::jsonb NOT NULL,
        deployment_profile JSONB DEFAULT '{}'::jsonb NOT NULL,
        policy JSONB DEFAULT '{}'::jsonb NOT NULL,
        revision BIGINT DEFAULT 1 NOT NULL,
        desired_state TEXT DEFAULT 'present' NOT NULL,
        observed_state TEXT DEFAULT 'unknown' NOT NULL,
        provider_state TEXT,
        expires_at TIMESTAMPTZ,
        expiration_known BOOLEAN DEFAULT false NOT NULL,
        lease_managed BOOLEAN DEFAULT false NOT NULL,
        release_supported BOOLEAN DEFAULT false NOT NULL,
        observed_at TIMESTAMPTZ,
        observation_error TEXT,
        scope_complete BOOLEAN DEFAULT false NOT NULL,
        inventory_verified_at TIMESTAMPTZ,
        inventory_verified_nodes JSONB DEFAULT '[]'::jsonb NOT NULL,
        release_committed_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        slot_host TEXT,
        slot_namespace TEXT,
        predecessor_id TEXT,
        CONSTRAINT agent_compute_allocations_desired_state_check CHECK (desired_state IN ('present', 'absent')),
        CONSTRAINT agent_compute_allocations_management_mode_check CHECK (management_mode IN ('observe', 'manage')),
        CONSTRAINT agent_compute_allocations_mode_check CHECK (mode IN ('attach', 'provision')),
        CONSTRAINT agent_compute_allocations_revision_check CHECK (revision > 0),
        CONSTRAINT agent_compute_allocations_pkey PRIMARY KEY (id),
        CONSTRAINT agent_compute_allocations_provider_id_external_id_key UNIQUE (provider_id, external_id),
        CONSTRAINT agent_compute_allocations_connection_id_fkey FOREIGN KEY (connection_id) REFERENCES agent_compute_connections(id),
        CONSTRAINT agent_compute_allocations_predecessor_id_fkey FOREIGN KEY (predecessor_id) REFERENCES agent_compute_allocations(id),
        CONSTRAINT agent_compute_allocations_ssh_connection_id_fkey FOREIGN KEY (ssh_connection_id) REFERENCES agent_compute_connections(id)
    )
    """,
    r"""
    CREATE UNIQUE INDEX idx_compute_allocation_deployment_profile ON agent_compute_allocations (((deployment_profile ->> 'id'))) WHERE (deployment_profile ? 'id') AND (observed_state <> ALL (ARRAY['terminated', 'absent']))
    """,
    r"""
    CREATE INDEX idx_compute_allocations_predecessor ON agent_compute_allocations (predecessor_id) WHERE predecessor_id IS NOT NULL
    """,
    r"""
    CREATE TABLE agent_compute_nodes (
        id TEXT NOT NULL,
        allocation_id TEXT NOT NULL,
        provider_node_id TEXT NOT NULL,
        instance_identity TEXT NOT NULL,
        name TEXT NOT NULL,
        connection JSONB DEFAULT '{}'::jsonb NOT NULL,
        managed BOOLEAN DEFAULT true NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_compute_nodes_allocation_id_instance_identity_key UNIQUE (allocation_id, instance_identity),
        CONSTRAINT agent_compute_nodes_allocation_id_provider_node_id_key UNIQUE (allocation_id, provider_node_id),
        CONSTRAINT agent_compute_nodes_pkey PRIMARY KEY (id),
        CONSTRAINT agent_compute_nodes_allocation_id_fkey FOREIGN KEY (allocation_id) REFERENCES agent_compute_allocations(id)
    )
    """,
    r"""
    CREATE TABLE agent_compute_operations (
        id TEXT NOT NULL,
        request_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        kind TEXT NOT NULL,
        allocation_id TEXT,
        parameters JSONB DEFAULT '{}'::jsonb NOT NULL,
        requested_by TEXT,
        state TEXT DEFAULT 'pending' NOT NULL,
        step TEXT DEFAULT 'pending' NOT NULL,
        message TEXT,
        result JSONB DEFAULT '{}'::jsonb NOT NULL,
        generation BIGINT DEFAULT 0 NOT NULL,
        worker_id TEXT,
        lease_expires_at TIMESTAMPTZ,
        next_attempt_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        completed_at TIMESTAMPTZ,
        CONSTRAINT agent_compute_operations_generation_check CHECK (generation >= 0),
        CONSTRAINT agent_compute_operations_state_check CHECK (state IN ('pending', 'running', 'waiting', 'blocked', 'succeeded', 'failed', 'unknown', 'cancelled')),
        CONSTRAINT agent_compute_operations_pkey PRIMARY KEY (id),
        CONSTRAINT agent_compute_operations_request_id_key UNIQUE (request_id),
        CONSTRAINT agent_compute_operations_allocation_id_fkey FOREIGN KEY (allocation_id) REFERENCES agent_compute_allocations(id)
    )
    """,
    r"""
    CREATE UNIQUE INDEX idx_compute_one_active_rotation ON agent_compute_operations (allocation_id) WHERE (kind = 'rotate') AND (state <> ALL (ARRAY['succeeded', 'failed', 'cancelled']))
    """,
    r"""
    CREATE INDEX idx_compute_operations_allocation ON agent_compute_operations (allocation_id)
    """,
    r"""
    CREATE INDEX idx_compute_operations_due ON agent_compute_operations (next_attempt_at) WHERE state = ANY (ARRAY['pending', 'running', 'waiting'])
    """,
    r"""
    CREATE TABLE agent_cloudlab_autoscaling_members (
        allocation_id TEXT NOT NULL,
        deployment_profile TEXT NOT NULL,
        state TEXT DEFAULT 'provisioning' NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_cloudlab_autoscaling_members_state_check CHECK (state IN ('provisioning', 'active', 'retiring', 'released', 'blocked')),
        CONSTRAINT agent_cloudlab_autoscaling_members_pkey PRIMARY KEY (allocation_id),
        CONSTRAINT agent_cloudlab_autoscaling_members_allocation_id_fkey FOREIGN KEY (allocation_id) REFERENCES agent_compute_allocations(id) ON DELETE RESTRICT
    )
    """,
    r"""
    CREATE TABLE agent_cloudlab_autoscaling_profile_reservations (
        deployment_profile TEXT NOT NULL,
        profile_snapshot JSONB NOT NULL,
        allocation_id TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_cloudlab_autoscaling_profile_snapshot_object CHECK (jsonb_typeof(profile_snapshot) = 'object'),
        CONSTRAINT agent_cloudlab_autoscaling_profile_reservatio_allocation_id_key UNIQUE (allocation_id),
        CONSTRAINT agent_cloudlab_autoscaling_profile_reservations_pkey PRIMARY KEY (deployment_profile),
        CONSTRAINT agent_cloudlab_autoscaling_profile_reservati_allocation_id_fkey FOREIGN KEY (allocation_id) REFERENCES agent_compute_allocations(id) ON DELETE RESTRICT
    )
    """,
    r"""
    CREATE TABLE agent_compute_node_registrations (
        id TEXT NOT NULL,
        allocation_id TEXT NOT NULL,
        operation_id TEXT NOT NULL,
        token_hash TEXT NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        host_keys JSONB,
        registered_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_compute_node_registrations_check CHECK ((host_keys IS NULL) = (registered_at IS NULL)),
        CONSTRAINT agent_compute_node_registrations_host_keys_check CHECK ((host_keys IS NULL) OR (jsonb_typeof(host_keys) = 'array')),
        CONSTRAINT agent_compute_node_registrations_pkey PRIMARY KEY (id),
        CONSTRAINT agent_compute_node_registrations_token_hash_key UNIQUE (token_hash),
        CONSTRAINT agent_compute_node_registrations_allocation_id_fkey FOREIGN KEY (allocation_id) REFERENCES agent_compute_allocations(id),
        CONSTRAINT agent_compute_node_registrations_operation_id_fkey FOREIGN KEY (operation_id) REFERENCES agent_compute_operations(id)
    )
    """,
    r"""
    CREATE INDEX idx_compute_node_registrations_allocation ON agent_compute_node_registrations (allocation_id, created_at)
    """,
)

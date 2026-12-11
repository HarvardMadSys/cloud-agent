"""Chats: threads, turns, attempts and their events, messages and resources.

Part of revision ``0141_schema_baseline``, which runs these statements in
order. A database at that revision already holds them, so they are never
edited: a change to the schema is a new revision.
"""

#: The conversations tables, each followed by its indexes.
STATEMENTS: tuple[str, ...] = (
    r"""
    CREATE TABLE agent_threads (
        id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        repo TEXT,
        title TEXT NOT NULL,
        title_source TEXT DEFAULT 'manual' NOT NULL,
        archived_at TIMESTAMPTZ,
        pinned_at TIMESTAMPTZ,
        deleted_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        setup_script TEXT,
        execution_profile TEXT NOT NULL,
        goal_objective TEXT,
        goal_state TEXT,
        goal_pause_reason TEXT,
        goal_revision INTEGER DEFAULT 0 NOT NULL,
        goal_max_rounds INTEGER,
        goal_created_at TIMESTAMPTZ,
        goal_updated_at TIMESTAMPTZ,
        goal_id TEXT,
        goal_pause_detail TEXT,
        goal_completion_basis TEXT,
        goal_completed_by_job_id TEXT,
        goal_repairs_used INTEGER DEFAULT 0 NOT NULL,
        user_input_seq BIGINT DEFAULT 0 NOT NULL,
        queue_paused_reason TEXT,
        queue_settled_job_id TEXT,
        revision BIGINT DEFAULT 0 NOT NULL,
        plugins JSONB DEFAULT '[]'::jsonb NOT NULL,
        environment_binding_id TEXT,
        CONSTRAINT agent_threads_goal_pause_detail_check CHECK ((goal_pause_detail IS NULL) OR (char_length(goal_pause_detail) <= 2000)),
        CONSTRAINT agent_threads_queue_paused_reason_check CHECK (queue_paused_reason IN ('stopped', 'failed', 'archived')),
        CONSTRAINT agent_threads_title_source_check CHECK (title_source IN ('fallback', 'generated', 'manual', 'inherited')),
        CONSTRAINT ck_agent_threads_execution_profile CHECK (execution_profile IN ('trusted-v1', 'untrusted-kata-v1')),
        CONSTRAINT ck_agent_threads_goal_complete_shape CHECK ((goal_state <> 'complete') OR ((goal_completion_basis IS NOT NULL) AND (goal_completed_by_job_id IS NOT NULL))),
        CONSTRAINT ck_agent_threads_goal_pause_reason CHECK ((goal_pause_reason IS NULL) OR (goal_pause_reason IN ('user', 'fork', 'needs_input', 'round_limit', 'execution_failed', 'cancelled', 'report_invalid', 'report_unavailable', 'runtime_unsupported', 'context_lost', 'access_denied', 'quota_unavailable', 'scheduling_failed', 'archived'))),
        CONSTRAINT ck_agent_threads_goal_paused_shape CHECK ((goal_state <> 'paused') OR ((goal_pause_reason IS NOT NULL) AND (goal_pause_detail IS NOT NULL))),
        CONSTRAINT ck_agent_threads_goal_shape CHECK (((goal_objective IS NULL) = (goal_id IS NULL)) AND ((goal_max_rounds IS NULL) OR ((goal_objective IS NOT NULL) AND (goal_max_rounds >= 1))) AND ((goal_pause_reason IS NOT NULL) OR (goal_pause_detail IS NULL)) AND (goal_repairs_used >= 0)),
        CONSTRAINT ck_agent_threads_goal_state CHECK ((goal_state IS NULL) OR (goal_state IN ('active', 'paused', 'complete'))),
        CONSTRAINT ck_agent_threads_goal_state_present CHECK ((goal_objective IS NULL) = (goal_state IS NULL)),
        CONSTRAINT ck_agent_threads_plugins_array CHECK (jsonb_typeof(plugins) = 'array'),
        CONSTRAINT agent_threads_pkey PRIMARY KEY (id),
        CONSTRAINT uq_agent_threads_owner UNIQUE (id, user_id)
    )
    """,
    r"""
    CREATE INDEX agent_environment_thread_binding ON agent_threads (environment_binding_id) WHERE environment_binding_id IS NOT NULL
    """,
    r"""
    CREATE INDEX idx_agent_threads_active_goal ON agent_threads (goal_updated_at) WHERE goal_state = 'active'
    """,
    r"""
    CREATE INDEX idx_agent_threads_archive_history ON agent_threads (user_id, archived_at DESC, id DESC) WHERE deleted_at IS NULL
    """,
    r"""
    CREATE INDEX idx_agent_threads_user_repo ON agent_threads (user_id, repo)
    """,
    r"""
    CREATE TABLE agent_goal_wakeups (
        id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        goal_id TEXT,
        revision INTEGER NOT NULL,
        trigger TEXT NOT NULL,
        trigger_ref TEXT NOT NULL,
        state TEXT DEFAULT 'pending' NOT NULL,
        waiting_job_id TEXT,
        attempts INTEGER DEFAULT 0 NOT NULL,
        detail TEXT,
        lease_owner TEXT,
        lease_expires_at TIMESTAMPTZ,
        not_before TIMESTAMPTZ DEFAULT now() NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_goal_wakeups_attempts_check CHECK (attempts >= 0),
        CONSTRAINT agent_goal_wakeups_state_check CHECK (state IN ('pending', 'processed')),
        CONSTRAINT agent_goal_wakeups_trigger_check CHECK (trigger IN ('owner', 'finish')),
        CONSTRAINT agent_goal_wakeups_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_goal_wakeups_due ON agent_goal_wakeups (not_before) WHERE state = 'pending'
    """,
    r"""
    CREATE INDEX idx_agent_goal_wakeups_thread ON agent_goal_wakeups (thread_id, created_at DESC)
    """,
    r"""
    CREATE INDEX idx_agent_goal_wakeups_waiting ON agent_goal_wakeups (waiting_job_id) WHERE (state = 'pending') AND (waiting_job_id IS NOT NULL)
    """,
    r"""
    CREATE UNIQUE INDEX uq_agent_goal_wakeups_event ON agent_goal_wakeups (thread_id, trigger, trigger_ref) WHERE state = 'pending'
    """,
    r"""
    CREATE TABLE agent_thread_pull_requests (
        thread_id TEXT NOT NULL,
        repo TEXT NOT NULL,
        number INTEGER NOT NULL,
        url TEXT NOT NULL,
        job_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        head_ref TEXT NOT NULL,
        base_ref TEXT NOT NULL,
        draft BOOLEAN DEFAULT false NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_thread_pull_requests_number_check CHECK (number > 0),
        CONSTRAINT agent_thread_pull_requests_pkey PRIMARY KEY (thread_id, repo, number),
        CONSTRAINT agent_thread_pull_requests_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES agent_threads(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_thread_pull_requests_recent ON agent_thread_pull_requests (thread_id, created_at DESC)
    """,
    r"""
    CREATE TABLE agent_thread_incident_cursors (
        thread_id TEXT NOT NULL,
        told_through BIGINT NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_thread_incident_cursors_told_through_check CHECK (told_through >= 0),
        CONSTRAINT agent_thread_incident_cursors_pkey PRIMARY KEY (thread_id),
        CONSTRAINT agent_thread_incident_cursors_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES agent_threads(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_jobs (
        id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        parent_job_id TEXT,
        turn_no INTEGER NOT NULL,
        native_turn_no INTEGER,
        fork_source_job_id TEXT,
        base_sha TEXT,
        task_prompt TEXT NOT NULL,
        runtime TEXT NOT NULL,
        model TEXT NOT NULL,
        reasoning_effort TEXT,
        state TEXT DEFAULT 'queued' NOT NULL,
        cancel_requested BOOLEAN DEFAULT false NOT NULL,
        terminal_resume_pending BOOLEAN DEFAULT false NOT NULL,
        current_attempt_id BIGINT,
        published_pr_url TEXT,
        detail TEXT,
        metadata JSONB,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        client_request_id TEXT,
        client_request_fingerprint TEXT,
        skills JSONB,
        attachments JSONB,
        turn_source TEXT DEFAULT 'human' NOT NULL,
        goal_round INTEGER,
        goal_revision INTEGER,
        goal_id TEXT,
        goal_round_kind TEXT,
        goal_repair_round INTEGER,
        goal_report_parse TEXT,
        goal_report_outcome TEXT,
        goal_report_evidence JSONB,
        goal_report_reason TEXT,
        goal_report_digest TEXT,
        goal_report_detail TEXT,
        input_seq_at_create BIGINT DEFAULT 0 NOT NULL,
        revision BIGINT DEFAULT 0 NOT NULL,
        claim_retry_at TIMESTAMPTZ,
        model_connection_id TEXT,
        CONSTRAINT agent_jobs_attachments_check CHECK ((attachments IS NULL) OR (jsonb_typeof(attachments) = 'array')),
        CONSTRAINT agent_jobs_goal_report_detail_check CHECK ((goal_report_detail IS NULL) OR (char_length(goal_report_detail) <= 500)),
        CONSTRAINT agent_jobs_goal_report_outcome_check CHECK ((goal_report_outcome IS NULL) OR (goal_report_outcome IN ('complete', 'needs_input'))),
        CONSTRAINT agent_jobs_goal_report_parse_check CHECK ((goal_report_parse IS NULL) OR (goal_report_parse IN ('absent', 'valid', 'invalid', 'unavailable'))),
        CONSTRAINT agent_jobs_goal_report_reason_check CHECK ((goal_report_reason IS NULL) OR (char_length(goal_report_reason) <= 2000)),
        CONSTRAINT agent_jobs_native_turn_no_check CHECK (native_turn_no > 0),
        CONSTRAINT agent_jobs_skills_check CHECK ((skills IS NULL) OR (jsonb_typeof(skills) = 'array')),
        CONSTRAINT agent_jobs_state_check CHECK (state IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
        CONSTRAINT agent_jobs_turn_no_check CHECK (turn_no > 0),
        CONSTRAINT agent_jobs_turn_source_check CHECK (turn_source IN ('human', 'goal')),
        CONSTRAINT ck_agent_jobs_client_request_complete CHECK ((client_request_id IS NULL) = (client_request_fingerprint IS NULL)),
        CONSTRAINT ck_agent_jobs_fork_copy_is_terminal CHECK ((fork_source_job_id IS NULL) OR (state IN ('succeeded', 'failed', 'cancelled'))),
        CONSTRAINT ck_agent_jobs_goal_report_shape CHECK ((goal_report_parse IS NULL) OR (goal_id IS NOT NULL)),
        CONSTRAINT ck_agent_jobs_goal_round_kind CHECK ((goal_round_kind IS NULL) OR (goal_round_kind IN ('work', 'repair'))),
        CONSTRAINT ck_agent_jobs_root_turn_has_no_parent CHECK ((turn_no = 1) = (parent_job_id IS NULL)),
        CONSTRAINT ck_agent_jobs_succeeded_has_native_turn CHECK ((state <> 'succeeded') OR (native_turn_no IS NOT NULL)),
        CONSTRAINT agent_jobs_pkey PRIMARY KEY (id),
        CONSTRAINT uq_agent_jobs_thread UNIQUE (thread_id, id),
        CONSTRAINT uq_agent_jobs_thread_turn UNIQUE (thread_id, turn_no),
        CONSTRAINT agent_jobs_fork_source_job_id_fkey FOREIGN KEY (fork_source_job_id) REFERENCES agent_jobs(id),
        CONSTRAINT fk_agent_jobs_parent_same_thread FOREIGN KEY (thread_id, parent_job_id) REFERENCES agent_jobs(thread_id, id),
        CONSTRAINT fk_agent_jobs_thread_owner FOREIGN KEY (thread_id, user_id) REFERENCES agent_threads(id, user_id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_jobs_created ON agent_jobs (created_at DESC, id DESC)
    """,
    r"""
    CREATE INDEX idx_agent_jobs_current_attempt ON agent_jobs (current_attempt_id) WHERE current_attempt_id IS NOT NULL
    """,
    r"""
    CREATE INDEX idx_agent_jobs_fork_source ON agent_jobs (fork_source_job_id) WHERE fork_source_job_id IS NOT NULL
    """,
    r"""
    CREATE UNIQUE INDEX idx_agent_jobs_native_turn ON agent_jobs (thread_id, native_turn_no) WHERE native_turn_no IS NOT NULL
    """,
    r"""
    CREATE INDEX idx_agent_jobs_notification_active ON agent_jobs (user_id, id) WHERE state = ANY (ARRAY['queued', 'running'])
    """,
    r"""
    CREATE INDEX idx_agent_jobs_pending_thread ON agent_jobs (thread_id) WHERE state = 'queued'
    """,
    r"""
    CREATE INDEX idx_agent_jobs_queued ON agent_jobs (created_at) WHERE state = 'queued'
    """,
    r"""
    CREATE INDEX idx_agent_jobs_queued_parent ON agent_jobs (parent_job_id) WHERE state = 'queued'
    """,
    r"""
    CREATE INDEX idx_agent_jobs_terminal_resume ON agent_jobs (updated_at, id) WHERE terminal_resume_pending
    """,
    r"""
    CREATE INDEX idx_agent_jobs_thread_activity ON agent_jobs (thread_id, updated_at DESC)
    """,
    r"""
    CREATE INDEX idx_agent_jobs_thread_goal_queued ON agent_jobs (thread_id) WHERE (state = 'queued') AND (turn_source = 'goal')
    """,
    r"""
    CREATE INDEX idx_agent_jobs_unfinished_thread ON agent_jobs (thread_id, turn_no) WHERE state = ANY (ARRAY['queued', 'running'])
    """,
    r"""
    CREATE INDEX idx_agent_jobs_user ON agent_jobs (user_id, created_at DESC)
    """,
    r"""
    CREATE UNIQUE INDEX uq_agent_jobs_client_request ON agent_jobs (user_id, client_request_id) WHERE client_request_id IS NOT NULL
    """,
    r"""
    CREATE TABLE agent_attempts (
        id BIGSERIAL,
        job_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        attempt_no INTEGER NOT NULL,
        lease_owner TEXT NOT NULL,
        lease_generation BIGINT NOT NULL,
        lease_expires_at TIMESTAMPTZ NOT NULL,
        terminal_ready BOOLEAN DEFAULT false NOT NULL,
        base_sha TEXT,
        status TEXT DEFAULT 'running' NOT NULL,
        started_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        finished_at TIMESTAMPTZ,
        host_id TEXT,
        sandbox_runtime TEXT,
        sandbox_image_digest TEXT,
        runtime_version TEXT,
        host_kernel TEXT,
        guest_kernel TEXT,
        continuity_mode TEXT,
        context_status TEXT,
        CONSTRAINT agent_attempts_attempt_no_check CHECK (attempt_no > 0),
        CONSTRAINT agent_attempts_context_status_check CHECK (context_status IN ('new', 'live', 'restored', 'lost')),
        CONSTRAINT agent_attempts_continuity_mode_check CHECK (continuity_mode IN ('hot', 'warm_native')),
        CONSTRAINT agent_attempts_lease_generation_check CHECK (lease_generation > 0),
        CONSTRAINT agent_attempts_status_check CHECK (status IN ('running', 'finished', 'superseded', 'aborted')),
        CONSTRAINT ck_agent_attempts_finished_when_not_running CHECK ((status = 'running') = (finished_at IS NULL)),
        CONSTRAINT agent_attempts_pkey PRIMARY KEY (id),
        CONSTRAINT uq_agent_attempts_job UNIQUE (job_id, id),
        CONSTRAINT uq_agent_attempts_job_no UNIQUE (job_id, attempt_no),
        CONSTRAINT uq_agent_attempts_thread UNIQUE (thread_id, id),
        CONSTRAINT agent_attempts_host_id_fkey FOREIGN KEY (host_id) REFERENCES agent_runner_hosts(host) ON DELETE SET NULL,
        CONSTRAINT fk_agent_attempts_job_thread FOREIGN KEY (job_id, thread_id) REFERENCES agent_jobs(id, thread_id)
    ) WITH (fillfactor='85')
    """,
    r"""
    CREATE INDEX idx_agent_attempts_host ON agent_attempts (host_id) WHERE host_id IS NOT NULL
    """,
    r"""
    CREATE INDEX idx_agent_attempts_running ON agent_attempts (id) WHERE status = 'running'
    """,
    r"""
    CREATE TABLE agent_job_events (
        id BIGSERIAL,
        job_id TEXT NOT NULL,
        attempt_id BIGINT NOT NULL,
        seq INTEGER NOT NULL,
        client_seq BIGINT,
        event_type TEXT NOT NULL,
        payload JSONB,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        usage_summary JSONB,
        CONSTRAINT agent_job_events_event_type_check CHECK (event_type <> ''),
        CONSTRAINT agent_job_events_seq_check CHECK (seq > 0),
        CONSTRAINT agent_job_events_pkey PRIMARY KEY (id),
        CONSTRAINT uq_agent_job_events_attempt_seq UNIQUE (attempt_id, seq),
        CONSTRAINT fk_agent_job_events_attempt_job FOREIGN KEY (job_id, attempt_id) REFERENCES agent_attempts(job_id, id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_job_events_job ON agent_job_events (job_id, id)
    """,
    r"""
    CREATE INDEX idx_agent_job_events_tool_use ON agent_job_events (job_id) WHERE event_type = 'tool_use'
    """,
    r"""
    CREATE UNIQUE INDEX uq_agent_job_events_attempt_client_seq ON agent_job_events (attempt_id, client_seq) WHERE client_seq IS NOT NULL
    """,
    r"""
    CREATE TABLE agent_thread_messages (
        id BIGSERIAL,
        thread_id TEXT NOT NULL,
        job_id TEXT NOT NULL,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        source_event_id BIGINT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        truncated BOOLEAN DEFAULT false NOT NULL,
        mid_turn BOOLEAN DEFAULT false NOT NULL,
        CONSTRAINT agent_thread_messages_role_check CHECK (role IN ('user', 'assistant')),
        CONSTRAINT ck_agent_thread_messages_mid_turn_user CHECK ((NOT mid_turn) OR (role = 'user')),
        CONSTRAINT agent_thread_messages_pkey PRIMARY KEY (id),
        CONSTRAINT agent_thread_messages_source_event_id_key UNIQUE (source_event_id),
        CONSTRAINT agent_thread_messages_source_event_id_fkey FOREIGN KEY (source_event_id) REFERENCES agent_job_events(id) ON DELETE SET NULL,
        CONSTRAINT fk_agent_thread_messages_job_thread FOREIGN KEY (thread_id, job_id) REFERENCES agent_jobs(thread_id, id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_thread_messages_job_order ON agent_thread_messages (job_id, (
    CASE
        WHEN ((role = 'user') AND (NOT mid_turn)) THEN 0
        ELSE 1
    END), id)
    """,
    r"""
    CREATE INDEX idx_agent_thread_messages_thread ON agent_thread_messages (thread_id, id)
    """,
    r"""
    CREATE UNIQUE INDEX idx_agent_thread_messages_user_job ON agent_thread_messages (job_id) WHERE (role = 'user') AND (NOT mid_turn)
    """,
    r"""
    CREATE TABLE agent_pending_messages (
        id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        "position" BIGINT DEFAULT nextval('agent_pending_message_position_seq'::regclass) NOT NULL,
        state TEXT NOT NULL,
        revision INTEGER DEFAULT 1 NOT NULL,
        prompt TEXT NOT NULL,
        skill_ids JSONB,
        attachment_ids JSONB,
        model TEXT,
        reasoning_effort TEXT,
        client_request_id TEXT,
        client_request_fingerprint TEXT,
        send_now_job_id TEXT,
        send_now_requested_at TIMESTAMPTZ,
        last_error TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        send_now_handed_off BOOLEAN DEFAULT false NOT NULL,
        model_connection_id TEXT,
        CONSTRAINT agent_pending_messages_attachment_ids_check CHECK ((attachment_ids IS NULL) OR (jsonb_typeof(attachment_ids) = 'array')),
        CONSTRAINT agent_pending_messages_last_error_check CHECK ((last_error IS NULL) OR (char_length(last_error) <= 2000)),
        CONSTRAINT agent_pending_messages_prompt_check CHECK (char_length(prompt) BETWEEN 1 AND 100000),
        CONSTRAINT agent_pending_messages_revision_check CHECK (revision >= 1),
        CONSTRAINT agent_pending_messages_skill_ids_check CHECK ((skill_ids IS NULL) OR (jsonb_typeof(skill_ids) = 'array')),
        CONSTRAINT agent_pending_messages_state_check CHECK (state IN ('queued', 'held', 'sending')),
        CONSTRAINT ck_agent_pending_messages_client_request CHECK ((client_request_id IS NULL) = (client_request_fingerprint IS NULL)),
        CONSTRAINT agent_pending_messages_pkey PRIMARY KEY (id),
        CONSTRAINT uq_agent_pending_messages_client_request UNIQUE (user_id, client_request_id),
        CONSTRAINT agent_pending_messages_send_now_job_id_fkey FOREIGN KEY (send_now_job_id) REFERENCES agent_jobs(id) ON DELETE SET NULL,
        CONSTRAINT agent_pending_messages_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES agent_threads(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX ix_agent_pending_messages_send_now ON agent_pending_messages (send_now_job_id) WHERE send_now_job_id IS NOT NULL
    """,
    r"""
    CREATE INDEX ix_agent_pending_messages_thread_position ON agent_pending_messages (thread_id, "position")
    """,
    r"""
    CREATE TABLE agent_job_attachments (
        id BIGSERIAL,
        user_id TEXT NOT NULL,
        job_id TEXT,
        thread_id TEXT,
        path TEXT NOT NULL,
        content BYTEA NOT NULL,
        content_type TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        claimed_at TIMESTAMPTZ,
        pending_message_id TEXT,
        CONSTRAINT agent_job_attachments_claim_ck CHECK ((job_id IS NULL) = (thread_id IS NULL)),
        CONSTRAINT agent_job_attachments_content_check CHECK (octet_length(content) BETWEEN 1 AND 5242880),
        CONSTRAINT agent_job_attachments_content_type_check CHECK (char_length(content_type) BETWEEN 1 AND 255),
        CONSTRAINT agent_job_attachments_path_check CHECK (char_length(path) BETWEEN 1 AND 512),
        CONSTRAINT agent_job_attachments_pkey PRIMARY KEY (id),
        CONSTRAINT agent_job_attachments_job_fk FOREIGN KEY (job_id, thread_id) REFERENCES agent_jobs(id, thread_id) ON DELETE CASCADE,
        CONSTRAINT agent_job_attachments_pending_message_id_fkey FOREIGN KEY (pending_message_id) REFERENCES agent_pending_messages(id) ON DELETE SET NULL
    )
    """,
    r"""
    CREATE INDEX ix_agent_job_attachments_owner ON agent_job_attachments (user_id)
    """,
    r"""
    CREATE INDEX ix_agent_job_attachments_pending ON agent_job_attachments (pending_message_id) WHERE pending_message_id IS NOT NULL
    """,
    r"""
    CREATE INDEX ix_agent_job_attachments_staged ON agent_job_attachments (created_at) WHERE job_id IS NULL
    """,
    r"""
    CREATE INDEX ix_agent_job_attachments_thread ON agent_job_attachments (thread_id, id) WHERE thread_id IS NOT NULL
    """,
    r"""
    CREATE TABLE agent_attempt_resources (
        attempt_id BIGINT NOT NULL,
        job_id TEXT NOT NULL,
        cpu_usec BIGINT,
        mem_peak_bytes BIGINT,
        mem_avg_bytes BIGINT,
        io_read_bytes BIGINT,
        io_write_bytes BIGINT,
        net_rx_bytes BIGINT,
        net_tx_bytes BIGINT,
        sample_count INTEGER DEFAULT 0 NOT NULL,
        coverage DOUBLE PRECISION DEFAULT 0 NOT NULL,
        sampler_version TEXT NOT NULL,
        tool_calls_truncated BOOLEAN DEFAULT false NOT NULL,
        tool_time_ms BIGINT,
        process_observer TEXT,
        process_observation_complete BOOLEAN DEFAULT false NOT NULL,
        process_events_lost BIGINT DEFAULT 0 NOT NULL,
        processes_truncated BOOLEAN DEFAULT false NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        turn_summary JSONB,
        turn_summary_seq BIGINT,
        turn_summary_received_at TIMESTAMPTZ,
        CONSTRAINT agent_attempt_resources_coverage_check CHECK ((coverage >= (0)::double precision) AND (coverage <= (1)::double precision)),
        CONSTRAINT agent_attempt_resources_pkey PRIMARY KEY (attempt_id),
        CONSTRAINT agent_attempt_resources_attempt_id_fkey FOREIGN KEY (attempt_id) REFERENCES agent_attempts(id) ON DELETE CASCADE,
        CONSTRAINT fk_agent_attempt_resources_attempt_job FOREIGN KEY (attempt_id, job_id) REFERENCES agent_attempts(id, job_id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_attempt_resources_job ON agent_attempt_resources (job_id)
    """,
    r"""
    CREATE INDEX idx_agent_attempt_resources_turn_summary ON agent_attempt_resources (job_id, attempt_id) WHERE turn_summary IS NOT NULL
    """,
    r"""
    CREATE TABLE agent_tool_call_resources (
        attempt_id BIGINT NOT NULL,
        call_seq INTEGER NOT NULL,
        tool_use_id TEXT NOT NULL,
        tool_name TEXT NOT NULL,
        timing_source TEXT DEFAULT 'message' NOT NULL,
        duration_ms BIGINT,
        sample_count INTEGER DEFAULT 0 NOT NULL,
        overlap_n INTEGER DEFAULT 1 NOT NULL,
        measured_span_ms BIGINT,
        cpu_usec_exclusive BIGINT,
        cpu_usec_shared BIGINT,
        mem_peak_exclusive_bytes BIGINT,
        mem_peak_shared_bytes BIGINT,
        process_count INTEGER DEFAULT 0 NOT NULL,
        process_cpu_usec BIGINT,
        process_mem_peak_bytes BIGINT,
        process_io_read_bytes BIGINT,
        process_io_write_bytes BIGINT,
        process_resources_partial BOOLEAN DEFAULT false NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_tool_call_resources_overlap_n_check CHECK (overlap_n >= 1),
        CONSTRAINT agent_tool_call_resources_process_count_check CHECK (process_count >= 0),
        CONSTRAINT agent_tool_call_resources_process_cpu_usec_check CHECK ((process_cpu_usec IS NULL) OR (process_cpu_usec >= 0)),
        CONSTRAINT agent_tool_call_resources_process_io_read_bytes_check CHECK ((process_io_read_bytes IS NULL) OR (process_io_read_bytes >= 0)),
        CONSTRAINT agent_tool_call_resources_process_io_write_bytes_check CHECK ((process_io_write_bytes IS NULL) OR (process_io_write_bytes >= 0)),
        CONSTRAINT agent_tool_call_resources_process_mem_peak_bytes_check CHECK ((process_mem_peak_bytes IS NULL) OR (process_mem_peak_bytes >= 0)),
        CONSTRAINT ck_agent_tool_call_resources_exclusive_xor_shared CHECK (NOT (((cpu_usec_exclusive IS NOT NULL) OR (mem_peak_exclusive_bytes IS NOT NULL)) AND ((cpu_usec_shared IS NOT NULL) OR (mem_peak_shared_bytes IS NOT NULL)))),
        CONSTRAINT ck_agent_tool_call_resources_needs_two_samples CHECK ((sample_count >= 2) OR ((measured_span_ms IS NULL) AND (cpu_usec_exclusive IS NULL) AND (cpu_usec_shared IS NULL) AND (mem_peak_exclusive_bytes IS NULL) AND (mem_peak_shared_bytes IS NULL))),
        CONSTRAINT ck_agent_tool_call_resources_overlap_columns CHECK (((overlap_n = 1) AND (cpu_usec_shared IS NULL) AND (mem_peak_shared_bytes IS NULL)) OR ((overlap_n > 1) AND (cpu_usec_exclusive IS NULL) AND (mem_peak_exclusive_bytes IS NULL))),
        CONSTRAINT ck_agent_tool_call_resources_process_resources_need_processes CHECK ((process_count > 0) OR ((process_cpu_usec IS NULL) AND (process_mem_peak_bytes IS NULL) AND (process_io_read_bytes IS NULL) AND (process_io_write_bytes IS NULL) AND (NOT process_resources_partial))),
        CONSTRAINT agent_tool_call_resources_pkey PRIMARY KEY (attempt_id, call_seq),
        CONSTRAINT agent_tool_call_resources_attempt_id_fkey FOREIGN KEY (attempt_id) REFERENCES agent_attempts(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_attempt_thread_stats (
        attempt_id BIGINT NOT NULL,
        event_seq INTEGER NOT NULL,
        reducer_version INTEGER NOT NULL,
        rollup JSONB NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        state JSONB,
        CONSTRAINT agent_attempt_thread_stats_event_seq_check CHECK (event_seq > 0),
        CONSTRAINT agent_attempt_thread_stats_reducer_version_check CHECK (reducer_version > 0),
        CONSTRAINT agent_attempt_thread_stats_rollup_check CHECK (jsonb_typeof(rollup) = 'object'),
        CONSTRAINT agent_attempt_thread_stats_pkey PRIMARY KEY (attempt_id),
        CONSTRAINT agent_attempt_thread_stats_attempt_id_fkey FOREIGN KEY (attempt_id) REFERENCES agent_attempts(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_attempt_context_profiles (
        attempt_id BIGINT NOT NULL,
        event_seq INTEGER NOT NULL,
        reducer_version INTEGER NOT NULL,
        main_requests INTEGER NOT NULL,
        subagent_requests INTEGER NOT NULL,
        peak_prompt_tokens BIGINT,
        latest_prompt_tokens BIGINT,
        latest_observed_at TIMESTAMPTZ,
        context_window BIGINT,
        compactions INTEGER NOT NULL,
        profile JSONB NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_attempt_context_profiles_compactions_check CHECK (compactions >= 0),
        CONSTRAINT agent_attempt_context_profiles_context_window_check CHECK (context_window > 0),
        CONSTRAINT agent_attempt_context_profiles_event_seq_check CHECK (event_seq >= 0),
        CONSTRAINT agent_attempt_context_profiles_latest_prompt_tokens_check CHECK (latest_prompt_tokens >= 0),
        CONSTRAINT agent_attempt_context_profiles_main_requests_check CHECK (main_requests >= 0),
        CONSTRAINT agent_attempt_context_profiles_peak_prompt_tokens_check CHECK (peak_prompt_tokens >= 0),
        CONSTRAINT agent_attempt_context_profiles_profile_check CHECK (jsonb_typeof(profile) = 'object'),
        CONSTRAINT agent_attempt_context_profiles_reducer_version_check CHECK (reducer_version > 0),
        CONSTRAINT agent_attempt_context_profiles_subagent_requests_check CHECK (subagent_requests >= 0),
        CONSTRAINT agent_attempt_context_profiles_pkey PRIMARY KEY (attempt_id),
        CONSTRAINT agent_attempt_context_profiles_attempt_id_fkey FOREIGN KEY (attempt_id) REFERENCES agent_attempts(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_conversation_read_receipts (
        user_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        job_id TEXT NOT NULL,
        turn_no INTEGER NOT NULL,
        attempt_id BIGINT,
        revision BIGSERIAL,
        CONSTRAINT agent_conversation_read_receipts_turn_no_check CHECK (turn_no > 0),
        CONSTRAINT agent_conversation_read_receipts_pkey PRIMARY KEY (user_id, thread_id),
        CONSTRAINT agent_conversation_read_receipts_job_id_attempt_id_fkey FOREIGN KEY (job_id, attempt_id) REFERENCES agent_attempts(job_id, id) ON DELETE CASCADE,
        CONSTRAINT agent_conversation_read_receipts_thread_id_job_id_fkey FOREIGN KEY (thread_id, job_id) REFERENCES agent_jobs(thread_id, id) ON DELETE CASCADE,
        CONSTRAINT agent_conversation_read_receipts_thread_id_user_id_fkey FOREIGN KEY (thread_id, user_id) REFERENCES agent_threads(id, user_id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_read_receipts_job_attempt ON agent_conversation_read_receipts (job_id, attempt_id)
    """,
    r"""
    CREATE INDEX idx_agent_read_receipts_revision ON agent_conversation_read_receipts (user_id, revision)
    """,
    r"""
    CREATE TABLE agent_recent_requests (
        message_id BIGINT NOT NULL,
        user_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL,
        CONSTRAINT agent_recent_requests_pkey PRIMARY KEY (message_id),
        CONSTRAINT agent_recent_requests_message_id_fkey FOREIGN KEY (message_id) REFERENCES agent_thread_messages(id) ON DELETE CASCADE,
        CONSTRAINT agent_recent_requests_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES agent_threads(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_recent_requests_owner ON agent_recent_requests (user_id, created_at DESC, message_id DESC)
    """,
    r"""
    CREATE INDEX idx_agent_recent_requests_thread ON agent_recent_requests (thread_id)
    """,
    r"""
    CREATE TABLE agent_process_observations (
        attempt_id BIGINT NOT NULL,
        process_seq INTEGER NOT NULL,
        uid BIGINT NOT NULL,
        pid BIGINT NOT NULL,
        tgid BIGINT NOT NULL,
        ppid BIGINT,
        comm TEXT NOT NULL,
        executable TEXT,
        started_offset_ms BIGINT NOT NULL,
        duration_ms BIGINT,
        exit_code INTEGER,
        observed_fork BOOLEAN DEFAULT false NOT NULL,
        observed_exec BOOLEAN DEFAULT false NOT NULL,
        observed_exit BOOLEAN DEFAULT false NOT NULL,
        tool_call_seqs INTEGER[] DEFAULT '{}'::integer[] NOT NULL,
        cpu_usec BIGINT,
        mem_peak_bytes BIGINT,
        io_read_bytes BIGINT,
        io_write_bytes BIGINT,
        io_rchar_bytes BIGINT,
        io_wchar_bytes BIGINT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_process_observations_cpu_usec_check CHECK ((cpu_usec IS NULL) OR (cpu_usec >= 0)),
        CONSTRAINT agent_process_observations_duration_ms_check CHECK ((duration_ms IS NULL) OR (duration_ms >= 0)),
        CONSTRAINT agent_process_observations_exit_code_check CHECK ((exit_code IS NULL) OR (exit_code BETWEEN 0 AND 255)),
        CONSTRAINT agent_process_observations_io_rchar_bytes_check CHECK ((io_rchar_bytes IS NULL) OR (io_rchar_bytes >= 0)),
        CONSTRAINT agent_process_observations_io_read_bytes_check CHECK ((io_read_bytes IS NULL) OR (io_read_bytes >= 0)),
        CONSTRAINT agent_process_observations_io_wchar_bytes_check CHECK ((io_wchar_bytes IS NULL) OR (io_wchar_bytes >= 0)),
        CONSTRAINT agent_process_observations_io_write_bytes_check CHECK ((io_write_bytes IS NULL) OR (io_write_bytes >= 0)),
        CONSTRAINT agent_process_observations_mem_peak_bytes_check CHECK ((mem_peak_bytes IS NULL) OR (mem_peak_bytes >= 0)),
        CONSTRAINT agent_process_observations_ppid_check CHECK ((ppid IS NULL) OR (ppid > 0)),
        CONSTRAINT agent_process_observations_started_offset_ms_check CHECK (started_offset_ms >= 0),
        CONSTRAINT agent_process_observations_uid_check CHECK (uid >= 0),
        CONSTRAINT ck_agent_process_observations_pids CHECK ((pid > 0) AND (tgid > 0)),
        CONSTRAINT agent_process_observations_pkey PRIMARY KEY (attempt_id, process_seq),
        CONSTRAINT agent_process_observations_attempt_id_fkey FOREIGN KEY (attempt_id) REFERENCES agent_attempts(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_attempt_incident_marks (
        attempt_id BIGINT NOT NULL,
        thread_id TEXT NOT NULL,
        through_id BIGINT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_attempt_incident_marks_through_id_check CHECK (through_id >= 0),
        CONSTRAINT agent_attempt_incident_marks_pkey PRIMARY KEY (attempt_id),
        CONSTRAINT agent_attempt_incident_marks_attempt_id_fkey FOREIGN KEY (attempt_id) REFERENCES agent_attempts(id) ON DELETE CASCADE,
        CONSTRAINT agent_attempt_incident_marks_thread_id_fkey FOREIGN KEY (thread_id) REFERENCES agent_threads(id) ON DELETE CASCADE
    )
    """,
)

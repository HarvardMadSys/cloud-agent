"""Local accounts and their sign-in, sessions, profiles and teams.

Part of revision ``0141_schema_baseline``, which runs these statements in
order. A database at that revision already holds them, so they are never
edited: a change to the schema is a new revision.
"""

#: The accounts tables, each followed by its indexes.
STATEMENTS: tuple[str, ...] = (
    r"""
    CREATE TABLE agent_local_accounts (
        id TEXT NOT NULL,
        status TEXT DEFAULT 'active' NOT NULL,
        is_admin BOOLEAN DEFAULT false NOT NULL,
        version BIGINT DEFAULT 1 NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        user_name TEXT,
        admin_note TEXT,
        suspension_message TEXT,
        tos_accepted_at TIMESTAMPTZ,
        last_login_at TIMESTAMPTZ,
        deleted_at TIMESTAMPTZ,
        erased_at TIMESTAMPTZ,
        locale TEXT,
        locale_chosen_at TIMESTAMPTZ,
        CONSTRAINT agent_local_accounts_admin_note_check CHECK ((admin_note IS NULL) OR (length(admin_note) <= 2000)),
        CONSTRAINT agent_local_accounts_deleted_at_check CHECK ((status = 'deleted') = (deleted_at IS NOT NULL)),
        CONSTRAINT agent_local_accounts_erased_at_check CHECK ((erased_at IS NULL) OR (status = 'deleted')),
        CONSTRAINT agent_local_accounts_id_check CHECK (id ~ '^[0-9A-HJKMNP-TV-Z]{26}$'),
        CONSTRAINT agent_local_accounts_locale_check CHECK ((locale IS NULL) OR (locale IN ('en', 'zh-CN'))),
        CONSTRAINT agent_local_accounts_status_check CHECK (status IN ('active', 'suspended', 'deleted')),
        CONSTRAINT agent_local_accounts_suspension_message_check CHECK ((suspension_message IS NULL) OR (length(suspension_message) <= 2000)),
        CONSTRAINT agent_local_accounts_user_name_check CHECK ((user_name IS NULL) OR (length(user_name) BETWEEN 1 AND 50)),
        CONSTRAINT agent_local_accounts_version_check CHECK (version > 0),
        CONSTRAINT agent_local_accounts_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_accounts_created ON agent_local_accounts (created_at DESC, id)
    """,
    r"""
    CREATE TABLE agent_local_admissions (
        account_id TEXT NOT NULL,
        status TEXT DEFAULT 'not_applied' NOT NULL,
        purpose TEXT DEFAULT '' NOT NULL,
        review_reason TEXT,
        submitted_at TIMESTAMPTZ,
        reviewed_at TIMESTAMPTZ,
        reviewed_by TEXT,
        CONSTRAINT agent_local_admissions_check CHECK ((status <> 'not_applied') OR (submitted_at IS NULL)),
        CONSTRAINT agent_local_admissions_purpose_check CHECK (length(purpose) <= 2000),
        CONSTRAINT agent_local_admissions_review_reason_check CHECK ((review_reason IS NULL) OR (length(review_reason) <= 2000)),
        CONSTRAINT agent_local_admissions_status_check CHECK (status IN ('not_applied', 'pending', 'approved', 'rejected', 'revoked')),
        CONSTRAINT agent_local_admissions_pkey PRIMARY KEY (account_id),
        CONSTRAINT agent_local_admissions_account_id_fkey FOREIGN KEY (account_id) REFERENCES agent_local_accounts(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_admissions_status ON agent_local_admissions (status)
    """,
    r"""
    CREATE TABLE agent_local_login_identities (
        account_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        value TEXT NOT NULL,
        value_normalized TEXT NOT NULL,
        verified_at TIMESTAMPTZ,
        verified_by TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_local_login_identities_check CHECK ((verified_at IS NULL) = (verified_by IS NULL)),
        CONSTRAINT agent_local_login_identities_check1 CHECK (((kind = 'email') AND (POSITION(('@') IN (value_normalized)) > 1) AND (value_normalized = lower(value_normalized)) AND (length(value_normalized) <= 320)) OR ((kind = 'login_name') AND (value_normalized ~ '^[a-z0-9][a-z0-9_.-]{2,31}$') AND (verified_at IS NOT NULL)) OR ((kind = 'phone') AND (value_normalized ~ '^\+[1-9][0-9]{7,14}$') AND (value = value_normalized) AND (verified_at IS NOT NULL)) OR ((kind = 'provider') AND (verified_by = 'provider') AND (POSITION((' ') IN (value_normalized)) > 1) AND ("right"(value_normalized, (length(value) + 1)) = (' ' || value)) AND (length(value_normalized) <= 1024))),
        CONSTRAINT agent_local_login_identities_kind_check CHECK (kind IN ('email', 'login_name', 'phone', 'provider')),
        CONSTRAINT agent_local_login_identities_value_check CHECK (length(value) BETWEEN 1 AND 320),
        CONSTRAINT agent_local_login_identities_verified_by_check CHECK (verified_by IN ('link', 'code', 'operator', 'policy', 'provider')),
        CONSTRAINT agent_local_login_identities_kind_value_normalized_key UNIQUE (kind, value_normalized),
        CONSTRAINT agent_local_login_identities_pkey PRIMARY KEY (account_id, kind),
        CONSTRAINT agent_local_login_identities_account_id_fkey FOREIGN KEY (account_id) REFERENCES agent_local_accounts(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_local_auth_rate_limits (
        bucket TEXT NOT NULL,
        key_hash BYTEA NOT NULL,
        window_start TIMESTAMPTZ NOT NULL,
        window_end TIMESTAMPTZ NOT NULL,
        hits INTEGER NOT NULL,
        CONSTRAINT agent_local_auth_rate_limits_hits_check CHECK (hits > 0),
        CONSTRAINT agent_local_auth_rate_limits_key_hash_check CHECK (length(key_hash) = 32),
        CONSTRAINT agent_local_auth_rate_limits_pkey PRIMARY KEY (bucket, key_hash, window_start)
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_auth_rate_limits_end ON agent_local_auth_rate_limits (window_end)
    """,
    r"""
    CREATE TABLE agent_local_auth_tokens (
        token_hash BYTEA NOT NULL,
        account_id TEXT NOT NULL,
        purpose TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        consumed_at TIMESTAMPTZ,
        pending_email TEXT,
        pending_email_normalized TEXT,
        CONSTRAINT agent_local_auth_tokens_pending_check CHECK (((purpose = 'bind_email') = (pending_email_normalized IS NOT NULL)) AND ((pending_email IS NULL) = (pending_email_normalized IS NULL))),
        CONSTRAINT agent_local_auth_tokens_pending_email_check CHECK ((pending_email IS NULL) OR (length(pending_email) <= 320)),
        CONSTRAINT agent_local_auth_tokens_purpose_check CHECK (purpose IN ('verify_email', 'reset_password', 'bind_email')),
        CONSTRAINT agent_local_auth_tokens_token_hash_check CHECK (length(token_hash) = 32),
        CONSTRAINT agent_local_auth_tokens_pkey PRIMARY KEY (token_hash),
        CONSTRAINT agent_local_auth_tokens_account_id_fkey FOREIGN KEY (account_id) REFERENCES agent_local_accounts(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_auth_tokens_expiry ON agent_local_auth_tokens (expires_at)
    """,
    r"""
    CREATE INDEX idx_agent_local_auth_tokens_open ON agent_local_auth_tokens (account_id, purpose) WHERE consumed_at IS NULL
    """,
    r"""
    CREATE TABLE agent_local_broadcasts (
        id TEXT NOT NULL,
        subject TEXT NOT NULL,
        body_html TEXT NOT NULL,
        body_text TEXT NOT NULL,
        template_key TEXT,
        target_statuses TEXT[] NOT NULL,
        target_admissions TEXT[] NOT NULL,
        status TEXT DEFAULT 'scheduled' NOT NULL,
        recipient_count INTEGER DEFAULT 0 NOT NULL,
        scheduled_at TIMESTAMPTZ,
        claimed_at TIMESTAMPTZ,
        claim_token TEXT,
        sent_at TIMESTAMPTZ,
        created_by TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_local_broadcasts_body_html_check CHECK (length(body_html) <= 200000),
        CONSTRAINT agent_local_broadcasts_body_text_check CHECK (length(body_text) <= 100000),
        CONSTRAINT agent_local_broadcasts_recipient_count_check CHECK (recipient_count >= 0),
        CONSTRAINT agent_local_broadcasts_status_check CHECK (status IN ('scheduled', 'sending', 'sent', 'failed', 'cancelled')),
        CONSTRAINT agent_local_broadcasts_subject_check CHECK (length(subject) BETWEEN 1 AND 300),
        CONSTRAINT agent_local_broadcasts_pkey PRIMARY KEY (id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_broadcasts_due ON agent_local_broadcasts (scheduled_at) WHERE status = ANY (ARRAY['scheduled', 'sending'])
    """,
    r"""
    CREATE TABLE agent_local_browser_sessions (
        id TEXT NOT NULL,
        token_hash BYTEA NOT NULL,
        active_account_id TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        revoked_at TIMESTAMPTZ,
        CONSTRAINT agent_local_browser_sessions_token_hash_check CHECK (length(token_hash) = 32),
        CONSTRAINT agent_local_browser_sessions_pkey PRIMARY KEY (id),
        CONSTRAINT agent_local_browser_sessions_token_hash_key UNIQUE (token_hash),
        CONSTRAINT agent_local_browser_sessions_active_account_id_fkey FOREIGN KEY (active_account_id) REFERENCES agent_local_accounts(id) ON DELETE SET NULL
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_browser_sessions_expiry ON agent_local_browser_sessions (expires_at)
    """,
    r"""
    CREATE TABLE agent_local_identity_namespace (
        singleton BOOLEAN DEFAULT true NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_local_identity_namespace_singleton_check CHECK (singleton),
        CONSTRAINT agent_local_identity_namespace_pkey PRIMARY KEY (singleton)
    )
    """,
    r"""
    CREATE TABLE agent_local_login_events (
        id BIGSERIAL,
        account_id TEXT,
        method TEXT NOT NULL,
        identifier TEXT NOT NULL,
        outcome TEXT NOT NULL,
        failure_reason TEXT,
        ip TEXT NOT NULL,
        user_agent TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_local_login_events_failure_reason_check CHECK ((failure_reason IS NULL) OR (length(failure_reason) <= 64)),
        CONSTRAINT agent_local_login_events_identifier_check CHECK (length(identifier) <= 320),
        CONSTRAINT agent_local_login_events_ip_check CHECK (length(ip) <= 64),
        CONSTRAINT agent_local_login_events_method_check CHECK (method IN ('password', 'phone', 'setup', 'provider')),
        CONSTRAINT agent_local_login_events_outcome_check CHECK (outcome IN ('success', 'failure')),
        CONSTRAINT agent_local_login_events_user_agent_check CHECK ((user_agent IS NULL) OR (length(user_agent) <= 512)),
        CONSTRAINT agent_local_login_events_pkey PRIMARY KEY (id),
        CONSTRAINT agent_local_login_events_account_id_fkey FOREIGN KEY (account_id) REFERENCES agent_local_accounts(id) ON DELETE SET NULL
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_login_events_account ON agent_local_login_events (account_id, created_at DESC)
    """,
    r"""
    CREATE INDEX idx_agent_local_login_events_created ON agent_local_login_events (created_at)
    """,
    r"""
    CREATE TABLE agent_local_password_credentials (
        account_id TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        password_changed_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_local_password_credentials_password_hash_check CHECK ("left"(password_hash, 10) = '$argon2id$'),
        CONSTRAINT agent_local_password_credentials_pkey PRIMARY KEY (account_id),
        CONSTRAINT agent_local_password_credentials_account_id_fkey FOREIGN KEY (account_id) REFERENCES agent_local_accounts(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE TABLE agent_local_phone_codes (
        phone_hash BYTEA NOT NULL,
        purpose TEXT NOT NULL,
        account_key TEXT DEFAULT '' NOT NULL,
        challenge_id TEXT NOT NULL,
        code_hash BYTEA NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        attempts INTEGER DEFAULT 0 NOT NULL,
        active BOOLEAN DEFAULT false NOT NULL,
        consumed_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_local_phone_codes_attempts_check CHECK (attempts >= 0),
        CONSTRAINT agent_local_phone_codes_code_hash_check CHECK (length(code_hash) = 32),
        CONSTRAINT agent_local_phone_codes_phone_hash_check CHECK (length(phone_hash) = 32),
        CONSTRAINT agent_local_phone_codes_purpose_check CHECK (purpose IN ('signup', 'login', 'bind', 'delete_account', 'bind_email', 'set_password', 'link_provider')),
        CONSTRAINT agent_local_phone_codes_challenge_id_key UNIQUE (challenge_id),
        CONSTRAINT agent_local_phone_codes_pkey PRIMARY KEY (phone_hash, purpose, account_key)
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_phone_codes_expiry ON agent_local_phone_codes (expires_at)
    """,
    r"""
    CREATE TABLE agent_local_sessions (
        id TEXT NOT NULL,
        account_id TEXT NOT NULL,
        token_hash BYTEA NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        revoked_at TIMESTAMPTZ,
        revoke_reason TEXT,
        CONSTRAINT agent_local_sessions_token_hash_check CHECK (length(token_hash) = 32),
        CONSTRAINT agent_local_sessions_pkey PRIMARY KEY (id),
        CONSTRAINT agent_local_sessions_token_hash_key UNIQUE (token_hash),
        CONSTRAINT agent_local_sessions_account_id_fkey FOREIGN KEY (account_id) REFERENCES agent_local_accounts(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_sessions_expiry ON agent_local_sessions (expires_at)
    """,
    r"""
    CREATE INDEX idx_agent_local_sessions_live ON agent_local_sessions (account_id) WHERE revoked_at IS NULL
    """,
    r"""
    CREATE TABLE agent_local_setup (
        singleton BOOLEAN DEFAULT true NOT NULL,
        setup_code TEXT,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        completed_at TIMESTAMPTZ,
        CONSTRAINT agent_local_setup_check CHECK ((setup_code IS NULL) = (completed_at IS NOT NULL)),
        CONSTRAINT agent_local_setup_singleton_check CHECK (singleton),
        CONSTRAINT agent_local_setup_pkey PRIMARY KEY (singleton)
    )
    """,
    r"""
    CREATE TABLE agent_local_signup_domains (
        domain TEXT NOT NULL,
        is_wildcard BOOLEAN NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        created_by TEXT NOT NULL,
        CONSTRAINT agent_local_signup_domains_domain_check CHECK ((length(domain) BETWEEN 1 AND 253) AND (domain = lower(domain)) AND (domain ~ '^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$')),
        CONSTRAINT agent_local_signup_domains_pkey PRIMARY KEY (domain, is_wildcard)
    )
    """,
    r"""
    CREATE TABLE agent_identity_namespace (
        singleton BOOLEAN DEFAULT true NOT NULL,
        gateway_issuer TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_identity_namespace_gateway_issuer_check CHECK (length(gateway_issuer) > 0),
        CONSTRAINT agent_identity_namespace_singleton_check CHECK (singleton),
        CONSTRAINT agent_identity_namespace_pkey PRIMARY KEY (singleton)
    )
    """,
    r"""
    CREATE TABLE agent_user_profiles (
        user_id TEXT NOT NULL,
        first_name TEXT DEFAULT '' NOT NULL,
        last_name TEXT DEFAULT '' NOT NULL,
        image_data_url TEXT,
        revision BIGINT DEFAULT 0 NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT ck_user_profile_first_name CHECK (char_length(first_name) <= 100),
        CONSTRAINT ck_user_profile_image CHECK ((image_data_url IS NULL) OR ((image_data_url ~~ 'data:image/png;base64,%') AND (octet_length(image_data_url) <= 2800000))),
        CONSTRAINT ck_user_profile_last_name CHECK (char_length(last_name) <= 100),
        CONSTRAINT ck_user_profile_revision CHECK (revision >= 0),
        CONSTRAINT agent_user_profiles_pkey PRIMARY KEY (user_id)
    )
    """,
    r"""
    CREATE TABLE agent_local_access_terminations (
        account_id TEXT NOT NULL,
        generation BIGINT NOT NULL,
        action TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        attempts INTEGER DEFAULT 0 NOT NULL,
        last_attempt_at TIMESTAMPTZ,
        last_outcome TEXT,
        revision INTEGER DEFAULT 1 NOT NULL,
        completed_at TIMESTAMPTZ,
        CONSTRAINT agent_local_access_terminations_action_check CHECK (action IN ('revoke', 'suspend', 'delete')),
        CONSTRAINT agent_local_access_terminations_attempts_check CHECK (attempts >= 0),
        CONSTRAINT agent_local_access_terminations_generation_check CHECK (generation > 0),
        CONSTRAINT agent_local_access_terminations_revision_check CHECK (revision > 0),
        CONSTRAINT agent_local_access_terminations_pkey PRIMARY KEY (account_id, generation),
        CONSTRAINT agent_local_access_terminations_account_id_fkey FOREIGN KEY (account_id) REFERENCES agent_local_accounts(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_access_terminations_open ON agent_local_access_terminations (created_at) WHERE completed_at IS NULL
    """,
    r"""
    CREATE TABLE agent_local_broadcast_recipients (
        broadcast_id TEXT NOT NULL,
        account_id TEXT NOT NULL,
        email TEXT NOT NULL,
        status TEXT DEFAULT 'pending' NOT NULL,
        error TEXT,
        sent_at TIMESTAMPTZ,
        CONSTRAINT agent_local_broadcast_recipients_error_check CHECK ((error IS NULL) OR (length(error) <= 500)),
        CONSTRAINT agent_local_broadcast_recipients_status_check CHECK (status IN ('pending', 'sent', 'failed', 'skipped')),
        CONSTRAINT agent_local_broadcast_recipients_pkey PRIMARY KEY (broadcast_id, account_id),
        CONSTRAINT agent_local_broadcast_recipients_account_id_fkey FOREIGN KEY (account_id) REFERENCES agent_local_accounts(id) ON DELETE CASCADE,
        CONSTRAINT agent_local_broadcast_recipients_broadcast_id_fkey FOREIGN KEY (broadcast_id) REFERENCES agent_local_broadcasts(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_broadcast_recipients_account ON agent_local_broadcast_recipients (account_id)
    """,
    r"""
    CREATE TABLE agent_local_browser_accounts (
        browser_id TEXT NOT NULL,
        account_id TEXT NOT NULL,
        session_id TEXT NOT NULL,
        added_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_local_browser_accounts_pkey PRIMARY KEY (browser_id, account_id),
        CONSTRAINT agent_local_browser_accounts_session_id_key UNIQUE (session_id),
        CONSTRAINT agent_local_browser_accounts_account_id_fkey FOREIGN KEY (account_id) REFERENCES agent_local_accounts(id) ON DELETE CASCADE,
        CONSTRAINT agent_local_browser_accounts_browser_id_fkey FOREIGN KEY (browser_id) REFERENCES agent_local_browser_sessions(id) ON DELETE CASCADE,
        CONSTRAINT agent_local_browser_accounts_session_id_fkey FOREIGN KEY (session_id) REFERENCES agent_local_sessions(id) ON DELETE CASCADE
    )
    """,
    r"""
    CREATE INDEX idx_agent_local_browser_accounts_account ON agent_local_browser_accounts (account_id)
    """,
    r"""
    CREATE TABLE agent_teams (
        id TEXT NOT NULL,
        name TEXT NOT NULL,
        owner_user_id TEXT NOT NULL,
        state TEXT DEFAULT 'active' NOT NULL,
        revision BIGINT DEFAULT 1 NOT NULL,
        created_by_user_id TEXT NOT NULL,
        create_request_key TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        deleted_at TIMESTAMPTZ,
        owner_membership_state TEXT GENERATED ALWAYS AS (
    CASE
        WHEN (state = 'deleted') THEN NULL::text
        ELSE 'active'
    END) STORED,
        CONSTRAINT agent_teams_revision_check CHECK (revision > 0),
        CONSTRAINT agent_teams_state_check CHECK (state IN ('active', 'deleted')),
        CONSTRAINT ck_agent_teams_deleted CHECK ((state = 'deleted') = (deleted_at IS NOT NULL)),
        CONSTRAINT ck_agent_teams_name CHECK ((char_length(name) BETWEEN 1 AND 80) AND (name = btrim(name))),
        CONSTRAINT ck_agent_teams_request_key CHECK (char_length(create_request_key) BETWEEN 1 AND 128),
        CONSTRAINT agent_teams_pkey PRIMARY KEY (id),
        CONSTRAINT uq_agent_teams_create_request UNIQUE (created_by_user_id, create_request_key)
    )
    """,
    r"""
    CREATE TABLE agent_team_audit_events (
        id BIGINT GENERATED ALWAYS AS IDENTITY,
        team_id TEXT NOT NULL,
        actor_user_id TEXT NOT NULL,
        action TEXT NOT NULL,
        target_user_id TEXT,
        target_id TEXT,
        details JSONB DEFAULT '{}'::jsonb NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_team_audit_events_action_check CHECK (action IN ('team_created', 'team_renamed', 'team_deleted', 'invitation_created', 'invitation_revoked', 'join_requested', 'join_approved', 'join_declined', 'member_left', 'member_removed', 'member_role_changed', 'ownership_transferred', 'environment_created', 'environment_updated', 'environment_archived')),
        CONSTRAINT agent_team_audit_events_pkey PRIMARY KEY (id),
        CONSTRAINT agent_team_audit_events_team_id_fkey FOREIGN KEY (team_id) REFERENCES agent_teams(id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_team_audit_events_team ON agent_team_audit_events (team_id, id DESC)
    """,
    r"""
    CREATE TABLE agent_team_invitations (
        id TEXT NOT NULL,
        team_id TEXT NOT NULL,
        created_by_user_id TEXT NOT NULL,
        request_key TEXT NOT NULL,
        token_hash BYTEA NOT NULL,
        state TEXT DEFAULT 'open' NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        revoked_at TIMESTAMPTZ,
        CONSTRAINT agent_team_invitations_state_check CHECK (state IN ('open', 'claimed', 'revoked')),
        CONSTRAINT agent_team_invitations_token_hash_check CHECK (octet_length(token_hash) = 32),
        CONSTRAINT ck_agent_team_invitations_expiry CHECK (expires_at > created_at),
        CONSTRAINT ck_agent_team_invitations_request_key CHECK (char_length(request_key) BETWEEN 1 AND 128),
        CONSTRAINT ck_agent_team_invitations_revoked CHECK ((state = 'revoked') = (revoked_at IS NOT NULL)),
        CONSTRAINT agent_team_invitations_pkey PRIMARY KEY (id),
        CONSTRAINT agent_team_invitations_token_hash_key UNIQUE (token_hash),
        CONSTRAINT uq_agent_team_invitations_request UNIQUE (team_id, created_by_user_id, request_key),
        CONSTRAINT uq_agent_team_invitations_team UNIQUE (team_id, id),
        CONSTRAINT agent_team_invitations_team_id_fkey FOREIGN KEY (team_id) REFERENCES agent_teams(id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_team_invitations_team ON agent_team_invitations (team_id, created_at DESC)
    """,
    r"""
    CREATE TABLE agent_team_join_requests (
        id TEXT NOT NULL,
        team_id TEXT NOT NULL,
        invitation_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        state TEXT DEFAULT 'pending' NOT NULL,
        decided_by_user_id TEXT,
        decided_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_team_join_requests_state_check CHECK (state IN ('pending', 'approved', 'declined', 'cancelled', 'expired')),
        CONSTRAINT ck_agent_team_join_requests_decided CHECK ((state = 'pending') = (decided_at IS NULL)),
        CONSTRAINT ck_agent_team_join_requests_decider CHECK ((state <> ALL (ARRAY['approved', 'declined'])) OR (decided_by_user_id IS NOT NULL)),
        CONSTRAINT agent_team_join_requests_invitation_id_key UNIQUE (invitation_id),
        CONSTRAINT agent_team_join_requests_pkey PRIMARY KEY (id),
        CONSTRAINT fk_agent_team_join_requests_invitation FOREIGN KEY (team_id, invitation_id) REFERENCES agent_team_invitations(team_id, id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_team_join_requests_user ON agent_team_join_requests (user_id, created_at DESC)
    """,
    r"""
    CREATE UNIQUE INDEX uq_agent_team_join_requests_pending ON agent_team_join_requests (team_id, user_id) WHERE state = 'pending'
    """,
    r"""
    CREATE TABLE agent_team_members (
        team_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        role TEXT DEFAULT 'member' NOT NULL,
        state TEXT DEFAULT 'active' NOT NULL,
        access_generation BIGINT DEFAULT 1 NOT NULL,
        joined_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        departed_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ DEFAULT now() NOT NULL,
        CONSTRAINT agent_team_members_access_generation_check CHECK (access_generation > 0),
        CONSTRAINT agent_team_members_role_check CHECK (role IN ('admin', 'member')),
        CONSTRAINT agent_team_members_state_check CHECK (state IN ('active', 'left', 'removed')),
        CONSTRAINT ck_agent_team_members_departed CHECK ((state = 'active') = (departed_at IS NULL)),
        CONSTRAINT agent_team_members_pkey PRIMARY KEY (team_id, user_id),
        CONSTRAINT uq_agent_team_members_state UNIQUE (team_id, user_id, state),
        CONSTRAINT agent_team_members_team_id_fkey FOREIGN KEY (team_id) REFERENCES agent_teams(id)
    )
    """,
    r"""
    CREATE INDEX idx_agent_team_members_user ON agent_team_members (user_id) WHERE state = 'active'
    """,
)

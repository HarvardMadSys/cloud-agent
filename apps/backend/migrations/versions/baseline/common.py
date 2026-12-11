"""What no one domain owns: functions, sequences, views, the foreign keys that
point at a table created later, triggers and column comments.

Part of revision ``0141_schema_baseline``, which runs these statements in
order. A database at that revision already holds them, so they are never
edited: a change to the schema is a new revision.
"""

#: Trigger and helper functions.
FUNCTIONS: tuple[str, ...] = (
    r"""
    CREATE FUNCTION agent_bump_revision() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                NEW.revision := OLD.revision + 1;
                RETURN NEW;
            END;
            $$
    """,
    r"""
    CREATE FUNCTION agent_count_measurement() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                IF TG_OP <> 'INSERT' THEN
                    UPDATE agent_operation_measurement_counts SET stored_count=stored_count-1
                    WHERE profiling_run_id=OLD.profiling_run_id
                      AND shard=mod(get_byte(decode(md5(OLD.measurement_id),'hex'),0),64);
                END IF;
                IF TG_OP <> 'DELETE' THEN
                    INSERT INTO agent_operation_measurement_counts(profiling_run_id,shard,stored_count)
                    VALUES (NEW.profiling_run_id,
                        mod(get_byte(decode(md5(NEW.measurement_id),'hex'),0),64), 1)
                    ON CONFLICT (profiling_run_id,shard) DO UPDATE
                    SET stored_count=agent_operation_measurement_counts.stored_count+1;
                END IF;
                RETURN NULL;
            END $$
    """,
    r"""
    CREATE FUNCTION agent_environment_immutable() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
                BEGIN RAISE EXCEPTION 'environment versions are immutable'; END; $$
    """,
    r"""
    CREATE FUNCTION agent_guard_active_host_drain_fence_delete() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                IF OLD.drain_fence_active THEN
                    RAISE EXCEPTION 'active host drain fence prevents deletion'
                        USING ERRCODE = '23514';
                END IF;
                RETURN OLD;
            END;
            $$
    """,
    r"""
    CREATE FUNCTION agent_mark_admin_sandbox_change(kind text, entity text) RETURNS void
        LANGUAGE sql
        AS $$
        INSERT INTO agent_admin_sandbox_changes (kind,entity_id,change_xid)
        VALUES (kind,entity,pg_current_xact_id())
        ON CONFLICT (kind,entity_id) DO UPDATE SET
            -- A transaction with a smaller XID may write this entity later.
            -- Store the last writer, not the numerically greatest XID.
            change_xid=EXCLUDED.change_xid,
            changed_at=clock_timestamp()
        -- A marker this transaction already wrote says all a second one would.
        WHERE agent_admin_sandbox_changes.change_xid IS DISTINCT FROM EXCLUDED.change_xid
    $$
    """,
    r"""
    CREATE FUNCTION agent_notify_job_state_changed() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                PERFORM pg_notify('agent_job_events', NEW.id);
                RETURN NULL;
            END;
            $$
    """,
    r"""
    CREATE FUNCTION agent_notify_mcp_changed() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            DECLARE
                changed RECORD;
            BEGIN
                IF TG_OP = 'DELETE' THEN
                    changed := OLD;
                ELSE
                    changed := NEW;
                END IF;
                PERFORM agent_notify_owner(j.user_id, 'mcp', j.id)
                FROM agent_jobs j WHERE j.id = changed.job_id;
                RETURN NULL;
            END;
            $$
    """,
    r"""
    CREATE FUNCTION agent_notify_mcp_decided() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                PERFORM pg_notify('agent_mcp_decisions', NEW.id::text);
                RETURN NULL;
            END;
            $$
    """,
    r"""
    CREATE FUNCTION agent_notify_owner(owner text, kind text, row_id text) RETURNS void
        LANGUAGE sql
        AS $$
                SELECT pg_notify(
                    'agent_owner_changes',
                    json_build_object('user', owner, 'kind', kind, 'id', row_id)::text
                )
            $$
    """,
    r"""
    CREATE FUNCTION agent_notify_owner_change() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
    DECLARE
        changed RECORD;
        durable BOOLEAN := TRUE;
        terminal_job BOOLEAN := FALSE;
    BEGIN
        IF TG_OP = 'DELETE' THEN
            changed := OLD;
        ELSE
            changed := NEW;
        END IF;
        IF TG_OP = 'INSERT' AND TG_ARGV[0] = 'job' THEN
            durable := NEW.fork_source_job_id IS NULL;
        ELSIF TG_OP = 'DELETE' AND TG_ARGV[0] = 'job' THEN
            durable := OLD.fork_source_job_id IS NULL;
        ELSIF TG_OP = 'UPDATE' AND TG_ARGV[0] = 'thread' THEN
            durable := OLD.user_id IS DISTINCT FROM NEW.user_id
                OR OLD.title IS DISTINCT FROM NEW.title
                OR OLD.repo IS DISTINCT FROM NEW.repo
                OR OLD.deleted_at IS DISTINCT FROM NEW.deleted_at;
        ELSIF TG_OP = 'UPDATE' AND TG_ARGV[0] = 'job' THEN
            durable := OLD.fork_source_job_id IS DISTINCT FROM NEW.fork_source_job_id
                OR (NEW.fork_source_job_id IS NULL AND (
                    OLD.user_id IS DISTINCT FROM NEW.user_id
                    OR OLD.thread_id IS DISTINCT FROM NEW.thread_id
                    OR OLD.state IS DISTINCT FROM NEW.state
                    OR OLD.current_attempt_id IS DISTINCT FROM NEW.current_attempt_id
                    OR OLD.cancel_requested IS DISTINCT FROM NEW.cancel_requested
                ));
        END IF;
        IF TG_ARGV[0] = 'job' THEN
            IF TG_OP <> 'DELETE' THEN
                terminal_job := NEW.fork_source_job_id IS NULL
                    AND NEW.state IN ('succeeded','failed','cancelled');
            END IF;
        END IF;
        IF durable THEN
            INSERT INTO agent_notification_changes (
                kind,entity_id,user_id,change_xid,changed_at,terminal
            ) VALUES (
                TG_ARGV[0],changed.id,changed.user_id,pg_current_xact_id(),
                clock_timestamp(),terminal_job
            )
            ON CONFLICT (kind,entity_id) DO UPDATE SET
                user_id=EXCLUDED.user_id,
                change_xid=EXCLUDED.change_xid,
                changed_at=EXCLUDED.changed_at,
                terminal=EXCLUDED.terminal;
        END IF;
        -- A writer that wakes this row's owner itself, after its commit, names it
        -- here: its transaction then commits without the notify lock.
        IF current_setting('cloud_agent.owner_wake_after_commit', true)
                IS DISTINCT FROM TG_ARGV[0] || ':' || changed.id THEN
            PERFORM pg_notify(
                'agent_owner_changes',
                json_build_object(
                    'user', changed.user_id, 'kind', TG_ARGV[0], 'id', changed.id
                )::text
            );
        END IF;
        RETURN NULL;
    END;
    $$
    """,
    r"""
    CREATE FUNCTION agent_notify_queue_changed() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            DECLARE
                changed RECORD;
            BEGIN
                IF TG_OP = 'DELETE' THEN
                    changed := OLD;
                ELSE
                    changed := NEW;
                END IF;
                PERFORM agent_notify_owner(changed.user_id, 'queue', changed.thread_id);
                RETURN NULL;
            END;
            $$
    """,
    r"""
    CREATE FUNCTION agent_notify_work_available() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                PERFORM pg_notify(
                    'agent_work_available',
                    COALESCE(
                        (
                            SELECT g.host
                            FROM agent_thread_sandbox_memberships m
                            JOIN agent_sandboxes g ON g.id = m.sandbox_id
                            WHERE m.thread_id = NEW.thread_id
                              AND g.state IN ('provisioning', 'starting', 'running', 'stopped')
                        ),
                        (
                            SELECT p.active_host
                            FROM agent_runner_policy p
                            WHERE p.id
                              AND NOT EXISTS (
                                  SELECT 1 FROM agent_thread_sandbox_memberships m
                                  WHERE m.thread_id = NEW.thread_id
                              )
                        ),
                        ':' || COALESCE(
                            CASE WHEN NEW.state IN ('succeeded', 'failed', 'cancelled') THEN (
                                SELECT queued_turn.id
                                FROM agent_jobs queued_turn
                                WHERE queued_turn.thread_id = NEW.thread_id
                                  AND queued_turn.state = 'queued'
                                ORDER BY queued_turn.turn_no
                                LIMIT 1
                            ) END,
                            NEW.id
                        )
                    )
                );
                RETURN NULL;
            END;
            $$
    """,
    r"""
    CREATE FUNCTION agent_project_recent_request() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                -- Assistant/tool output never contributes to insights; avoid a
                -- thread lock and eligibility joins on that higher-volume path.
                IF NEW.role <> 'user' THEN
                    DELETE FROM agent_recent_requests WHERE message_id=NEW.id;
                    RETURN NEW;
                END IF;
                -- Serialize with soft-delete/restore so a concurrent message is
                -- neither resurrected after deletion nor lost during restoration.
                PERFORM 1 FROM agent_threads WHERE id=NEW.thread_id FOR SHARE;
                DELETE FROM agent_recent_requests WHERE message_id = NEW.id;
                INSERT INTO agent_recent_requests(message_id,user_id,thread_id,created_at)
                SELECT NEW.id,j.user_id,NEW.thread_id,NEW.created_at
                FROM agent_jobs j JOIN agent_threads t ON t.id=j.thread_id AND t.user_id=j.user_id
                WHERE j.id=NEW.job_id AND j.thread_id=NEW.thread_id AND t.deleted_at IS NULL
                  AND NEW.role='user' AND j.fork_source_job_id IS NULL
                  AND (j.turn_source <> 'goal' OR NEW.mid_turn);
                RETURN NEW;
            END $$
    """,
    r"""
    CREATE FUNCTION agent_project_recent_thread() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                DELETE FROM agent_recent_requests WHERE thread_id=NEW.id;
                IF NEW.deleted_at IS NULL THEN
                    INSERT INTO agent_recent_requests(message_id,user_id,thread_id,created_at)
                    SELECT m.id,j.user_id,m.thread_id,m.created_at
                    FROM agent_thread_messages m JOIN agent_jobs j
                      ON j.id=m.job_id AND j.thread_id=m.thread_id
                    WHERE m.thread_id=NEW.id AND j.user_id=NEW.user_id
                      AND m.role='user' AND j.fork_source_job_id IS NULL
                      AND (j.turn_source <> 'goal' OR m.mid_turn)
                    ON CONFLICT (message_id) DO NOTHING;
                END IF;
                RETURN NEW;
            END $$
    """,
    r"""
    CREATE FUNCTION agent_record_sandbox_lifecycle_event() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                IF TG_OP = 'INSERT' THEN
                    INSERT INTO agent_sandbox_events (
                        sandbox_id, generation, event_type, to_state, source, details, created_at
                    ) VALUES (
                        NEW.id, NEW.generation, 'created', NEW.state, 'system',
                        jsonb_build_object(
                            'container_present', NEW.container_id IS NOT NULL,
                            'inventory_archived', NEW.archived_at IS NOT NULL,
                            'deletion_state', NEW.deletion_state
                        ),
                        NEW.created_at
                    );
                    RETURN NEW;
                END IF;
    
                IF OLD.state IS DISTINCT FROM NEW.state THEN
                    INSERT INTO agent_sandbox_events (
                        sandbox_id, generation, event_type, from_state, to_state, source
                    ) VALUES (
                        NEW.id, NEW.generation, 'state_changed', OLD.state, NEW.state, 'system'
                    );
                END IF;
                IF OLD.container_id IS DISTINCT FROM NEW.container_id THEN
                    INSERT INTO agent_sandbox_events (
                        sandbox_id, generation, event_type, source, details
                    ) VALUES (
                        NEW.id, NEW.generation, 'container_changed', 'system',
                        jsonb_build_object(
                            'previous_present', OLD.container_id IS NOT NULL,
                            'current_present', NEW.container_id IS NOT NULL
                        )
                    );
                END IF;
                IF OLD.archived_at IS DISTINCT FROM NEW.archived_at THEN
                    INSERT INTO agent_sandbox_events (
                        sandbox_id, generation, event_type, from_state, to_state, source
                    ) VALUES (
                        NEW.id,
                        NEW.generation,
                        'inventory_visibility_changed',
                        CASE WHEN OLD.archived_at IS NULL THEN 'visible' ELSE 'archived' END,
                        CASE WHEN NEW.archived_at IS NULL THEN 'visible' ELSE 'archived' END,
                        'system'
                    );
                END IF;
                IF OLD.deletion_state IS DISTINCT FROM NEW.deletion_state THEN
                    INSERT INTO agent_sandbox_events (
                        sandbox_id, generation, event_type, from_state, to_state, source
                    ) VALUES (
                        NEW.id,
                        NEW.generation,
                        'deletion_state_changed',
                        OLD.deletion_state,
                        NEW.deletion_state,
                        'system'
                    );
                END IF;
                RETURN NEW;
            END;
            $$
    """,
    r"""
    CREATE FUNCTION agent_reject_sandbox_event_mutation() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                RAISE EXCEPTION 'agent_sandbox_events is append-only';
            END;
            $$
    """,
    r"""
    CREATE FUNCTION agent_rotate_host_drain_fence_epoch() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                IF NEW.status IS DISTINCT FROM OLD.status
                    OR NEW.credential_hash IS DISTINCT FROM OLD.credential_hash
                    OR NEW.drain_fence_token IS DISTINCT FROM OLD.drain_fence_token
                    OR NEW.drain_fence_status_before IS DISTINCT FROM OLD.drain_fence_status_before
                    OR NEW.drain_fence_active IS DISTINCT FROM OLD.drain_fence_active
                    OR NEW.compute_node_id IS DISTINCT FROM OLD.compute_node_id
                THEN
                    NEW.drain_fence_epoch := gen_random_uuid();
                ELSE
                    -- This generation belongs to the database. Ignore attempts to
                    -- choose one directly when none of the state it fences changed.
                    NEW.drain_fence_epoch := OLD.drain_fence_epoch;
                END IF;
                RETURN NEW;
            END;
            $$
    """,
    r"""
    CREATE FUNCTION agent_start_incident_cursor() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                INSERT INTO agent_thread_incident_cursors (thread_id, told_through)
                VALUES (NEW.thread_id, COALESCE((
        SELECT max(e.id) FROM agent_sandbox_events e
        WHERE e.sandbox_id = NEW.sandbox_id AND starts_with(e.event_type, 'incident.')
    ), 0))
                ON CONFLICT (thread_id) DO UPDATE
                SET told_through = GREATEST(
                        agent_thread_incident_cursors.told_through, EXCLUDED.told_through
                    ),
                    updated_at = NOW();
                RETURN NEW;
            END;
            $$
    """,
    r"""
    CREATE FUNCTION agent_track_admin_host_change() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                IF TG_OP='UPDATE' AND (NEW.host,NEW.last_heartbeat_at) IS NOT DISTINCT FROM
                    (OLD.host,OLD.last_heartbeat_at) THEN
                    RETURN NULL;
                END IF;
                IF TG_OP='UPDATE' AND NEW.host IS DISTINCT FROM OLD.host THEN
                    PERFORM agent_mark_admin_sandbox_change('host',OLD.host);
                END IF;
                PERFORM agent_mark_admin_sandbox_change('host',COALESCE(NEW.host,OLD.host));
                RETURN NULL;
            END $$
    """,
    r"""
    CREATE FUNCTION agent_track_admin_membership_change() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
    BEGIN
        IF TG_OP='UPDATE' AND
            (NEW.sandbox_id,NEW.resident_slot_id,NEW.active_attempt_id) IS NOT DISTINCT FROM
            (OLD.sandbox_id,OLD.resident_slot_id,OLD.active_attempt_id) THEN
            RETURN NULL;
        END IF;
        -- The group before its marker. FOR NO KEY UPDATE conflicts with every
        -- write to the group and with this lock in another membership write, so
        -- a transaction holding a group's marker also holds the group.
        PERFORM 1 FROM agent_sandboxes
        WHERE id IN (OLD.sandbox_id,NEW.sandbox_id)
        ORDER BY id
        FOR NO KEY UPDATE;
        IF TG_OP<>'INSERT' THEN
            PERFORM agent_mark_admin_sandbox_change('sandbox',OLD.sandbox_id);
        END IF;
        IF TG_OP<>'DELETE' THEN
            PERFORM agent_mark_admin_sandbox_change('sandbox',NEW.sandbox_id);
        END IF;
        RETURN NULL;
    END $$
    """,
    r"""
    CREATE FUNCTION agent_track_admin_origin_change() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            DECLARE sandbox text;
            BEGIN
                SELECT id INTO sandbox FROM agent_sandboxes WHERE origin_thread_id=NEW.id;
                IF sandbox IS NOT NULL THEN
                    PERFORM agent_mark_admin_sandbox_change('sandbox',sandbox);
                END IF;
                RETURN NULL;
            END $$
    """,
    r"""
    CREATE FUNCTION agent_track_admin_sandbox_change() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
            BEGIN
                IF TG_OP='UPDATE' AND NEW.id IS DISTINCT FROM OLD.id THEN
                    PERFORM agent_mark_admin_sandbox_change('sandbox',OLD.id);
                END IF;
                PERFORM agent_mark_admin_sandbox_change('sandbox',COALESCE(NEW.id,OLD.id));
                RETURN NULL;
            END $$;
    
    
    SET default_tablespace = '';
    
    SET default_table_access_method = heap
    """,
)

#: Sequences no single column owns.
SEQUENCES: tuple[str, ...] = (
    r"""
    CREATE SEQUENCE agent_mcp_catalog_generation_seq
        START WITH 1
        INCREMENT BY 1
        NO MINVALUE
        NO MAXVALUE
        CACHE 1
    """,
    r"""
    CREATE SEQUENCE agent_mcp_policy_revision_seq
        START WITH 1
        INCREMENT BY 1
        NO MINVALUE
        NO MAXVALUE
        CACHE 1
    """,
    r"""
    CREATE SEQUENCE agent_pending_message_position_seq
        START WITH 1
        INCREMENT BY 1
        NO MINVALUE
        NO MAXVALUE
        CACHE 1
    """,
    r"""
    CREATE SEQUENCE agent_ssh_access_revision_seq
        START WITH 1
        INCREMENT BY 1
        NO MINVALUE
        NO MAXVALUE
        CACHE 1
    """,
)

#: Views.
VIEWS: tuple[str, ...] = (
    r"""
    CREATE VIEW agent_local_account_access AS
     SELECT a.id AS account_id,
        v.identity_verified,
        ((a.status = 'active'::text) AND v.identity_verified) AS may_sign_in,
        ((a.status = 'active'::text) AND v.identity_verified AND COALESCE((m.status = 'approved'::text), false)) AS has_use
       FROM ((agent_local_accounts a
         LEFT JOIN agent_local_admissions m ON ((m.account_id = a.id)))
         CROSS JOIN LATERAL ( SELECT COALESCE(((NOT (EXISTS ( SELECT 1
                       FROM agent_local_login_identities i
                      WHERE ((i.account_id = a.id) AND (i.kind = 'email'::text) AND (i.verified_at IS NULL))))) AND (EXISTS ( SELECT 1
                       FROM agent_local_login_identities i
                      WHERE ((i.account_id = a.id) AND (i.verified_at IS NOT NULL))))), false) AS identity_verified) v)
    """,
)

#: Foreign keys that point at a table created later.
DEFERRED_FOREIGN_KEYS: tuple[str, ...] = (
    r"""
    ALTER TABLE agent_runner_hosts ADD CONSTRAINT agent_runner_hosts_compute_node_id_fkey FOREIGN KEY (compute_node_id) REFERENCES agent_compute_nodes(id)
    """,
    r"""
    ALTER TABLE agent_host_admission_holds ADD CONSTRAINT agent_host_admission_holds_allocation_id_fkey FOREIGN KEY (allocation_id) REFERENCES agent_compute_allocations(id)
    """,
    r"""
    ALTER TABLE agent_teams ADD CONSTRAINT fk_agent_teams_owner_active_member FOREIGN KEY (id, owner_user_id, owner_membership_state) REFERENCES agent_team_members(team_id, user_id, state) DEFERRABLE INITIALLY DEFERRED
    """,
    r"""
    ALTER TABLE agent_threads ADD CONSTRAINT agent_threads_environment_binding_id_fkey FOREIGN KEY (environment_binding_id) REFERENCES agent_environment_bindings(id)
    """,
    r"""
    ALTER TABLE agent_jobs ADD CONSTRAINT fk_agent_jobs_current_attempt FOREIGN KEY (id, current_attempt_id) REFERENCES agent_attempts(job_id, id)
    """,
    r"""
    ALTER TABLE agent_sandboxes ADD CONSTRAINT agent_sandboxes_restore_checkpoint_id_fkey FOREIGN KEY (restore_checkpoint_id) REFERENCES agent_sandbox_checkpoints(id) ON DELETE SET NULL
    """,
    r"""
    ALTER TABLE agent_superseded_container_removals ADD CONSTRAINT agent_superseded_container_removals_operation_id_fkey FOREIGN KEY (operation_id) REFERENCES agent_compute_operations(id) ON DELETE SET NULL
    """,
    r"""
    ALTER SEQUENCE agent_pending_message_position_seq OWNED BY agent_pending_messages."position"
    """,
)

#: Triggers.
TRIGGERS: tuple[str, ...] = (
    r"""
    CREATE TRIGGER agent_environment_value_immutable BEFORE UPDATE ON agent_environment_version_variables FOR EACH ROW EXECUTE FUNCTION agent_environment_immutable()
    """,
    r"""
    CREATE TRIGGER agent_environment_version_immutable BEFORE UPDATE ON agent_environment_versions FOR EACH ROW EXECUTE FUNCTION agent_environment_immutable()
    """,
    r"""
    CREATE TRIGGER agent_jobs_bump_revision BEFORE UPDATE ON agent_jobs FOR EACH ROW WHEN (old.* IS DISTINCT FROM new.*) EXECUTE FUNCTION agent_bump_revision()
    """,
    r"""
    CREATE TRIGGER agent_jobs_owner_changed AFTER UPDATE ON agent_jobs FOR EACH ROW WHEN (old.revision IS DISTINCT FROM new.revision) EXECUTE FUNCTION agent_notify_owner_change('job')
    """,
    r"""
    CREATE TRIGGER agent_jobs_owner_deleted AFTER DELETE ON agent_jobs FOR EACH ROW EXECUTE FUNCTION agent_notify_owner_change('job')
    """,
    r"""
    CREATE TRIGGER agent_jobs_owner_inserted AFTER INSERT ON agent_jobs FOR EACH ROW EXECUTE FUNCTION agent_notify_owner_change('job')
    """,
    r"""
    CREATE TRIGGER agent_jobs_state_changed AFTER UPDATE OF state ON agent_jobs FOR EACH ROW WHEN (old.state IS DISTINCT FROM new.state) EXECUTE FUNCTION agent_notify_job_state_changed()
    """,
    r"""
    CREATE TRIGGER agent_jobs_work_queued AFTER INSERT ON agent_jobs FOR EACH ROW WHEN (new.state = 'queued') EXECUTE FUNCTION agent_notify_work_available()
    """,
    r"""
    CREATE TRIGGER agent_jobs_work_released AFTER UPDATE OF state ON agent_jobs FOR EACH ROW WHEN ((old.state IS DISTINCT FROM new.state) AND (new.state <> 'running')) EXECUTE FUNCTION agent_notify_work_available()
    """,
    r"""
    CREATE TRIGGER agent_mcp_invocations_changed AFTER UPDATE OF status ON agent_mcp_invocations FOR EACH ROW WHEN (old.status IS DISTINCT FROM new.status) EXECUTE FUNCTION agent_notify_mcp_changed()
    """,
    r"""
    CREATE TRIGGER agent_mcp_invocations_decided AFTER UPDATE OF status ON agent_mcp_invocations FOR EACH ROW WHEN ((old.status = 'pending') AND (new.status IS DISTINCT FROM 'pending')) EXECUTE FUNCTION agent_notify_mcp_decided()
    """,
    r"""
    CREATE TRIGGER agent_mcp_invocations_deleted AFTER DELETE ON agent_mcp_invocations FOR EACH ROW EXECUTE FUNCTION agent_notify_mcp_changed()
    """,
    r"""
    CREATE TRIGGER agent_mcp_invocations_inserted AFTER INSERT ON agent_mcp_invocations FOR EACH ROW EXECUTE FUNCTION agent_notify_mcp_changed()
    """,
    r"""
    CREATE TRIGGER trg_agent_measurement_count_delete AFTER DELETE ON agent_operation_measurements FOR EACH ROW EXECUTE FUNCTION agent_count_measurement()
    """,
    r"""
    CREATE TRIGGER trg_agent_measurement_count_insert AFTER INSERT ON agent_operation_measurements FOR EACH ROW EXECUTE FUNCTION agent_count_measurement()
    """,
    r"""
    CREATE TRIGGER trg_agent_measurement_count_update AFTER UPDATE OF measurement_id, profiling_run_id ON agent_operation_measurements FOR EACH ROW EXECUTE FUNCTION agent_count_measurement()
    """,
    r"""
    CREATE TRIGGER agent_pending_messages_queue_changed AFTER INSERT OR DELETE OR UPDATE ON agent_pending_messages FOR EACH ROW EXECUTE FUNCTION agent_notify_queue_changed()
    """,
    r"""
    CREATE TRIGGER agent_runner_hosts_guard_active_drain_fence_delete BEFORE DELETE ON agent_runner_hosts FOR EACH ROW EXECUTE FUNCTION agent_guard_active_host_drain_fence_delete()
    """,
    r"""
    CREATE TRIGGER agent_runner_hosts_rotate_drain_fence_epoch BEFORE UPDATE ON agent_runner_hosts FOR EACH ROW EXECUTE FUNCTION agent_rotate_host_drain_fence_epoch()
    """,
    r"""
    CREATE TRIGGER trg_agent_admin_host_change AFTER INSERT OR DELETE OR UPDATE ON agent_runner_hosts FOR EACH ROW EXECUTE FUNCTION agent_track_admin_host_change()
    """,
    r"""
    CREATE TRIGGER trg_agent_sandbox_events_append_only BEFORE DELETE OR UPDATE ON agent_sandbox_events FOR EACH ROW EXECUTE FUNCTION agent_reject_sandbox_event_mutation()
    """,
    r"""
    CREATE TRIGGER trg_agent_sandbox_events_no_truncate BEFORE TRUNCATE ON agent_sandbox_events FOR EACH STATEMENT EXECUTE FUNCTION agent_reject_sandbox_event_mutation()
    """,
    r"""
    CREATE TRIGGER trg_agent_admin_sandbox_change AFTER INSERT OR DELETE OR UPDATE ON agent_sandboxes FOR EACH ROW EXECUTE FUNCTION agent_track_admin_sandbox_change()
    """,
    r"""
    CREATE TRIGGER trg_agent_sandbox_lifecycle_event AFTER INSERT OR UPDATE OF state, container_id, archived_at, deletion_state ON agent_sandboxes FOR EACH ROW EXECUTE FUNCTION agent_record_sandbox_lifecycle_event()
    """,
    r"""
    CREATE TRIGGER trg_agent_recent_request AFTER INSERT OR UPDATE OF role, job_id, thread_id, created_at, mid_turn ON agent_thread_messages FOR EACH ROW EXECUTE FUNCTION agent_project_recent_request()
    """,
    r"""
    CREATE TRIGGER trg_agent_admin_membership_change AFTER INSERT OR DELETE OR UPDATE ON agent_thread_sandbox_memberships FOR EACH ROW EXECUTE FUNCTION agent_track_admin_membership_change()
    """,
    r"""
    CREATE TRIGGER trg_agent_memberships_incident_cursor_insert AFTER INSERT ON agent_thread_sandbox_memberships FOR EACH ROW EXECUTE FUNCTION agent_start_incident_cursor()
    """,
    r"""
    CREATE TRIGGER trg_agent_memberships_incident_cursor_move AFTER UPDATE OF sandbox_id ON agent_thread_sandbox_memberships FOR EACH ROW WHEN (old.sandbox_id IS DISTINCT FROM new.sandbox_id) EXECUTE FUNCTION agent_start_incident_cursor()
    """,
    r"""
    CREATE TRIGGER agent_threads_bump_revision BEFORE UPDATE ON agent_threads FOR EACH ROW WHEN (old.* IS DISTINCT FROM new.*) EXECUTE FUNCTION agent_bump_revision()
    """,
    r"""
    CREATE TRIGGER agent_threads_owner_changed AFTER UPDATE ON agent_threads FOR EACH ROW WHEN (old.revision IS DISTINCT FROM new.revision) EXECUTE FUNCTION agent_notify_owner_change('thread')
    """,
    r"""
    CREATE TRIGGER agent_threads_owner_deleted AFTER DELETE ON agent_threads FOR EACH ROW EXECUTE FUNCTION agent_notify_owner_change('thread')
    """,
    r"""
    CREATE TRIGGER agent_threads_owner_inserted AFTER INSERT ON agent_threads FOR EACH ROW EXECUTE FUNCTION agent_notify_owner_change('thread')
    """,
    r"""
    CREATE TRIGGER trg_agent_admin_origin_change AFTER UPDATE OF title, title_source, repo ON agent_threads FOR EACH ROW WHEN ((old.title, old.title_source, old.repo) IS DISTINCT FROM (new.title, new.title_source, new.repo)) EXECUTE FUNCTION agent_track_admin_origin_change()
    """,
    r"""
    CREATE TRIGGER trg_agent_recent_thread AFTER UPDATE OF deleted_at ON agent_threads FOR EACH ROW WHEN (old.deleted_at IS DISTINCT FROM new.deleted_at) EXECUTE FUNCTION agent_project_recent_thread()
    """,
)

#: Column comments.
COMMENTS: tuple[str, ...] = (
    r"""
    COMMENT ON COLUMN agent_operation_profiling_runs.lifecycle IS 'One of: pending, active, stopped, expired, failed. NULL means this experiment predates runtime control and no control state was ever recorded for it.'
    """,
)

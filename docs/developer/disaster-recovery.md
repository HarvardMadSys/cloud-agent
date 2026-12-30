# Backup and recovery

Back up the agent database, its encryption keys and retained host state
together, as one recovery set. A database dump cannot rebuild a native CLI
session whose Docker writable layer was lost. Restorable checkpoints in S3 cover
only groups that stopped cleanly with archives on, and CloudLab node rotation
only moves a source that is still available; neither replaces an off-node
backup. The deployment owner provides backup storage and scheduling; this guide
installs no backup service and claims no measured recovery times.

## Initial operating policy

Use these targets until the deployment owner records others and proves them
with a restore drill. Alert on failed or late backups and on failed integrity
checks: retention alone meets no objective.

| Recovery material | Frequency and retention | Initial recovery objective |
| --- | --- | --- |
| Agent Postgres database | Hourly encrypted dumps for 24 hours; daily copies for 30 days; monthly copies for 3 months | Database recovery point at most 1 hour old |
| Coordinated database and retained host state | Daily off-node recovery set for 7 days; weekly set for 4 weeks | Native-session recovery point at most 24 hours old |
| Configuration, encryption keys, host credentials, SSH trust, release locks and recipes | Capture with every recovery set and before every change; retain while any dependent backup/release is retained | Recover the exact keys and identities used by the selected set |
| Previous verified artifact release | Keep the current and previous successful release, plus every release referenced by retained recovery sets | Available without rebuilding or relying on mutable image tags |

The initial recovery-time target is 4 hours after choosing a usable set. Large
Docker stores can take longer, so measure copy and restore times and revise the
target. A restore that includes retained chats needs a coherent host and
database set, so hourly database dumps do not give a 1-hour native-session
objective. For a shorter database recovery point, use Postgres continuous WAL
archiving.

Keep encrypted backups off the machines and CloudLab allocation they protect.
Restrict access, keep decryption material apart from the backups, watch free
space, and verify hashes after transfer. Do not delete an encryption key or
registry image that a retained set still needs.

## What belongs in a recovery set

Record a set ID, start and end times (UTC), source host identities, source
commit, database revision, deployment protocol, Docker and storage-driver
versions, data-root paths, container inventory, file hashes and the release
manifest hash: identifiers only, never prompts, tokens or credentials. Preserve,
privately:

- **A full Postgres backup** of the agent database, including settings,
  accounts, hosts, placement, jobs, attempts, connections and compute records;
  never just the conversation tables.
- **The deployment keys, apart from the database.** The `agent-keys` volume
  holds `AGENT_SETTINGS_ENCRYPTION_KEY`, the account key and the database
  connection. Export them only to the
  encrypted backup storage:

  ```bash
  docker exec "${COMPOSE_PROJECT:?}-control-plane-1" python -m cloud_agent.deployment.deployment_keys export > keys.env
  ```

  On a replacement machine, that file used as the deployment's `.env` restores
  them at the first start. Also keep each deployment root's `.env`, where one
  exists, and mounted credential files: source-control and compute encryption
  keys, signing secrets and GitHub App keys. Keys
  held in saved settings still need the settings root key to decrypt, and
  generating new keys recovers nothing.
- **Each host's state**: the enrollment credential directory and deployment
  identity, `.deployed-sha`, readiness marker, namespace and project, tunnel SSH
  credentials and verified `known_hosts`, and runtime and storage
  configuration. The credential must match the restored host row's credential
  hash.
- **The complete retained Docker store and containerd image store**:
  `<disk>/docker` and `<disk>/containerd` in the supported bind layout, while
  `docker info` still reports `DockerRootDir=/var/lib/docker`. Copy both with
  Docker and containerd stopped, preserving ownership, modes, hard links,
  extended attributes and sparse files, and keep the matching database: a
  container filesystem export alone lacks the thread-to-host-to-container
  identities. A read-only Docker socket does not make raw overlay copying safe
  ([retained Docker storage](operations.md#retained-docker-storage-on-a-host)).
- **Release material** for the current and previous serving releases: the
  verified `release.json`, its pinned SHA-256, `recipe.tar.gz`, the extracted
  recipe, helper dependencies and image digests, with the digest-addressed
  images kept in the registry or a tested private archive.

Never put these backups in the repository or attach credential archives to
issues or CI logs.

## Capture a coordinated set

1. Record the deployment markers, placement, host status, container inventory
   and encryption-key version identifiers. In a maintenance window, stop new
   admissions and admin configuration changes, drain the hosts and wait for
   active attempts to finish. Note which hosts were already draining or
   disabled.
2. Stop the main API and the MCP, model and GitHub relays, which also stops
   compute reconciliation and background writers. Stop the retained sandbox containers and each host
   stack, then `docker.socket`, Docker and containerd. No source host may write
   while its set is captured.
3. With the listeners stopped, take a full database dump from the control-plane
   deployment root, with the generated Compose file and project selected. It
   writes no credentials to the output:

   ```bash
   umask 077
   export BACKUP_DIRECTORY=/path/on/encrypted-backup-storage/set-id
   mkdir -p "${BACKUP_DIRECTORY:?}"
   docker compose -p "${COMPOSE_PROJECT:?}" $([ -f .env ] && echo --env-file .env) \
     -f "${COMPOSE_FILE:?}" exec -T postgres \
     sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
     > "${BACKUP_DIRECTORY}/agent.dump"
   ```

   It dumps `POSTGRES_DB`, the database `AGENT_POSTGRES_DB` names, which is the
   deployment's database only while `AGENT_DATABASE_URL` uses it too: confirm
   that `docker compose logs keys` for this project shows no `AGENT_POSTGRES_DB`
   warning. Capture the configuration and the stopped host storage into the same
   set with your encrypted backup tooling, transfer it off-node, record hashes,
   and check that the archive and dump are readable.
4. Start the daemons, the API and the relays, then the host stacks, and run the host
   checks; their live probes need the API and the MCP relay. Verify identity,
   sandbox manager access and readiness, restore only the drain states you
   changed, and reopen admissions. A failed backup never justifies deleting or
   replacing the source state.

An hourly database-only dump can run while Postgres serves; `pg_dump` takes a
consistent snapshot. Label it database-only, and never pair it with a host
snapshot from another time as a coherent native-session restore.

**Admin → Database → Download backup**, once allowed in Settings, gives the same
database-only dump to an administrator's browser
([Database backup download](operations.md#database-backup-download)); it needs
`pg_restore` 17 or newer.

## Restore and verify before reopening

1. Keep ingress closed and replacement host daemons stopped. Isolate recovered
   compute controllers from provider side effects until allocations are
   reconciled, because an old database can refer to expired allocations.
   Confirm the source hosts are stopped or fenced: two machines must never serve
   the same host credential and namespace.
2. Verify the set's hashes and decryption material, and restore into an isolated
   database first, with a compatible Postgres and the selected release. Restore
   the matching configuration and root keys before starting a listener. A
   settings root key in the environment that differs from the stored one stops
   the start, because the `keys` service never replaces a root. Only when the
   environment's key is the one the settings were saved with, delete the stored
   file first, using the Postgres image the deployment pins so nothing new is
   pulled:

   ```bash
   docker run --rm --entrypoint rm -v "${COMPOSE_PROJECT:?}_agent-keys:/keys" postgres:16.16-alpine@sha256:0adbf25a9e96d38823bb813f3ac0ed41fadb665c88f1df7fe6dbfb060cbdc106 /keys/AGENT_SETTINGS_ENCRYPTION_KEY
   ```

   A deployment that serves the restored database on the bundled `postgres`
   service sets `AGENT_POSTGRES_DB` to its name along with `AGENT_DATABASE_URL`.
   The database must be bound to the account system. Do not improvise an
   Alembic downgrade.
3. Restore the complete stopped host state with a compatible Docker and storage
   driver and the right mounts, checking the mounts before starting Docker. Keep
   the matching enrollment credential, namespace and container IDs. Start and
   inspect the daemon without admitting tasks; do not run generic prune or
   orphan cleanup to make mismatched state look empty.
4. Compare each retained group's database owner and container identity with the
   restored Docker labels, and reconcile stale attempts, leases and compute
   operations through their supported recovery paths. A missing container or a
   credential mismatch is a blocked recovery, not a sign that another host can
   recreate the session.
5. Run namespace verification and the Kata and candidate checks, then the phased
   deployment sequence, listeners before host live checks. Once those pass, set
   only hosts that were eligible for work back to `online`; the readiness fence
   needs an online host and reverse sandbox manager probes. This can resume work
   already queued in the restored database. With external ingress still closed,
   check with disposable conversations: sign-in, file access, retained
   continuation, separate Fork context, a queued turn, cancellation, a pull
   request the agent opens, and a host restart. Reopen admissions only after
   these checks and external health and queue monitoring pass.

Run an isolated restore drill quarterly and after changing storage topology, key
handling or the deployment protocol. Record the set and release IDs, checks,
elapsed time, lost-data window and failures, without secrets. A static test, a
readable dump, a manual node rotation or a backup hash is not a drill.

Moving retained sessions to another host needs a compatible full host-state
restore. The exception is a stopped group whose
[restorable checkpoint](operations.md#restoring-a-removed-hosts-sandboxes) is
in S3: once its host is removed from the pool, its node is confirmed terminated,
or the host moves out before its lease ends, another host restores it on the
group's next turn. If the source disk, its off-node copy and any checkpoint are
all lost, native context cannot be recovered from Postgres.

A checkpoint is restored only from the archive bucket it was written to, by
the exact object version its record names, and the record does not name a
bucket: a restore reads the bucket the archive policy names now. So a recovery
set must keep that bucket, with its versioning, its object versions and the
access the policy uses to read it. Restore into a deployment whose policy names
the same bucket. Copying the objects to another bucket does not keep their
versions, and once a checkpoint or environment snapshot is stored the control
plane refuses to change the bucket; moving a deployment to another bucket is not
supported ([Sandbox archives](operations.md#sandbox-archives)).

## Restore an older database under intact hosts

When only the control plane's database is lost, the hosts still hold the current
sandboxes and chat files, and the restored dump is older than they are. Chats,
turns and hosts added after the dump are missing from the database. Heartbeats
remove nothing the database does not know, so the containers of missing chats stay
on their hosts. Chats and accounts deleted or erased after the dump come back, and have
to be deleted again.

The rest of the dump does not fit the hosts either:

- A host remembers a count of the activations and starts of every chat, and refuses a
  request with an earlier count, which an older database sends. The chat's messages
  then fail.
- A sandbox that was restored or moved after the dump has a container of a later
  generation than the database names. Its own host refuses the chat, or the server it
  left goes on with older files. If the dump names it as `restoring`, its container can
  even be removed as superseded.
- Work that was queued or running in the dump starts again, and administrator mail that
  was waiting or being sent goes out again.

Restore in this order, with ingress closed. Steps 4 to 6 run once, after the dump is
restored and before the API starts.

1. Keep the API and the relays stopped, and stop every host stack with
   `deploy/host/sandbox_host.sh down`, which waits for running turns. This clears the
   counts in the sandbox manager's memory, and its archive policy, which it does not
   replace with an older revision.
2. On every intact host, list the sandbox containers of its Compose project. Replace
   `host-a` with the host's name in the database:

   ```bash
   docker ps --all --no-trunc --filter label=org.freeinference.chat-shared-live=true \
     --filter "label=org.freeinference.sandbox-namespace=${COMPOSE_PROJECT:?}" \
     --format 'host-a,{{.Label "org.freeinference.chat-sandbox-id"}},{{.Label "org.freeinference.chat-generation"}},{{.ID}}'
   ```

   Join the lists of all hosts into one `held.csv`, where `psql` can read it.
3. Restore only the database from the dump, with the matching root keys: steps 1 and 2
   of [the full restore](#restore-and-verify-before-reopening). Do not restore any
   host's storage, and start no listener.
4. Look at the work and the mail in the dump:

   ```sql
   SELECT state, turn_source, user_id, thread_id, id, created_at
   FROM agent_jobs WHERE state IN ('queued', 'running') ORDER BY created_at;
   SELECT user_id, id, goal_updated_at FROM agent_threads WHERE goal_state = 'active';
   SELECT state, purpose, user_id, id FROM agent_environment_runs
   WHERE state IN ('queued', 'running');
   SELECT id, status, scheduled_at, subject FROM agent_local_broadcasts
   WHERE status IN ('scheduled', 'sending');
   ```

   Much of it probably ran after the dump, and running it again repeats its effects
   outside the sandbox. The next step ends the running turns. To let nothing else start,
   cancel the queued turns, the environment runs and the mail, and pause the goals and
   waiting messages. Owners can send their messages again or resume them:

   ```sql
   BEGIN;
   UPDATE agent_threads t
   SET queue_paused_reason = COALESCE(t.queue_paused_reason, 'stopped')
   WHERE EXISTS (SELECT 1 FROM agent_pending_messages p WHERE p.thread_id = t.id);
   UPDATE agent_threads
   SET goal_state = 'paused', goal_pause_reason = 'user',
       goal_pause_detail = 'paused after the service was restored from a backup',
       goal_revision = goal_revision + 1, goal_updated_at = NOW()
   WHERE goal_state = 'active';
   UPDATE agent_jobs
   SET state = 'cancelled', cancel_requested = TRUE, terminal_resume_pending = TRUE,
       updated_at = NOW()
   WHERE state = 'queued';
   UPDATE agent_environment_runs
   SET cancel_requested = TRUE, cleanup_complete = (host IS NULL), state = 'cancelled',
       finished_at = NOW(), updated_at = NOW()
   WHERE state IN ('queued', 'running');
   UPDATE agent_local_broadcasts SET status = 'cancelled'
   WHERE status IN ('scheduled', 'sending');
   COMMIT;
   ```
5. Always end the turns that were running in the dump, and release their chats. Those
   turns are over on the hosts. Without this, each turn runs again, or its chat is marked
   lost, when the turn's lease is found expired. A chat whose first turn was running
   keeps its files, but its agent does not remember that turn:

   ```sql
   BEGIN;
   UPDATE agent_jobs SET cancel_requested = TRUE, updated_at = NOW()
   WHERE state = 'running';
   UPDATE agent_thread_sandbox_memberships
   SET active_attempt_id = NULL, admitted_job_id = NULL, admitted_at = NULL
   WHERE active_attempt_id IS NOT NULL OR admitted_job_id IS NOT NULL;
   COMMIT;
   ```
6. In one interactive `psql` session, load the list, bind each sandbox to the newest
   container a host holds, and raise the start counts. A host keeps the start count of
   each sandbox's last [checkpoint](operations.md#restoring-a-removed-hosts-sandboxes) on
   disk, so stopping the stack does not clear it. Name every intact host in `intact`,
   also one that holds no container, and say `TRUE` for a host enrolled after the dump:

   ```sql
   \set ON_ERROR_ROLLBACK off
   BEGIN;
   CREATE TEMP TABLE intact (host text PRIMARY KEY, enrolled_after_dump boolean NOT NULL);
   INSERT INTO intact VALUES ('host-a', FALSE), ('host-b', FALSE);
   CREATE TEMP TABLE held (
       host text NOT NULL,
       sandbox_id text NOT NULL,
       generation bigint NOT NULL CHECK (generation > 0),
       container_id text NOT NULL CHECK (container_id ~ '^[0-9a-f]{64}$'),
       PRIMARY KEY (sandbox_id, generation)
   );
   \copy held FROM 'held.csv' WITH (FORMAT csv)
   DO $$
   DECLARE wrong text;
   BEGIN
       IF NOT EXISTS (SELECT 1 FROM held) THEN
           RAISE EXCEPTION 'the list is empty';
       END IF;
       SELECT string_agg(DISTINCT h.host, ', ') INTO wrong FROM held h
       WHERE NOT EXISTS (SELECT 1 FROM intact i WHERE i.host = h.host);
       IF wrong IS NOT NULL THEN
           RAISE EXCEPTION 'hosts not named in intact: %', wrong;
       END IF;
       SELECT string_agg(i.host, ', ') INTO wrong FROM intact i
       WHERE NOT i.enrolled_after_dump
         AND NOT EXISTS (SELECT 1 FROM agent_runner_hosts r WHERE r.host = i.host);
       IF wrong IS NOT NULL THEN
           RAISE EXCEPTION 'hosts the database does not know: %', wrong;
       END IF;
       SELECT string_agg(format('%s is on %s, not %s', g.id, g.host, h.host), '; ')
       INTO wrong FROM held h JOIN agent_sandboxes g
         ON g.id = h.sandbox_id AND g.generation = h.generation AND g.host <> h.host;
       IF wrong IS NOT NULL THEN
           RAISE EXCEPTION 'wrong host in the list: %', wrong;
       END IF;
   END $$;
   UPDATE agent_sandboxes g
   SET host = held.host, generation = held.generation, container_id = held.container_id,
       state = 'stopped', restore_checkpoint_id = NULL, restore_attempt_id = NULL,
       restore_attempts = 0, idle_deadline = NULL, updated_at = NOW()
   FROM held
   WHERE g.id = held.sandbox_id AND g.deletion_state IN ('none', 'failed')
     AND (held.generation > g.generation
          OR (held.generation = g.generation AND g.state = 'restoring'))
     AND NOT EXISTS (SELECT 1 FROM held newer WHERE newer.sandbox_id = held.sandbox_id
                     AND newer.generation > held.generation);
   WITH changed AS (
       UPDATE agent_sandboxes g
       SET start_seq = g.start_seq + 1000000
       FROM held
       WHERE g.id = held.sandbox_id AND g.host = held.host
         AND g.generation = held.generation
       RETURNING g.id, g.generation
   )
   SELECT held.host, count(*) AS listed, count(changed.id) AS changed,
          count(*) FILTER (WHERE g.id IS NULL) AS not_in_database
   FROM held
   LEFT JOIN changed ON changed.id = held.sandbox_id
     AND changed.generation = held.generation
   LEFT JOIN agent_sandboxes g ON g.id = held.sandbox_id
   GROUP BY held.host ORDER BY held.host;
   CREATE TEMP VIEW unheld AS
   SELECT g.id, g.host, g.state, g.deletion_state, g.container_id FROM agent_sandboxes g
   WHERE g.deletion_state <> 'deleted' AND g.state NOT IN ('cold', 'restoring')
     AND g.container_id IS NOT NULL AND g.host IN (SELECT host FROM intact)
     AND NOT EXISTS (SELECT 1 FROM held
                     WHERE held.sandbox_id = g.id AND held.host = g.host
                       AND held.generation = g.generation
                       AND held.container_id = g.container_id);
   UPDATE agent_sandboxes g
   SET state = 'cold', container_id = NULL, restore_attempts = 0,
       restore_attempt_id = NULL, checkpoint_invalid_reports = '{}',
       idle_deadline = NULL, updated_at = NOW()
   FROM agent_sandbox_checkpoints c
   WHERE g.id IN (SELECT id FROM unheld) AND g.state = 'stopped'
     AND g.deletion_state IN ('none', 'failed') AND g.stop_requested_at IS NULL
     AND c.id = g.restore_checkpoint_id AND c.sandbox_id = g.id
     AND c.state IN ('reported', 'verified') AND c.host = g.host
     AND c.generation = g.generation AND c.container_id = g.container_id
     AND c.start_seq = g.start_seq AND c.base_image = g.sandbox_image_digest
     AND c.base_image LIKE '%.%/%@sha256:%'
     AND NOT EXISTS (
         SELECT 1 FROM agent_thread_sandbox_memberships m
         WHERE m.sandbox_id = g.id
           AND (m.fork_operation_id IS NOT NULL
                OR (m.native_session_id IS NOT NULL AND m.resident_slot_id IS NOT NULL
                    AND m.context_status <> 'lost'
                    AND NOT c.members @> jsonb_build_array(jsonb_build_object(
                        'thread_id', m.thread_id,
                        'last_settled_job_id', m.last_settled_job_id))))
     )
   RETURNING g.host, g.id AS set_to_cold;
   SELECT * FROM unheld ORDER BY host, id;
   SELECT host, count(*) AS not_intact FROM agent_sandboxes
   WHERE deletion_state <> 'deleted' AND host NOT IN (SELECT host FROM intact)
   GROUP BY host ORDER BY host;
   ```

   After an error, enter `ROLLBACK`, correct the list and start this step again. A
   sandbox and generation can be listed only once, so remove the line of a copy that is
   not in use. Otherwise look at the four results before you commit:

   - `listed` is the number of lines `docker ps` printed on that host. `changed` and
     `not_in_database` add up to it, except for older copies of a moved sandbox and
     sandboxes the dump was deleting.
   - `set_to_cold` names sandboxes that no intact host holds, for example because they
     moved after the dump to a host that is gone. Their next message restores them from
     their checkpoint. Check that their hosts really do not hold them: a container
     missing from the list by mistake would be removed, with its newer files.
   - The third result names sandboxes that no intact host holds and no checkpoint covers.
     Do not commit until you can explain each one: a line missing from the list, a
     deletion after the dump, or a lost disk. The next message marks such a chat lost.
   - `not_intact` counts the sandboxes of other hosts. Only hosts that are gone may
     appear.

   Then enter `COMMIT`, or `ROLLBACK` if a result is wrong.
7. In the same session, list the containers that no sandbox in the database matches,
   mostly of chats made after the dump:

   ```sql
   SELECT host, sandbox_id, container_id FROM held
   WHERE NOT EXISTS (SELECT 1 FROM agent_sandboxes g WHERE g.id = held.sandbox_id)
   ORDER BY host, sandbox_id;
   ```

   Their work is not in the database, and no chat can use them again. The list also has
   the container of a chat whose first turn was still queued in the dump: if that turn
   runs again, it gets a new sandbox. Ids that begin with `aenv_`, `asgn_` or
   `asbx_preflight_` are environment runs, sign-ins and host checks, not chats.

   These containers take only disk space, so they can stay. To keep the files of one, or
   to remove it, work on its host while the host stack is stopped, one container at a
   time. Look at it first, and keep the saved files private. This saves only
   `/workspace`, not the agent's session or anything installed elsewhere. `docker rm`
   deletes all of it:

   ```bash
   CONTAINER=container-id-from-the-list
   docker container inspect --format '{{.Name}} {{.State.Status}} {{.Created}}' "$CONTAINER"
   docker cp "$CONTAINER:/workspace" - > "$CONTAINER.tar"
   ```

   ```bash
   docker rm "$CONTAINER"
   ```
8. Start the API and the relays, then each host stack with
   `deploy/host/sandbox_host.sh activate`. Enroll a host again, under the same name, if
   it was enrolled, or got a new credential, after the dump.
9. Continue a chat on each host before you reopen ingress.

The checkpoints in the dump no longer count as current for the sandboxes in the list,
because a host may hold newer files. This includes a sandbox that has not changed since.
Until such a sandbox has started and stopped once more, no other host can take it, and
removing its server is refused because it cannot move. Its chat's owner starts it with a
message or by opening its files or a terminal; an administrator cannot do this for
another person's chat. So keep each server until its chats have been used and their
sandboxes have stopped. If a server is removed anyway, the chats left on it continue only
after it is enrolled again.

## Recover a previous artifact release

The host deployer is handed one release and does not restore an older manifest
by itself. Keep each previous verified release in its own immutable directory
outside `DEPLOY_ROOT`, with the reviewed lock, and never overwrite it with a
failed candidate.

Before rolling back, verify the previous manifest's pinned hash, the recipe
hash, registry digests, platforms and labels, and the deployment protocol. Check
the candidate's `compatibility.verified_rollback_to` against the previous
commit, and the previous release against the database now installed; empty
compatibility records prove nothing. An older recipe must not run migrations
backwards or cross the deployment-protocol fence. Database preparation runs
`upgrade head` from the selected recipe, and Alembic refuses unknown newer
revisions, so verify this against the current schema in isolation. If it is
refused, do not delete or stamp migration history; use an explicitly tested
compatible recipe or a full stopped-writer recovery.

For a compatible rollback, on **each** machine select its previously verified
directory and stable deployment root:

```bash
export AGENT_DEPLOY_MODE=artifacts
export RECOVERY_RELEASE=/opt/cloud-agent/releases/previous-verified-release
export AGENT_RELEASE_MANIFEST="${RECOVERY_RELEASE}/release.json"
export AGENT_DEPLOY_PYTHON=/opt/cloud-agent/deployer/bin/python
export DEPLOY_ROOT=/path/to/this-machines/persistent-deployment
```

Then run the [phased deployment sequence](releases.md#rolling-out-both-machines)
with `"${RECOVERY_RELEASE}/recipe/deploy/control-plane/deploy.sh"` on the
control-plane machine and `"${RECOVERY_RELEASE}/recipe/deploy/host/deploy.sh"`
on its execution host: prepare both, prepare the database, activate the host,
then activate the control plane. Every exact-generation and isolation check
still applies. Afterwards, read both `.deployed-sha` files and host readiness,
verify retained continuation and sandbox manager access before reopening
traffic, and record the incident as a failed candidate rollout even though the
previous release serves again.

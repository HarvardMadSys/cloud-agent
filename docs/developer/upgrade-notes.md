# Upgrade notes

What an operator upgrading an existing deployment needs to know. A new
installation starts from an empty database and can skip this page. The
deployment order and rollback are in
[rolling deployment order](operations.md#rolling-deployment-order) and
[deployment reliability](deployment-reliability.md).

## Before starting this release

Before starting this release, run `alembic upgrade head`. The supported
deployment scripts migrate before replacing the API, so the control plane being
replaced serves on the new schema until then. A migration it cannot serve on is
listed below, and is applied with the writers stopped, as
[applying migrations that are not backwards-compatible](operations.md#applying-migrations-that-are-not-backwards-compatible)
describes. After migrating, start the main control-plane listener with its
complete existing environment, so it imports newly registered settings once
([Admin Settings](operations.md#admin-settings)).

### The MCP revocation endpoints are dropped

`0121_drop_mcp_revocation` drops `revocation_endpoint` from
`agent_mcp_connections` and `agent_mcp_oauth_flows`. Nothing has read or written
them since [#1198](https://github.com/HarvardMadSys/cloud-agent/pull/1198), but
a control plane from before it selects and writes both: if one is still serving
when the migration runs, its MCP connection reads and authorization flows fail
until it is replaced, and with them MCP tools. Apply it with the writers
stopped, or accept those failures for the length of the deployment. Each drop
changes only the catalog: it rewrites no row and holds its table's lock only
for that change. The downgrade adds both columns back, empty.

### Goal rounds no longer wait for `goal_report_v1`

`0122_drop_goal_report_routing` removes `goal_report_v1` from every turn's
`metadata.requires`, and removes `requires` where nothing else is left in it.
Goal rounds wrote the requirement, and every later turn of their conversation
copied it. Hosts of this release no longer advertise the capability, so a
queued turn that still named it would wait for a host that never comes; a host
of the previous release still advertises it, and runs the rewritten turns as
it would any other. Until its replacement serves, the control plane being
replaced still writes the requirement into each goal round it queues, so apply
the migration with the writers stopped, or apply it once more afterwards. Its
downgrade changes nothing, so `alembic downgrade 0121_drop_mcp_revocation`
followed by `alembic upgrade head` repeats it. It updates, and locks, only the
rows that name the capability.

### Indexes for the MCP history and the tool counts

`0123_mcp_history_tool_counts` builds three indexes concurrently: `(job_id, id)`
and `(thread_id, id)` on `agent_mcp_invocations`, and
`(job_id) WHERE event_type = 'tool_use'` on `agent_job_events`. It changes no
rows and blocks no reads or writes; the event index's build reads the whole
event table, so it takes longer on a long history. The control plane being
replaced keeps serving while they build. An interrupted build is dropped and
retried, and the downgrade drops the three indexes concurrently.

### Lease renewals update their rows in place

`0124_hot_lease_renewals` lets lease renewals update their rows in place (HOT
updates). It builds partial indexes concurrently on `agent_attempts (id)` for
running attempts and on `agent_thread_sandbox_memberships (thread_id)` for hot
residencies, then drops `idx_agent_attempts_expiry` and
`idx_agent_memberships_hot_residency`, whose keys every renewal changed, and
sets `fillfactor = 85` on both tables. It changes no rows and blocks no reads
or writes: the builds, the drops and the fillfactor change take only
`SHARE UPDATE EXCLUSIVE`. The fillfactor applies to pages written from now on
and nothing rewrites the tables, so a live row on a full page moves once, by an
ordinary update, before its renewals stay in place. The control plane being
replaced keeps serving; with many hot residencies, its residency reaper may
read every sandbox group on its 30-second pass until it is replaced (73 ms
instead of 10 ms, measured with 10,000 hot residencies among 300,000 groups).
An interrupted build is dropped and retried, and offline SQL builds the indexes
plainly. The downgrade restores the expiry indexes concurrently and resets the
fillfactor; pages already written keep their free space.

### Sandbox groups are marked changed once per transaction

`0125_admin_sandbox_marker_guard` replaces 0097's
`agent_mark_admin_sandbox_change` so a transaction that writes a sandbox group
several times marks it changed once: the marker's upsert now skips a marker
that already names the writing transaction. A host heartbeat writes a running
group's terminal count and resource reading in one transaction, and rewrote its
marker for each write. What the admin inventory reads is unchanged. Only the
function changes, and the control plane being replaced keeps serving under it.
The downgrade restores the 0097 function.

### The audit trail's rollout trigger is dropped

`0126_drop_audit_rollout_trigger` drops `agent_admin_audit_attribute_legacy`,
the trigger `0114_admin_audit_attribution` added to fill in the target and
outcome of audit rows written by the release before it. Every release since
writes them itself. A row the trigger failed on and left without them gets the
target `unknown` (or the user it affected) and an outcome from its success,
and `target_type`, `target_id` and `outcome` become `NOT NULL`. That step holds
`agent_admin_audit_log`'s exclusive lock while it reads the table once. The
control plane being replaced fills all three on every row, so it keeps
recording actions while the migration runs. The downgrade makes the columns
nullable again and restores the trigger as 0114 made it.

### Provided models lose their retired limits and budgets

`0127_drop_operator_allowances` drops what provided models kept for request
limits, budgets and per-account access, none of which anything reads:
`user_daily_requests`, `global_concurrency` and `named_only` from
`agent_operator_model_limits`, which keeps each model's prices; `default_model`,
`is_default` with its unique index, `end_user_header`, `user_concurrency` and
`user_daily_budget_microusd` from `agent_operator_model_connections`; and the
tables `agent_operator_model_user_limits`, `agent_operator_model_user_access`
and `agent_operator_user_budgets`. Their contents are lost; no row of what
stays is rewritten. The control plane being replaced writes
`user_daily_requests` when it prices a model and deletes from two of the
tables when a connection stops listing one, so until its replacement serves,
adding a connection under **Admin → Settings → Models**, editing one or
reading its models again fails; apply the migration with the writers stopped,
or leave those connections alone during the deployment. The downgrade puts
every column, index and table back, empty or at its default.

### Work notifications name their turn, or the pinned host

`0129_work_wake_targets` replaces 0092's `agent_notify_work_available`. A
notification for work any host may take now names the turn (`:` and the job's
id; for a turn that ended, the next queued turn of its conversation), so the
control plane can tell which claim took it. While the new-chat placement pin
names a host, a turn of a conversation with no group yet names that host
instead, so only it is woken. No row changes and no table is locked: only the
function changes. The control plane being replaced reads a payload that names
a turn as a host name and wakes no host for it, so until its replacement
serves, its idle hosts find such work when their waits time out, within five
seconds; work for one host still wakes that host. The downgrade restores the
0092 function.

### Stored events wake their streams after the commit

`0130_drop_event_notify_trigger` drops `agent_job_events_stored`, the trigger
`0030_job_event_notify` added to notify `agent_job_events` of every stored
event, and its function. Postgres commits one notifying transaction at a time,
so every event upload of every running turn waited on that one lock. The
control plane now wakes a job's event streams itself once an upload has
committed, and its listening connection tells its other processes at most once
every 25 ms; the usage push a model call sends left the upload's transaction
the same way. A job's change of state still notifies through its trigger.
Dropping the trigger takes `agent_job_events`'s exclusive lock for that step
alone: it waits for the reads and uploads already running on the table, and
those that arrive meanwhile wait behind it. It waits at most five seconds
(`lock_timeout`); if a long read holds the table that long, the migration fails
and changes nothing, and `alembic upgrade head` can run again once the read is
done. No row is rewritten. The control plane being replaced keeps serving and
still pushes usage, but it relied on the trigger to wake its open chats: until
its replacement serves, they show a new event at their 15-second backstop read
instead of at once. Nothing is lost. The downgrade puts the trigger and its
function back as 0030 made them.

To roll the control plane back past this change, run
`alembic downgrade 0129_work_wake_targets` first, then deploy the older code.
That code does not wake event streams itself, so on a schema without the
trigger its open chats would show each new event only at their 15-second
backstop read. This release serves on the downgraded schema too: the trigger
only wakes its streams a second time.

### Thread statistics resume from a stored reduction

`0131_thread_stats_resume_state` adds a nullable `state` column to
`agent_attempt_thread_stats`, the cache of each attempt's thread statistics.
It rewrites no row and holds the table's lock only for the catalog change. The
cache now keeps, beside each rollup, the reduction it came from, so a
thread-statistics read and the usage push that follows each model call reduce
only the events after it, not the whole attempt. Rows cached before name the
previous reducer version, so each attempt is reduced once more from its first
event the next time it is read, which takes as long as every read did before.
The control plane being replaced neither reads nor writes the column and keeps
serving; while both serve, each treats the other's rows as stale and reduces
them again, and every answer stays exact. The downgrade drops the column, and
an earlier release reduces the rows this one wrote once more.

### Retired schema is dropped

`0132_drop_retired_schema` drops what nothing reads or writes any more: the
platform publisher's `agent_sandbox_snapshots` and `agent_snapshot_jobs` with
their triggers, and `agent_jobs.published_commit_sha`; `0032`'s wake-ups on
`agent_background_work`, which no process listens on; the Gateway's grant
columns (`agent_attempts.grant_id`, the memberships' `residency_grant_id` and
`residency_binding_id`, and a Fork operation's `previous_source_grant_id` and
`previous_target_grant_id`) and its `agent_attempt_ledger`; the user-run MCP
connector tables and `agent_mcp_connections.connector_id`;
`agent_mcp_legacy_bindings`; and `agent_user_model_preferences`,
`agent_pr_archive_checks` and `agent_mcp_catalog_cache`. Their contents are
lost. Before dropping, it fails each queued follow-up of a successful turn
whose conversation has no sandbox membership, with the detail the periodic
sweep gave it, and pauses that conversation's goal; and it retires every
environment snapshot saved from a test run, whose object its host then deletes.

It holds the exclusive locks of `agent_session_forks`, `agent_attempts`,
`agent_threads`, `agent_jobs`, `agent_thread_sandbox_memberships` and
`agent_sandboxes` for its few statements, waiting at most five seconds for
each; on a timeout it changes nothing and can be applied again. The control
plane being replaced still names the residency grant and the ledger: until its
replacement serves, it cannot start, renew or release a residency, admit a turn
or prepare a Fork. Running turns keep their residencies, whose leases last 30
minutes by default, but turns that start in between fail. Apply it with the
writers stopped, or replace the control plane promptly. The downgrade puts
every object back, empty.

### Hosts no longer import settings registered later

`0133_drop_host_late_settings` drops `settings_late_imported` from
`agent_runner_hosts`. It listed the settings registered after a host's first
import that the host had already been offered, so each was imported once. A
host's first complete heartbeat now waits for a report that carries every
setting the host applies, as every host of this release sends, and nothing is
imported after it. The control plane being replaced writes and returns the
column in every host heartbeat, so until its replacement serves, every
heartbeat fails: a host silent for 90 seconds shows offline and takes no new
turns until a heartbeat reaches the new control plane, while its running turns
continue. Apply the migration with the writers stopped, or accept that window.
The drop takes `agent_runner_hosts`'s lock for a catalog change only and
rewrites no row. The downgrade adds the column back, empty for every host.

## Deploy hosts, the control plane and the web app together

Each now reads the others' answers only as this release sends them:

- A host refuses a heartbeat answer that carries no `runtime_downloads` or
  `runtime_registry_url`, so its heartbeats fail until its control plane runs
  this release.
- The control plane refuses a terminal listing from a sandbox manager that does
  not state its session and input limits.
- The web app requires the job, thread, terminal and usage shapes this control
  plane sends. Open tabs need a reload.
- `GET /v1/agent/threads/{thread_id}` no longer carries the queue
  (`pending_messages`, `pending_messages_complete` and `queue_paused_reason`):
  read it from `GET /v1/agent/threads/{thread_id}/messages`.

## Retained chats on older images are refused

Hosts no longer migrate or repair a retained chat container an older release
created:

- A Codex, OpenCode or Kilo chat whose provider home is still in the shared
  `/agent-state/<cli>-members` collections, the layout before 2026-10-12, is no
  longer moved into its member's private home. Its native session is lost, and
  its next turn is refused.
- A container whose image lacks `member-process-reaper` (images from before
  2026-09-08) is refused instead of having the helper copied in. The runner
  image no longer carries that copy and no longer reads
  `AGENT_MEMBER_PROCESS_REAPER_SOURCE`: delete it from a host's `.env`.
- Agent versions downloaded under the former `<namespace>-agent-runtime`
  repository name are no longer listed, used or removed. Remove them with
  `docker rmi`.
- A chat container without this deployment's namespace label is skipped, like
  another deployment's, and **Admin → Servers** no longer counts it or warns
  about it. Capacity snapshots stored earlier still load.

## Usage reads take only a range

`GET /v1/agent/usage/tokens` and `GET /v1/agent/usage/resources` take only
`range`: `today`, `7d`, `30d` or `all`, and `7d` when it is omitted. `days` and
`all` are ignored, and the reported `period` no longer carries `days`. A script
that reads either endpoint must send `range` instead.

## Sessions from before multi-account browsers end

A session cookie set before a browser could hold several accounts no longer
signs anyone in, and signing in or out no longer ends it. Its browser shows the
sign-in page: sign in again.

## A local stack needs an exact deployment SHA

`deploy/local/dev.sh` no longer turns an `AGENT_DEPLOYMENT_SHA` of the form
`local-…` in `deploy/local/.env.local` into `unknown`: it stops and asks for
`unknown` or an exact 40-character commit. Set it to `unknown`, or regenerate
the file.

## The bundled Postgres runs with production settings

The control plane's `postgres` service no longer runs on PostgreSQL's stock
settings. It sets these on its command line
([how to change them](../../ENVIRONMENT.md#database)):

| Setting | Before | Now | Change with |
|---|---|---|---|
| `shared_buffers` | `128MB` | `512MB` | `AGENT_POSTGRES_SHARED_BUFFERS` |
| `work_mem` | `4MB` | `16MB` | `ALTER DATABASE` |
| `max_wal_size` | `1GB` | `4GB` | `AGENT_POSTGRES_MAX_WAL_SIZE` |
| `checkpoint_timeout` | `5min` | `15min` | |
| `wal_compression` | `off` | `lz4` | |
| `random_page_cost` | `4.0` | `1.1` | `ALTER DATABASE` |
| The container's `/dev/shm` | `64m` | `1g` | `AGENT_POSTGRES_SHM_SIZE` |

Durability is unchanged. The first deploy of this release recreates
`postgres` once, in the `prepare-database` phase while the previous API is
still serving, so Postgres is unavailable for the few seconds of the restart;
the running services reconnect by themselves. Compose now gives Postgres a
minute to stop instead of ten seconds, so that it can finish its shutdown
checkpoint. After a crash, Postgres replays the WAL written since the last
checkpoint before it accepts connections, and with checkpoints a third as
often that can take longer.

Before deploying:

- Make sure the disk that holds the `agent-postgres` volume has room for 3 GB
  more WAL: under sustained writes the WAL directory can now grow to 4GB
  instead of 1GB. On a small disk, set `AGENT_POSTGRES_MAX_WAL_SIZE` lower.
- Check whether these settings were tuned on this server. Command-line
  settings override `postgresql.conf` and `ALTER SYSTEM`, so this release
  replaces any value set there:

  ```bash
  docker exec -i cloudagent-postgres-1 sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At' <<'SQL'
  SELECT name, setting, unit, sourcefile FROM pg_settings
  WHERE name IN ('shared_buffers', 'work_mem', 'max_wal_size',
                 'checkpoint_timeout', 'wal_compression', 'random_page_cost')
    AND source = 'configuration file';
  SQL
  ```

  `shared_buffers` at 128MB and `max_wal_size` at 1GB in `postgresql.conf` are
  what initdb wrote. Any other row is a value someone chose. Set
  `shared_buffers` and `max_wal_size` again with their variables, and
  `work_mem` and `random_page_cost` with `ALTER DATABASE`;
  `checkpoint_timeout` and `wal_compression` take the values above.

## Control-plane logs rotate, and the edge reuses its connections

Every service in the control plane's Compose file now logs to Docker's
json-file driver with rotation, at most five files of 100 MB each
([the edge and request logs](operations.md#the-edge-and-request-logs)). Unless
the Docker daemon limited them, these logs grew for as long as their containers
lived. The first deploy of this release recreates every service once.
`postgres` is unavailable for the few seconds of its restart, and `edge`, where
its profile is enabled, starts with its new configuration: connections kept
open to the control plane and the web app, gzipped JSON, and buffered answers
except the event streams and the workspace archive.

A service's `logging` takes precedence over the Docker daemon's defaults in
`/etc/docker/daemon.json`. If the daemon sends container logs elsewhere
(`log-driver`) or rotates them at other sizes (`log-opts`), set that driver or
those sizes for each service in your Compose override
(`AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE`) before you deploy. Otherwise these
services log to json-file at the sizes above. A different driver replaces the
rotation options.

## The profiling switch is no longer read

`AGENT_OPERATION_PROFILING_ENABLED` is gone. It was the static switch from
before **Admin → Measurements**: with no `AGENT_OPERATION_PROFILING_MODE`,
`true` put a process in environment mode. A process with no mode is now always
under Admin control, and a static experiment needs
`AGENT_OPERATION_PROFILING_MODE=environment` beside its
`AGENT_OPERATION_PROFILING_RUN`, on the control plane, the runner and the
sandbox manager alike. A deployment that still sets only the switch stops
collecting its static run, and an administrator can start one from the page
instead.

## The former Sandbox Manager names are no longer read

Hosts, the control plane, the local stack and automatic setup read only the
`AGENT_SANDBOX_MANAGER_*` names, and the `sandbox-manager` service no longer
answers as `workspace-broker`. Before upgrading, rename any former name left in
a deploy root's `.env`, in `deploy/local/.env.local`, or in the environment of
a stored compute deployment profile:

| Former name | Name |
| --- | --- |
| `AGENT_WORKSPACE_BROKER_TOKEN` | `AGENT_SANDBOX_MANAGER_TOKEN` |
| `AGENT_WORKSPACE_BROKER_URL` | `AGENT_SANDBOX_MANAGER_URL` |
| `AGENT_WORKSPACE_BROKER_ADVERTISE_URL` | `AGENT_SANDBOX_MANAGER_ADVERTISE_URL` |
| `AGENT_BROKER_URL_ALLOWED_HOSTS` | `AGENT_SANDBOX_MANAGER_URL_ALLOWED_HOSTS` |
| `AGENT_BROKER_REVERSE_BIND` | `AGENT_SANDBOX_MANAGER_REVERSE_BIND` |
| `AGENT_BROKER_REVERSE_PORT` | `AGENT_SANDBOX_MANAGER_REVERSE_PORT` |
| `AGENT_BROKER_REVERSE_TARGET_HOST` | `AGENT_SANDBOX_MANAGER_REVERSE_TARGET_HOST` |
| `AGENT_BROKER_REVERSE_TARGET_PORT` | `AGENT_SANDBOX_MANAGER_REVERSE_TARGET_PORT` |
| `AGENT_BROKER_STOP_GRACE` | `AGENT_SANDBOX_MANAGER_STOP_GRACE` |

A host that still uses one stops at the preflight of `sandbox_host.sh`, which
names the variable it misses, and automatic setup refuses such a profile as
missing its sandbox manager settings. A Sandbox manager host allowlist that
names `workspace-broker` no longer admits `sandbox-manager`.

## The old web addresses are gone

`/integrations`, `/admin/accounts` and `/admin/teams` only redirected to pages
that had moved, and the web app no longer serves them. An MCP authorization
now returns straight to `/settings/plugins`, and `GET /v1/agent/config`
reports `/settings/integrations` as its `github_install_url`. A bookmark of an
old address, or a link to one in mail sent before the pages moved, now gets
the web app's 404 page: use **Settings** and **Admin → Users** instead. If a
GitHub App's optional Setup URL points at `/integrations`, point it at
`/settings/integrations`; its Callback URL, `/connected?provider=github`, does
not change.

## The bundled database is the one `AGENT_POSTGRES_DB` names

The bundled `postgres` service's healthcheck, pgAdmin's bundled server and the
documented backup, drain and undrain commands open the database
`AGENT_POSTGRES_DB` names (`cloudagent` by default). A deployment that went
through the [cutover](#independent-accounts-cutover) on the bundled service by
pointing `AGENT_DATABASE_URL` at a new database there, and left
`AGENT_POSTGRES_DB` unset, still has all of them on the archived database:
pgAdmin and `psql` show its old state, and the documented backup dumps it. The
`keys` service warns at every start while the two differ. To fix it:

1. Set `AGENT_POSTGRES_DB` in `.env` to the database `AGENT_DATABASE_URL` uses,
   and deploy. Postgres restarts with its healthcheck on that database. Both
   databases stay, since `POSTGRES_DB` creates nothing in a data directory
   that already holds one.
2. In pgAdmin, edit the server it imported at its first setup and set its
   maintenance database to the same name.
3. Take a new backup. Every dump taken before step 1 is of the archive.
4. Optionally, rename the archive so nothing opens it by default, for example
   `ALTER DATABASE cloudagent RENAME TO cloudagent_archive`, run from another
   database with no session on the archive. Record the new name with its dump
   and keys.

## Independent accounts cutover

Cloud Agent keeps its own accounts. HybridInference Gateway sign-in, admission
and inference are gone
([decision](../agents/specs/2026-10-30-independent-accounts-only.md)), and two
things from that era are refused:

- **A Gateway variable.** The control plane stops at startup, and
  `deploy/control-plane/deploy.sh` before it pulls anything, when the
  environment sets one of the
  [retired Gateway variables](../../ENVIRONMENT.md#retired-gateway-variables).
  Remove it. `AGENT_SESSION_REDIRECT_URI` was also this API's public address:
  set `AGENT_PUBLIC_API_URL` to it without `/v1/session/callback`.
- **A Gateway-era database**, whose owners are Gateway user IDs that no account
  holds. It is not upgraded, converted or mapped. Keep it untouched as an
  archive, with its dump, configuration and root keys, and point
  `AGENT_DATABASE_URL` at a new, empty database, where people register, apply
  and add their model connections again. `deploy.sh` checks the database
  read-only before it migrates and stops on such a database; to check one
  yourself:

  ```bash
  AGENT_DATABASE_URL='<database>' python -m cloud_agent.deployment.identity_namespace --check
  ```

  It exits non-zero on a Gateway-era database and changes nothing.

## When a change needs a note here

Describe it here in the same pull request:

- a migration: which existing rows it changes, how long it can lock, whether
  the control plane being replaced can serve on it until its replacement, and
  whether its downgrade refuses;
- a `.env` line an upgraded deployment can then delete;
- a new pinned Postgres or nginx image, which the next deploy restarts that
  service on.

A note stays until every deployment has upgraded past it.

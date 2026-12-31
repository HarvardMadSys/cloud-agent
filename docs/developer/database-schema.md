# Database schema

The control plane keeps its state in one PostgreSQL database of its own:
accounts, conversations and their turns, sandbox groups, hosts, the
credentials owners connect, settings and the admin trail. Only the control
plane connects to it. Hosts reach the control plane over HTTP and hold no
database connection, and nothing here reads the HybridInference Gateway's
database ([AGENTS.md §5](../../AGENTS.md#5-permanent-rules)).

This page maps the schema at the head of the migration chain: what each table
holds, how the tables connect, and what the database enforces by itself. The
revisions are the source of truth. For a table's exact columns, read the file
named in its row, or a database migrated to head
([Read the live schema](#read-the-live-schema)).

## Alembic owns the schema

The schema is the chain of Alembic revisions in
`apps/backend/migrations/versions/`, which starts at `0141_schema_baseline.py`
([why it starts there](../../AGENTS.md#2-repo-map)). The baseline creates the
whole schema in one step, from statements kept under `versions/baseline/`, one
part per domain. Neither the baseline nor its parts are ever edited: a change
to the schema is a new revision. A deployment runs `alembic upgrade head`
before it replaces the API. Service startup never creates or alters a table,
the storage layer executes no DDL, and there is no SQLAlchemy model metadata
to generate a migration from: store code under
`apps/backend/cloud_agent/storage/` writes its SQL by hand.

The baseline's docstring records the design the tables share, and each later
revision's docstring records what it changed and why. The last column of
every table below names the file under `versions/` that creates the table: a
part of the baseline, or the revision that added it. Search the later
revisions for a table's name to see what changed since. The revisions the
baseline replaced, whose docstrings explained each table as it was added, stay
in git history: `git log -- apps/backend/migrations/versions`.

## Read the live schema

Migrate a scratch database and ask PostgreSQL. `scripts/test-db-local.sh`
gives each checkout its own databases on this machine's shared test PostgreSQL
([Database tests](development.md#database-tests)):

```bash
eval "$(scripts/test-db-local.sh env)"
AGENT_DATABASE_URL="postgresql://postgres:postgres@127.0.0.1:$TEST_DB_PORT/$TEST_DB_NAME" \
  uv run alembic upgrade head
docker exec cloud-agent-test-postgres psql -U postgres -d "$TEST_DB_NAME" -c '\d+ agent_jobs'
docker exec cloud-agent-test-postgres pg_dump -U postgres -d "$TEST_DB_NAME" --schema-only > schema.sql
scripts/test-db-local.sh reset
```

`reset` drops this checkout's databases again. Never run
`make test-db-local-down`: it removes every checkout's databases.

In a running deployment, the admin dashboard's database browser shows a
reviewed set of tables and columns
(`apps/backend/cloud_agent/schemas/admin_database.py`). It is an allowlist: a
new table or column appears there only once someone adds it, and credentials,
user content, configuration and opaque JSON never do.

## Conventions

**Names and keys.** Every table name starts with `agent_`. Conversations,
jobs and sandbox groups are keyed by text identifiers the control plane mints.
Logs and rows written in volume, such as events, messages, attempts and the
admin audit log, use a `BIGSERIAL`, and a table that joins two things is keyed
by the pair. A table that holds one row for the whole deployment, such as
`agent_settings` or `agent_runner_policy`, has `id BOOLEAN PRIMARY KEY` and
`CHECK (id)`, so it cannot hold a second.

**Owners.** `user_id` holds an account's id (`agent_local_accounts.id`, a
ULID that never changes), and no table declares a foreign key to it: an
account row is never deleted, only scrubbed to a tombstone when the account is
erased. The column's name is what matters: erasing an account deletes the
owner's rows in every table with a `user_id` column, together with the rows
that reference them, which it finds by walking the foreign keys in the catalog
(`apps/backend/cloud_agent/storage/_sql/local_erasure.py`). The few tables whose
`thread_id` has no foreign key are listed there and deleted by it.
A table that stores an owner's data therefore names the column `user_id`, and
the account tables themselves avoid that name.

**Ownership and chains are composite keys.** Where two identifiers on one row
must belong to the same conversation, or to the same owner, they form one
composite foreign key against a unique pair on the parent:

- `agent_threads` and `agent_sandboxes` expose `(id, user_id)`. Jobs,
  memberships, forks, read receipts and usage rows reference it, so no row can
  join one owner's conversation to another owner's job or sandbox group.
- `agent_jobs` exposes `(thread_id, id)`. A message, a membership, a parent
  turn, and a fork's source and anchor reference it, so the job each names is
  a turn of that conversation.
- `agent_attempts` exposes `(job_id, id)` and `(thread_id, id)`. Events,
  resource rows, web search admissions and the job's own `current_attempt_id`
  reference them, so the attempt each names is one of that job's.

The baseline's docstring explains the design, and
`tests/integration/storage/test_schema_invariants.py` checks what the database
refuses. Not every table follows it. A conversation's links to its owner's
environment binding, SSH servers, MCP connections and model connections, an
attempt's incident mark, and the `user_id` of a pending message, an upload or
a pull request are single-column keys or plain columns, and only store code
keeps the two sides with one owner.

One foreign key is deferred to commit: a team and its owner's membership
reference each other, so `agent_teams` checks that its owner is an active
member only when the transaction ends.

**Vocabularies are CHECKs.** A column that holds a state or a kind lists its
values in a CHECK constraint. Adding a value is a migration, and a writer that
invents one fails at once. Generations, ordinals and counters are checked
positive or non-negative, and a CHECK ties columns together where one implies
another: an attempt has a `finished_at` exactly when its status is no longer
`running`.

**Hosts are labels.** A sandbox group and its checkpoints name their host as
text, not as a foreign key to `agent_runner_hosts`, so a host can be forgotten
while rows still name it. Forgetting waits only for the groups that still need
the machine: a deleted group stays as an audit row, and a `cold` group lives
in its checkpoint until a host restores it. An attempt's `host_id` is a
foreign key with `ON DELETE SET NULL`, so the attempts a forgotten host ran
are kept.

**Time.** Every timestamp is `TIMESTAMPTZ`. Only the per-day usage rollups use
`DATE`.

**Secrets at rest.** No usable credential is stored in the clear:

- A token the control plane only has to recognize is stored as a hash:
  account sessions, emailed links, the codes sent by mail and by SMS, team
  invitation links, named admin tokens, host enrollment tokens and
  credentials, server registration tokens and OAuth `state` values. Passwords
  are stored as password hashes.
- A credential the control plane must use again is stored in a `*_ciphertext`
  column. It is Fernet ciphertext under a key derived from a secret and a
  domain that names the kind of credential (`apps/backend/cloud_agent/crypto/`),
  so a value stored as one kind cannot be decrypted as another.
- Owners' credentials (GitHub and GitLab tokens, MCP tokens, model connection
  keys, SSH server keys, environment values and kept subscription sign-ins)
  are encrypted under the
  `source_control_encryption_key` setting, and managed-server credentials
  under `compute_encryption_key`. Both settings are generated on first start,
  or imported once from `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` and
  `AGENT_COMPUTE_SECRET_KEY`, and are stored in `agent_settings`. Every secret
  setting there, these two included, provided models' keys and the sandbox
  archive's access key are encrypted under the settings root key,
  `AGENT_SETTINGS_ENCRYPTION_KEY`, which the database never holds
  ([operations](operations.md#recovery-access-and-the-settings-root-key)).

**Revisions.** `agent_threads` and `agent_jobs` carry a `revision` that a
trigger increments on every update that changes the row, so a reader can tell
a newer copy of a row from an older one. A change of
`agent_threads.last_activity_at` alone does not count: the conversation's
turns move it, and their own revisions announce that.

## What the database does itself

Triggers keep a few things true whichever code path writes the rows. Four of
them announce changes on three `pg_notify` channels. A notification carries
identifiers only, and the listener reads the rows: the channel names are in
`apps/backend/cloud_agent/ports/change_wakes.py`, and
`apps/backend/cloud_agent/workers/notifications.py` listens.

| Trigger function | Fires on | What it does |
|---|---|---|
| `agent_notify_work_available` | `agent_jobs`: a job inserted as `queued`, or a state change to anything but `running` | Wakes a waiting host on `agent_work_available`. The payload names the one host that can take the turn (its group's host, or the host new chats are pinned to), or `:` and the turn's id when any host can. |
| `agent_notify_job_state_changed` | `agent_jobs`: a state change | Notifies `agent_job_events` with the job's id. |
| `agent_notify_owner_change` | `agent_threads`, `agent_jobs` | Records the change in `agent_notification_changes` and wakes the owner's open tabs on `agent_owner_changes`. |
| `agent_notify_queue_changed` | `agent_pending_messages` | Wakes the owner's open tabs on `agent_owner_changes`. |
| `agent_bump_revision` | `agent_threads`, `agent_jobs`: an update that changes the row, other than in `agent_threads.last_activity_at` alone | Increments `revision`. |
| `agent_track_conversation_activity`, `agent_track_turn_activity` | `agent_threads`: an insert, or a change of `updated_at` or `last_activity_at`; `agent_jobs`: an insert, a delete, or a change of `updated_at` or `thread_id` | Keep `agent_threads.last_activity_at`, which the conversation list pages by, equal to the later of the conversation's `updated_at` and its newest turn's, and `NULL` while it has no turn. A turn's write locks its conversation, so a writer of turns takes the conversation first. |
| `agent_project_recent_request`, `agent_project_recent_thread` | `agent_thread_messages`; a change of `agent_threads.deleted_at` | Keep `agent_recent_requests` equal to the owner's own requests in conversations that are not deleted. |
| `agent_record_sandbox_lifecycle_event` | `agent_sandboxes`: an insert, or a change of state, container, archiving or deletion state | Appends the change to `agent_sandbox_events`. |
| `agent_reject_sandbox_event_mutation` | `agent_sandbox_events`: update, delete, truncate | Refuses: the log is append-only. Since `0169_erase_sandbox_events.py` it lets a delete through while the transaction erases the account that owns the sandbox, and since `0195_forget_unused_sandbox.py` one of the entries triggers wrote while it removes a sandbox no turn got. |
| `agent_track_admin_host_change`, `agent_track_admin_sandbox_change`, `agent_track_admin_membership_change`, `agent_track_admin_origin_change` | hosts, sandbox groups, memberships, a conversation's title or repository | Mark what changed in `agent_admin_sandbox_changes`, so the admin sandbox inventory reads only what changed. |
| `agent_start_incident_cursor` | `agent_thread_sandbox_memberships`: an insert, or a move to another group | Starts the conversation's incident cursor at its group's newest incident, so the chat hears only of later ones. |
| `agent_rotate_host_drain_fence_epoch`, `agent_guard_active_host_drain_fence_delete` | `agent_runner_hosts`: update; delete | Give the host a new drain-fence epoch when its status, credential, fence or compute node changes; refuse to delete a host whose drain fence is active. |
| `agent_environment_immutable` | `agent_environment_versions`, `agent_environment_version_variables`: update | Refuses: a saved version never changes. |
| `agent_signup_domains_to_setting` | `agent_local_signup_domains` | Locks the row of `agent_settings` before the change, and after it writes the domains of the table into the setting `accounts.signup_domains`, with a new `revision`. |
| `agent_signup_domains_from_setting` | `agent_settings`: a change of `accounts.signup_domains` | Makes the rows of `agent_local_signup_domains` those of the setting. |
| `agent_count_measurement` | `agent_operation_measurements` | Keeps each profiling run's measurement count in `agent_operation_measurement_counts`, in 64 shards. |

## Tables by area

Each table appears once, in the area that writes it. The last column names
the file under `apps/backend/migrations/versions/` that creates it.

### Accounts and sign-in

Accounts are this service's own
([Accounts and the waiting list](local-accounts.md)). Sign-up creates, in one
transaction, the account, its sign-in identities, an optional password and its
waiting-list application. The view `agent_local_account_access` combines an
account's status, its verified identities and its admission into
`may_sign_in` and `has_use`, and the access checks in SQL read it. Revoking,
suspending or closing an account (status `deleted`) opens a termination record, which a pass
every 30 seconds works through until the account's running work has stopped.
Session tokens, emailed links, phone codes and rate-limit keys are stored as
HMAC-SHA256 digests under keys derived from `AGENT_LOCAL_SESSION_SECRET`, and
passwords as Argon2id hashes.

| Table | What a row is | Created in |
|---|---|---|
| `agent_local_accounts` | One account: its status, administrator flag, locale, how many wrong verification codes it has entered in its life (`0155_email_code_failures`), its own cap on running turns (`max_running_turns`, `0165_account_running_turns`: `NULL` follows the deployment's setting, `0` is no limit), and the `version` its edits bump. Deletion marks it `deleted`, and erasure scrubs it to a tombstone. | `baseline/accounts.py` |
| `agent_local_login_identities` | One way to sign in to an account: an email, a login name, a phone number or a link to the deployment's sign-in provider. An identifier belongs to one account, and an account has at most one of each kind. `owner_proven` is false for a provider link a model setup made, until the owner signs in with it (added in `0203_linked_model_accounts.py`). A provider link also keeps the email the provider last named (`provider_email`, `0216_provider_email.py`). | `baseline/accounts.py` |
| `agent_local_password_credentials` | An account's password hash, if it has a password. | `baseline/accounts.py` |
| `agent_local_admissions` | An account's waiting-list application and the latest decision on it. An account without one has no access. | `baseline/accounts.py` |
| `agent_local_auth_tokens` | One emailed single-use link: verify an email, reset a password or bind a new email. A verification link also keeps the keyed hash of the six-digit code its mail shows, which is spent with it, and how many times the code was checked. | `baseline/accounts.py` |
| `agent_local_phone_codes` | The one open SMS code for a phone number, a purpose and an account. | `baseline/accounts.py` |
| `agent_local_sessions` | One signed-in session of one account. A session is never extended; signing out, changing the password, suspension and deletion revoke it. | `baseline/accounts.py` |
| `agent_local_browser_sessions` | One browser cookie: the browser that holds up to five signed-in accounts, and which of them is active. | `baseline/accounts.py` |
| `agent_local_browser_accounts` | One account signed in on one browser, through one session. | `baseline/accounts.py` |
| `agent_local_login_events` | One sign-in attempt, successful or not, for the administrator's sign-in history; of those a rate limit refused, the first per address in 15 minutes. It keeps the identifier, address and user agent until an administrator purges it. | `baseline/accounts.py` |
| `agent_local_auth_rate_limits` | One fixed-window abuse counter for a bucket and a hashed key. Ended windows are deleted as new ones open. | `baseline/accounts.py` |
| `agent_local_access_terminations` | One revocation, suspension or deletion whose running work must be stopped, at the account version it produced. Kept after it completes. `reported_at` (`0190_termination_reported.py`) is when the operator was last told that it stays open. | `baseline/accounts.py` |
| `agent_local_setup` | First-run setup: the pending one-time setup code, or the time setup closed. | `baseline/accounts.py` |
| `agent_local_signup_domains` | One email domain whose people need no approval, exact or with its subdomains, as the release before `0213_sign_up_domains_setting.py` stores it. The setting `accounts.signup_domains` holds the list now, and triggers keep the two the same until a later release drops the table. | `baseline/accounts.py` |
| `agent_local_broadcasts` | One administrator mail to accounts: its audience, its body and its send state. | `baseline/accounts.py` |
| `agent_local_broadcast_recipients` | One account a broadcast goes to, with the address it had when the broadcast was created and the delivery outcome. | `baseline/accounts.py` |
| `agent_user_profiles` | An owner's display name, profile picture and chosen companion. | `baseline/accounts.py` |
| `agent_oauth_states` | One pending single-use OAuth state: connecting GitHub or GitLab, signing in at a model provider, creating the GitHub App, or signing in with the deployment's sign-in provider. `user_id` binds it to whoever started the flow, which is not always an owner. | `baseline/connections.py` |

### Teams

A team shares environments among its members
([AGENTS.md §7](../../AGENTS.md#team-environments)). People join only by
claiming a single-use invitation link, which creates a join request that the
team's owner or an admin decides. A member who leaves keeps a row, in state
`left` or `removed`, and every departure or return bumps the member's access
generation, which fences team-environment bindings. Deleting a team is soft and
leaves its memberships as they were, so readers check the team's state too.

| Table | What a row is | Created in |
|---|---|---|
| `agent_teams` | One team: its name, owner and state. The owner must be an active member, which is checked at commit. Deleting a team marks it `deleted`. | `baseline/accounts.py` |
| `agent_team_members` | One person's membership of a team: role, state and access generation. Kept after they leave. | `baseline/accounts.py` |
| `agent_team_invitations` | One single-use invitation link, valid for 24 hours and stored as the hash of its token. | `baseline/accounts.py` |
| `agent_team_join_requests` | The request an account makes by claiming an invitation, and the decision on it. | `baseline/accounts.py` |
| `agent_team_audit_events` | One change to a team, its members, links, requests or environments, shown to the team's owner and to administrators. | `baseline/accounts.py` |

### Conversations and turns

A conversation is an `agent_threads` row, and its turns are `agent_jobs` rows
numbered from 1, each follow-up naming the turn before it. A conversation runs
one turn at a time, in order. A host's claim on a turn inserts an
`agent_attempts` row: a lease that its worker renews while the turn runs.
Every write the worker makes for the turn is fenced: it lands only while the
attempt is still `running` under the same `lease_generation` and its lease has
not expired by the database's clock
([Runner lease failures](runner-lease-troubleshooting.md)). A pass every 30
seconds supersedes an attempt whose lease lapsed and requeues, cancels or
fails its turn. Deleting a conversation is soft: its queued turns are
cancelled, a running one is asked to stop, its uploads and pending messages
are deleted, and its turns, attempts, events and transcript stay.

| Table | What a row is | Created in |
|---|---|---|
| `agent_projects` | One named multi-repository project of one owner: its name, normalized name, optimistic `revision`, and soft-delete stamp (`deleted_at`). Active project names are unique per owner, case-insensitively. | `0185_multi_repo_projects.py` |
| `agent_project_repositories` | One repository bound to a named project: its `owner/name`, its safe subdirectory `mount_path` under `/workspace`, and its display `ordinal` (0–9). Deleted with its project. | `0185_multi_repo_projects.py` |
| `agent_threads` | One conversation of one owner: its repository (`repo`) or named project (`project_id`, added in `0185_multi_repo_projects.py`, mutually exclusive with `repo`; both null for a temporary workspace), title, execution profile and environment binding, its archive, pin and delete stamps, the state of its goal and of its queue of pending messages, and the time of its latest activity, which two partial indexes keep in the conversation list's order. A side chat names the conversation it was opened beside (`side_chat_of`, added in `0160_side_chat_threads.py`); the owner's lists leave it out, and that conversation's archive and delete take it along. | `baseline/conversations.py` |
| `agent_thread_repositories` | One repository frozen on a named-project conversation when it was created (and copied by Fork): its `repo`, `mount_path`, `ordinal` and the `base_sha` checked out on its first turn, so later edits to the project affect new conversations only. | `0185_multi_repo_projects.py` |
| `agent_jobs` | One turn: its prompt, runtime, model and `turn_no`, its state (`queued`, `running`, then `succeeded`, `failed` or `cancelled`) and its current attempt. `settled_outcome` (added in `0200_settled_outcome.py`) is how its host said that it ends, for a turn whose lease expires before the host's `finish`. A goal's rounds are turns too, and a Fork copies its source's turns as finished ones. | `baseline/conversations.py` |
| `agent_attempts` | One run of a turn on one host: the worker holding its lease, `lease_generation` and `lease_expires_at`, the context it ran with, the control plane's release when the attempt was claimed (`deployment_sha`), and how it ended: `finished`, `superseded` once its lease lapsed, or `aborted` before the agent started, with the reason in `release_reason`. An attempt aborted before `0193_release_reason.py`, or by an older control plane after it, has it only in its `attempt_aborted` event. `log_version` says which version of the event reader made its log in `agent_records`; the worker makes an older one again. `uploads` (added in `0210_host_records.py`) counts what a host uploaded of the log it writes itself. It is empty where the log is made from events, and the worker makes only those logs again. | `baseline/conversations.py` |
| `agent_job_events` | One event an attempt reported (thinking, a message, a tool call or its result, a diff, usage, an error), a request to its model provider (`model_request`), a stage of its startup (`stage`), or a control event the store added, numbered per attempt. `occurred_at` is when it happened, by the clock of whoever recorded it, and `created_at` when its row was stored. Append-only. | `baseline/conversations.py` |
| `agent_thread_messages` | One message of the transcript: a turn's prompt, an assistant answer copied from the turn's log, or a message sent into a running turn (`mid_turn`). `source_attempt_id` and `source_span` (added in `0210_host_records.py`) name the span an answer was copied from, and `source_event_id` the event where a host uploaded events. Append-only. | `baseline/conversations.py` |
| `agent_pending_messages` | One message the owner wrote that waits behind the running turn: `queued`, `held` while it is edited or cannot be sent, or `sending`. It is deleted when it becomes the next turn or is sent into the running one. | `baseline/conversations.py` |
| `agent_spent_message_keys` | The `Idempotency-Key` of a message that a running turn took (`job_id`) or that its owner deleted, so that a repeated send does not make the message again. A message that becomes the next turn hands its key to `agent_jobs`. | `0177_spent_message_keys.py` |
| `agent_job_attachments` | One uploaded file of up to 5 MiB: staged, pinned to a pending message, or claimed by a turn. Staged uploads are deleted after `attachments.staged_retention_hours`, 24 by default. | `baseline/conversations.py` |
| `agent_conversation_read_receipts` | The newest finished turn an owner has read in a conversation, so every browser shows the same unread state. It only moves forward. | `baseline/conversations.py` |
| `agent_thread_pull_requests` | One pull request a conversation's agent opened through the GitHub relay. The newest is the one the conversation's workspace links to. | `baseline/conversations.py` |
| `agent_goal_wakeups` | One pending decision about an active goal's next step, after the owner wrote or a turn finished. A pass every 30 seconds takes it under a lease and marks it `processed`; processed rows are kept. | `baseline/conversations.py` |
| `agent_session_forks` | One Fork: copying a source conversation, as of one of its turns, into a new conversation with its own native session, which joins the same sandbox group or gets one of its own with a copy of the files. It goes from `preparing` through `materialized` to `ready`, or to `failed`. | `baseline/sandboxes.py` |
| `agent_recent_requests` | One message the owner wrote, in a conversation that is not deleted. Triggers keep it, so the home page's work insights find an owner's newest requests by index. | `baseline/conversations.py` |
| `agent_notification_changes` | A marker that one of an owner's turns or conversations changed, stamped with the id of the last transaction that changed it. An open tab asks for the markers after its cursor instead of reloading every row. Markers older than 24 hours are pruned. | `baseline/operations.py` |
| `agent_notification_change_floors` | For one owner, the transaction id the markers were last pruned through. A tab whose cursor is older reloads. | `baseline/operations.py` |

### What attempts record

Rows that belong to one attempt record what it measured, what its agent was
told and what it was admitted to do, and go with the attempt. A sandbox
incident is an `incident.*` row of `agent_sandbox_events` that a host reported,
and the prompt of a conversation's next turn tells its agent of those it has
not been told yet. An `incident.files_restored` row is no incident: the control
plane writes it when the owner puts the files back, so that every agent of the
group is told the same way.

What an agent does has its times from one clock per turn, so they can be compared
to each other: an event of the agent has `occurred_at`, and a tool call or a process
has `started_at` with `duration_ms`. Events the platform writes itself have the
writer's own time. An empty time is one that is not known, as for every turn that
ran before `0192_trajectory_times.py`. Times from two machines agree only as well
as those machines' clocks.

An attempt's trajectory is a log of records and the spans they add up to. The log
is the source: a span is written in the transaction that stores its records, by
the rules in `cloud_agent_shared/trajectory/spans.py`, and can be made again from
them. The host writes the records and uploads them, and the control plane adds its
own, numbered below 0. Neither then writes a row to `agent_job_events` or to the
three resource tables below.

A host of an earlier release uploads events and resource reports. The control
plane stores them in those tables, and makes the records of them in the same
transaction. An attempt whose log would lack something has none while it runs.
Once it is over, a worker makes the log that it lacks from those tables.

| Table | What a row is | Created in |
|---|---|---|
| `agent_records` | One record of an attempt's log: that a span opened, grew, was noted on or ended (`record`), the span's number (`no`), when (`at`) and the rest of what the record says (`value`). `seq` counts an attempt's records from 1 without gaps. Append-only. | `0194_trajectory.py` |
| `agent_spans` | What the records of one span add up to: one answer, text, tool call, request or process of an attempt, with its kind, name, times, state and facts. `opened` and `ended` name its records in the log, which has its text. How long its input and output are stands beside them, in characters and in estimated tokens. | `0194_trajectory.py` |
| `agent_attempt_totals` | What the spans of an attempt that is over add up to: its tool calls, times and reported tokens, how many model requests its agents made and how large they were, and the estimated tokens of its texts by category. An attempt without a row is added up as it is read, with the same result. | `0202_attempt_totals.py` |
| `agent_attempt_resources` | What an attempt's container used, sampled: CPU, memory, disk and network totals with their coverage, and the cumulative summary of its turn. | `baseline/conversations.py` |
| `agent_tool_call_resources` | One tool call of an attempt: when it began, how long it took and the resources attributed to it, alone or shared with the calls that overlapped it. Replaced on every report. | `baseline/conversations.py` |
| `agent_process_observations` | One process seen in an attempt's container during its turn: its ids, command, timing, exit code and resources, and the tool calls it served. It holds no arguments or environment. Replaced on every report. | `baseline/conversations.py` |
| `agent_attempt_context_profiles` | An attempt's context use as earlier releases added it up. No longer read or written. | `baseline/conversations.py` |
| `agent_attempt_thread_stats` | An attempt's token counts and times as earlier releases added them up. No longer read or written. | `baseline/conversations.py` |
| `agent_attempt_incident_marks` | The newest sandbox incident an attempt's prompt tells its agent about. The conversation's cursor moves to it once the prompt went out. | `baseline/conversations.py` |
| `agent_thread_incident_cursors` | The newest sandbox incident a conversation's agent has been told about. It starts at the group's newest incident when the conversation joins, so a Fork is not told its parent's past. | `baseline/conversations.py` |
| `agent_web_search_admissions` | One call of the built-in web search tool that a live attempt was admitted to make. It holds no query; it counts against the deployment's fixed limits on searches at once and per minute, and is deleted a minute later. | `baseline/connections.py` |

### Sandbox groups

A sandbox group is one retained container and its workspace on one host,
shared by the conversations that are its members: the chat that created it
and its Forks
([Native conversation recall](context-recall.md#sandbox-groups-and-fork)).
Each member has its own native session and its own resident agent process,
held by a residency lease that the host's heartbeats renew. With sandbox
archives on, a clean stop records a checkpoint. A stopped group whose
checkpoint covers every member goes `cold` when its host is released or falls
silent, and any host that can restore may bring it back. Deleting a group
changes its `deletion_state`: the deletion worker archives and removes the
container, and the row stays.

| Table | What a row is | Created in |
|---|---|---|
| `agent_sandboxes` | One sandbox group: its host, container, limits and `state`, the checkpoint it restores from while `cold`, and its deletion's progress and receipt. Created with the chat that originates it; a deleted group stays as an audit row. | `baseline/sandboxes.py` |
| `agent_thread_sandbox_memberships` | One conversation's place in a group: its native session, its resident process and slot, the generations that fence stale writers, and its residency lease. A conversation is in at most one group, and leaves it only if no turn ever got its sandbox. | `baseline/sandboxes.py` |
| `agent_sandbox_checkpoints` | One checkpoint a host archived: the object holding a group's changes, its digest, size and layers, and the members it covers. | `baseline/sandboxes.py` |
| `agent_sandbox_events` | One entry of a group's history: a lifecycle change a trigger recorded, an admin action, or an incident a host reported. Append-only: a trigger refuses updates, and deletes other than those of erasing the owner or of removing a sandbox no turn got. | `baseline/sandboxes.py` |
| `agent_file_restores` | One request to put a group's files back: the saved state they went to, the one that reverses it, and what changed. Written before the host is asked, so a row without `finished_at` is a restore that goes on or whose answer never came. The next run or restore that reaches the host closes it: with the error `not_done` when the host did not do it, which hides it from the chat, or `unknown` when the host cannot tell. | `0188_file_restores.py` |
| `agent_sandbox_deletion_attempts` | One claim of a group's deletion by the deletion worker: the step it reached and how it ended, for the admin page. It holds no secret. | `baseline/sandboxes.py` |
| `agent_sandbox_usage_days` | A group's measured running time, CPU and memory on one UTC day. | `baseline/sandboxes.py` |
| `agent_superseded_container_removals` | One authorization to remove a container that a moved group left behind on a host being released, and when it was removed. | `baseline/sandboxes.py` |

### Hosts

A host is a machine that runs the sandbox manager. It enrolls with a
single-use token, and the control plane keeps only the hash of the credential
it issues. A host heartbeats every 30 seconds and claims work only while it
is `online`; one silent for 90 seconds is marked `offline`. Draining stops new
claims while running work finishes. A rollout drains a host through a fence it
holds with a token and an epoch: any other change to the host rotates the
epoch, so the rollout's stale request fails, and the database refuses to
delete a host whose fence is active
([Drain through both activations](deployment-reliability.md#drain-through-both-activations)).

| Table | What a row is | Created in |
|---|---|---|
| `agent_runner_hosts` | One host, by its enrollment name: its `status` (`enrolling`, `online`, `draining`, `offline` or `disabled`), the hash of its credential, its slots, capacity and reported settings, the settings saved for it with the revision that counts their changes, when each of its loops last succeeded (`host_loops`, `0197_host_loops.py`), its drain fence, the server node it runs on, and the lifecycle archive namespace named by the first lifecycle request granted to it since enrolling, the only one its credential may then use (the SHA-256 digest of its Compose project name, which is not secret; only hosts of earlier releases make such requests). | `baseline/hosts.py` |
| `agent_runner_policy` | The fleet's policy: the host new chats are pinned to, if any, runtime versions, and host, archive and server defaults, among them the SSH key every machine signs in with. One revision counts the changes of the host defaults and the host for new chats, another those of the server defaults, and the archive settings have their own. The archive's access key is encrypted under the settings root key. | `baseline/hosts.py` |
| `agent_host_enroll_tokens` | One single-use enrollment token for one host name, stored as its hash and valid for 15 minutes. | `baseline/hosts.py` |
| `agent_host_admission_holds` | One restriction on what a host may admit (no new groups, or no claims at all), held for one purpose (bootstrap, lease deadline, retirement, rotation, autoscaling or move-out) until that purpose lifts it. A hold never changes the host's status. | `baseline/hosts.py` |
| `agent_sign_in_slots` | One slot that a sign-in made before a task holds on its host, until the sandbox is removed or `expires_at` passes. It names no account. | `0182_sign_in_slots.py` |
| `agent_host_capacity_history` | One host's CPU and memory for one minute, for the admin capacity chart. Kept 24 hours. | `baseline/hosts.py` |

### Managed servers

The control plane provisions servers at a provider such as CloudLab, or
attaches existing machines over SSH, and deploys hosts onto them
([Compute resources](operations-compute.md)). Each provider action is an
operation row that one worker leases at a time, and a server's deadlines,
retirement, rotation, autoscaling and move-out reach its hosts as admission
holds. Provider credentials and setup inputs are encrypted under the
`compute_encryption_key` setting.

| Table | What a row is | Created in |
|---|---|---|
| `agent_compute_connections` | One saved provider account or SSH key that servers use, with its secret encrypted and bound to the row. | `baseline/compute.py` |
| `agent_compute_deployment_profiles` | One saved setup: the host release bundle to deploy, its configuration and its encrypted inputs. | `baseline/compute.py` |
| `agent_compute_allocations` | One server, provisioned at a provider or attached over SSH, observed or managed, with the setup it was deployed with. Removing a server deletes it with its hosts, nodes, operations, tokens and holds. | `baseline/compute.py` |
| `agent_compute_nodes` | One machine of a server as the provider reports it, with its address and registered SSH host key. A host names the node it runs on. | `baseline/compute.py` |
| `agent_compute_node_registrations` | One single-use registration a new machine completes to report its SSH host keys before the first connection to it, stored as the hash of its token and valid for 2 hours. | `baseline/compute.py` |
| `agent_compute_operations` | One provider operation on a server (acquire, inspect, extend, retire, rotate, upgrade and so on), idempotent by its request id and leased to one worker at a time. | `baseline/compute.py` |
| `agent_cloudlab_autoscaling_policy` | The autoscaler's settings: the provider that grows the pool (`provider_id`, `cloudlab` or `chameleon`), the account and setups it uses, the range of hosts, and how long load or idleness must last before it acts. | `baseline/compute.py` |
| `agent_cloudlab_autoscaling_runtime` | The autoscaler's state: the load and idle windows it is measuring, its cooldown and its last decision, fenced by a generation. | `baseline/compute.py` |
| `agent_cloudlab_autoscaling_profile_reservations` | One setup reserved for the autoscaler: the snapshot its next server deploys from, and the server using it now. | `baseline/compute.py` |
| `agent_cloudlab_autoscaling_members` | One server the autoscaler created, from `provisioning` until it is `released`. | `baseline/compute.py` |

### Environments

An environment is what a sandbox starts from: setup and start scripts, saved
actions, variables and Secrets
([operations](operations.md#reusable-cloud-environments)). Saving never edits
one. Every save, copy or restore publishes a new version with its complete set
of variables, the environment's `revision` names the current one, and
triggers refuse to update a version or its variables. A conversation's binding
pins, when the conversation is created, the environment's version and the
owner's global-variables version, so later edits never reach it; Forks of the
same owner share it. Only its runtime variables are refreshed afterwards. A
team environment's binding records the member's access generation, and every
read that hands its values to a container refuses once the member has left.

| Table | What a row is | Created in |
|---|---|---|
| `agent_environments` | One environment: an owner's personal environment for a repository, a team's environment for a repository, a Named Project's built-in 1:1 environment (`project_id`, since `0186_project_env_and_memory.py`), or the owner's single row of global variables (`repo IS NULL AND project_id IS NULL`). Archiving hides it; nothing but account erasure deletes it. | `baseline/environments.py` |
| `agent_environment_versions` | One published version of an environment: its scripts and saved actions, and what the publish changed, without any value. | `baseline/environments.py` |
| `agent_environment_version_variables` | One variable or Secret of a version, with its phase (setup, runtime or both). Every value is encrypted, and a Secret's is never returned to its owner. | `baseline/environments.py` |
| `agent_environment_bindings` | The environment configuration a conversation runs with: the versions pinned when it was created, the task's own install script, and the runtime variables refreshed since. Environment tests and snapshot rebuilds get one too. | `baseline/environments.py` |
| `agent_environment_snapshots` | One installation snapshot: a container after its environment's install script ran, without the repository, stored in the archive bucket and matched by environment, setup fingerprint and base image. `deleted` is a tombstone. | `baseline/environments.py` |
| `agent_environment_preparation` | The latest preparation receipt of a sandbox group: the masked install and start steps for its conversation's binding. | `baseline/environments.py` |
| `agent_environment_runs` | One environment run leased to a host: an owner's environment test, or the prebuild of an installation snapshot. An owner has at most one test queued or running. | `baseline/environments.py` |
| `agent_environment_action_runs` | One run of a saved action in a chat's terminal, with its exit code and masked output. | `baseline/environments.py` |
| `agent_repository_environment_defaults` | The environment an owner's new tasks in a repository use, or none. | `baseline/environments.py` |

### Source control

An owner connects GitHub through the deployment's GitHub App, and GitLab with
OAuth. Each token pair is encrypted and refreshed under a lease and a
generation, so two refreshes never both write. The GitHub relay sends a
running turn's requests with the owner's GitHub token
([AGENTS.md §7](../../AGENTS.md#github)); GitLab is used for identity and
project discovery.

| Table | What a row is | Created in |
|---|---|---|
| `agent_github_accounts` | An owner's connected GitHub account: the GitHub user the connection saw, and that user's App user token pair. Disconnecting deletes it with the owner's grants. | `baseline/connections.py` |
| `agent_repo_grants` | One GitHub App installation an owner's connection reaches, replaced on every connect. Which repositories qualify is still asked of GitHub as the owner. | `baseline/connections.py` |
| `agent_gitlab_connections` | An owner's GitLab connection: the GitLab user and its token pair. | `baseline/connections.py` |

### Owner SSH servers

An owner registers SSH servers and turns them on per chat
([operations](operations.md#ssh-servers)). The platform generates each
server's key and pins the host key the owner confirmed. The sequence
`agent_ssh_access_revision_seq` orders the SSH state pushed to hosts, so a
host never applies an older one over a newer one.

| Table | What a row is | Created in |
|---|---|---|
| `agent_ssh_servers` | One owner SSH server: address, port and user, the platform's Ed25519 key pair, the confirmed host key and, during a key rotation, the pending pair. Deleting a server archives it and erases both private keys. | `baseline/connections.py` |
| `agent_ssh_server_events` | The history of a server: created, scanned, verified, enabled or disabled for a chat, rekeyed and so on. A check is added as failed before it dials, and then says how it ended. The hourly check limit counts these. | `baseline/connections.py` |
| `agent_ssh_thread_bindings` | Whether one owner SSH server is on for one chat. Turning it off keeps the row, and a Fork copies its source's rows. | `baseline/connections.py` |

### MCP servers

An owner connects MCP servers, remote or started in the sandbox, and chooses
per conversation which ones its turns may use and how
([operations](operations.md#mcp-servers)). A connection carries revisions of
its configuration, its authorization, its OAuth sign-in, its credentials and
its capabilities, and every decision the MCP relay makes is checked against
them, so a change the owner makes wins over a call already in flight. A
conversation's rules take their `policy_revision` from the sequence
`agent_mcp_policy_revision_seq`, so a revision number is never used twice.

| Table | What a row is | Created in |
|---|---|---|
| `agent_mcp_connections` | One MCP server an owner connected: its address or launch command, transport, kind of authorization, encrypted tokens, a program's encrypted keys (`env_secrets` in `launch_spec`), health, and the revisions every relay decision is checked against. Disconnecting erases the tokens and keys and marks it deleted. | `baseline/connections.py` |
| `agent_mcp_oauth_flows` | One OAuth sign-in for a connection, valid for 15 minutes and keyed by the hash of its `state`, with the encrypted PKCE verifier and client secret. Disconnecting the connection, or changing what it reaches, deletes it. | `baseline/connections.py` |
| `agent_mcp_capabilities` | A connection's latest discovery: its tools, resources, resource templates and prompts. | `baseline/connections.py` |
| `agent_mcp_thread_bindings` | One conversation's use of one connection: its alias, whether it is on, and the rule for each tool, resource and prompt. A Fork copies its source's rows. | `baseline/connections.py` |
| `agent_mcp_catalog_snapshots` | The cached MCP registry directory that Admin settings name, refreshed hourly by default and saved only if that address did not change meanwhile and no newer scan saved first: when, from which registry and under which settings revision it was saved. Its servers are the rows of `agent_mcp_catalog_entries`. | `baseline/connections.py` |
| `agent_mcp_catalog_entries` | One server of the cached MCP directory, numbered by its place in it. A save replaces every row in the transaction that updates the snapshot. | `0150_mcp_catalog_entry_rows.py` |

### Model connections

Owners connect their own model endpoints
([AGENTS.md §7](../../AGENTS.md#owner-model-connections)), and a deployment
can offer provided models to every admitted owner
([AGENTS.md §7](../../AGENTS.md#provided-models)). A provider may also make
the owner's account itself, in one click, knowing the owner only by a random
handle ([operations](operations.md#one-click-where-the-provider-makes-the-account)).
A connection is saved only with what verification found, and deleting one
erases its key and keeps the row. A turn names its connection in `agent_jobs.model_connection_id` without a
foreign key, so nothing rewrites a past turn's source. A residency records the
connection and the `credential_revision` a conversation's agent process
started with, and the process is released once that revision is no longer
current or the connection is disabled or deleted.

| Table | What a row is | Created in |
|---|---|---|
| `agent_model_connections` | One owner model connection: a name, an `https` Base URL, the encrypted key, up to 16 models and what verification found for each. Deleting erases the key and marks it deleted. | `baseline/connections.py` |
| `agent_model_connection_checks` | One model verification an owner spent. An owner gets 20 an hour, and a cancelled check still counts. | `baseline/connections.py` |
| `agent_model_connection_residencies` | The owner connection, and its `credential_revision`, that one conversation's agent process started with. | `baseline/connections.py` |
| `agent_model_account_handles` | The random handle that stands for one owner at a provider that makes accounts: made on the owner's first one-click setup and sent unchanged after, so the provider comes back to the account it made. `claimed_until` is the owner's setup claim, which keeps two setups at once from each being issued a key. Where the provider also signs people in, `identity_key` is the account there that the handle stands for, and `connection_id` the connection the last setup saved (both added in `0203_linked_model_accounts.py`). | `0144_model_account_handles.py` |
| `agent_subscription_logins` | One owner's sign-in to one agent on their own subscription (Codex, Grok Build or Muse Code), kept across their chats: the agent's login file, encrypted, and its SHA-256, which a chat's copy replaces only from the version it names, and when the owner last signed in or forgot (`signed_in_at`, added in `0183_kept_login_signed_in_at.py`). Forgetting the sign-in, or a password reset that reclaims the account, clears both and keeps the row. | `0145_subscription_logins.py` |
| `agent_subscription_models` | The models one owner's own subscription to one agent offers, as the agent's CLI listed them when a process of it last started on their sign-in, replaced by each later list. The composer offers them to that owner; an owner with no row is offered the vendor's defaults. | `0156_subscription_models.py` |
| `agent_operator_model_connections` | One provided-model connection: the deployment's own endpoint and key, whose models every admitted owner can use through the model relay, and what the administrator says about each listed model in the composer (`model_notes`, added in `0159_provided_model_notes.py`). The key never reaches a sandbox. | `baseline/connections.py` |
| `agent_operator_connection_residencies` | The provided connection, and its `credential_revision`, that one conversation's agent process started with. | `baseline/connections.py` |
| `agent_operator_model_limits` | Despite its name, no limit: what the provider lists for one model of a provided connection, its prices per million tokens and its context size in tokens (`context_length`, added in `0162_provided_model_context.py`). A model without prices has its use recorded in tokens only. | `baseline/connections.py` |
| `agent_operator_model_usage` | One owner's use of one provided model on one UTC day: requests, cost and tokens. | `baseline/connections.py` |

### Memory and skills

Agents and owners save memories for later turns, and an owner keeps a
personal library of skills that turns can use.

| Table | What a row is | Created in |
|---|---|---|
| `agent_memories` | One memory of up to 240 characters that an agent or the owner saved, or that was imported from the notes an agent's CLI keeps in a chat's sandbox, for one repository, for one Named Project (`project_id`, since `0186_project_env_and_memory.py`), or for all the owner's projects (`repo IS NULL AND project_id IS NULL`). An imported memory is `pending`, given to no task, until the owner approves it (since `0161_pending_native_memories.py`); at most 30 wait per repository or project. A scope keeps 30 active: past that, the least recently used imported memory is archived, or else the least recently used one an agent saved, and archived memories are deleted after 90 days. | `baseline/operations.py` |
| `agent_memory_settings` | Whether memory is on for one owner in one scope (`repo` or `project_id`, with `''` for both standing for all projects), and, for a repository or Named Project, whether the notes Claude Code keeps in its sandboxes are imported (`native_import`, added in `0151_native_memory_imports.py`, extended with `project_id` in `0186_project_env_and_memory.py`): `NULL` is no choice, which imports, since `0152_native_import_default.py`. No row means memory on and, for a repository or project, importing on. | `baseline/operations.py` |
| `agent_native_memory_imports` | One text imported into an owner's repository or Named Project (`project_id`, since `0186_project_env_and_memory.py`) memory from the notes an agent's CLI keeps in its sandbox: the SHA-256 of its comparison key, the note's name, and the memory it became (`NULL` once that memory is deleted). A text recorded here is never imported again, and each scope keeps the 512 its sandboxes sent most recently. | `0151_native_memory_imports.py` |
| `agent_skills` | One skill in an owner's personal library, created, uploaded or imported from GitHub. Deleting one is soft, and a turn keeps its own copy of the skills it ran with. | `baseline/operations.py` |

### Settings and the admin trail

Admin settings are one row that every listener reads again when its
`revision` moves ([operations](operations.md#admin-settings)). The audit trail
outlives what it names: erasing an account keeps it whole. The admin
Sandboxes inventory reads a snapshot first and then only what changed since:
triggers mark each sandbox group and host that changed with the id of the
transaction that changed it.

| Table | What a row is | Created in |
|---|---|---|
| `agent_settings` | The single row of Admin settings: every value in one JSON document, and the `revision` a save compares and every listener polls. Secret settings are encrypted under the settings root key. | `baseline/hosts.py` |
| `agent_admin_audit_log` | One administrative or account action: who did it, to what, with what outcome and reason, naming everything as it was at the time. Append-only. The kind of actor is derived from who did it; a named admin token's is `named_token`, since `0163_admin_tokens.py`. | `baseline/operations.py` |
| `agent_admin_audit_outcomes` | The final result of a `requested` action, reported later by the work it started, or kept from a server's operation when the server is removed. | `baseline/operations.py` |
| `agent_admin_audit_write_failures` | One audit write that failed, counted for the Audit log's warning. The change it was recording still committed. | `baseline/operations.py` |
| `agent_admin_tokens` | One named admin token for automation that calls the admin API: its name, purpose, owner, scope and expiry, who created and revoked it, and when and from where it was last used. Only the keyed hash of its secret is kept, with an 8-byte fingerprint of the key that hash was made with, so a token made before `AGENT_LOCAL_SESSION_SECRET` was rotated is listed as ended. Revoked and expired tokens stay. | `0163_admin_tokens.py` |
| `agent_admin_sandbox_inventory_snapshots` | One captured inventory: its filter, its total and the PostgreSQL snapshot that its change pages continue from. It expires after 5 minutes. | `baseline/operations.py` |
| `agent_admin_sandbox_inventory_pages` | One page of a captured inventory. | `baseline/operations.py` |
| `agent_admin_sandbox_changes` | A marker that a sandbox group or host changed, stamped with the id of the last transaction that changed it. Markers older than 24 hours are pruned. | `baseline/operations.py` |
| `agent_admin_sandbox_change_floor` | The lowest transaction id a change cursor can resume from; an older cursor starts again from a new snapshot. | `baseline/operations.py` |

### Operation profiling

Profiling is off unless an administrator starts a run
([Shared operation profiling](code-structure.md#shared-operation-profiling)).
A run selects operations, and each selected operation then stores one
immutable record of its timings. A record holds only facts on an allowlist,
never file contents, paths, prompts or tokens, and its conversation, turn,
sandbox group and host are ids the control plane resolved, not foreign keys.

| Table | What a row is | Created in |
|---|---|---|
| `agent_operation_profiling_control` | The profiling switch of one deployment: on or off, the run in force and the last stop. | `baseline/operations.py` |
| `agent_operation_profiling_commands` | One Start or Stop an administrator sent, kept so a retried request gets the same answer. | `baseline/operations.py` |
| `agent_operation_profiling_runs` | One profiling run: the operations it selects, its target, its deadline and its lifecycle. | `baseline/operations.py` |
| `agent_operation_measurements` | One immutable record of one operation in a run. | `baseline/operations.py` |
| `agent_operation_measurement_counts` | How many records of a run one of 64 shards holds, kept by a trigger so a count never scans the records. | `baseline/operations.py` |

## Change the schema

1. Add a revision to `apps/backend/migrations/versions/`, named
   `NNNN_<what_it_does>.py` with the next unused number, whose `down_revision`
   is the current head. Never edit the baseline or its parts: a database that
   already ran them never runs them again. The chain has one head and no
   number twice (`tests/unit/test_migration_hygiene.py`).
2. Write the SQL out with `op.execute`, and give the revision a docstring that
   records the design: what it adds and why, what it refuses, and what it does
   to existing rows.
3. Make the database refuse the rows its readers cannot handle: a CHECK for a
   vocabulary, a composite foreign key for a pair that must belong together,
   `NOT NULL` for what every row has. A rule that only store code enforces is
   one missed check away from a row nothing was written to read.
4. Keep the migration compatible with the control plane it upgrades under.
   `deploy/control-plane/deploy.sh` migrates before it replaces the API, so
   the running version serves on the new schema until then. A migration that
   cannot allow that says so in the [upgrade notes](upgrade-notes.md), and is
   applied with the writers stopped
   ([operations](operations.md#applying-migrations-that-are-not-backwards-compatible)).
   Build an index on a table the running version writes with
   `CREATE INDEX CONCURRENTLY` in an autocommit block, dropping the leftover of
   an interrupted try first and every index `IF EXISTS`, so running the
   migration again finishes it. Start a revision that alters, drops or
   references an existing table, or changes its indexes or triggers without
   `CONCURRENTLY`, with `SET LOCAL lock_timeout = '5s'`: while it waits for a lock,
   every later write to that table waits behind it. The setting ends with its
   transaction, so repeat it after an autocommit block. Inside such a block
   `SET LOCAL` does nothing: run `SET lock_timeout = '5s'` before a statement there
   that locks a table, and `RESET lock_timeout` after it, or the limit stays for the
   revisions that follow.
5. Name a new table's owner column `user_id`, so erasure finds its rows, or
   reference the owner's rows with a foreign key that is `NOT NULL`.
   `tests/integration/storage/test_account_erasure_store.py` fails on a table
   with a `thread_id` or `job_id` that erasure cannot reach. Give
   the table a reader and a row on this page, and remove a dropped table's
   row. `tests/unit/test_migration_hygiene.py` fails on a table no
   Python code reads, and on a table this page does not list with the
   file that creates it.
6. Record the change in the [upgrade notes](upgrade-notes.md), and run
   `make test-db-local` ([Database tests](development.md#database-tests)).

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
describes. The control plane imports no settings from its environment on an
upgrade ([Admin Settings](operations.md#admin-settings)).

### One baseline replaces the revisions before `0141_schema_baseline`

`0141_schema_baseline` is now the first revision: the revisions before it are
gone from the repository, and git history keeps them. It creates exactly the
schema they left at that revision, under the same id, so a database at
`0141_schema_baseline` or later upgrades from there and nothing is run again.
This release cannot upgrade a database at an earlier revision, which Alembic
cannot locate: upgrade it with the release before this one first, then with
this one. Below the baseline lies an empty database, so its downgrade drops the
whole schema.

### What `0141_schema_baseline` kept is dropped

`0142_drop_retired_schema` drops what `0141_schema_baseline` kept for the
control plane it replaced: `agent_runner_hosts.last_worker_id`, the Gateway
grant columns of memberships, `agent_environment_bindings.overrides` and both
identity namespace tables. No control plane since the release that brought
`0141` reads them, so one running that release or a later one serves on this
revision until its replacement does.

A deployment that skipped that release runs a control plane that still reads
them: stop its writers before applying this revision, as
[applying migrations that are not backwards-compatible](operations.md#applying-migrations-that-are-not-backwards-compatible)
describes. Every statement changes only the catalog and waits at most five
seconds for its table's lock. The downgrade puts every column and table back,
empty.

### `migration` is no longer a sandbox event source

`0143_drop_migration_event_source` narrows the `CHECK` on
`agent_sandbox_events.source` to `system`, `admin` and `host`, and fails on a
row that names `migration`. Only a revision the baseline replaced wrote one, for
each sandbox group a database already held when that revision ran, so a
database that held none then holds none now. The control plane being replaced
writes no such row, so it serves on this revision until its replacement does.
Validating the new `CHECK` reads the table once while holding its lock, which
the revision waits at most five seconds for. The downgrade accepts `migration`
again.

### Interrupted runs: the control plane first, then the hosts

A chat now goes on after an [interrupted run](operations.md#interrupted-runs).
Update the control plane first, then the hosts. An updated host under the older
control plane ends such a chat as LOST, as before, but that control plane also
has it compare prompts at every Fork, and it refuses Forks of ordinary chats
whose history it cannot tell apart. An older host under the updated control
plane goes on as before.

This includes a chat whose very first run was interrupted, if its agent had saved
the prompt. Such a chat still ends as LOST while the host or the control plane is
from a release without this.

### Hosts no longer hold an S3 credential

The control plane now signs each archive request a host makes
([Archive requests](operations.md#archive-requests)). Each host stack gains the
`archive-relay` service, built from the runner image, which passes its Sandbox
Manager's requests on with the host's credential; `sandbox_host.sh up` starts
it, and the local stack runs it too. A saved access key is no longer sent to
hosts.

- **Permissions.** Before deploying, grant the control plane's AWS identity, or
  the saved access key, the permissions listed under
  [Sandbox archives](operations.md#sandbox-archives), `s3:GetBucketVersioning`
  included. Once every host runs this release and archives, checkpoint restores
  and snapshots have worked on it, remove the bucket's permissions from the
  hosts' own identities. Keep them until then: a rollback to the previous
  release needs them.
- **Rollout.** Deploy hosts and the control plane together, as for every
  release. Until the control plane is replaced, a host of this release has
  every archive request answered 404 and handles it as a failed S3 request:
  deferred initial archives and snapshot deletions wait for their next retry, a
  restore returns its group to `cold` for a later attempt, and a clean stop
  fails as it would with S3 unreachable. A host of the previous release that
  uses a saved access key gets the policy without the key from the new control
  plane: its Sandbox Manager refuses the changed policy, and the host claims
  nothing until it is redeployed.
- **Migration.** `0147_host_archive_namespace` adds the nullable
  `agent_runner_hosts.archive_namespace` column, where the control plane records
  the one lifecycle archive namespace a host's credential may use, the first
  named by a lifecycle request granted to it after enrolling (the SHA-256
  digest of its Compose project name, which is not secret), and changes no row. It waits at most five seconds for the
  table's lock, which heartbeats contend for, and fails without a change when it
  cannot get it; apply it again. The control plane being replaced never reads
  the column, so it serves on this revision until its replacement does. The
  downgrade drops the column; after the next upgrade, each host records its
  namespace again with its first lifecycle archive.

### Profiling records name the Sandbox Manager by its own ID

`0148_sandbox_manager_producer` rewrites the stored profiling records
(`agent_operation_measurements.record`) that name the Sandbox Manager `broker`,
the ID earlier builds gave its producer. Wherever a record names a producer, and
in each stage, span or milestone name that begins with that ID, it reads
`sandbox_manager` instead. Nothing else in a record changes: not its timings,
and not its stored payload hash. The revision reads the table once and locks
only the rows it rewrites, which no writer changes, because a record is stored
once and never updated. The control plane being replaced serves on this
revision unchanged. The records it stores until it is replaced keep `broker`,
and the admin pages show that ID as it is. The downgrade leaves every record as
it is.

### Verification mail shows a code

`0149_email_verification_codes` adds two columns to
`agent_local_auth_tokens`: `code_hash`, the keyed hash of the six-digit code a
verification mail now shows beside its link, and `code_attempts`, how many
times it was checked. It changes no row, and a link mailed before the upgrade
has no code and keeps working. Validating the two new `CHECK` constraints
reads the table, which holds only the links of the last day or two, once while
holding its lock. The revision waits at most five seconds for that lock, which
every sign-up and followed link contends for, and fails without a change when
it cannot get it; apply it again. The control plane being replaced neither
writes nor reads either column, so it serves on this revision until its
replacement does. The downgrade drops both columns: a code already mailed
stops working, and its link keeps working.

Mail sent through SMTP shows the code from this release on. Mail sent through
Tencent SES shows it once **Admin → Settings → Email and SMS** names a verification
template with the code, approved with `{{code}}` beside `{{link}}` and
`{{site_name}}`; until then it carries its link alone, and the account pages
ask for no code.

### Notes kept in sandboxes become repository memories

`0151_native_memory_imports` lets a memory's origin be `native`, for one
imported from the notes Claude Code keeps in a chat's sandbox. It adds
`agent_memory_settings.native_import`, each repository's switch for that
import, `FALSE` for every existing scope. It adds `agent_native_memory_imports`,
which records each text imported into a repository's memory. It rewrites no
row. Replacing the `CHECK` on `agent_memories.origin` reads `agent_memories`,
which keeps at most 30 active memories per scope, once while holding its lock,
and the new column's `CHECK` reads `agent_memory_settings` once while holding
its lock. The revision waits at most five seconds for each lock, which memory
writes and turn claims contend for, and fails without a change when it cannot
get one; apply it again. The control plane being replaced uses neither the new
origin, the new column nor the new table, so it serves on this revision until
its replacement does. The downgrade drops the table and the switch, and makes
every imported memory one an agent saved: the memories stay.

### Repositories import those notes until their owner turns it off

`0152_native_import_default` turns that import on by default.
`agent_memory_settings.native_import` loses its `NOT NULL` and its default:
`NULL` stands for an owner who has not chosen, which imports, and `TRUE` or
`FALSE` is the owner's choice under **My settings → Memory**. The revision
turns every `FALSE` into `NULL`, so every repository imports from this release
on, one whose owner turned the import off under `0151_native_memory_imports`
included: that revision's default was `FALSE` too, and the two cannot be told
apart, so such an owner turns it off again. The table holds a row only for a
scope whose owner switched its memory or its import, and the revision rewrites
those rows while holding the table's lock. It waits at most five seconds for
that lock, which memory writes and turn claims contend for, and fails without a
change when it cannot get it; apply it again. The control plane being replaced
reads `NULL` as off, so it serves on this revision, importing only where an
owner turned the import on, until its replacement does. The downgrade turns
every `NULL` back into `FALSE` and restores the default and `NOT NULL`: a
repository then imports only where its owner turned the import on.

### An account can have its own limit on running turns

`0165_account_running_turns` adds `agent_local_accounts.max_running_turns`, one
account's own limit in place of **Running turns**
([operations](operations.md#running-turns-per-user)): empty follows the setting,
and `0` is no limit. Every existing account starts empty, so nothing changes.
Adding the column changes only the catalog, and validating its `CHECK` reads the
accounts table once while holding its lock. The revision waits at most five
seconds for that lock and fails without a change when it cannot get it; apply it
again. The control plane being replaced neither writes nor reads the column, so
it serves on this revision until its replacement does. The downgrade refuses
nothing and drops the column with every account's own limit: the setting applies
to all accounts again, and no running turn stops.

### Each user's running and queued turns are limited by default

One user may now run `4` turns at once and have `20` more waiting, where the
default was no limit ([Running turns per user](operations.md#running-turns-per-user),
[Queued turns per user](operations.md#queued-turns-per-user)). An upgraded
deployment follows the new defaults unless its saved settings already hold a
value: one that first started on a release with these settings saved `0`, no
limit, and keeps it. Check both under **Admin → Settings → Tasks**.

### Running turns are indexed by user

`0164_running_turns_index` adds a small index of the running turns, which every
claim reads while
[Running turns per user](operations.md#running-turns-per-user) is set. It
changes no row. The index is built `CONCURRENTLY`: turns go on being written,
and the build waits for the transactions already running to finish. When it is
interrupted, apply the revision again, which drops the invalid index and builds
it anew. The control plane being replaced serves on this revision, and the
downgrade drops the index.

### Erasing an account checks its foreign keys through indexes

`0172_foreign_key_indexes` adds four indexes, which erasing an account with
many turns needs to finish in seconds, and drops thirteen that no query needs.
It changes no row. Every index is built and dropped `CONCURRENTLY`: writes go
on, and each step waits for the transactions already running to finish. When it
is interrupted, apply the revision again, which drops an invalid index and
builds it anew. The control plane being replaced serves on this revision. The
downgrade refuses nothing: it builds the thirteen again and drops the four.

`0189_more_foreign_key_indexes` adds five more, for sandbox checkpoints,
removed containers, sandbox incidents, environment actions and Forks. It
changes no row, is built and run again in the same way, and the control plane
being replaced serves on it. The downgrade drops the five.

### Work that was given up is counted through indexes

`0207_given_up_indexes` adds five small indexes, which the metrics of the
[background queues](deployment-reliability.md#background-queues) read. Each holds
only the rows of work that was given up. It changes no row. Every index is built
`CONCURRENTLY`: writes go on, and each build waits for the transactions already
running to finish. When it is interrupted, apply the revision again, which drops
an invalid index and builds it anew. The downgrade drops the five.

The control plane being replaced serves on this revision only if it includes
[#3124](https://github.com/HarvardMadSys/cloud-agent/pull/3124), so deploy a version
with that change first. An earlier version can take over 20 seconds to claim a server
operation when 20,000 are due. When you go back to such a version, downgrade this
revision together with the image.

### Imported notes wait for their owner's approval

`0161_pending_native_memories` lets a memory's status be `pending`: a memory
imported from a sandbox note now waits there, given to no task, until the
repository's owner approves it under **My settings → Memory**. The revision
makes every active imported memory (origin `native`) pending, so none reaches
a task again until its owner approves it. Replacing the `CHECK` on
`agent_memories.status` reads `agent_memories` once while holding its lock;
the revision waits at most five seconds for that lock, which memory writes and
turn claims contend for, and fails without a change when it cannot get it;
apply it again. The control plane being replaced reads only active memories,
so it serves on this revision without the pending ones, and imports new notes
as active until its replacement does. The downgrade archives every pending
memory: none reaches a task unapproved, and the owner can restore it.

### Conversations keep their activity time

`0154_conversation_activity` adds `agent_threads.last_activity_at`, the time
the conversation list sorts by: the later of the conversation's own update and
its newest turn's. The list worked it out for every conversation an owner had
on each page it read; triggers now keep it on the row, and two partial
indexes hold the list's order, so a page reads only what it shows. The
revision writes the column of every conversation that has a turn, reading every
turn once, and adds a `CHECK` that `pinned_at` is later than `-infinity`, which
every pin is. It needs PostgreSQL 14 or later, for `CREATE OR REPLACE TRIGGER`
and statistics on an expression; the bundled `postgres` service runs 16.

While it writes the column, the revision holds `agent_threads` in
`ACCESS EXCLUSIVE` mode, which keeps conversations from being read as well as
written, and it keeps turns from being written: a request that needs either
waits until the revision commits. That time grows linearly with the
conversations and turns: in a test, about 6 seconds with 65,000 conversations
and 80,000 turns, and about 11 seconds with twice as many. It waits at most
five seconds for each lock and fails without a change when it cannot get one;
apply it again. It then builds the indexes `CONCURRENTLY`, while writes go on,
and a build that is interrupted is built again when the revision is applied
again.

The control plane being replaced does not read the column, so it serves on this
revision until its replacement does. A turn's write now writes its
conversation too, and some of that control plane's writes, a host's claim
among them, take a turn before its conversation: until it is replaced, such a
write and an owner's write to the same conversation can deadlock, and
PostgreSQL then aborts one of the two. A claim is tried again at the host's
next poll and a periodic pass at its next run; an owner's action that is
aborted fails and can be repeated. The downgrade drops the column, its
triggers and indexes and the `CHECK`, and refuses nothing: the turns it is
worked out from stay.

### An account's wrong verification codes are counted for good

`0155_email_code_failures` adds `agent_local_accounts.email_code_failures`,
how many wrong verification codes the account has entered, over every mail it
was sent. Once it reaches twenty, no code verifies the account's address, and
only the link in its mail does. Every existing account starts at zero. Adding
the column changes only the catalog, and validating its `CHECK` reads the
accounts table once while holding its lock. The revision waits at most five
seconds for that lock and fails without a change when it cannot get it; apply
it again. The control plane being replaced neither writes nor reads the
column, so it serves on this revision until its replacement does. The
downgrade drops the column and its count.

From this release a code also never verifies an address listed in
**Admin → Settings → Sign-in** as an administrator's, since proving it makes
the account an administrator, nor an address on a sign-up domain the approval
policy lists, since proving it approves the account; verification
mail to such an address shows its link alone.

### Saved settings are read only under their own names

An existing deployment's saved settings are no longer completed from its
environment when the control plane starts: a setting they lack takes its
default until it is saved in Admin → Settings. Review the settings page after
upgrading.

The Sandbox Manager's allowed hosts, which earlier releases saved as
`broker_url_allowed_hosts`, are now read only as
`sandbox_manager_url_allowed_hosts`. Save them again as **Allowed sandbox
manager addresses** in Admin → Settings: until then, the control plane accepts any
hostname.

### Settings have shorter names

Most settings in Admin → Settings have a shorter name, and a unit is written
beside the value instead of in the name: **Session lifetime (days)** is now
**Sign in again after**, with `30 days`. **Find a setting** still finds each one by
the name it had before. Keys, values, environment variables and the admin API's
routes are the same.

### Settings have a page for each subject

The tabs of Admin → Settings are now eleven pages, such as
`/admin/settings/sign-in`, and a setting may be on another one than before. An
address with `?tab=` opens the page that took the tab's place, and a link to a
setting still opens that setting.

### Mail settings take only the values they list

**Send email with** and **SMTP security** in **Admin → Settings → Email and SMS** no
longer take any text. A wrong value saved earlier stays, and keeps account mail
off as before, until a listed one replaces it. A value that differs from a
listed one only in case or surrounding space now stands for it: a provider saved
as `SMTP`, which kept account mail off, sends mail after the upgrade.

### Each host has its own sandbox manager credential

One `AGENT_SANDBOX_MANAGER_TOKEN` used to be saved in Admin → Settings and held
by every host. The control plane now derives one for each host from the server
signing key and the host's name, and server setup writes it. The saved
setting is no longer read, and the variable can be removed from the control
plane's environment.

A host gets its own when it is next updated. Until then its sandbox manager
refuses the control plane with 401: files, terminals and **Stop** do not work for
the chats it runs, and it takes no new ones. A turn that was running ends as
usual. Every other turn of these chats waits in the queue until the host is
updated, and its page says so. Update every host right after the control plane,
when few turns are running.

The control plane updates only the hosts it installed. For a host with an `.env`
you keep yourself, put its credential there before you activate the host. After
`deploy.sh --phase prepare`, print it with the new image, on the control-plane
machine, in the deployment's directory:

```bash
AGENT_DEPLOYMENT_SHA=<new commit> docker compose -p <project> \
  $([ -f .env ] && echo --env-file .env) \
  -f deploy/control-plane/docker-compose.yml run --rm --no-deps control-plane \
  python -m cloud_agent.deployment.host_manager_token <host>
```

The readiness check of `deploy.sh` does not wait for the hosts the control plane
updates to accept the new credential.

An earlier release cannot update a server whose setup was prepared on this one:
it stops with `deployment_profile_invalid`.

### The control plane reaches hosts without a proxy

The control plane now connects to every sandbox manager directly. It ignores
`HTTP_PROXY`, `HTTPS_PROXY` and `ALL_PROXY` for these connections, because it
checks the address it is connected to. If it reached a host through a proxy
before, open a direct route from the control plane to that host's sandbox manager
before you upgrade. Without one, files and terminals of the host's chats do not
work and its turns fail. The control plane's log names each host it cannot reach,
as `agent_host_sandbox_manager_unreachable`.

### CloudLab servers without SSH host-key checking

The control plane now opens SSH to a server only with its host key checked. A
CloudLab server that an earlier build added without host-key checking, whose
Servers page says **SSH host-key checking is disabled for this CloudLab
server**, keeps a reference that this release does not resolve: every step that
reaches its node over SSH fails with `credential_unavailable` before it
connects. Its Host can then be neither installed nor updated, so it stays on the
commit it runs and takes no new chat.

Before deploying, add a replacement for each such server with **SSH host-key
checking → Registered by the node at first boot**
([CloudLab nodes that register their own host keys](operations-compute.md#cloudlab-nodes-that-register-their-own-host-keys)),
and release the old one while the earlier build still runs. This query lists
the servers whose experiments are still there:

```sql
SELECT id, name
FROM agent_compute_allocations
WHERE provider_id = 'cloudlab'
  AND observed_state NOT IN ('terminated', 'absent')
  AND configuration->>'ssh_known_hosts_ref' = 'cloudlab:unchecked-host-key-v1';
```

A release begun after the upgrade still checks first that nothing depends on
the server. It then stops at the scan of the server's node with
`credential_unavailable`, and deletes nothing while the experiment exists.
Delete the experiment in the CloudLab portal, or let it expire, and retry the
release: it finds the experiment gone and completes.

### Secrets of disconnected MCP servers are deleted

Disconnecting an MCP server left parts of its secrets in the database:

- the keys of a server that runs a program, which are the secret environment
  values saved with it, encrypted;
- the first two and last two characters of a static key, in plain text;
- its finished OAuth sign-ins, which hold an encrypted copy of the client
  secret.

Disconnecting now deletes all three, and `0166_disconnected_mcp_secrets`
deletes the ones left by earlier disconnects, with any unfinished sign-in. This
is permanent: the downgrade changes nothing and cannot bring them back.
Connections that were not disconnected, paused and failing ones included, keep
everything.

The revision reads `agent_mcp_connections` and `agent_mcp_oauth_flows` and
locks only the rows it changes, which no request needs. It waits at most five
seconds for each lock and fails without a change when it cannot get one; apply
it again. The control plane being replaced serves on it until its replacement
does, but still leaves the same things behind for a server disconnected in that
time. Once it is stopped, run the revision's statements again to delete those
too; they can be run any number of times:

```sql
UPDATE agent_mcp_connections SET launch_spec = launch_spec - 'env_secrets'
 WHERE deleted_at IS NOT NULL AND launch_spec -> 'env_secrets' <> '{}'::jsonb;
UPDATE agent_mcp_connections SET auth_config = auth_config - 'hint'
 WHERE deleted_at IS NOT NULL
   AND jsonb_typeof(auth_config) = 'object' AND auth_config ? 'hint';
DELETE FROM agent_mcp_oauth_flows f USING agent_mcp_connections c
 WHERE c.id = f.connection_id AND c.deleted_at IS NOT NULL;
```

Database backups made before the upgrade still hold copies of all of these. An
owner who wants to be sure that a key of a disconnected server can no longer be
used can revoke or rotate it at the provider that issued it.

A program already running in a sandbox keeps the key it was started with, also
after its server is disconnected. Rotating the key at its provider is the only
way to revoke it at once.

### Erasing an account that ran a turn

Erasure refused every account that had ever run a turn. One of the two causes
was the history of the account's sandboxes: a trigger refuses to delete it.
`0169_erase_sandbox_events` replaces the trigger's function, which now lets a
row go while the transaction erases the account that owns the sandbox, and
refuses every other delete, update and truncate as before. No row changes and
no table is locked. The control plane being replaced serves on this revision,
and still refuses to erase such an account until its replacement does. The
downgrade restores the function that refuses every change.

### Pages open during an update keep working

The web container keeps the scripts of earlier releases in the new volume
`agent-web-releases` ([Deployment and rollback](operations.md#deployment-and-rollback)).
The container being replaced has no such volume, so people who have a page open
during this update have to reload it once. A deployment with a Compose file of
its own mounts a volume at `/app/kept-releases` and keeps the image's command.

### A table of MCP sessions and a goal counter are dropped

`0170_drop_mcp_sessions` drops the table `agent_mcp_transport_sessions` and the
column `agent_threads.goal_repairs_used`, which nothing reads. The table's rows
and the column's values are deleted for good.

A control plane built before commit `33f8497f7` still uses them, so it cannot
serve on this revision. When replacing one, stop its writers before applying
the revision, as
[applying migrations that are not backwards-compatible](operations.md#applying-migrations-that-are-not-backwards-compatible)
describes. A later one serves on it until its replacement does.

The revision waits at most five seconds for each lock and fails without a
change when it cannot get one; apply it again. It reads `agent_threads` once
while holding its lock. The downgrade puts both back, empty.

### Compute operations an internal error stopped are settled

`0171_interrupted_operations` settles the compute operations that an unexpected
error left `unknown`, where they held back every other operation of their
server. **Before the upgrade, look for them under Activity**, because most of
them continue by themselves after it:

- A read, import, extension or Host update continues from its saved step.
- A release continues too, and **deletes its server**. So does a `pending` or
  `waiting` release behind any `unknown` operation of the same server.
- A node replacement ends as `blocked`, for an administrator to retry or
  cancel. If its Host had not begun to stop, the Host takes work again.
- An acquisition stays `unknown`. If it names no resource, its provider may
  have created one, which an administrator has to identify. If it names one,
  retry it to finish the server; a release of that server waits until you do.

To keep a server with a `pending` or `waiting` release, cancel the release
before the upgrade. To keep one whose release is `unknown`, do not retry it,
because the retry runs the release. Instead:

1. Before the upgrade, note the server's `policy`, `revision` and `expires_at`
   from `GET /v1/admin/servers`.
2. Send `PATCH /v1/admin/compute-allocations/{allocation_id}/policy` with
   `expected_revision` set to that revision, `"management_mode": "observe"`, and
   the noted policy with `enabled` and `rotation_enabled` set to `false`. The
   request replaces the whole policy. Nothing renews the server from here on, so
   finish before it expires.
3. After the upgrade the release ends as `blocked`. Cancel it.
4. Send the request again with the server's new revision,
   `"management_mode": "manage"` and the policy as you noted it. Then check when
   the server expires, and extend it if the time is short.

Three servers cannot be kept: one that autoscaling manages and one whose release
is committed, for which step 2 is refused, and one whose release has begun to
stop its runners, which cannot be cancelled.

The revision changes only those rows, which no worker holds, and waits at most
five seconds for each lock. The control plane being replaced serves on it. If
that control plane leaves another operation `unknown` before its replacement
starts, retry it under **Operations** on the Servers page. The downgrade changes
nothing.

### The table of held MCP calls is dropped

`0173_drop_mcp_approvals` drops the table `agent_mcp_invocations`, which held
the MCP calls that waited for their owner's approval, and the two functions its
triggers ran. Agents run without tool approvals, so nothing reads it. The rows
are deleted for good.

A control plane built before commit `ae31cd3e7` still uses the table, so it
cannot serve on this revision. When replacing one, stop its writers before
applying the revision, as
[applying migrations that are not backwards-compatible](operations.md#applying-migrations-that-are-not-backwards-compatible)
describes. A later one serves on it until its replacement does.

The revision waits at most five seconds for each lock and fails without a
change when it cannot get one; apply it again. The downgrade puts the table and
the functions back, empty.

### Archives of deleted sandboxes are uploaded in parts

`0174_deletion_composite_sha256` adds a nullable column to `agent_sandboxes`: the
checksum S3 answers for a deletion's archive that was stored in parts. It is
empty for every archive stored before, and those are still verified by the
SHA-256 of the whole object. The control plane being replaced serves on the
revision. The revision waits at most five seconds for its lock and fails without
a change when it cannot get it; apply it again.

**Archive to S3 and delete** needs a control plane and a host of this release.
While only one of them is updated, each such request fails and the container
stays, and an administrator has to make the request again after the rollout. That
includes the requests the control plane makes for the sandboxes of deleted chats,
and requests whose archive the host had packed before its update. Deletions that
an earlier release had already verified in S3 finish as before, and so does
**Delete without archive**. Update the hosts soon after the control plane.

The archive's S3 identity needs `s3:AbortMultipartUpload` on
`cloud-agent/sandbox/deletion/*`. A bucket set up as
[operations](operations.md#sandbox-archives) describes grants it already. Check
that the bucket's `AbortIncompleteMultipartUpload` rule covers that prefix. It
now matters for these archives too: it removes the parts of an upload that
neither the control plane nor a later attempt could abort, up to 100 GiB each,
which S3 keeps and charges for otherwise.

The downgrade drops the column. A control plane of the earlier release cannot
verify an archive stored in parts, so let deletions finish before it.

### Archives deleted by earlier releases keep their server from being released

A release of a server excuses the receipts of a finished sandbox deletion, but
only in the form this release writes. **Archive to S3 and delete**, carried out
or aborted by a release that did not yet upload archives in parts, left a
`prepare.json` of another form. The release of such a server stops with
`orphan_state_present`. Nothing is lost, and no chat is affected: a server gets
this far only when it runs no turn and every sandbox on it is deleted or handed
over. But its runner is stopped by then and the release can no longer be
cancelled, so the server takes no new turns and stays leased until these
directories are dealt with and the release is retried. List them on the server,
with its Host name in place of `HOST`:

```bash
sudo find /var/lib/cloud-agent/HOST/sandbox-archives -name prepare.json \
  -exec grep -L '"parts":{' {} +
```

Look at each one with `sudo ls -A DIRECTORY` and compare the complete listing.
Remove files only in the first two cases, by name as shown, and never with
`rm -r`: `rmdir` refuses a directory that still holds something. Finish one
directory before the next, because the search finds only those that still have
their `prepare.json`.

**The deletion finished.** The directory holds exactly `commit.json`,
`deleted.json`, `prepare.json` and `upload.json`. The archive was verified in S3
before the container was removed, and only the receipts are left:

```bash
sudo rm DIRECTORY/commit.json DIRECTORY/deleted.json \
  DIRECTORY/prepare.json DIRECTORY/upload.json
sudo rmdir DIRECTORY
```

**The request was aborted.** The directory holds exactly `abort.json` and
`prepare.json`, with or without `upload.json`. Its archive is gone from the
server, and the request deleted nothing. First check that the sandbox is gone:
**Admin → Sandboxes** shows the one that `sandbox_id` in `prepare.json` names as
deleted. If its account was erased, the page does not have it. Then check
instead that `sudo docker ps -aq --no-trunc --filter id=CONTAINER_ID`, with the
`container_id` in `prepare.json`, prints neither a container nor an error. If
neither check succeeds, leave the directory as it is. Otherwise remove the
receipts, without `upload.json` if it is not there:

```bash
sudo rm DIRECTORY/abort.json DIRECTORY/prepare.json DIRECTORY/upload.json
sudo rmdir DIRECTORY
```

**Anything else.** Leave the directory as it is. The server then stays leased and
takes no new turns, because the release cannot finish while the directory is
there. `archive.head`, `container-rootfs.tar` and `rootfs.partial` are the
archive itself, and may be the only copy of a sandbox. Without `deleted.json` the
deletion may not have finished.

Once every directory of the first two kinds is removed, retry the release.

### Sandboxes without a container can be deleted

**Delete without archive** now also deletes a sandbox whose container was never
created or never restored
([deleting a sandbox](operations.md#deleting-a-sandbox)). Its host has to run this
release: an older one answers 404, the request fails, and nothing is deleted.
Update the hosts soon after the control plane, then request the deletion again.
For the sandboxes of deleted chats, the control plane asks again by itself, later
each time, up to a day. Let these deletions finish before you go back to an earlier control
plane, which leaves them pending.

### Sandboxes keep which hosts found their checkpoint invalid

`0175_checkpoint_invalid_reports` adds a column to `agent_sandboxes` that keeps
which hosts found the sandbox's checkpoint invalid, since when and how often. It
starts empty.
The control plane being replaced serves on the revision, but still marks a
sandbox lost after its fourth failed restore, whatever the cause. The revision
waits at most five seconds for its lock and fails without a change when it
cannot get it; apply it again. The downgrade drops the column.

If the control plane's AWS policy limits `s3:ListBucket` with an `s3:prefix`
condition, as the operations guide said before, remove the condition. S3 may
otherwise answer a read of a missing checkpoint with 403, and its sandbox then
waits instead of being marked lost. Without the condition the identity can list
the names of all objects in the bucket. Use a bucket for this alone if it holds
others whose names matter.

An administrator can now have a lost sandbox restored from its recorded
checkpoint, so such a checkpoint keeps the archive bucket from being changed,
also when the sandbox was lost before this release. **Delete without archive** on
the sandbox's page gives the checkpoint up.

### A Fork that was given up is over after a fixed time

`0176_fork_end_due` adds a nullable column to `agent_session_forks`: when a Fork
whose host did not answer is failed without the host's word. It is empty for
every Fork that exists, and those are failed 15 minutes after their last request,
as before. The control plane being replaced serves on the revision. The revision
waits at most five seconds for its lock and fails without a change when it cannot
get it; apply it again. The downgrade drops the column.

### A Fork with a copy of the files needs an updated host

**Fork** and **Edit & rewind** now give the new chat a copy of the files. A host
that has not been updated cannot make one, and they are refused there with
`workspace_copy_unavailable`. Side chats and **New chat in this workspace** work
on it as before. Forks made earlier go on sharing their source's files.

### Memory cannot be switched between the migration and the new control plane

`0186_project_env_and_memory` gives named projects their own environment and
memories, and changes the primary keys of `agent_memory_settings` and
`agent_native_memory_imports`. From then until the new control plane runs, the one
being replaced answers `500` when an owner switches memory on or off, and does not
import the notes that agents saved. Saved memories are kept, and everything else
goes on. `deploy.sh` may wait up to `SHARED_READY_TIMEOUT`, 15 minutes by default,
between the two. The revision waits at most five seconds for each lock; apply it
again when it fails.

### Turns name the saved state of their files

`0187_files_point` adds two nullable columns to `agent_jobs`: `files_point`, the
[restore point](operations.md#restore-points) of the files a turn began with, and
`files_point_reason`, why it has none. Both are empty for every turn the database
already holds, and for every turn while restore points are off. The revision changes
only the catalog. It waits at most five seconds for the table's lock and fails
without a change when it cannot get it; apply it again. The control plane being
replaced serves on it. The downgrade drops both columns. The saved states then stay
in their sandboxes, unused, until those are deleted.

### Restored files are recorded

`0188_file_restores` adds a table with each request to put a chat's files back. The
control plane being replaced serves on the revision. The revision waits at most five
seconds for its locks on `agent_sandboxes` and `agent_jobs` and fails without a
change when it cannot get them; apply it again. The downgrade drops the table.

### Repeated sends of a message that is gone

`0177_spent_message_keys` adds a table with the `Idempotency-Key` of each message
that a running turn took or that its owner deleted. A repeated send is then
answered with that turn, or refused with 409 for a deleted message, where it made
a second message before. The table starts empty, so sending a message again that
was taken or deleted before the upgrade still makes a new one. The control plane
being replaced serves on the revision. The revision waits at most five seconds
for its locks on `agent_threads` and `agent_jobs` and fails without a change when
it cannot get them; apply it again. The downgrade drops the table.

### Hosts say when they are short of storage

`0178_new_sandbox_error` adds a nullable column to `agent_runner_hosts` for why a
host takes no turn that needs a new sandbox. The control plane being replaced
serves on the revision. The revision waits at most five seconds for its lock and
fails without a change when it cannot get it; apply it again. The downgrade drops
the column.

A host below its **Free disk to keep** no longer restores a paused
chat, which it did before. With a single server such a chat waits until storage is
free or the reserve is lowered.

Hosts and the control plane can be updated in either order. A host of the earlier
release does not report the state, so until it is updated it still claims a turn
for a new sandbox and hands it back.

### Servers keep which scripts and actions ran

An update of a server no longer makes it forget which manual actions ran, and
which chats ran the `setup_script` they were started with. The script is now
recorded inside the chat's sandbox, so a restore or a move to another server
keeps the record too. The receipts of actions are kept in `environment-actions`
under `AGENT_HOST_STATE_ROOT`.

- The update to this release still forgets the earlier ones. Such a script runs
  once more in its chat's next turn, as after every update before.
- There is nothing to prepare. Docker creates the directory, and the sandbox
  manager runs as root, so it can also write to one that another user owns. With
  an earlier Compose file a server keeps forgetting its actions.
- A sandbox's receipts are deleted with the sandbox. The previous release does
  not delete them: if a managed server goes back to it, remove
  `environment-actions` before you release the server. Otherwise the release
  stops with `orphan_state_present`. Nothing is lost, but the server stays leased
  until you remove the directory and retry the release.

### Environment tests and prebuilds get the size set for sandboxes

The container of an environment test or a prebuild now gets the CPU, memory and
disk set for new sandboxes on its server
([Sandbox settings](operations.md#sandbox-settings)). Earlier releases gave it the
default size. Where a server's sandboxes are smaller than that, an install script
that needs more now fails in the test or the prebuild, as it already does in a
chat that runs it. A chat that starts from an installation snapshot does not run
it, and works until a new snapshot is needed. Raise the setting, or make the
script need less. With the default settings nothing changes.

### Environment tests and prebuilds follow the repository size limit

An environment test or a prebuild now imports a repository up to the size of
**Largest repository** in Admin ([Sandbox settings](operations.md#sandbox-settings)), as
a chat's first turn does. Earlier releases used the server's own
`AGENT_SOURCE_IMPORT_MAX_MIB`. Where Admin's limit is the higher one, a test or a
prebuild that failed for its repository's size now works. Where it is the lower
one, a larger repository now fails there as it does in a chat.

### Copies of owners' model keys are deleted

A model key that a sandbox used was also kept as an encrypted copy in
`agent_model_connection_scan_keys`, even after its owner replaced the key or
deleted the connection. Nothing read the copies. They are no longer made, and
`0179_delete_model_key_copies` deletes the ones that exist. This is permanent:
the downgrade changes nothing.

The revision locks only the rows it deletes, which no request needs. It waits at
most five seconds for each lock and fails without a change when it cannot get
one; apply it again. The control plane being replaced serves on it until its
replacement does, but still makes copies in that time.
[`0198_drop_unused_tables`](#two-unused-tables-and-four-unused-columns-are-dropped)
deletes those with the table.

Database backups made before the upgrade still hold the copies.

### The page after GitHub or GitLab knows whether it was saved

`0180_oauth_state_saved` adds a nullable column to `agent_oauth_states` for when
the connection of an authorization was stored. The control plane being replaced
serves on the revision. The revision waits at most five seconds for its lock and
fails without a change when it cannot get it; apply it again. The downgrade drops
the column.

### A turn on an owner's own subscription waits for the sign-in

A turn whose agent is not signed in to its owner's subscription no longer fails at
once: it waits up to 15 minutes for the owner to sign in in the chat's Terminal,
then goes on by itself ([Bring your own
subscription](operations.md#bring-your-own-subscription)). It keeps its place on
the host while it waits.

`0181_sign_in_wait` adds a column to `agent_attempts` that says so. The control
plane being replaced serves on the revision. The revision waits at most five
seconds for its lock and fails without a change when it cannot get it; apply it
again. The downgrade drops the column.

Hosts and the control plane can be updated in either order. Until both run this
release, such a turn fails at once without the sign-in, as before.

### A sign-in made before a task holds a slot of its host

An owner can sign in to Codex, Grok Build or Muse Code before sending a task, in a
sandbox of its own ([Bring your own
subscription](operations.md#bring-your-own-subscription)). It holds one of the
host's slots while it lasts.

`0182_sign_in_slots` adds the empty table `agent_sign_in_slots`, which locks
nothing. The control plane being replaced serves on the revision. The downgrade
drops the table.

### A kept sign-in records when it was made

`0183_kept_login_signed_in_at` adds a column to `agent_subscription_logins` for
when the owner last signed in to the agent or forgot the sign-in, and fills it
from `updated_at`. The control plane being replaced serves on the revision. The
downgrade drops the column.

### A changed model connection no longer ends the chats running on it

A new key, a disabled or deleted connection, and ended Agent access close the
agent processes that run on it. A chat whose turn was running then was lost for
good. The turn is now stopped first and its process closed when it has ended
([model connections](operations.md#owner-model-connections)).

`0184_residency_ends` adds three nullable columns: when a residency ends, and which
one that is, to `agent_thread_sandbox_memberships`, and why a turn was stopped, to
`agent_jobs`. It also adds an index over the marked residencies, none of which exist
yet. The control plane being replaced serves on the revision. The revision waits at
most five seconds for each lock and fails without a change when it cannot get it;
apply it again. The downgrade drops the columns.

Hosts and the control plane can be updated in either order. Until a host runs this
release, a turn that is only starting at such a change can still lose its chat.

### Ending an account's work reports a server that does not answer

A server whose address is refused no longer counts as done when an account loses
its access. The account's cleanup waits for it, and the operator is
told after ten minutes ([stopping an account's
work](local-accounts.md#stopping-an-accounts-work)).

`0190_termination_reported` adds a nullable column to
`agent_local_access_terminations`. The control plane being replaced serves on the
revision. The downgrade drops the column.

### Replacements record that their Host moved in

Erasures now wait for a server that a move left with a copy of a Host's files, and
`compute_rotation_copy_kept` names it once a day
([node replacement](operations-compute.md#automatic-cloudlab-node-replacement)).
The replacement of a finished move is no such copy: the acquisition of that server
records `host_moved_in`.

`0191_host_moved_in` sets that record for earlier moves: for a replacement on which
a Host of the pool runs, and for one that its move's record names as the Host's new
server. It changes one row for each finished move and waits at most five seconds for
each row's lock. The control plane being replaced serves on the revision. The
downgrade removes the record.

One case cannot be told from a copy, and stays without the record: a finished move
whose Host was removed from the pool and whose old server's records are gone too. The
same holds for a move that the control plane being replaced finishes after the
migration, once its Host is removed. The erasure and the alert then name a server
that may be healthy. **Do not delete it before you have looked at it.** Sign in to it
over SSH and look for a file `.deployed-sha` in its deployment directory, and for
running Docker:

- With the file, and with Docker running since before you looked, a Host ran there and
  the server is no copy. Set the record, with the server's id. Erasures and alerts then
  leave the server out:

  ```sql
  UPDATE agent_compute_operations
     SET result = result || '{"host_moved_in": true}'
   WHERE kind = 'acquire' AND allocation_id = '<server id>';
  ```

- Without the file, no Host ever ran there, and the server has a copy. Go on as
  described for a replacement that is kept.
- With the file but with Docker stopped, a move may have gone back from this server.
  Treat it as a copy, unless you know that you stopped Docker yourself.

### An unreadable `AGENT_EGRESS_PROTECTED_CIDRS` stops the start

The control plane and its relays do not start when `AGENT_EGRESS_PROTECTED_CIDRS`
holds anything but valid IPv4 blocks, such as `10.0.0.0/33` or an IPv6 block. They used to
start and refuse every model provider, MCP server and alert webhook. `deploy.sh`
names the value and stops before it migrates the database.

Check the value before you update, on the control-plane machine, in the
deployment's directory. The command works on an earlier release too, and changes
nothing:

```bash
AGENT_DEPLOYMENT_SHA="$(cat .deployed-sha)" docker compose -p <project> \
  $([ -f .env ] && echo --env-file .env) \
  -f deploy/control-plane/docker-compose.yml run --rm --no-deps control-plane \
  python -c 'import ipaddress, os, re
for block in re.split(r"[\s,]+", os.environ.get("AGENT_EGRESS_PROTECTED_CIDRS", "")):
    if block: print(block, flush=True); ipaddress.IPv4Network(block)'
```

It prints each block. An error follows the first block it cannot read. If your
deployment has a private Compose override, add it with a second `-f`.

### Host settings that never applied are gone

`AGENT_SANDBOX_RUNTIME`, `AGENT_SANDBOX_UID`, `AGENT_SANDBOX_GID`,
`AGENT_SANDBOX_HOME`, `AGENT_SANDBOX_DOCKER`, `AGENT_SANDBOX_EXTRA_ARGS`,
`AGENT_SANDBOX_ALLOW_UNISOLATED` and `AGENT_RUNNER_VERSION` were documented for a
host, but its Compose file never passed them on, so they had no effect. Delete
these lines from a host's `.env`. `AGENT_SANDBOX_BACKEND` alone chooses the
sandboxes' runtime, as before. Its value `process`, with which no host could
start, is gone.

### `AGENT_WEB_VARIANT` is gone

A release has one web image, and the release scripts now find it by its role.
Delete `AGENT_WEB_VARIANT` from the control plane's `.env`. A downstream
deployer may still pass `--variant` to `deploy/release/release_env.py`; the
option has no effect.

### Requests that span the upgrade

The control plane no longer reads the forms of these requests that earlier
releases sent or issued, so each is refused once around the upgrade. None of
them changes stored data.

- **Sign-in.** A browser tab that loaded the web app before the upgrade names
  the account in a field the control plane no longer reads, so its sign-in is
  refused with 422 until the page is reloaded.
- **Retries.** A new conversation or message retried with the same
  `Idempotency-Key` across the upgrade is refused with 409, the answer to a key
  reused for different content. The first send was accepted and stands.
- **Next pages.** A next-page cursor of the conversation list or of a
  conversation search issued before the upgrade is refused. Loading the list
  again starts from its first page.

### The tunnel firewall on the control-plane machine

Server setup installs the `ip cloud_agent_tunnels` firewall table on the
control-plane machine before it authorizes any tunnel key
([Automatic setup](operations-compute.md#automatic-setup)). A machine whose
setups were all prepared by earlier builds has no table until a setup is
prepared there again. After upgrading, prepare one, then check that
`sudo nft list table ip cloud_agent_tunnels` shows the table.

### Tunnel accounts end a lost host's session

The sshd policy of every tunnel account on the control-plane machine now has
these two lines:

```text
    ClientAliveInterval 15
    ClientAliveCountMax 3
```

Without them, sshd keeps the session of a host that lost its network, and with
it the host's reverse port, until TCP gives up. That can take more than two
hours, and until then every new tunnel from the host is refused and the host is
offline.

Preparing a server setup writes the policy of that setup's accounts only. For
each account of an earlier setup, and each one authorized by hand:

1. Add the two lines to its `Match User` block, above any `Match all`. Automatic
   setup keeps one file per account,
   `/etc/ssh/sshd_config.d/00-cloud-agent-tunnels-<account>.conf`; the block of
   an account made by hand is where you put it.
2. Run `sudo sshd -t`. Go on only if it prints nothing.
3. Check that
   `sudo sshd -T -C user=<account>,host=localhost,addr=127.0.0.1 | grep clientalive`
   shows `15` and `3`. Other values come from a `Match` block that sshd reads
   earlier. A higher number may stay. `0` turns the check off: remove it or
   raise it. Server setup refuses a `0` and names these two settings.
4. Reload sshd with `sudo systemctl reload ssh` (`sshd` on some systems). Open
   sessions stay open and keep the old policy.
5. Reconnect the tunnels of each host. Deploying a host does this only when its
   tunnel image or configuration changed, so restart them yourself, one host at a
   time and only while no turn runs on it. A tunnel can come back with another
   address, and a sandbox that is already running can then lose its models, its
   MCP servers and `git` until its next turn.

   Drain the host with
   [`host_fence`](deployment-reliability.md#reaching-the-fence-without-a-credential),
   as in step 1 of
   [Applying migrations that are not backwards-compatible](operations.md#applying-migrations-that-are-not-backwards-compatible),
   and wait until `host_fence snapshot` shows it `draining` with `slots_used` at
   0. Then, on the host, where `<project>` is the `COMPOSE_PROJECT` in its `.env`:

   ```bash
   docker restart <project>-control-plane-tunnel-1 <project>-mcp-tunnel-1 <project>-model-tunnel-1
   ```

   Add `<project>-github-tunnel-1` on a host that has the GitHub relay's tunnel.
   The host is out of reach for a few seconds, and files and terminals answer 503
   in the meantime.
6. On the control-plane machine, `ps -u <account> -o lstart,args` lists an
   account's session with its start time, which must be later than the reload.
   The accounts are the user names in the host's `AGENT_*_TUNNEL_SSH_DESTINATION`
   values. Then end the drain with `host_fence undrain` and check in
   **Admin → Servers** that the host is online.

### The edge starts nginx with more connections

The `edge` service now has a `command` that starts nginx with 8,192 connections
per worker in place of 1,024, and `ulimits` of 65,536 open files. An open page
holds an event stream, which takes two connections.

- With the shipped edge there is nothing to do. The deployment replaces its
  container once.
- A file named by `AGENT_EDGE_CONFIG_FILE` keeps working as it is, relative
  `include` lines among them, and gets the new limit.
- A Compose override that sets `command` for `edge` keeps its own start, and with
  it the old limit. Set `worker_connections` there.
- An override that sets only `entrypoint` must now set `command` too: Compose
  appends the new `command` to it, and nginx then does not start. An entrypoint
  that ends in `exec "$@"` needs no change and gets the new limit.
- Where `/etc/nginx` cannot be written, as with `read_only: true` or another
  `user`, nginx starts with the image's 1,024 connections and the log says so.
- A proxy of your own in the edge's place needs the same room: two connections
  and two open files for each open page.

### Archive reads name an exact object version

The control plane now signs a checkpoint restore or an environment snapshot
read only at the object version its receipt recorded, and a checkpoint only
under its own sandbox's key. A host reports a version for every object it
writes, because writes are signed only while bucket versioning is on, so no
current row lacks one. A checkpoint or snapshot row recorded without a version
can no longer be read: a checkpoint's restore is refused until the group is
marked lost, and a snapshot is reported unavailable. To find any, before
upgrading:

```sql
SELECT count(*) FROM agent_sandbox_checkpoints WHERE object_version_id IS NULL;
SELECT count(*) FROM agent_environment_snapshots
 WHERE state = 'ready' AND object_version_id IS NULL;
```

Archive storage requires bucket versioning: as before this release, the control
plane signs no archive write to a bucket without it, and a host now also
refuses a checkpoint upload that returns no version.

### Two routes take a larger body at the edge

The edge accepted at most 1 MiB for a file saved through the API and for a server
setup entered by hand, which refused large files and every release bundle. These
two locations now have their own limits, and the locations for attachments and
profile pictures keep theirs:

- `/api/v1/jobs/<job>/files`: 13 MiB.
- `/api/v1/admin/compute-deployment-profiles`: 16 MiB.

The sign-in is checked before the body is read: `auth_request` asks
`POST /v1/session/file-save-access` or
`POST /v1/admin/compute-deployment-profiles/access`, which answer `204`,
`401`, `403` or `409`. The first is also asked for an attachment and a profile
picture. A new edge in front of the earlier control plane answers these four paths
with `503` until the control plane is replaced.

- With the shipped edge there is nothing to do.
- A file named by `AGENT_EDGE_CONFIG_FILE` and a proxy of your own keep their
  limits, and refuse what they refused before. To accept the larger bodies, copy
  both locations from `deploy/control-plane/edge.nginx.conf` together with the
  locations and the `map` and `limit_conn_zone` lines they name. Do not raise a
  limit without the check. Answer `404` to requests from outside for the two
  addresses the check uses. Copy the locations for attachments and profile pictures
  too, so that the sign-in is checked before their body is read.
- The API takes at most 16 MiB for a server setup, so a release bundle of up to
  about 11 MiB.

### An announcement is not sent twice

`0199_announcement_request_key` adds `agent_local_broadcasts.request_key`, with a
unique index. It is empty for the messages the database already holds. The table has
one row for each announcement, so the index is built at once, and the revision waits
at most five seconds for the table's lock. The downgrade drops the column, and
with it the protection of a send that is repeated.

The same revision adds `sent_count`, `failed_count` and `skipped_count`, and counts the
recipients of every finished announcement once (about 3 s for 20 announcements to 100,000
accounts each). The control plane being replaced serves on the new schema. Counts it does
not store are counted when they are read.

### Turns record when their steps began

`0192_trajectory_times` adds `agent_job_events.occurred_at`, `started_at` on
`agent_tool_call_resources` and `agent_process_observations`, and
`agent_attempts.deployment_sha`. They are empty for every row the database already
holds, since those times were never kept. The revision changes only the catalog and
waits at most five seconds for each table's lock. The control plane being replaced
serves on it. The downgrade drops the columns, and the recorded times with them.

Update the control plane first, then the hosts. The older control plane refuses the
resource report of an updated host, so the turns that end in between keep no
tool calls' times or resources and no processes. The turns themselves are not
affected.

### Server settings and compute defaults get a revision

`0196_configuration_revisions` adds `host_settings_revision` and
`compute_defaults_revision` on `agent_runner_policy` and `settings_revision` on
`agent_runner_hosts`, 0 for every row. The revision changes only the catalog and
waits at most five seconds for each table's lock. The control plane being replaced
serves on it, and what it saves meanwhile raises none of the three. On each of its
database connections, the first claim of an environment test or prebuild after the
migration can fail once with `InvalidCachedStatementError`, and so can the step that
binds a new compute server to its node. The server asks again, and the step is
tried again from there. The downgrade drops the columns.

### Sign-ups through the sign-in provider have their own limits

New accounts made through the sign-in provider no longer count against the limits
of email and phone sign-up, but against **Provider sign-ups per address** (50 an
hour) and **Provider sign-ups per address, daily** (100). The defaults assume a
provider that limits who gets an account there. If anyone can make one, lower both
under **Admin → Settings**.

### Two unused tables and four unused columns are dropped

`0198_drop_unused_tables` drops what nothing reads:

- `agent_native_session_edges`, one row for each Fork made by a control plane
  built before commit `3318658e5`. `agent_session_forks` still says from which
  native session each Fork came;
- `agent_model_connection_scan_keys`, which held the
  [copies of owners' model keys](#copies-of-owners-model-keys-are-deleted);
- `goal_repair_round`, `goal_report_evidence` and `goal_report_digest` of
  `agent_jobs`, and `slot_policy` of `agent_cloudlab_autoscaling_policy`.

The rows and values are deleted for good. The downgrade puts the tables and the
columns back, empty.

A control plane built before commit `3318658e5` still writes to them, so it
cannot serve on this revision. When replacing one, stop its writers before
applying the revision, as
[applying migrations that are not backwards-compatible](operations.md#applying-migrations-that-are-not-backwards-compatible)
describes. A later one serves on it until its replacement does. Right after the
revision, the first read of the autoscaling settings can fail, about once in each
process, and works when repeated. An autoscaling pass reads them, and so do the
Admin pages when they show the settings, save them, or list the saved setups.

The revision changes only the catalog and locks one table in use at a time. It
waits at most five seconds for each lock. When it cannot get one it fails, and
what it dropped until then stays dropped; the running control plane serves in
that state too. Apply it again to drop the rest.

### One save for several parts of the configuration

`0201_settings_revision_start` starts the `settings_revision` of every server at
a number of its own, a million apart, so that a server added again under an
earlier name never repeats that server's revisions. It writes each row of
`agent_runner_hosts` once and waits at most five seconds for the table's lock.
The downgrade restores the default 0 and keeps the revisions, and a later upgrade
starts above every number in the rows and the audit records.

`0211_lease_revision` adds `policy_revision` to `agent_compute_allocations` and
starts it in the same way. It writes each row of the table once and waits at most
five seconds for its lock. On each database connection of the control plane being
replaced, one read of the servers after the migration can fail with
`InvalidCachedStatementError`. The worker and the Servers page read again. The
downgrade drops the column. While the release before runs beside this one, or
after a rollback, a lease saved there does not raise `policy_revision`, so a
save reviewed before it can replace that change without a conflict.

`0212_account_address` adds `entered_for` to `agent_compute_connections`: the
CloudLab API address that an account's token was entered for, and the only one it
is [sent to](operations-compute.md#the-cloudlab-api-endpoint). Existing accounts
get the address in effect, saved by hand or imported from
`AGENT_CLOUDLAB_API_URL`, so they need nothing. If CloudLab is off during the
migration, its accounts need their tokens again once it has an address. So does
an account that the release before adds while it runs beside this one, or after a
rollback. A token that the release before replaces keeps the address of the
earlier one: change the **API address** only once no control plane of that
release runs. `reported_address` is the address for which administrators were
told that an account needs its token. The migration writes each account once and
waits at most five seconds for the table's lock. On each database connection of
the control plane being replaced, one read of the accounts after it can fail with
`InvalidCachedStatementError`. The downgrade drops both columns, and a later
upgrade takes the address in effect at that time for every account. After it,
enter the token again of each account whose token is for another address: its
page no longer says so.

`0214_github_token_address` adds `connected_to` to `agent_github_accounts`: the
GitHub API address that was set when the user connected. After a change of the
address their token [is not used](operations.md#who-may-run-a-job-against-which-repository)
until they connect again. Existing connections get the address in effect, whether
it was saved by hand, imported from `AGENT_GITHUB_API` or is the default, so
nobody has to connect again. So does a first connection that the release before
makes while it runs beside this one, or after a rollback. When a user connects
again there, that release leaves `connected_to` as it is, so change the address
only once no control plane of that release runs. The migration writes no row and
waits at most five seconds for the table's lock. The downgrade drops the column.

A setting returned to its default is no longer stored, so it follows the default
of a later release, also when the stored value already was the default. After a
rollback, an earlier release cannot refresh the MCP directory while the **MCP
registry URL** is not stored: save an address there.

A save of the application settings is refused with 409 only when one of the same
settings was changed since the review. Before, any save in between refused it.

`0206_configuration_history_index` indexes the audit records that the history of
the configuration reads. It changes no row, and the control plane being replaced
serves on it and goes on writing while the index is built. After an interrupted
build, run the migration again. The downgrade drops the index.

### The sign-up domains are a setting

The domains whose people need no approval have moved from **Users → Sign-up
rules** to **Settings → Sign-in**, where they show while the approval policy is
`domains`. Whom they let in has not changed. `0213_sign_up_domains_setting` copies
them from their table into the setting `accounts.signup_domains`. It waits at most
five seconds each for the locks of `agent_settings` and
`agent_local_signup_domains`, and holds both until it ends.

The control plane being replaced serves on it. It goes on reading and writing the
table, and triggers write each change of the table into the setting and each
change of the setting into the table, in the same transaction. A domain that is
added on the old page during the update therefore counts in both releases, and the
Audit log records it as before. A save of the settings that was reviewed before
such a change is refused once, and has to be reviewed again. After a rollback, the
earlier release finds in the table every domain that was saved in the setting. The
downgrade removes the triggers and changes no domain. The earlier release ignores
the setting, and the next upgrade writes it from the table. Stop the control plane
of this release before the downgrade: afterwards it no longer sees what the earlier
one changes.

From this release on, the Audit log has a change of the domains as a change of
settings, with the domains that were added and removed. Earlier records stay. The
routes under `/v1/admin/accounts/signup-domains` still answer, and give `settings`
as `created_by` of a domain that was added in the settings. Every named
administrator token can read the domains now, since it can read the settings.

### Servers keep 5 GiB free for new sandboxes

The default of **Free disk to keep** rises from 1024 to 5120 MiB.
Once a server runs this release, it takes no new chats while its sandbox storage
has less than that free, unless a value was saved for it or for all servers.
Chats whose sandbox it already holds go on. The Servers page gives the reason on
its row, and it logs `agent_host_storage_low`.

Before upgrading, look at the **Storage** column of the Servers page. On a server
with less free space, delete the images of earlier releases, or save a lower
reserve in the
[sandbox settings](configuration.md#sandbox-settings-from-the-admin-pages), for
that server or for all. Host Compose now also passes
`AGENT_STORAGE_MIN_AVAILABLE_MIB` to the runner, which it did not before. Like the
other values there, it counts until the server's first report. A first report of
1024 is taken for the old default and not saved.

### Attempts name why they went back to the queue

`0193_release_reason` adds `agent_attempts.release_reason`, by which a claim now
counts how often a turn went back to the queue because its sandbox manager was
away. It is empty for every row the database already holds, and for an attempt that
the control plane being replaced still releases. The reason of those is read from
their events, so turns that wait during the upgrade, or after a rollback, are tried
again as before. The revision changes only the catalog and waits at most five
seconds for the table's lock. The control plane being replaced serves on it. The
downgrade drops the column, and the events keep the reasons.

### Tables for the trajectories of turns

`0194_trajectory` adds `agent_records` and `agent_spans`, both empty. The revision
waits at most five seconds for the lock of `agent_attempts`, and the control plane
being replaced serves on it. The downgrade drops both tables.

The control plane fills them as turns run, beside the events and the resource
reports it stores as before. A worker fills them for the turns that have ended,
those from before the update included, newest first: up to about 10,000 events every
15 seconds, and one attempt per transaction. They take about as much space as the
events of the same turns, so have that much free before the update. A turn that
cannot be converted is logged as `agent_trajectory_conversion_failed` and left as it
is until the control plane starts again.

The measurements in a run's details, the time its tools took, and the resources of a
run in Admin read the new tables. For a turn from before the update they stay empty
until the worker has come to it, and so they do for one that runs during the update
until it has ended.

`0205_record_notes_index` indexes the notes in `agent_records`, which a page of a
conversation looks up by span. It changes no row. The index is built `CONCURRENTLY`:
records go on being written, and the build waits for the transactions already
running to finish. When it is interrupted, apply the revision again, which drops the
invalid index and builds it anew. The control plane being replaced serves on it, and
the downgrade drops the index.

### A chat leaves a server that could not make its sandbox

`0195_forget_unused_sandbox` replaces the function of the trigger that keeps
`agent_sandbox_events` append-only. The control plane may now remove a sandbox that no
turn ever got, together with the events that triggers wrote for it, so that any
server can take the chat. Before, the chat stayed with the server that could not make
the sandbox. The revision changes no row and locks no table. The control plane being
replaced serves on it. The downgrade restores the function as it was, and refuses
nothing.

### Hosts report whether their loops work

`0197_host_loops` adds the column `agent_runner_hosts.host_loops`, empty at first.
It rewrites no row and waits at most five seconds for the table's lock. The control
plane being replaced serves on it. The downgrade drops the column, and the next
heartbeats fill it again after another upgrade.

Update the control plane and the hosts in either order. An older control plane
ignores the report, and an older host sends none, so its loops are missing from
the [metrics](deployment-reliability.md#the-loops-of-a-host) until it is updated.

Copy the two new sample alerts, `CloudAgentHostSilent` and
`CloudAgentHostLoopFailing`, from `deploy/monitoring/prometheus-alerts.yml`. If a
host goes back to a release without the report, its stored times stay and grow
old, and the second alert fires. Clear them on the control plane's database:

```sql
UPDATE agent_runner_hosts SET host_loops = '{}' WHERE host = '<host>';
```

### Settlements say how the turn ends

`0200_settled_outcome` adds `agent_jobs.settled_outcome`, by which a turn whose
host is lost between the settlement and the `finish` ends as its host had decided.
Before, it failed. The column is empty for every row the database already holds.
Hosts and the control plane can be updated in either order. A host of the release
before sends no outcome, and a control plane of the release before does not read
one, so with either of them such a turn fails as it did. The revision changes only
the catalog and waits at most five seconds for the table's lock. The control plane
being replaced serves on it. The downgrade drops the column.

### Token counts and times come from the trajectories

`0202_attempt_totals` adds `agent_attempt_totals`, empty. The revision waits at most
five seconds for the lock of `agent_attempts`, and the control plane being replaced
serves on it. The downgrade drops the table.

The token counts on the Usage pages, in Context and in Admin, and a run's times in
Admin are now read from the tables of the entry above. The counts of a turn from
before the update are missing until the worker has come to it, so the Usage pages
show less at first. Some figures of earlier turns change a little: times are those
the host read, not those at which the control plane stored an event, and an output
of 0 tokens beside a text shows as unknown everywhere.

`GET /v1/jobs/{id}/usage` and the usage in a run's admin detail name the whole
input `prompt_tokens`, which was `normalized_input_tokens`. `GET
/v1/jobs/{id}/thread/stats` returns only turns, tokens, the uncached input, the
cache hit ratio and the output rate.

### Models are set up on the provider account an owner linked

`0203_linked_model_accounts` adds `identity_key` and `connection_id` to
`agent_model_account_handles`: the account at the model provider that a handle stands
for, and the connection its last setup saved. Both are empty for a handle the database
already holds, until its owner next sets up models or links an account. It also adds
`owner_proven` to `agent_local_login_identities`, which is false for a link that a
model setup made, until the owner signs in with it. Every link the database already
holds counts as proven. The revision rewrites no row. It waits at most five seconds
for the lock of each table and fails without a change when it cannot get one; apply it
again. The control plane being replaced serves on it. The downgrade drops the columns:
an owner with a linked account then sets up models on the account their handle stands
for, whichever that is.

### Conversations, commands and Context are read from the trajectories

The web app reads the steps of a conversation, its commands and file activity, and its
Context from `agent_records` and `agent_spans`.

`0208_context_totals` adds columns to `agent_attempts`, `agent_spans` and
`agent_attempt_totals`, and rewrites no row. It waits at most five seconds for the
lock of each table. The control plane being replaced serves on it, and the downgrade
drops the columns.

A worker then makes the logs of all ended turns again, newest first, as in the entry on
[their tables](#tables-for-the-trajectories-of-turns). Until it has come to a turn:

- A turn from before `0194_trajectory` shows its prompt and its reply, and no steps,
  commands or files. One that runs during that update gets them after its end.
- Context and Context insights count the sizes that a turn's model reported, and none
  of its texts.
- Run details do not list the commands that a turn left running.

Load pages again that were open during the update: the reads they make are gone. These
are `GET /v1/jobs/{id}/thread/events`, `GET /v1/jobs/{id}/events`, `GET
/v1/jobs/{id}/stream` and `POST /v1/jobs/trajectory-telemetry`, and with
them `attempt_telemetry` in a turn's row. An API client reads `GET
/v1/jobs/{id}/thread/trajectory`, `GET /v1/jobs/{id}/trajectory/stream`
and `GET /v1/jobs/{id}/attempts/{attempt_id}/records` instead ([web
app](web-sidebar.md#conversation-history-api)). A proxy of your own must pass
`/api/v1/jobs/<job>/trajectory/stream` unbuffered ([the
edge](operations.md#the-edge-and-request-logs)).

`GET /v1/jobs/{id}/thread/context/commands` and `GET
/v1/jobs/{id}/thread/files/operations` name a call by `span_id`, its attempt and
its number there, which was its call and event ids. The coverage of `GET
/v1/jobs/{id}/thread/files` counts calls, which were events. Context, Context
insights and commands answer 503 with `read_timed_out` when a read takes longer than
ten seconds.

Some figures of earlier turns change:

- A background command lasts until its work ended, and one with no recorded end reads
  **Left running**. A command that was stopped reads **Stopped** and does not count as
  failed. The commands of agents that speak ACP are listed, and the lines of very long
  edits are counted.
- A model request is one answer of the agent, so a report that was repeated no longer
  counts as a second request, and an answer that was cut before its size was told is not
  counted. A request's own answer is no longer among what it carried. The time of a
  request goes up to the start of the next one.

`agent_attempt_context_profiles` is no longer read or written, and a later revision
drops it.

### The control plane takes logs that hosts write

A host can upload the records of its turn's log to `POST
/v1/agent/worker/jobs/<job>/records`. The hosts of this release do not do so yet: they
upload events and resource reports as before, and the control plane makes the records
of them. The hosts of a later release write their logs themselves, so update the
control plane to this release before you update a host past it.

`0210_host_records` adds `agent_attempts.uploads`, and `source_attempt_id` and
`source_span` with an index to `agent_thread_messages`. It rewrites no row and
waits at most five seconds for the lock of each table. The index is built
`CONCURRENTLY`, so that messages can be added meanwhile. If the build is
interrupted, run the migration again. The control plane being replaced serves on
it. The downgrade drops the columns.

### A check before the old events can go

A later release deletes the events and resource reports that logs were made of
before hosts wrote them. This command makes each of those logs again and compares it
with the stored one:

```bash
docker exec <project>-control-plane-1 python -m cloud_agent.deployment.check_trajectories
```

It changes nothing and can run beside the control plane. It also looks for each value of
an event or a report in the log. For a log that differs it prints the attempt with the
spans and the fields, but not what they say. The last line has the sums. The status is 1
if a log differs, is still to be made or is of a turn that still runs. Then the events
are needed, so report it before you update to the release that deletes them.

After the update the control plane makes the logs of earlier turns again, in the
background. They then have some values that were left out, such as the model that a
Codex subagent was started with. Until that is done, the command counts these logs as
still to be made.

### Hosts write the logs of their turns

A host now writes the records of its turns' logs itself and uploads them to `POST
/v1/agent/worker/jobs/<job>/records`. Before, it uploaded events and resource
reports, and the control plane made the records of them. It still does for a host of
the release before.

**Update the control plane first** to a release that [takes these
logs](#the-control-plane-takes-logs-that-hosts-write). An older one answers the claim
of an updated host with 422, so that host runs no turn until the control plane is
updated. Before you take the control plane back past that release, take the hosts back.

`agent_job_events`, `agent_attempt_resources`, `agent_tool_call_resources` and
`agent_process_observations` get no rows for a turn whose host writes its log. A
query of your own on them reads `agent_records` and `agent_spans` instead ([what
attempts record](database-schema.md#what-attempts-record)).

In a runner's log, uploads that were refused or could not be drained have the
operations `record_retry` and `record_drain`, which were `event_retry` and
`event_drain`.

### The control plane decides whether a turn is tried again

A host that could not start a turn now asks the control plane whether the turn
[goes back to the queue](runner-lease-troubleshooting.md#whether-a-turn-that-could-not-start-is-tried-again),
with `POST /v1/agent/worker/jobs/<job>/start-failed`. Before, the host decided. How
often a turn is tried and how long it waits stay the same, and there is no
migration.

Hosts and the control plane can be updated in either order. A host of the release
before does not ask. It decides by `attempt_no`, `unserved_attempts` and
`unserved_seconds` of its claim, and its release names the wait in
`retry_after_seconds`, which the control plane still follows. A control plane of
the release before answers the question with 404, and the host then decides by the
same rules (`turn/earlier_retry_rules.py`).

The release after this one can drop that module, `unserved_attempts`,
`unserved_seconds` and `retry_after_seconds`. Before it is deployed, every host has
to run this release. An older one would return a turn to the queue for as long as
its sandbox manager is away, without an end.

### Startups are read through indexes

`0204_startup_indexes` adds an index on `agent_attempts` and two partial ones on
`agent_spans`, by which the admin routes find the startups of a period and their
stages. It changes no row. Every index is built `CONCURRENTLY`: writes go on, and
each build waits for the transactions already running to finish. The two on
`agent_spans` read that table, which can take minutes. When the revision is
interrupted, apply it again, which drops an invalid index and builds it anew. The
control plane being replaced serves on this revision, and the downgrade drops the
three.

### Two account commands have new names

`python -m cloud_agent.accounts.bootstrap_admin` is now
`python -m cloud_agent.deployment.bootstrap_admin`, and
`python -m cloud_agent.accounts.import_accounts` is now
`python -m cloud_agent.deployment.import_accounts`. The old names are gone. The
arguments, the output and what each writes are the same. No deployment script of
this repository runs either; change the name in your own scripts.

### Measurement no longer times startups

Every turn records [the stages of its startup](operations.md#the-stages-of-every-startup),
which **Admin → Measurements** shows under **Startup**. What **Turn on** collects
is about terminals and files only. The startup samples that earlier releases
stored stay in the list of **Terminals and files**.

- **Collection that is on at the upgrade** goes on with the terminals or files it
  names, and goes on naming startup too. If it names startup alone, the control
  plane turns it off when it starts, with the reason *every turn records its own
  startup*.
- **A static run** (`AGENT_OPERATION_PROFILING_RUN`) can go on naming
  `attempt.startup`, for which nothing is collected.
- **Hosts and the control plane** can be updated in either order. A host of the
  release before goes on sending the startups that it measures, and the updated
  control plane keeps none of them. An updated host sends none.
- **An Admin page from before the upgrade** that asks to measure startup is
  refused with 422, until it has been reloaded.

### Owners choose their companion

`0209_chosen_companion` adds the empty column `companion` to
`agent_user_profiles`. An account whose owner has not chosen keeps the companion
it had. Adding the column changes no row and takes the table's lock for a moment;
a revision that cannot have it within five seconds fails with nothing changed, and
can be applied again. The control plane being replaced serves on this revision.
The downgrade drops the column and every choice in it.

### One background loop starts the next turns

One loop does the work of three, so names changed that your own alerts, dashboards
or log searches may use. The rules and the dashboard in `deploy/monitoring` name none
of them.

- In the metrics of the background loops, the label `loop` has the value
  `conversation_advance_task` in place of `goal_wakeup_maintenance_task`,
  `goal_scheduling_maintenance_task` and `pending_message_maintenance_task`.
- The log events `agent_conversation_advance_failed` and
  `agent_conversation_advance_timeout` replace those that began with
  `agent_goal_wakeup_maintenance` and `agent_pending_message_maintenance`. The events
  that begin with `agent_goal_scheduling_maintenance` keep their names.

### Three admin routes for settings are gone

The admin pages stopped using them. A script of yours that calls one with
`ADMIN_TOKEN` or a named token uses `/v1/admin/configuration` instead:

- **`PUT /v1/admin/host-settings`:** `PUT` with the document `servers`, as in
  [the example](operations.md#sandbox-settings).
- **`GET /v1/admin/sandbox-archive-settings`:** `GET`, where a value is at
  `documents["sandbox-archive"].settings.<key>.value`. `s3_uri` is `bucket` now, the
  secret shows only `configured`, and there is no `updated_at`.
- **`PUT /v1/admin/sandbox-archive-settings`:** `PUT` with the document
  `sandbox-archive`. It changes only the settings that it names, where the old route
  replaced all of them. `bucket` takes the name of the bucket, in place of the address
  in `s3_uri`. A bucket that cannot be changed is refused with 422, no longer 409.
- **The revision:** both saves need the revision that you read, as `reviewed_revision`.
  The archive's was `revision`.
- **The secret access key:** leave `aws_secret_access_key` out to keep the stored one. An
  empty one beside the same key ID kept it before. Now it means no secret and is refused
  with 422.

An admin page that was loaded before the Settings pages were replaced cannot save these
settings any more. Reload it.

### More admin routes are gone

The admin pages stopped using these routes too. If a script of yours calls one, change
it to what the table names. The documents are read and saved at
`/v1/admin/configuration`, with `GET` and `PUT`:

| Gone | Instead |
|---|---|
| `PUT /v1/admin/runner-hosts/{host}/settings` | The document `server`, with the server's name as `host` |
| `PUT /v1/admin/compute-ssh-key` | The setting `ssh_connection_id` of the document `compute` |
| `GET` and `PUT` `/v1/admin/compute-defaults/cloudlab` and `/chameleon` | The settings `cloudlab.<key>` and `chameleon.<key>` of the document `compute` |
| `PUT /v1/admin/compute-autoscaling/cloudlab` | The document `autoscaling`. The `GET`, with the state of the pool, stays |
| `PATCH /v1/admin/accounts/{id}/running-turns` and `/notes` | `PATCH /v1/admin/accounts/{id}/values` |

```sh
api=https://agent.example.org/api
auth="Authorization: Bearer $ADMIN_TOKEN"
json="Content-Type: application/json"

# A value of one server. The revision is in the list of servers.
revision=$(curl -fsS -H "$auth" "$api/v1/admin/runner-hosts" |
  jq '.hosts[] | select(.host == "runner-a").settings_revision')
curl -fsS -X PUT -H "$auth" -H "$json" "$api/v1/admin/configuration" -d '{
  "documents": [{"document": "server", "host": "runner-a",
    "reviewed_revision": '"$revision"', "changes": {"agent_timeout_s": 10800}}]}'

# The SSH key, two defaults of new CloudLab servers and a value of auto-scaling.
documents=$(curl -fsS -H "$auth" "$api/v1/admin/configuration" | jq .documents)
compute=$(echo "$documents" | jq .compute.revision)
pool=$(echo "$documents" | jq .autoscaling.revision)
curl -fsS -X PUT -H "$auth" -H "$json" "$api/v1/admin/configuration" -d '{
  "documents": [
    {"document": "compute", "reviewed_revision": '"$compute"', "changes": {
      "ssh_connection_id": "<ID of the SSH key>",
      "cloudlab.duration": 8, "cloudlab.node_types": "c6525-25g, r650"}},
    {"document": "autoscaling", "reviewed_revision": '"$pool"',
      "defaults_revision": '"$compute"', "changes": {"scale_down_idle_seconds": 7200}}]}'

# An account's limit on running turns and its note. The version is in the account.
account="$api/v1/admin/accounts/<account ID>"
version=$(curl -fsS -H "$auth" "$account" | jq .waitlist.version)
curl -fsS -X PATCH -H "$auth" -H "$json" "$account/values" -d '{
  "expected_version": '"$version"', "admin_note": "Known collaborator",
  "running_turns": {"mode": "limited", "limit": 3}}'
```

- **Only what is named changes.** The old `PUT` of the defaults and of auto-scaling
  replaced every value. `null` returns a setting to its default, and one of a server to
  the value for every server.
- **Names in auto-scaling:** `policy.configuration.<key>` is `cloudlab.<key>` or
  `chameleon.<key>`, by the provider of the pool, and `policy.renewal_policy.<key>` is
  `renewal_policy.<key>`. The other values of `policy` keep their names.
- **A save that changes nothing does nothing.** With the old `PUT` of auto-scaling, the
  same values sent again let a pool add servers again that had stopped, or waited,
  because servers failed. Use `POST /v1/admin/compute-autoscaling/retry` for that.
- **Lists and template parameters are texts:** node types and server setups are
  separated by commas, and `cloudlab.bindings` is JSON in a text.
- **Refusals:** a save that is refused lists every setting at fault, with 422, also where
  the old routes answered 404 or 409. A setting that somebody else changed since the
  revision that you read is answered with 409.
- **`sandbox_archive_settings_applied_revision`** is no longer in the answer of
  `GET /v1/admin/runner-hosts`. `documents["sandbox-archive"].servers` says which
  servers use the saved values.

### Model time and output speed leave out the sandbox's start

**Model time** and **Output speed** of a turn in Admin, and the output speed and Timing
stats in Context, count from the agent getting the prompt to the last thing recorded of
it. Before, they counted the start of the sandbox and the platform's wrap-up too, so a
chat's first turn looked slower than it was. No migration is needed.

Timing stats are right at once. The other figures of earlier turns are stored, so a worker
makes them again, newest first, at the pace in the entry on [their
tables](#tables-for-the-trajectories-of-turns). A turn shows its old figures until the
worker has come to it. For a turn that was stored as events, the worker makes the log again
too, and `check_trajectories` counts that log as still to be made. A log that a host wrote
stays as it is.

A run from before hosts recorded when they handed the prompt over counts from the agent's
first sign of work. The wait for that is not in its model time, so its speed can read too
high.

### Records stored by earlier builds

The web app reads only the forms of records that current builds store. Older
records still open, with less detail:

- **Trajectories.** A Codex event stored without the mark that names its
  protocol, and a Claude progress counter that a run kept as a diagnostic, are
  in **Raw** in a run's details and are not steps.
- **Audit log.** A sandbox archive settings change recorded without the
  settings before and after it reads *Changed sandbox archive settings*. A
  server request whose server was removed by an earlier build lost its result,
  and reads *Outcome no longer recorded*.
- **pi chats.** A Fork of an older pi chat is refused if one of its plugins has a
  command that runs the plugin's own code. If a server goes back to the previous
  release and is upgraded again, a Fork of a pi chat with plugins that ran on it
  in between can end at the wrong turn.

### The last two unused MCP columns are dropped

`0215_drop_unused_mcp_columns` drops `request_timeout_s` of
`agent_mcp_connections` and `support` of `agent_mcp_capabilities`, which nothing
reads or writes. Their values are deleted for good. Every connection already uses
the setting **MCP request timeout (seconds)**. The downgrade puts the columns back,
without the values.

A control plane built before commit `4c7e60ea9` still uses them, so it cannot serve
on this revision. When replacing one, stop its writers before applying the revision,
as
[applying migrations that are not backwards-compatible](operations.md#applying-migrations-that-are-not-backwards-compatible)
describes. A later one serves on it until its replacement does.

The revision changes only the catalog, locks one table at a time and waits at most
five seconds for each lock. When it cannot get one it fails, and the running control
plane serves in that state too. Apply it again to drop the rest.

### Sandboxes are no longer archived at their start and at each stop

A host took an archive of a sandbox before a new chat's first prompt and another at each
clean stop. It takes neither any more. No program read them, and there is nothing to
configure. [Checkpoints](operations.md#restorable-checkpoints), environment snapshots
and **Archive and delete** work as before, under the same setting, **Archive to S3**.

- **In the bucket.** What earlier releases stored under `cloud-agent/sandbox/v1/` stays.
  You can delete it, or have a retention rule do so. The rule must leave
  `cloud-agent/sandbox/v2/`, `env/` and `deletion/` alone.
- **On a host.** The new Sandbox Manager deletes the archives of first prompts that the
  earlier one had packed and not uploaded yet
  (`sandbox_initial_archives_removed`). Checkpoints and archives of deletions that wait
  there are kept and finished. A sandbox whose stop waited for its last archive, for
  example because the disk was full, can start and be deleted again.
- **When an agent cannot write its session history at a stop.** Earlier, the stop stored no
  final archive and no checkpoint, and the chat went on; the sandbox was blocked only if
  that could not be recorded. Now the stop takes no checkpoint and the chat goes on. It
  stays on its server until a later stop takes one. The host logs
  `sandbox_native_history_flush_failed`, as before.
- **Chats whose first message never reached the agent.** The next message keeps the files
  in the sandbox, unless their preparation was not finished. A preparation that an earlier
  release did not finish cannot be told apart, so its files are kept too: the changes then
  show the missing files as deleted, or the message fails because the sandbox could not be
  prepared. Start a new task in that case.
- **Order.** The control plane and the hosts can be updated in either order. The control
  plane still signs these archives for hosts of an earlier release.
- **Going back.** The Sandbox Manager of an earlier release does not take the checkpoints
  that this one had left on record. Such a chat goes on working, but it stays on its server
  until its next stop. The archives deleted on the host do not come back. The next message
  of a chat whose first message never reached the agent empties its workspace there, with
  the changes its owner made in the terminal. If a preparation had
  failed here before that, its mark is still in the sandbox after the next update, and the
  first message that follows empties the workspace once more, even if the earlier release
  has prepared it since.

These parts stay for hosts of earlier releases. They can go when no enrolled host runs one,
from 2027-01-31 on at the earliest:

- the signing of requests for `v1/` objects, and the column
  `agent_runner_hosts.archive_namespace`;
- the copy of packed first archives when a server is replaced, and their deletion when a
  Sandbox Manager starts;
- the reason `sandbox_disk_full` for a turn that goes back to the queue, and the message that
  a chat shows for it;
- the texts of the earlier refusals to delete a sandbox.

The names of startup stages and incidents stay for as long as stored records use them.

### API paths are shorter

The API's paths no longer contain `agent`, and every administrator route is
under one prefix. The old paths answer 404.

| Before | Now |
|---|---|
| `/v1/agent/…` | `/v1/…` |
| `/admin/agent/…` | `/v1/admin/…` |

The routes that hosts call (`/v1/agent/worker/…`, `/v1/agent/host/…` and
`/v1/agent/hosts/…`) and the MCP relay that sandboxes call (`/v1/agent/mcp`) are
unchanged, so hosts and running turns are not affected. A browser tab opened
before the update must be reloaded.

Before deploying, change what names an old path:

- **GitHub MCP sign-in.** If an OAuth App or GitHub App is registered for it,
  set its callback to `<public API base>/v1/mcp/oauth/callback/github`. An
  owner who gave an MCP connection a client ID of their own must change its
  callback too, before signing in again: `/v1/agent/mcp/` becomes `/v1/mcp/`.
  Other connections register a client at each sign-in and need nothing.
- **pgAdmin.** Nothing for now. A public pgAdmin URL that ends in
  `/admin/agent/pgadmin`, which the setup in the dashboard saved, is read as the
  new address until 2027-03-31. By then, save it with `/v1/admin/pgadmin` in
  Admin Settings, or in `AGENT_PGADMIN_BOOTSTRAP_PUBLIC_URL` if it is set there.
- **A parent site's proxy** that names API paths needs the new ones, as in
  `deploy/control-plane/edge.nginx.conf`.
- **Monitoring.** The `route` label of the request metrics has the new paths.
- **Scripts** that call the API with an administrator token.

### API paths name tasks and turns

A conversation is a task in the API's paths, as in the web app, and each message
the agent answers is a turn of it. The old paths answer 404. Database tables and
the fields of answers keep their names, and so do the routes that hosts call.

| Before, under `/v1` | Now |
|---|---|
| `GET /sessions`, `POST /jobs` | `GET /tasks`, `POST /tasks` |
| `GET /jobs/{id}/thread` | `GET /tasks/{task_id}` |
| `/jobs/{id}/archive`, `/pin` and `/title` | `PATCH /tasks/{task_id}` with one of `archived`, `pinned` and `title` |
| `/jobs/{id}/files`, `/git`, `/terminals`, `/workspace/archive` and `/artifacts/images` | the same under `/tasks/{task_id}` |
| `/jobs/{id}/thread/context`, `/environment`, `/stats` and `/trajectory` | the same under `/tasks/{task_id}` |
| `/jobs/{id}/thread/files` | `/tasks/{task_id}/file-activity` |
| `/jobs/{id}/thread/messages/{message_id}` | `/tasks/{task_id}/transcript/{message_id}` |
| `/threads/{id}/…` | `/tasks/{task_id}/…` |
| `/mcp/threads/{id}/bindings`, `/ssh-servers/threads/{id}/bindings` | `/tasks/{task_id}/mcp-bindings`, `/tasks/{task_id}/ssh-bindings` |
| `GET /jobs`, `GET /jobs/{id}` | `GET /turns`, `GET /turns/{turn_id}` |
| `/jobs/{id}/cancel`, `/fork`, `/usage`, `/attempts/…` and `/trajectory/stream` | the same under `/turns/{turn_id}` |
| `GET /conversations`, `/conversations/read-receipts` | `GET /search/tasks`, `/read-receipts` |
| `/named-projects`, `GET /projects` | `/projects`, `GET /task-groups` |
| `/admin/runner-hosts`, `/admin/conversations`, `/admin/runs` | `/admin/hosts`, `/admin/tasks`, `/admin/turns` |

`{task_id}` is the task's own id (`athr_…`) or the id of any of its turns
(`ajob_…`), so links to a task go on working. A browser tab opened before the
update must be reloaded. Before deploying, change a parent site's proxy and any
script that names an old path.

### Host routes also answer under one prefix

The control plane takes what hosts call under `/v1/host/` too: `/v1/host/claim`
is `/v1/agent/worker/claim`. Hosts go on calling the former paths, and change in
a later release. The edge in this repository refuses `/api/v1/host/` from the
internet. A parent site's proxy must do the same before the update.

## When a change needs a note here

Describe it here in the same pull request:

- a migration: which existing rows it changes, how long it can lock, whether
  the control plane being replaced can serve on it until its replacement, and
  whether its downgrade refuses;
- a `.env` line an upgraded deployment can then delete;
- a new pinned Postgres or nginx image, which the next deploy restarts that
  service on.

A note stays until every deployment has upgraded past it.

### Administrators see the email the sign-in provider names

`0216_provider_email` adds a nullable column to `agent_local_login_identities` for the
verified email a sign-in provider's token may carry
([signing in with another service](local-accounts.md#signing-in-with-another-service)).
The control plane being replaced serves on the revision and ignores the column. The
revision waits at most five seconds for its lock and fails without a change when it
cannot get it; apply it again. The downgrade drops the column.

An account already linked gets its email the next time it signs in with the provider.

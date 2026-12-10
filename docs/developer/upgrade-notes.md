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

### Saved settings are read only under their own names

An existing deployment's saved settings are no longer completed from its
environment when the control plane starts: a setting they lack takes its
default until it is saved in Admin → Settings. Review the settings page after
upgrading.

The Sandbox Manager credential and its allowed hosts, which earlier releases
saved as `workspace_broker_token` and `broker_url_allowed_hosts`, are now read
only as `sandbox_manager_token` and `sandbox_manager_url_allowed_hosts`. Until
they are saved under those names, the deployment's readiness check stops with
`set the sandbox manager credential in Admin Settings`, and the control plane
being replaced cannot save them under the new names. Before deploying, run the
script below once with this release's control-plane image and the
control-plane service's environment, with `SANDBOX_MANAGER_TOKEN` set to the
credential the hosts hold (their `AGENT_SANDBOX_MANAGER_TOKEN`) and
`SANDBOX_MANAGER_URL_ALLOWED_HOSTS` to the saved allowlist, or empty to accept
any hostname. The control plane being replaced ignores both new entries.

```python
import asyncio
import os

import asyncpg

from cloud_agent import settings
from cloud_agent.storage.repositories.settings import PostgresSettingsRepository


async def main() -> None:
    pool = await asyncpg.create_pool(os.environ["AGENT_DATABASE_URL"], min_size=1, max_size=1)
    try:
        await PostgresSettingsRepository(pool).update_settings(
            settings.encode_changes(
                {
                    "sandbox_manager_token": os.environ["SANDBOX_MANAGER_TOKEN"],
                    "sandbox_manager_url_allowed_hosts": os.environ.get(
                        "SANDBOX_MANAGER_URL_ALLOWED_HOSTS", ""
                    ),
                }
            )
        )
    finally:
        await pool.close()


asyncio.run(main())
```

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
- **Profiling samples.** While operation profiling collects, each record a host
  of the previous release delivers is refused with 422, and the host drops that
  sample. Stop collection for the rollout to keep the samples whole.

## When a change needs a note here

Describe it here in the same pull request:

- a migration: which existing rows it changes, how long it can lock, whether
  the control plane being replaced can serve on it until its replacement, and
  whether its downgrade refuses;
- a `.env` line an upgraded deployment can then delete;
- a new pinned Postgres or nginx image, which the next deploy restarts that
  service on.

A note stays until every deployment has upgraded past it.

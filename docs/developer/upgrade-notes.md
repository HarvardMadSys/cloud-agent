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

## When a change needs a note here

Describe it here in the same pull request:

- a migration: which existing rows it changes, how long it can lock, whether
  the control plane being replaced can serve on it until its replacement, and
  whether its downgrade refuses;
- a `.env` line an upgraded deployment can then delete;
- a new pinned Postgres or nginx image, which the next deploy restarts that
  service on.

A note stays until every deployment has upgraded past it.

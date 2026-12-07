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

### The schema kept for the previous release is dropped

`0141_schema_baseline` drops what earlier revisions kept only for older control
planes: `agent_attempt_ledger`, the Gateway grant columns of Forks,
`agent_threads.mcp_servers`, `agent_mcp_connections.server` and
`agent_runner_hosts.settings_late_imported`. Two `CHECK`s lose a value nothing
writes (`http-sse` as an MCP transport, `stopped_dirty` as a sandbox state),
and the revision fails on a row that holds one. It also recomputes
`agent_admin_audit_log.actor_type` without two retired script actors and
deletes the unused `ledger_idle_s` setting.

The control plane being replaced reads none of them, so it serves on this
revision until its replacement does. What it still reads stays for the next
revision: `agent_runner_hosts.last_worker_id`, the Gateway grant columns of
memberships, `agent_environment_bindings.overrides` and both identity namespace
tables. So does `migration` as a sandbox event source, which `0046` records for
the groups a database already holds. Only the audit log is rewritten; every
other statement changes only the catalog, and each waits at most five seconds
for its table's lock, so a long transaction fails the revision, which can be
applied again, rather than stalling heartbeats. The downgrade puts every table,
column and constraint back, empty.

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

## When a change needs a note here

Describe it here in the same pull request:

- a migration: which existing rows it changes, how long it can lock, whether
  the control plane being replaced can serve on it until its replacement, and
  whether its downgrade refuses;
- a `.env` line an upgraded deployment can then delete;
- a new pinned Postgres or nginx image, which the next deploy restarts that
  service on.

A note stays until every deployment has upgraded past it.

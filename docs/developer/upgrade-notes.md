# Upgrade notes

What an operator upgrading an existing deployment needs to know. A deployment
upgrades from the previous release only, and a new installation starts from an
empty database and can skip this page. The deployment order and rollback are
in [rolling deployment order](operations.md#rolling-deployment-order) and
[deployment reliability](deployment-reliability.md).

## Before starting this release

Before starting this release, run `alembic upgrade head`. The supported
deployment scripts migrate before replacing the API. Every migration is
additive and safe under the running previous release unless this page says
otherwise; one that needs stopped writers is applied as
[applying migrations that are not backwards-compatible](operations.md#applying-migrations-that-are-not-backwards-compatible)
describes. After migrating, start the main control-plane listener with its
complete existing environment, so it imports newly registered settings once
([Admin Settings](operations.md#admin-settings)).

`0121_mcp_history_tool_counts` builds three indexes concurrently: `(job_id, id)` and
`(thread_id, id)` on `agent_mcp_invocations`, and `(job_id) WHERE event_type = 'tool_use'`
on `agent_job_events`. It changes no rows and blocks no reads or writes; the event
index's build reads the whole event table, so it takes longer on a long history. The
previous release keeps running beside it. An interrupted build is dropped and retried,
and the downgrade drops the three indexes concurrently.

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
  the previous release keeps running beside it, and whether its downgrade
  refuses;
- a `.env` line an upgraded deployment can then delete;
- a new pinned Postgres or nginx image, which the next deploy restarts that
  service on.

A note stays only while an upgrade from the previous release can still cross
it.

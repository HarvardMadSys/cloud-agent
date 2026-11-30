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

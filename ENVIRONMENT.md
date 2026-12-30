# Environment inventory

This page lists the configuration values Cloud Agent reads: which component
reads each one, its default, and where to set it. Where the application default
differs from the supported Compose deployment, both are given.

A deployment needs no hand-written configuration. A new control plane starts
without a `.env` ([Settings and bootstrap configuration](#settings-and-bootstrap-configuration)),
and Admin → Servers → Add server writes each host's configuration
([Compute resources](docs/developer/operations-compute.md)). The variables below
are optional overrides. For local setup, start with the
[developer guide](docs/developer/development.md); the
[release contract](deploy/release/README.md) describes the packaged artifacts.

> **Keep deployment values outside this public repository.**
>
> Keep secrets in the operator's private environment or unit files, or in
> read-only key mounts, and back them up with the data they protect. Keep real
> identifiers, hostnames, port allocations, tunnel topology and app
> registrations in the private deployment overlay. Public examples use
> placeholders such as `agents.example.org`.

## Settings and bootstrap configuration

Set a value where it belongs:

- **Admin → Settings**: application behavior, integration URLs and
  credentials, web appearance, operational intervals, upload and skill limits,
  task titles, and global sandbox and workspace limits.
- A server's page under **Servers**: sandbox and workspace values for that
  server only.
- Deployment files: bootstrap configuration, which gives access to the database
  or configures processes outside the control plane.

Bootstrap configuration covers database access, the settings encryption root
(`AGENT_SETTINGS_ENCRYPTION_KEY`),
recovery access (`ADMIN_TOKEN`), host enrollment and sandbox manager
provisioning, networking, tunnels and listeners, host isolation, image and
build routing, mounted paths, and trusted compute deployment profiles.

### Deployment keys

A new installation has no `.env` and no keys to make up. The values the stack
needs before it can read a setting (`AGENT_DATABASE_URL`,
`AGENT_POSTGRES_PASSWORD`, `AGENT_LOCAL_SESSION_SECRET` and
`AGENT_SETTINGS_ENCRYPTION_KEY`) live in the `agent-keys` Docker volume, one file
each, readable only by the user that needs it. The Compose `keys` service
(`cloud_agent.deployment.deployment_keys`) runs before anything that needs one:

| The value is | The `keys` service |
|---|---|
| Set in the environment or `.env` | Stores it. After one start you can delete the line. |
| A settings root that differs from the stored one | Stops the start: the stored root may be the only copy of the key every saved secret needs. |
| Already stored | Keeps it. |
| Missing, and the bundled database volume holds no database | Generates it. |
| Missing, with an existing database or an `AGENT_DATABASE_URL` naming another database | Stops the start and names what to set. A missing settings root is only a warning here: on a database without saved settings the control plane then does not start, and names the key. |

Each control-plane process fills these variables from their files when the
environment leaves them unset, so `docker compose exec` and `docker compose run`
see them too; Postgres reads its password through `POSTGRES_PASSWORD_FILE`.
Back the keys up apart from the database
([Disaster recovery](docs/developer/disaster-recovery.md)). This command prints
them as single-quoted `.env` lines that restore them byte for byte on another
machine (unquoted, Compose would read a `$` as interpolation):

```bash
docker exec <project>-control-plane-1 python -m cloud_agent.deployment.deployment_keys export
```

The control plane then creates its first settings row with random
`AGENT_CONTROL_TOKEN_SECRET`, `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` and
`AGENT_COMPUTE_SECRET_KEY` values where the environment supplies none. An
existing settings row never gets generated values.

### Saved settings

Saved settings live in the Agent database and stay in force across restarts.
A row marked *Initial import* is such a setting: its environment value is
imported once, and later `.env` changes are ignored.

Run `alembic upgrade head` before starting this release; the
[upgrade notes](docs/developer/upgrade-notes.md) say what an upgrade needs. When the
database holds no settings yet, the main listener saves them from its
environment. Once they exist it never reads these variables again: an upgrade
imports nothing, a setting the saved values lack takes its default, and no
saved value is overwritten, even an empty one. The other listeners wait for the
saved settings and use the same values.

After that, edit values in **Admin → Settings**. **Use default**, or **Remove**
for a credential, restores the built-in default, never an old environment value.
Listeners pick up changes within five seconds, and the web server reads saved
appearance on every request, with no rebuild or restart. Existing user and
compute encryption keys cannot be replaced or reset in the editor; that needs a
separate re-encryption procedure.

The Settings page shows missing required fields and incomplete integrations.
A new deployment's first administrator signs in with the one-time setup code
the control plane logs and completes them there. When no administrator can sign
in, an operator with `ADMIN_TOKEN` can open `/setup`, which uses the same
audited settings API and keeps the token in page memory only.

The table below lists every saved setting an environment variable imports: its
page and label in Admin → Settings, its built-in default and the values it
accepts. The rows in the sections further down say what each one does. The
table is generated from
[`cloud_agent/settings_pages/`](apps/backend/cloud_agent/settings_pages), which
declares each setting with the rules the admin pages check its value against.
After changing one, run `uv run python scripts/render_environment_settings.py`;
`tests/unit/test_environment_inventory.py` fails while the table is out of date.

<!-- saved-settings:begin: generated, edit the registry instead -->

| Variable | Admin page | Admin label | Default | Accepts |
|---|---|---|---|---|
| `AGENT_PUBLIC_API_URL` | General | API address | Empty | URL |
| `AGENT_WEB_APP_NAME` | General | Service name | `Cloud Agent` |  |
| `AGENT_WEB_BASE_URL` | General | Web address | Empty | URL |
| `AGENT_WEB_CONTACT_URL` | General | Contact | Empty | URL |
| `AGENT_WEB_DOCS_URL` | General | Documentation | Empty | URL |
| `AGENT_WEB_ORG_NAME` | General | Organization name | Empty |  |
| `AGENT_WEB_ORG_URL` | General | Organization address | Empty | URL |
| `AGENT_WEB_STATUS_URL` | General | Status page | Empty | URL |
| `AGENT_LOCAL_ADMIN_EMAILS` | Sign-in | Always administrators | Empty |  |
| `AGENT_LOCAL_LOGIN_ACCOUNT_RATE_LIMIT_PER_15MIN` | Sign-in | Sign-ins per account | 50 per 15 minutes | 1 to 10,000 per 15 minutes |
| `AGENT_LOCAL_LOGIN_RATE_LIMIT_PER_15MIN` | Sign-in | Sign-ins per account and address | 5 per 15 minutes | 1 to 1,000 per 15 minutes |
| `AGENT_LOCAL_LOGIN_RATE_LIMIT_PER_HOUR_PER_IP` | Sign-in | Sign-ins per address | 20 per hour | 1 to 10,000 per hour |
| `AGENT_LOCAL_SESSION_TTL_DAYS` | Sign-in | Sign in again after | 30 days | 1 to 365 days |
| `AGENT_LOCAL_SIGNUP_ADMIN_NOTIFY` | Sign-in | Email administrators about applications | `true` |  |
| `AGENT_LOCAL_SIGNUP_APPROVAL` | Sign-in | Approval | `manual` | `manual`, `domains` |
| `AGENT_LOCAL_SIGNUP_ENABLED` | Sign-in | Public sign-up | `true` |  |
| `AGENT_LOCAL_SIGNUP_NOTIFY_EMAILS` | Sign-in | Send applications to | Empty |  |
| `AGENT_LOCAL_SIGNUP_RATE_LIMIT_PER_DAY` | Sign-in | Sign-ups per address, daily | 10 per day | 1 to 10,000 per day |
| `AGENT_LOCAL_SIGNUP_RATE_LIMIT_PER_HOUR` | Sign-in | Sign-ups per address | 5 per hour | 1 to 1,000 per hour |
| `AGENT_LOCAL_SIGNUP_REQUIRE_EMAIL_VERIFICATION` | Sign-in | Verify email addresses | `true` |  |
| `AGENT_LOCAL_SIGNUP_REQUIRE_RESOLVED_CLIENT_IP` | Sign-in | Refuse sign-up without a client address | `false` |  |
| `AGENT_LOCAL_SMS_ALLOWED_PREFIXES` | Sign-in | Allowed country codes | Empty |  |
| `AGENT_LOCAL_SMS_DEFAULT_COUNTRY_CODE` | Sign-in | Default country code | Empty |  |
| `AGENT_LOCAL_SMS_ENABLED` | Sign-in | Phone sign-in | `false` |  |
| `AGENT_LOCAL_TERMS_TEXT` | Sign-in | Terms text | Empty |  |
| `AGENT_LOCAL_TERMS_URL` | Sign-in | Terms address | Empty | URL |
| `AGENT_LOCAL_UNRESOLVED_SIGNUP_RATE_LIMIT_PER_DAY` | Sign-in | Sign-ups without an address, daily | 10 per day | 1 to 10,000 per day |
| `AGENT_LOCAL_UNRESOLVED_SIGNUP_RATE_LIMIT_PER_HOUR` | Sign-in | Sign-ups without an address | 5 per hour | 1 to 1,000 per hour |
| `AGENT_SESSION_COOKIE_SECURE` | Sign-in | HTTPS only | `true` |  |
| `AGENT_TURNSTILE_SECRET_KEY` | Sign-in | Turnstile secret key | Empty | Secret, encrypted |
| `AGENT_TURNSTILE_SITE_KEY` | Sign-in | Turnstile site key | Empty |  |
| `AGENT_LOCAL_EMAIL_PROVIDER` | Email and SMS | Send email with | `smtp` | `smtp`, `tencent_ses` |
| `AGENT_LOCAL_SMS_PROVIDER` | Email and SMS | Send text messages with | `none` | `none`, `tencent` |
| `AGENT_SMTP_FROM` | Email and SMS | Sender address | Empty |  |
| `AGENT_SMTP_HOST` | Email and SMS | SMTP host | Empty |  |
| `AGENT_SMTP_PASSWORD` | Email and SMS | SMTP password | Empty | Secret, encrypted |
| `AGENT_SMTP_PORT` | Email and SMS | SMTP port | 0 | 0 to 65535 |
| `AGENT_SMTP_SECURITY` | Email and SMS | SMTP security | `starttls` | `starttls`, `tls`, `none` |
| `AGENT_SMTP_USERNAME` | Email and SMS | SMTP username | Empty |  |
| `AGENT_TENCENT_CLOUD_SECRET_ID` | Email and SMS | SecretId | Empty | Secret, encrypted |
| `AGENT_TENCENT_CLOUD_SECRET_KEY` | Email and SMS | SecretKey | Empty | Secret, encrypted |
| `AGENT_TENCENT_CLOUD_TOKEN` | Email and SMS | Session token | Empty | Secret, encrypted |
| `AGENT_TENCENT_SES_FROM_EMAIL` | Email and SMS | Sender address | Empty |  |
| `AGENT_TENCENT_SES_FROM_NAME` | Email and SMS | Sender name | Empty |  |
| `AGENT_TENCENT_SES_REGION` | Email and SMS | Region | `ap-guangzhou` | `ap-guangzhou`, `ap-hongkong` |
| `AGENT_TENCENT_SES_TEMPLATE_ADMIN_SIGNUP` | Email and SMS | New application | 0 | 0 to 2,147,483,647 |
| `AGENT_TENCENT_SES_TEMPLATE_APPROVAL` | Email and SMS | Approved | 0 | 0 to 2,147,483,647 |
| `AGENT_TENCENT_SES_TEMPLATE_NOTICE` | Email and SMS | Plain notice | 0 | 0 to 2,147,483,647 |
| `AGENT_TENCENT_SES_TEMPLATE_PASSWORD_RESET` | Email and SMS | Reset password | 0 | 0 to 2,147,483,647 |
| `AGENT_TENCENT_SES_TEMPLATE_REJECTION` | Email and SMS | Declined | 0 | 0 to 2,147,483,647 |
| `AGENT_TENCENT_SES_TEMPLATE_VERIFICATION` | Email and SMS | Verify address | 0 | 0 to 2,147,483,647 |
| `AGENT_TENCENT_SES_TEMPLATE_VERIFICATION_CODE` | Email and SMS | Verify address with a code | 0 | 0 to 2,147,483,647 |
| `AGENT_TENCENT_SMS_REGION` | Email and SMS | Region | `ap-guangzhou` |  |
| `AGENT_TENCENT_SMS_SDK_APP_ID` | Email and SMS | Application ID | Empty |  |
| `AGENT_TENCENT_SMS_SIGN_NAME` | Email and SMS | Signature | Empty |  |
| `AGENT_TENCENT_SMS_TEMPLATE_ID` | Email and SMS | Template ID | Empty |  |
| `AGENT_MAX_STREAMS_PER_USER` | Tasks | Open live views | 24 | 1 to 1,000,000 |
| `AGENT_RESIDENCY_TTL_S` | Tasks | Keep a sandbox reserved for | 1,800 seconds | 120 to 86,400 seconds |
| `AGENT_GITHUB_API` | Integrations | GitHub API address | `https://api.github.com` | HTTPS URL |
| `AGENT_GITHUB_APP_CLIENT_ID` | Integrations | OAuth client ID | Empty |  |
| `AGENT_GITHUB_APP_CLIENT_SECRET` | Integrations | OAuth client secret | Empty | Secret, encrypted |
| `AGENT_GITHUB_APP_ID` | Integrations | App ID | Empty |  |
| `AGENT_GITHUB_APP_INSTALL_URL` | Integrations | Installation page | Empty | URL |
| `AGENT_GITHUB_APP_PRIVATE_KEY` | Integrations | Private key | Empty | Secret, encrypted |
| `AGENT_GITHUB_COAUTHOR` | Integrations | Commit co-author | Empty |  |
| `AGENT_GITLAB_OAUTH_CLIENT_ID` | Integrations | OAuth client ID | Empty |  |
| `AGENT_GITLAB_OAUTH_CLIENT_SECRET` | Integrations | OAuth client secret | Empty | Secret, encrypted |
| `AGENT_GITLAB_OAUTH_REDIRECT_URI` | Integrations | Callback address | Empty | URL |
| `AGENT_MCP_ALLOW_PLAIN_HTTP` | Integrations | Plain HTTP | `false` |  |
| `AGENT_MCP_ALLOW_PRIVATE_TARGETS` | Integrations | Private addresses | `false` |  |
| `AGENT_MCP_GITHUB_CLIENT_ID` | Integrations | GitHub client ID | Empty |  |
| `AGENT_MCP_GITHUB_CLIENT_SECRET` | Integrations | GitHub client secret | Empty | Secret, encrypted |
| `AGENT_MCP_PUBLIC_BASE_URL` | Integrations | OAuth callback address | Empty | URL |
| `AGENT_REPO_ALLOWLIST` | Integrations | Allowed repositories | Empty |  |
| `BRAVE_SEARCH_API_KEY` | Integrations | Brave Search API key | Empty | Secret, encrypted |
| `PARALLEL_API_KEY` | Integrations | Parallel API key | Empty | Secret, encrypted |
| `SERPER_API_KEY` | Integrations | Serper API key | Empty | Secret, encrypted |
| `WEB_SEARCH_PROVIDER` | Integrations | Search with | `auto` | `auto`, `serper`, `brave`, `parallel` |
| `AGENT_DEFAULT_EXECUTION_PROFILE` | Sandboxes | Isolation | `trusted-v1` | `trusted-v1`, `untrusted-kata-v1` |
| `AGENT_CLOUDLAB_API_URL` | Servers | API address | Empty | HTTPS URL |
| `AGENT_COMPUTE_REGISTRATION_URL` | Servers | Registration address | Empty | HTTPS URL |
| `AGENT_RUNTIME_REGISTRY_URL` | Servers | Package registry | Empty |  |
| `AGENT_SANDBOX_MANAGER_URL_ALLOWED_HOSTS` | Servers | Allowed sandbox manager addresses | Empty |  |
| `AGENT_API_DOCS` | Security | Public API documentation | `false` |  |
| `AGENT_COMPUTE_SECRET_KEY` | Security | Server credential key | Generated on first start | Secret, encrypted |
| `AGENT_CONTROL_TOKEN_SECRET` | Security | Server signing key | Generated on first start | Secret, encrypted |
| `AGENT_PGADMIN_PUBLIC_URL` | Security | pgAdmin, public address | Empty | URL |
| `AGENT_PGADMIN_URL` | Security | pgAdmin, private address | Empty | URL |
| `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` | Security | User credential key | Generated on first start | Secret, encrypted |
| `AGENT_TRUST_PROXY_HEADERS` | Security | Trust client addresses from the proxy | `false` |  |
| `AGENT_ALERT_WEBHOOK_URL` | Alerts and logs | Webhook | Empty | Secret, encrypted |
| `AGENT_LOG_FORMAT` | Alerts and logs | Format | `text` | `text`, `json` |
| `AGENT_LOG_LEVEL` | Alerts and logs | Level | `INFO` | `CRITICAL`, `ERROR`, `WARNING`, `INFO`, `DEBUG`, `NOTSET` |

<!-- saved-settings:end -->

Host sandbox and workspace settings have their own precedence
([Sandbox settings from the admin pages](#sandbox-settings-from-the-admin-pages)),
and sandbox archives are configured in Admin only ([Sandbox archives](#sandbox-archives)).

### Sandbox Manager naming

The service is **Sandbox Manager** (`sandbox-manager` in Compose,
`cloud_agent_host.sandbox_manager` in Python, `sandbox_manager` in profiling
records), configured by the `AGENT_SANDBOX_MANAGER_*` variables. Two stored
names differ: the `broker_url` database column holds each host's Sandbox
Manager address, which the API takes only as `sandbox_manager_url`, and the
manager keeps its lifecycle markers in `/var/lib/freeinference-broker` inside
each retained sandbox.

## The one rule

> The HybridInference Gateway's `API_KEY_SECRET` and `JWT_SECRET_KEY`, and its
> database credentials, must never appear in this repository, in its
> configuration, or on any host that runs it.

Cloud Agent keeps its own accounts and signs its own tokens with its own
secrets; it does not depend on the Gateway. An SMTP credential an operator
chooses to share is configuration: keep it in the operator's secret store,
never in this repository.

## Local development tools

Local tooling reads these; they are not saved settings.

| Variable | Value / who provisions |
|---|---|
| `CI_LOG_DIR` | Optional log directory for `scripts/ci-local.sh`: gate logs and the database JUnit report. Defaults to a fresh gitignored `.local-ci/<tier>.XXXXXX` directory in the checkout. |

### Local and CI permission regression

`AGENT_PERMISSION_TEST_IMAGE` turns on the opt-in Linux UID regression in
`tests/external/test_shared_member_permissions.py`. It names an already-pulled
Docker image with Python 3 and GNU `find`/`stat`, such as `python:3.12-slim`:

```bash
AGENT_PERMISSION_TEST_IMAGE=python:3.12-slim \
  uv run pytest -q -m external tests/external/test_shared_member_permissions.py
```

The test runs the production normalizer as separate member UIDs without
capabilities, in disposable containers with no network or mounts. CI runs it
before deployment; it needs no model API key or deployed service.

### Local and CI restore regression

`AGENT_RESTORE_TEST_IMAGE` names the base image for
`tests/external/test_checkpoint_restore_roundtrip.py`, `python:3.12-slim` by
default; pull it first. In real Docker, the test stops a chat container as the
Sandbox Manager does, checkpoints it, loads the checkpoint as a later generation
and starts it through the archive start fence; only S3 is a local file:

```bash
uv run pytest -q -m external tests/external/test_checkpoint_restore_roundtrip.py
```

CI runs it before deployment; it needs no S3 bucket, model API key or deployed
service.

## Control plane (`cloud_agent`)

### Database

| Variable | Value / who provisions |
|---|---|
| `AGENT_DATABASE_URL` | Postgres DSN of a database only Cloud Agent uses. A new deployment starts on an empty one. |
| `AGENT_POSTGRES_USER` / `AGENT_POSTGRES_DB` / `AGENT_POSTGRES_PASSWORD` | The bundled `postgres` service's user, the database the deployment uses on it, and its password. User and database default to `cloudagent`; PostgreSQL applies these only to an empty data directory. On a new installation the `keys` service generates the password and a matching DSN. `AGENT_POSTGRES_DB` must name the database `AGENT_DATABASE_URL` uses on the bundled service, because the healthcheck, pgAdmin's bundled server and the documented backup, drain and undrain commands open it; while the two differ, the `keys` service logs a warning at every start. |
| `AGENT_POSTGRES_SHARED_BUFFERS` | The bundled Postgres's page cache, `shared_buffers`, in PostgreSQL's units; default `512MB`. A quarter of the machine's memory is the usual size. Postgres takes the memory only as it reads pages, so a small database uses less. |
| `AGENT_POSTGRES_MAX_WAL_SIZE` | The bundled Postgres's `max_wal_size`, how large the WAL may grow before a checkpoint is forced; default `4GB`. The WAL directory in the `agent-postgres` volume grows towards it only under sustained writes, so leave that much disk free; raise it for a busy database. |
| `AGENT_POSTGRES_SHM_SIZE` | The bundled Postgres container's `/dev/shm`, in Docker's units; default `1g`. Parallel queries and parallel VACUUM share memory there and fail with `could not resize shared memory segment` when it is full. Docker's own default, 64 MB, fails even a parallel VACUUM at the stock `maintenance_work_mem`. It is a limit, not a reservation; raise it if you raise `work_mem`. |
| `TEST_DB_HOST` / `TEST_DB_PORT` / `TEST_DB_NAME` / `TEST_DB_USER` / `TEST_DB_PASSWORD` | Read by `make test-db` and the CI `dbtest` tier as five separate values, not a DSN. Defaults: `localhost` / `5432` / `hybridinference_test_db` / `postgres` / `postgres`. The database name must contain `_test_`; fixtures refuse other names. With xdist, each worker appends its ID and needs a pre-created database. CI creates `<TEST_DB_NAME>_gw0`…`_gw3` for `-n 4`. |

The bundled `postgres` service also sets `work_mem=16MB`,
`checkpoint_timeout=15min`, `wal_compression=lz4` and `random_page_cost=1.1`
on its command line
([why each](deploy/control-plane/docker-compose.yml)), and leaves durability
at PostgreSQL's defaults. Command-line settings override `postgresql.conf`
and `ALTER SYSTEM`, so neither changes these four, nor `shared_buffers` and
`max_wal_size`, which only their variables set; a changed variable restarts
Postgres on the next deploy. A database setting does override `work_mem` and
`random_page_cost`, for example
`ALTER DATABASE cloudagent SET work_mem = '64MB'` on the database
`AGENT_POSTGRES_DB` names, or `random_page_cost = 4` on a spinning disk. It
applies to connections opened after it, so restart the control-plane services
to apply it at once.

### pgAdmin database administration

The optional `pgadmin` Compose profile adds **Admin → Database → Open pgAdmin**.
The service has no published port. Every request needs a current `agent.admin`
decision, and pgAdmin asks for its own login too. Its accounts, sessions and
saved connections persist in `agent-pgadmin`.

| Variable | Value / who provisions |
|---|---|
| `AGENT_PGADMIN_URL` | *Initial import*, as **pgAdmin, private address**: the private origin, `http://pgadmin:5050` for the bundled service. Empty disables the launch link; credentials, paths, queries and fragments are refused. Start the service with `COMPOSE_PROFILES=pgadmin`. The saved setting may only name the bundled service or the scheme, host and port of this variable or `AGENT_PGADMIN_BOOTSTRAP_URL`, so keep a custom address set here. |
| `AGENT_PGADMIN_PUBLIC_URL` | *Initial import.* Optional public proxy URL ending in `/admin/agent/pgadmin`. Empty derives it from the saved web base URL plus `/api/admin/agent/pgadmin`; set it for a separately mounted API. Never derived from browser headers. |
| `AGENT_PGADMIN_BOOTSTRAP_DIR` | *Required for dashboard setup.* `/var/lib/cloud-agent/pgadmin-bootstrap` for the bundled service. The first administrator chooses pgAdmin's email and password in **Admin → Database**. They are written once to the private `agent-pgadmin-bootstrap` volume, readable only by the control plane and pgAdmin's supplementary group, and never appear in responses, audit records, Compose or source control. pgAdmin manages accounts and passwords after that. |
| `AGENT_PGADMIN_BOOTSTRAP_URL` | *Required for dashboard setup.* Private origin used only to initialize the bundled service, normally `http://pgadmin:5050`. Setup saves it as the pgAdmin URL when none is saved; later requests follow the saved setting, including a reset that disables access. |
| `AGENT_PGADMIN_BOOTSTRAP_PUBLIC_URL` | *Optional.* Public proxy URL for first-time setup, ending in `/admin/agent/pgadmin`, used while no public pgAdmin URL is saved. Without either, setup derives it from the saved web base URL plus `/api/admin/agent/pgadmin`. |
| `AGENT_PGADMIN_ENTRYPOINT_FILE` | *Optional.* Startup wrapper that waits for dashboard setup, then runs pgAdmin's entrypoint. Defaults to the bundled `pgadmin-entrypoint.py`; artifact deployments take it from the release recipe. |
| `AGENT_PGADMIN_SERVERS_FILE` | *Optional.* Read-only server definitions, imported on first initialization. The bundled `pgadmin-servers.json` registers `postgres:5432` with the database and user that `AGENT_POSTGRES_DB` and `AGENT_POSTGRES_USER` name and no password; the entrypoint fills in `${AGENT_POSTGRES_DB}` and `${AGENT_POSTGRES_USER}` in a custom file too. Artifact deployments take the default from the release recipe. |
| `AGENT_PGADMIN_COOKIE_SECURE` | *Optional.* pgAdmin Python boolean, default `True`; `False` only for an HTTP local stack. The proxy scopes pgAdmin's cookies to its route itself, with HttpOnly, SameSite=Lax and, on HTTPS, Secure. |

### Public addresses

| Variable | Value / who provisions |
|---|---|
| `AGENT_WEB_BASE_URL` | *Initial import.* Public web-app URL, for example `https://agents.example.org`. Every emailed link is built from it, never from a request's `Host`. The main API refuses with 403 a POST, PUT, PATCH or DELETE that carries the session cookie and that the browser reports as coming from another origin, unless that origin is this one, the pgAdmin public URL's or, for a browser that sends no `Sec-Fetch-Site`, the request's own host. |
| `AGENT_PUBLIC_API_URL` | *Initial import.* This API's public base URL with its prefix, for example `https://agents.example.org/api`. OAuth callbacks (MCP sign-in, compute registration) are built from it. |

### Own secrets

| Variable | Value / who provisions |
|---|---|
| `AGENT_SETTINGS_ENCRYPTION_KEY` | The settings root key, at least 32 bytes, which encrypts the secrets saved in Admin. Every listener must use the same root; keep it with every database backup. Changing it requires re-encrypting the saved settings first. The `keys` service generates it on a new installation. |
| `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` | *Initial import*, generated into the first settings row when unset. Encrypts the credentials users store, each kind in its own domain: source-control credentials, MCP connections, environment variables and Secrets, SSH server keys, model connection keys and kept subscription sign-ins. The control plane refuses to start without it. Use 32 random bytes, unique per environment: a shorter value is refused. Replacing it needs a separate re-encryption procedure. |
| `AGENT_CONTROL_TOKEN_SECRET` | *Initial import*, generated into the first settings row when unset. Signs host and worker control tokens. Use 32 random bytes, unique per environment: a shorter value is refused. Replacing it invalidates host and worker credentials: running turns end at their next heartbeat, and hosts must be set up again. While it is empty no turn can start, and the queue monitor reports [`execution_unconfigured`](docs/developer/deployment-reliability.md#an-empty-signing-key). |
| `AGENT_DEFAULT_EXECUTION_PROFILE` | *Initial import.* Isolation policy for new conversations. Application default `trusted-v1`; the production Compose file sets `untrusted-kata-v1` and the local one `trusted-v1`. The untrusted profile needs the host's current enrolled credential and the claiming replica's attestation of `io.containerd.kata.v2` with a guest kernel different from the host's. The trusted profile allows runc, for trusted internal or development repositories. Follow-ups and Fork keep the stored policy; callers cannot choose it. |
| `AGENT_ALERT_WEBHOOK_URL` | *Initial import.* An operator-owned JSON webhook for queue incidents and recoveries ([queue monitoring](docs/developer/deployment-reliability.md#detection-after-deployment)) and compute replacement events. Unset, events go only to the structured logs. Payloads carry the event, deployment SHA and aggregate counts; compute events add the Host identity and reason codes, `admin_token_shared_use` (a use of `ADMIN_TOKEN`) the caller's address, method and route, and an alert about a crashed background loop the loop's name. Each step of a delivery times out after five seconds, and the whole delivery after 30. Every address the URL's host resolves to must be public: a loopback, private, link-local or cloud metadata address, or one in `AGENT_EGRESS_PROTECTED_CIDRS`, is refused when the URL is saved in Admin Settings and before each delivery, which connects only to the addresses just checked and follows no redirect. The URL never reaches runners or sandboxes. |
| `AGENT_RESIDENCY_TTL_S` | *Initial import.* How long a member's live-process residency survives between host heartbeats; default and range: [Saved settings](#saved-settings). It governs credential and process ownership only: `AGENT_CHAT_IDLE_TIMEOUT_S` alone decides when a settled sandbox group stops. |
| `ADMIN_TOKEN` | Optional recovery credential for the admin API, and the way into `/setup` when no administrator can sign in. Unset, it grants nothing. Use at least 32 random bytes; startup logs `agent_weak_credential` for a shorter value. It belongs to no person, so every use is recorded in the Audit log (once per source address per hour, and behind a proxy once per address and `User-Agent`) and sent to `AGENT_ALERT_WEBHOOK_URL` when set. Give automation a named admin token instead ([Admin tokens](docs/developer/local-accounts.md#admin-tokens)). |

### Accounts

Every control-plane listener reads `AGENT_LOCAL_SESSION_SECRET` from the process
environment only. Every other variable here is the initial value of a setting in
Admin → Settings, imported once and edited there afterwards; the
[Saved settings](#saved-settings) table gives each one's default and range. Saved
secrets are encrypted and never shown again. See
[accounts](docs/developer/local-accounts.md).

| Variable | Value / who provisions |
|---|---|
| `AGENT_LOCAL_SESSION_SECRET` | Required: at least 32 random bytes; the `keys` service generates it on a new installation. Keys the hashes of session cookies, emailed tokens, named admin tokens and abuse counters. Rotating it ends every session, outstanding link and named admin token; **Admin → Security** then shows each token as ended. |
| `AGENT_LOCAL_SIGNUP_ENABLED` | Defaults to on. `false` closes public sign-up, by email and by phone; existing accounts still sign in. Signing up never grants Agent use. |
| `AGENT_LOCAL_SIGNUP_REQUIRE_EMAIL_VERIFICATION` | Defaults to `true`. `false` treats a new email account as verified at sign-up and sends it no link, so sign-up works without SMTP. Such an address is accepted, not proven: it matches neither the signup domain list nor `AGENT_LOCAL_ADMIN_EMAILS` until a link sent to it is followed. Accounts created while it was on still verify. |
| `AGENT_LOCAL_SIGNUP_APPROVAL` | `manual` (default): every account waits for an administrator. `domains`: a verified account whose proven email domain is on the list **Domains that need no approval** (Admin → Settings → Sign-in) is approved at once; with an empty list, every verified account is. |
| `AGENT_LOCAL_SIGNUP_ADMIN_NOTIFY` / `AGENT_LOCAL_SIGNUP_NOTIFY_EMAILS` | Mail administrators when an application starts waiting for approval, sent at sign-up or later from the waiting list (default on). Recipients are the comma-separated list, or every local administrator with a verified email when it is empty. |
| `AGENT_LOCAL_TERMS_URL` | Optional link to the Terms of Service the sign-up forms ask every new account to accept. Acceptance is required either way. |
| `AGENT_LOCAL_SMS_ENABLED` / `AGENT_LOCAL_SMS_PROVIDER` | Phone sign-up, sign-in and binding with a code sent by text message. Off (`false` / `none`) by default; on needs a configured provider (`tencent`). |
| `AGENT_LOCAL_SMS_DEFAULT_COUNTRY_CODE` / `AGENT_LOCAL_SMS_ALLOWED_PREFIXES` | Digits prepended to a number typed without `+`, and the comma-separated `+` prefixes codes may be sent to (empty: any). |
| `AGENT_TENCENT_CLOUD_SECRET_ID` / `AGENT_TENCENT_CLOUD_SECRET_KEY` / `AGENT_TENCENT_CLOUD_TOKEN` | Tencent Cloud CAM credentials of the `tencent` text message provider (the token only for temporary credentials). This deployment's own; never sent to a host or sandbox. |
| `AGENT_TENCENT_SMS_REGION` / `AGENT_TENCENT_SMS_SDK_APP_ID` / `AGENT_TENCENT_SMS_SIGN_NAME` / `AGENT_TENCENT_SMS_TEMPLATE_ID` | The Tencent SMS application, its approved signature and its approved template, which takes the code and its lifetime in minutes. |
| `AGENT_TURNSTILE_SITE_KEY` / `AGENT_TURNSTILE_SECRET_KEY` | Cloudflare Turnstile for sign-up and phone codes. With no secret key nothing is checked; with one, a missing or rejected token, or no answer from Cloudflare, refuses. |
| `AGENT_LOCAL_ADMIN_EMAILS` | Comma-separated, as HybridInference's `ADMIN_EMAILS`: an account whose **proven** email is listed is approved and made an administrator when it signs in. Proven means a link sent to the address was followed (verification, address change or password reset) or the operator created the account, never an address accepted while verification is off. The list stays in charge: withdrawing a listed account's administration or access is refused until the address is removed from it. |
| `AGENT_LOCAL_TERMS_TEXT` | Plain-text Terms of Service shown at `/terms` and in the sign-up consent when `AGENT_LOCAL_TERMS_URL` is empty. Deployment Terms [site content files](#site-content-files) replace both settings, which Admin then shows read-only. |
| `AGENT_LOCAL_SESSION_TTL_DAYS` | Lifetime of a new sign-in, never extended by use. |
| `AGENT_LOCAL_LOGIN_RATE_LIMIT_PER_15MIN` / `AGENT_LOCAL_LOGIN_ACCOUNT_RATE_LIMIT_PER_15MIN` / `AGENT_LOCAL_LOGIN_RATE_LIMIT_PER_HOUR_PER_IP` | Sign-in windows: per account per address in 15 minutes (also a recognized browser's own window), per account from every address in 15 minutes (counting only attempts the per-address windows let through; the account's recognized browsers share a window of the same size) and per address in an hour (requests without an address of their own share one window of ten times that). |
| `AGENT_LOCAL_SIGNUP_RATE_LIMIT_PER_HOUR` / `AGENT_LOCAL_SIGNUP_RATE_LIMIT_PER_DAY` | Sign-ups per client address, an hour and a day. |
| `AGENT_LOCAL_SIGNUP_REQUIRE_RESOLVED_CLIENT_IP` / `AGENT_LOCAL_UNRESOLVED_SIGNUP_RATE_LIMIT_PER_HOUR` / `AGENT_LOCAL_UNRESOLVED_SIGNUP_RATE_LIMIT_PER_DAY` | Sign-ups whose client address is unknown share one budget, an hour and a day. With the first set to `true` they are refused (503) instead. |
| `AGENT_LOCAL_EMAIL_PROVIDER` | `smtp` (default) or `tencent_ses`. No fallback between them. |
| `AGENT_TENCENT_SES_REGION` / `AGENT_TENCENT_SES_FROM_EMAIL` / `AGENT_TENCENT_SES_FROM_NAME` | Tencent SES region, approved sender address and display name, with the `AGENT_TENCENT_CLOUD_*` credentials. |
| `AGENT_TENCENT_SES_TEMPLATE_VERIFICATION` / `AGENT_TENCENT_SES_TEMPLATE_PASSWORD_RESET` / `AGENT_TENCENT_SES_TEMPLATE_APPROVAL` / `AGENT_TENCENT_SES_TEMPLATE_REJECTION` / `AGENT_TENCENT_SES_TEMPLATE_ADMIN_SIGNUP` / `AGENT_TENCENT_SES_TEMPLATE_NOTICE` | Approved SES template ids (0: none). Verification and password reset are required; any other mail without its own template goes through the notice template. |
| `AGENT_TENCENT_SES_TEMPLATE_VERIFICATION_CODE` | Approved SES template id (0: none) for verification mail that shows its six-digit code, with `{{code}}` beside `{{link}}` and `{{site_name}}`. Without one, verification mail goes through the verification template with its link alone, and the sign-up pages ask for no code. |
| `AGENT_SMTP_HOST` / `AGENT_SMTP_PORT` | Mail relay for verification, password-reset and address-change links and the account notices. Port defaults to 587, or 465 with `AGENT_SMTP_SECURITY=tls`. Without a host and sender, email sign-up is closed while verification is required, and recovery answers 503. |
| `AGENT_SMTP_SECURITY` | `starttls` (default), `tls` for implicit TLS, or `none` for a local relay. |
| `AGENT_SMTP_USERNAME` / `AGENT_SMTP_PASSWORD` | Optional relay credentials. Never logged. The saved password is sent only to the host, port and security it was saved with: in Admin Settings, changing any of them needs the password entered again, or cleared, in the same save. |
| `AGENT_SMTP_FROM` | Sender address of account mail, e.g. `Cloud Agent <no-reply@example.org>`. Links in it are built from `AGENT_WEB_BASE_URL` only. |

### Sandbox archives

Automatic lifecycle archives and **Archive and delete** share one policy,
set only in **Admin → Settings → Sandboxes**; no environment variable sets it or
its destination. Archives go to `s3://<bucket>/cloud-agent/sandbox`, and the
bucket defaults to `freeinference`. The policy holds the bucket, region, upload
size limits, and either an AWS access key, whose secret is encrypted with the
settings key and never returned by the admin API, or workload identity fields
(a customer-managed KMS key ARN and the expected bucket owner). Hosts hold no S3
credential: the control plane signs each archive request a Sandbox Manager
makes, with the access key or, without one, the standard AWS SDK credential
chain. Each Sandbox Manager keeps the local state of both, restorable
checkpoints included, in `AGENT_SANDBOX_ARCHIVE_STATE_DIR`. See
[Sandbox archives](docs/developer/operations.md#sandbox-archives) for IAM,
bucket versioning and rollout.

| Variable | Value / who provisions |
|---|---|
| `AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE` | *Optional.* Absolute path to a private Compose override, kept outside the checkout and limited to the main `control-plane` service, apart from a service's `logging` ([request logs](docs/developer/operations.md#the-edge-and-request-logs)) and the model relay's [direct route](docs/developer/operations.md#a-provider-on-the-same-machine). `deploy.sh` requires a readable regular file and applies it after the release's own overlays. |
| Standard AWS SDK credentials | Needed only when the policy has no saved access key: the main control plane then signs every host's archive requests, and signs and verifies deletion archives, through the SDK chain, preferably with an IAM workload role. The base Compose file forwards no AWS variables, so put environment or shared-profile credentials in `AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE`. No AWS credential reaches a host, a sandbox, the web app or the MCP listener. |

[Sandbox archive storage](docs/developer/operations.md#sandbox-archive-storage)
lists the permissions, retention and verification requirements.

### Behaviour switches read by the control plane

| Variable | Value / who provisions |
|---|---|
| `COMPOSE_PROFILES` (`edge`, `pgadmin`, `github-relay`) | Read by `docker compose`, not by the service. `edge` starts the nginx edge for a deployment with its own hostname: `/api/*` goes to the control plane with the prefix stripped, everything else to the web app. `pgadmin` starts the private database UI. `github-relay` starts the GitHub relay (see `AGENT_SANDBOX_GITHUB_RELAY_CA_FILE`). Combine them with commas, for example `edge,pgadmin`. |
| `AGENT_EDGE_BIND` / `AGENT_EDGE_PORT` | Where the edge listens; defaults `127.0.0.1` / `3003`. Only meaningful with the `edge` profile. The edge believes `X-Forwarded-For` from private addresses, so bind it elsewhere only where Docker NATs the port: through docker-proxy (an IPv6 address without ip6tables NAT, rootless Docker, Docker Desktop) every client arrives from the bridge's gateway and could choose its own recorded address (`deploy/control-plane/edge.nginx.conf`). |
| `AGENT_CONTROL_PLANE_BIND` / `AGENT_CONTROL_PLANE_PORT` | Compose main-API binding, defaults `127.0.0.1` / `8000`. Put a TLS reverse proxy in front of public access. |
| `AGENT_MCP_RELAY_BIND` / `AGENT_MCP_RELAY_PORT` | Compose MCP-only listener binding, defaults `127.0.0.1` / `8001`. Keep sandbox tools on this listener. |
| `AGENT_MODEL_RELAY_BIND` / `AGENT_MODEL_RELAY_PORT` | Compose model relay binding, defaults `127.0.0.1` / `8002`. The `model-relay` service always runs and refuses every request while no provided connection exists. It adds the deployment's provider key to requests that carry a running turn's placeholder, so only the hosts' `model-tunnel` should reach it; keep it off the public edge. See [Provided models](docs/developer/operations.md#provided-models). |
| `AGENT_MODEL_RELAY_DIRECT_ROUTE` | *Optional.* `<provider's https:// origin>=<its address inside>`, for example `https://models.example=http://gateway:3001`: the model relay sends its requests for that one provider to the address inside, which must be private. Read by the `model-relay` service alone, which does not start on a value it cannot use. A Compose override must also join the relay to the provider's network. See [A provider on the same machine](docs/developer/operations.md#a-provider-on-the-same-machine). |
| `AGENT_WEB_BIND` / `AGENT_WEB_PORT` | Compose web-server binding, defaults `127.0.0.1` / `3002`. |
| `AGENT_EDGE_CONFIG_FILE` | Host-side nginx configuration mounted read-only by the edge service. Default `./edge.nginx.conf`, relative to the Compose file. |
| `AGENT_SITE_CONTENT_DIR` | Host-side directory of [site content files](#site-content-files) mounted read-only by the control plane at `/etc/cloud-agent/site`. Default `./site-content`, relative to the Compose file: the recipe's empty directory, which configures none of them. |
| `AGENT_NETWORK_NAME` | Control-plane Compose network name, default `cloud-agent`. Use distinct names for independent stacks. |
| `AGENT_SESSION_COOKIE_SECURE` | *Initial import*, default on. Set `false` **only** for a whole stack on plain `http://localhost`: a cookie without `Secure` can be taken by anyone on the network path. On, the session and device cookies are `__Host-cloud_agent_local_session` and `__Host-cloud_agent_device`, names another host on the same site cannot set. Off, they use the plain names `cloud_agent_local_session` and `cloud_agent_device`, which are never read while it is on. |
| `AGENT_API_DOCS` | *Initial import.* Saved as **Public API documentation** in Admin → Settings → Security; default off, checked on every request. On, the main API serves `/docs`, `/redoc` and `/openapi.json`; turn it on only on a development stack, because the schema is unauthenticated and the two pages load scripts from a CDN at a floating version. The MCP-only listener never serves them. |
| `AGENT_MAX_STREAMS_PER_USER` | *Initial import.* Saved as **Open live views** in Admin → Settings → Tasks (default and range: [Saved settings](#saved-settings)), checked when a stream opens: how many live-update streams (the change stream and the streams of running turns) one account may hold open on one control-plane process. One more answers 429 with `Retry-After`, which the web app backs off on. A browser tab holds one change stream plus one per conversation it watches. |
| `AGENT_TRUST_PROXY_HEADERS` | *Initial import*, default off. The shipped edge needs no setting: the control plane believes `X-Forwarded-For` from it alone, recognising it as the peer its Compose service name, `edge`, resolves to, and the edge overwrites the header with the client it derived (`deploy/control-plane/edge.nginx.conf`: the header of a hop on loopback or a private network is believed, a load balancer with a public address has to be named there). Set `true` only when a proxy of your own is the only way to the control plane and writes `X-Forwarded-For`: the header is then believed from every peer, so anything else that reaches the API, a host through its tunnel for one, chooses its own address. Only the rightmost entry, the one that proxy wrote, is read, as an address, for the audit trail and the per-address rate limits: a port after it is dropped, with the brackets around an IPv6 address (`198.51.100.7:40001` and `[2001:db8::7]:40001` count as `198.51.100.7` and `2001:db8::7`), the address is recorded in one spelling (`::ffff:198.51.100.7` as `198.51.100.7`, `2001:DB8:0::7` as `2001:db8::7`), and an entry that still names no IP address counts as the socket peer, as a request without the header does. An address in a loopback, private or link-local range is a proxy's or a local network's, not one client's: it keys no per-address limit. Sign-in attempts, mail and phone-code sends from all such addresses share one window per limit, at ten times it, beside the per-account and per-number windows, device cookies and the captcha (sign-up treats them as clients it cannot resolve), and the control plane logs `agent_client_addresses_collapsed` once. |
| `AGENT_RUNTIME_REGISTRY_URL` | *Initial import.* Saved as **Package registry** in Admin → Settings → Servers; empty is `https://registry.npmjs.org`. Version lists come from it, and each heartbeat answer tells hosts to download from it. Until every online host that downloads agent versions reports the saved registry, **Agent versions** there names the hosts still missing it and updates are refused. On a host, this variable is only the registry before its first heartbeat answer. An unreachable registry blocks updating and nothing else. |
| `AGENT_DEPLOYMENT_SHA` | The exact commit this API serves. The production Compose stack requires it and `deploy/control-plane/deploy.sh` exports it; do not edit it by hand during a rollout. A host replica claims new retained groups only while it advertises the completed marker for this commit, so a pending or failed host deployment cannot claim through a freshly started API. The local stack generates its own marker. |

### Source control

Every variable here except `AGENT_GITHUB_APP_PRIVATE_KEY_PATH` and
`AGENT_GITHUB_APP_PRIVATE_KEY_FILE` is an *initial import* into Admin → Settings
→ Integrations (`AGENT_GITHUB_API` under Advanced).

| Variable | Value / who provisions |
|---|---|
| `AGENT_GITHUB_APP_ID` | The GitHub App used for repository access. Setting it turns on key loading; an unreadable key makes GitHub unavailable and is retried every 30 seconds. Set the App's Callback URL for this deployment and turn on Request user authorization (OAuth) during installation; it needs no Setup URL ([credentials](docs/developer/operations.md#2-credentials)). |
| `AGENT_GITHUB_APP_CLIENT_ID` | GitHub App OAuth client ID for users connecting their own GitHub account. |
| `AGENT_GITHUB_APP_CLIENT_SECRET` | GitHub App OAuth client secret. Store outside Git; rotate when changing the App's audience. |
| `AGENT_GITHUB_APP_PRIVATE_KEY_PATH` | *Bootstrap.* Path inside the container to a read-only PEM key; the supported Compose file mounts it at `/etc/cloud-agent/github-app.pem`. A key saved in Admin Settings takes precedence, and a change of the GitHub API address there needs one ([where a saved credential goes](docs/developer/operations.md#editing-settings)). Keep private keys out of environment variables, `docker inspect` output and logs. |
| `AGENT_GITHUB_APP_PRIVATE_KEY_FILE` | Host-side key file mounted read-only by control-plane Compose at `/etc/cloud-agent/github-app.pem`. Default `/dev/null` supplies no key. This differs from the in-container `_PATH` setting. |
| `AGENT_GITHUB_APP_PRIVATE_KEY` | Inline PEM, imported once like the others; Compose does not forward it, so it arrives only through an override. Set or replace an inline key in Admin Settings, where it is encrypted and never returned to the browser. |
| `AGENT_GITHUB_APP_INSTALL_URL` | `https://github.com` authorization/installation URL used by the Connect GitHub flow; any other host, scheme or port is refused when saved or imported. The App, OAuth credentials and this URL must all be configured for user connections. |
| `AGENT_GITHUB_COAUTHOR` | The co-author agents name in their commits, as `Name <email>`. Use the App bot's noreply address, `<bot-user-id>+<app-slug>[bot]@users.noreply.github.com`, so GitHub shows its avatar beside the owner's. Empty: commits name the owner only. Agents always author commits as the conversation's owner. |
| `AGENT_GITHUB_API` | Default `https://api.github.com`: where the control plane sends GitHub App, token and repository requests, and with them the App's credentials and owners' tokens. Only an `https://` address without a user name, password, query or fragment is accepted when saved or imported. A saved value that breaks this rule is kept rather than replaced by the default, and GitHub stays unavailable (`source_control_load_failed`, reason `api_url_unusable`) until it is replaced. GitHub Enterprise Server is not supported: Connect GitHub uses GitHub.com's OAuth and installation URLs, and the GitHub relay serves only `github.com` and `api.github.com`. |
| `AGENT_GITLAB_OAUTH_CLIENT_ID` | GitLab.com OAuth application client ID for user connections. The application needs only the `read_user` and `read_api` scopes. |
| `AGENT_GITLAB_OAUTH_CLIENT_SECRET` | GitLab.com OAuth client secret; store outside Git. |
| `AGENT_GITLAB_OAUTH_REDIRECT_URI` | Public OAuth callback URI registered with GitLab, normally `<frontend>/connected?provider=gitlab`. Must use HTTPS, except for localhost development, and anything else is refused when saved or imported; update the registration when the deployment URL changes. |
| `AGENT_REPO_ALLOWLIST` | Comma-separated `owner/name` entries or `owner/*` rules, matched case-insensitively. Not per user: every user admitted to Cloud Agent may have the platform clone the listed repositories with this deployment's GitHub App, without connecting GitHub, so list only repositories all of them may work on. It grants no push: agents push and open pull requests only with their owner's own GitHub connection, through the GitHub relay. Empty grants no allowlist access. |

### MCP

Cloud Agent owns MCP discovery, per-user credentials, authorization and attempt
fencing. Users add remote URLs, imported `mcpServers` snippets or stdio launch
specs; templates only prefill the form, and environment variables neither add
servers nor grant access to them. Credentials live per user in
`agent_mcp_connections`, encrypted with
[`AGENT_SOURCE_CONTROL_ENCRYPTION_KEY`](#own-secrets). The public base URL,
GitHub sign-in and both `ALLOW` switches below are *initial imports* into
Admin → Settings → Integrations: GitHub sign-in in its MCP group, the rest under
Advanced. A switch applies from the next request on, and turning one off ends
the open MCP sessions it refuses, with the calls running in them, within a
minute. The MCP tunnel is a host setting
([Tunnels and relays](#tunnels-and-relays)).

| Variable | Value / who provisions |
|---|---|
| `AGENT_MCP_PUBLIC_BASE_URL` | *Optional override* of the public API base for MCP OAuth callbacks, including the API prefix, for example `https://example.com/agents/api`. The callback is `<base>/v1/agent/mcp/oauth/callback/<connection-id>`, after which the browser returns to `<AGENT_WEB_BASE_URL>/settings/plugins`. Unset, `AGENT_PUBLIC_API_URL` is used; never derived from request headers. With neither, browser authorization is unavailable and static credentials still work. |
| `AGENT_MCP_GITHUB_CLIENT_ID` / `AGENT_MCP_GITHUB_CLIENT_SECRET` | *Optional initial import* for GitHub MCP browser sign-in. Register a service-owned GitHub OAuth App or GitHub App with callback `<public API base>/v1/agent/mcp/oauth/callback/github`. With both values and a public callback base, the preset defaults to browser sign-in and each user authorizes their own account. The client secret stays in encrypted settings; user tokens stay in their MCP connections. Prefer a GitHub App limited to the needed repositories and permissions (Contents and Pull requests read and write when agents publish changes); an OAuth App requests `repo` and `read:org`, and `repo` permits writes. A personal access token remains an option for narrower access. |
| `AGENT_MCP_ALLOW_PRIVATE_TARGETS` | Whether a user-added MCP connection may dial private and loopback addresses. Off by default: a connection that reaches loopback reaches **this** service. Turn it on only for MCP servers on a private network you trust. The ranges the platform never dials, such as the cloud metadata service, and the blocks in `AGENT_EGRESS_PROTECTED_CIDRS` stay refused. |
| `AGENT_MCP_ALLOW_PLAIN_HTTP` | Whether a user-added MCP connection may use `http://`. Off by default, because the credential would travel in the clear; it is separate from the private-target switch because it is a separate risk. |
| `AGENT_MCP_SERVERS` | **Not operator-set.** The runner publishes the relay endpoints under this name, as one JSON object of `{alias: url}`, for the image's CLI wrappers to merge into their CLI's MCP configuration. A hand-set value would point a sandbox at servers nobody connected. |
| `AGENT_MCP_TOKEN` | **Not operator-set.** The generated sandbox runtime config references `${AGENT_MCP_TOKEN}` for the relay credential the runner injects at launch, the chat process's residency credential. A hand-set value would be a static tool credential shared by every job. |

### Model connections

| Variable | Value / who provisions |
|---|---|
| `AGENT_MODEL_CONNECTIONS_ENABLED` | Whether owners may add model connections (OpenAI Chat Completions or Responses, Anthropic Messages) and start turns on them, and whether turns start on connections the deployment provides. On unless set to `0`, `false` or `no`. Connections are the only inference, so off stops every new turn; turns already admitted still run or fail. Set it to `false` to hold new turns during maintenance, then unset it. |

### Web search

| Variable | Value / who provisions |
|---|---|
| `WEB_SEARCH_PROVIDER` | *Optional initial import.* Provider behind the built-in `web_search` tool: `auto` (default; the first of Serper, Brave and Parallel that has a key), `serper`, `brave` or `parallel`. Saved in Admin → Settings → Integrations → Web search. The supported control-plane Compose file does not pass it: set it in Admin Settings, or pass it through an override for the first import. |
| `SERPER_API_KEY` / `BRAVE_SEARCH_API_KEY` / `PARALLEL_API_KEY` | *Optional initial import.* Provider keys for the built-in `web_search` tool, stored encrypted in Admin → Settings → Integrations → Web search and never sent to a sandbox. Queries go only to the provider in use; review its data-use, retention and end-user terms before saving its key. Imported once, as above. |

### Sandbox settings from the admin pages

The host settings in the table below are set from the admin pages, not in each
host's `.env`. **Admin → Settings → Sandboxes** sets a value for every server
(document `servers` of `PUT /admin/agent/configuration`), with the terminal,
workspace and storage limits and **Move a turn after silence of** under Advanced,
and a server's settings under **Servers** set one for that server alone
(document `server` of the same request, with the server's name as `host`). The
[operations guide](docs/developer/operations.md#sandbox-settings) shows a request.
A host uses, highest first:

1. the value set for that server;
2. the value set for every server;
3. the built-in default.

Each heartbeat answer carries the complete effective values, so a host applies a
change within about 30 seconds, without a redeploy; clearing a value falls back
to the next level. A host's environment values apply only until its first
settings answer. Its first complete heartbeat also imports its non-default values
once as that server's values, unless an administrator has already set or reset
them. The ranges are typo guards, not capacity statements.

Nothing running is interrupted. A turn keeps the time limit it started with, and
a sandbox keeps the session capacity and CPU, memory and disk limits it was
created with; Fork members share them. The sandbox manager applies terminal
limits from its next sweep. The page shows a value as *applying* until the host
confirms it.

CPU is entered in cores and stored in millicores (1 core = 1000); memory and disk
take MiB, GiB or TiB.

A positive disk limit sets Docker's `--storage-opt size=<MiB>M` on the writable
layer: the workspace, caches and installed files, not the image or memory-backed
temporary files. It needs Docker `overlay2` on XFS mounted with project quotas
(`pquota` or `prjquota`); otherwise Docker refuses to create the container. A
positive limit is recommended on every server that runs `untrusted-kata-v1`,
whose sandboxes otherwise share one unbounded disk. A server at 0 still takes
untrusted work; it logs a warning, and its page shows **No container
disk quota**. Apart from this limit, disk is guarded only at admission, by
`AGENT_STORAGE_MIN_AVAILABLE_MIB`.

`AGENT_KATA_GUEST_NETWORK_RESYNC_S` at 0 makes every activation of a running
Kata sandbox rewrite `/etc/hosts` and `/etc/resolv.conf` inside its guest; above
0, the sandbox manager skips that while both files read back current. It is not
yet qualified on a Kata host
([#1056](https://github.com/HarvardMadSys/cloud-agent/issues/1056)): keep 0.

The table is generated from
[`cloud_agent_shared/host_settings.py`](apps/backend/cloud_agent_shared/host_settings.py),
the registry the admin pages and the hosts check values against. After changing
the registry, run `uv run python scripts/render_environment_settings.py`;
`tests/unit/test_environment_inventory.py` fails while the table is out of date.

<!-- host-settings:begin: generated, edit the registry instead -->

| Variable | Admin label | Default | Range | What it sets |
|---|---|---|---|---|
| `AGENT_SANDBOX_CPU_MILLICORES` | CPU | 2,000 millicores | 100 to 256,000 millicores | CPU limit shared by all sessions in one new sandbox. Existing sandboxes and their forks keep the limit they were created with. |
| `AGENT_SANDBOX_MEMORY_MIB` | Memory | 4,096 MiB | 128 to 1,048,576 MiB | Memory limit shared by all sessions in one new sandbox. Existing sandboxes and their forks keep the limit they were created with. |
| `AGENT_SANDBOX_DISK_MIB` | Disk | 0 MiB | 0 to 16,777,216 MiB | Writable disk limit for one new sandbox; 0 means no quota. Needs XFS with project quotas. Existing sandboxes keep their limit. |
| `AGENT_TIMEOUT_S` | Longest turn | 7,200 seconds | 60 to 86,400 seconds | How long one agent turn may run before the host stops it. Applies to turns that start after the server picks the value up. |
| `AGENT_SOURCE_IMPORT_MAX_MIB` | Largest repository | 1,024 MiB | 1 to 65,536 MiB | Largest repository a session, environment test or prebuild may import, files and Git objects together. A larger one fails at the start. |
| `AGENT_CHAT_IDLE_TIMEOUT_S` | Stop an idle sandbox after | 1,800 seconds | 60 to 604,800 seconds | How long an unused sandbox keeps running before it is stopped; it restarts on the next turn. Applies from each sandbox's next idle period. |
| `AGENT_STORAGE_MIN_AVAILABLE_MIB` | Free disk to keep | 5,120 MiB | 1 to 1,048,576 MiB | New sandboxes are declined below this much free sandbox storage. Existing sessions can resume. Raise it when you raise Largest repository. |
| `AGENT_SHARED_RESIDENT_CAPACITY` | Tasks per sandbox | 8 | 2 to 128 | How many sessions, a conversation and its forks, one new sandbox can hold. Fork is refused once it is full. Existing sandboxes keep theirs. |
| `AGENT_RESTORE_POINTS_PER_SANDBOX` | Restore points | 0 | 0 to 100 | How many earlier states of a sandbox's files are kept, so that owners can undo a run's file changes. 0 turns it off. |
| `AGENT_LEASE_TTL` | Move a turn after silence of | 120 seconds | 41 to 900 seconds | How long a claimed turn stays with its server between renewals before another server may take it. Applies to turns claimed later. |
| `AGENT_TERMINAL_IDLE_TTL_SECONDS` | Close an idle terminal after | 1,800 seconds | 60 to 86,400 seconds | How long an interactive terminal may sit with no input or output before it is closed. Applies to open terminals too. |
| `AGENT_TERMINAL_HARD_TTL_SECONDS` | Close any terminal after | 28,800 seconds | 60 to 86,400 seconds | The longest one terminal may stay open, even in use. A shorter value also closes open terminals already past it. |
| `AGENT_TERMINAL_MAX_SESSIONS` | Terminals per server | 64 | 1 to 4,096 | How many interactive terminals one server may hold open at once, across all sessions. A lower value refuses new terminals and closes none. |
| `AGENT_TERMINAL_MAX_SESSIONS_PER_WORKSPACE` | Terminals per sandbox | 4 | 1 to 4 | Maximum open terminals in one shared workspace. A lower value refuses new terminals and closes none. |
| `AGENT_WORKSPACE_COMMAND_TIMEOUT_S` | Command timeout | 60 seconds | 1 to 120 seconds | Default time limit for commands and Git inspection in the workspace. Applies to new requests. |
| `AGENT_WORKSPACE_FILE_WRITE_MAX_MIB` | Largest file write | 2 MiB | 1 to 2 MiB | Largest UTF-8 file replacement accepted by the workspace editor. Applies to new requests. |
| `AGENT_WORKSPACE_FILE_PREVIEW_MAX_KIB` | Largest file preview | 512 KiB | 1 to 512 KiB | Largest file preview returned by the workspace browser. Applies to new requests. |
| `AGENT_WORKSPACE_COMMAND_OUTPUT_MAX_MIB` | Largest command output | 2 MiB | 1 to 2 MiB | Maximum output from a workspace command or Git inspection. Larger command output stops the command. |
| `AGENT_WORKSPACE_DIRECTORY_MAX_ENTRIES` | Entries per folder | 5,000 | 1 to 5,000 | Maximum entries returned for one directory in the workspace browser. Applies to new requests. |
| `AGENT_WORKSPACE_DOWNLOAD_MAX_MIB` | Largest download | 1,024 MiB | 1 to 16,384 MiB | Largest workspace one download may hold, before compression. Its Git data counts too, though it is left out. Applies to new requests. |
| `AGENT_TERMINAL_BUFFER_MAX_MIB` | History kept | 2 MiB | 1 to 2 MiB | Output history retained for reconnecting terminal viewers. Applies to open terminals too. |
| `AGENT_TERMINAL_BUFFER_MAX_EVENTS` | History kept, events | 4,096 | 2 to 4,096 | Maximum events retained in a terminal's output history. Applies to open terminals too. |
| `AGENT_TERMINAL_OUTPUT_MAX_MIB` | Largest output | 32 MiB | 1 to 32 MiB | Total output allowed during one terminal's lifetime. An open terminal exceeding a lower limit stops on its next output. |
| `AGENT_TERMINAL_INPUT_MAX_KIB` | Largest paste | 64 KiB | 1 to 64 KiB | Maximum input accepted in one terminal request, including pasted text. Applies to new requests. |
| `AGENT_TERMINAL_MAX_STREAMS_PER_SESSION` | Viewers per terminal | 4 | 1 to 4 | Maximum concurrent streams viewing one terminal. A lower value refuses new viewers and disconnects none. |
| `AGENT_KATA_GUEST_NETWORK_RESYNC_S` | Rewrite Kata network files every | 0 seconds | 0 to 600 seconds | Keep 0 until qualified on a Kata host. Above 0, a Kata sandbox's network files are rewritten less often. Applies from the next activation. |

<!-- host-settings:end -->

The Sandbox Manager runs at most 16 workspace commands and Git inspections at
once per host and 4 per workspace; one more is refused with 429. A command that
times out or overflows its output limit is stopped with its own process group,
so other sessions and terminals in the shared container keep running. A Claude
Code or Codex record over 8 MiB, such as the result of reading a large PDF, is
kept without its large values, which a notice replaces, and the turn goes on. A
record of another agent over 8 MiB, or one of these two over 256 MiB, stops its
member process. In a record, what
is nested more than 5,000 levels deep is replaced by a notice, as is an integer
of more than 4,300 digits. Events are capped at 256 KiB, a value nested more
than 64 levels deep in one is stored as its JSON text, and text Postgres cannot
store (a NUL or an unpaired surrogate) becomes U+FFFD.

### Optional compute-resource management

These values belong only to the stable main control plane, not its MCP-only
listener, any Host or any sandbox. See
[the compute runbook](docs/developer/operations-compute.md) for deployment
profiles, verified SSH access and CloudLab setup. Without them, manual Host
management still works.

| Variable | Meaning |
| --- | --- |
| `AGENT_COMPUTE_SANDBOX_IMAGE_REPOSITORY` | Where automatic Server setup looks for this release's sandbox image, `<repository>:sandbox-<commit>`. Default `ghcr.io/harvardmadsys/cloud-agent-sandbox`; empty turns the lookup off. The image is used when it exists (checked anonymously) and its digest has the build-provenance attestation that `HarvardMadSys/cloud-agent`'s publish workflow on `dev` signed for that commit; a mirror serving the same digest qualifies. The generated Host configuration then pulls `<repository>:sandbox-{deployment_sha}` with `AGENT_SANDBOX_IMAGE_PULL=true`, each deploy giving the Host the digest proven for the commit it deploys, so its chats record a registry digest and can be restored on another Host. Otherwise the Host builds its own image and its chats stay on it. |
| `AGENT_COMPUTE_SECRET_KEY` | *Initial import*, generated when unset: the key, at least 32 bytes, for stored compute connections and Admin-managed deployment profiles, itself stored encrypted under the settings root key. Later `.env` values are ignored, so you can delete the line; back up the settings root key with the database. |
| `AGENT_CONTROL_PLANE_SSH_HOST` | First-time Server setup address of the service node. The supported deployer defaults it to the node's FQDN, else its hostname; set it for another deployment system or SSH alias. Saved setups take precedence. |
| `AGENT_CLOUDLAB_API_URL` | *Initial import.* CloudLab's HTTPS Portal API, `https://boss.emulab.net:43794`, not the portal's web address `www.cloudlab.us`. Unset disables CloudLab. |
| `AGENT_COMPUTE_REGISTRATION_URL` | *Initial import.* Optional HTTPS address new CloudLab nodes post their SSH host keys to, ending in `/v1/compute/node-registrations`. Unset, it is `AGENT_PUBLIC_API_URL` plus that path, when that URL is HTTPS. A node checks the control plane's certificate before sending its one-time token. Without either, new CloudLab experiments cannot register their keys, which is their default; choose verified keys saved on the SSH key instead. |

## Host agent (`cloud_agent_host`)

### The stack's own identity

`deploy/host/deploy.sh` and `deploy/host/sandbox_host.sh` read these, not
Compose: they name the stack rather than configure it.

| Variable | Value / who provisions |
|---|---|
| `COMPOSE_PROJECT` | Required host-stack project name, with no host default. It prefixes containers, images and networks, and reusing a name lets a second deployment recreate the first stack, so give sibling environments distinct names such as `cloud-agent-sandbox-staging` and `cloud-agent-sandbox-prod`. The control-plane deploy script defaults its own project to `cloudagent`. |
| `AGENT_HOST_STATE_ROOT` | Host path for the host credential, upload receipts and sandbox archive state; host Compose default `/var/lib/hybridinference/agent-host`. Use a unique path per execution environment (required when `SIBLING_COMPOSE_PROJECTS` is set) and back it up with retained host state. |
| `AGENT_RUNNER_STOP_GRACE` / `AGENT_SANDBOX_MANAGER_STOP_GRACE` | Compose shutdown windows, defaults `5m` / `30s`. The runner drains active children; sandbox manager cleanup follows the runner drain. The sandbox manager stops the running sandboxes before it uploads anything, and the next one finishes the archives of stopped sandboxes that the window cut off. |
| `SIBLING_COMPOSE_PROJECTS` | Comma-separated projects on this machine that belong to the other environment. The deploy guard reports containers shaped like this stack under any project it does not know, so name each legitimate sibling here. Setting it makes `AGENT_HOST_STATE_ROOT` required: sharing that path would share an enrollment credential. |
| `SHARED_READY_TIMEOUT` | Seconds the deploy scripts wait for the two parallel rollout halves, default 900: the host for cold-start MCP and control endpoints, the control deploy for a fresh exact-SHA heartbeat and reverse sandbox manager probes. A rollout watchdog, not a chat timeout. |

### Scheduling

| Variable | Notes |
|---|---|
| `AGENT_HOST_CREDENTIAL` | What `/v1/agent/host/register` returns. It authenticates and names this machine's heartbeats and claims; there is no shared claim credential. Removing the host revokes it. The runner normally reads the persisted file (`AGENT_HOST_CREDENTIAL_FILE`) instead. |
| `AGENT_LEASE_TTL` | Attempt lease length. *Host bootstrap*: the admin **Move a turn after silence of** setting (for all servers or one) replaces it from the next heartbeat, and a host imports this value once as its own server setting. Default and range: [admin pages](#sandbox-settings-from-the-admin-pages). A turn renews with the lease it was claimed with. See [Runner lease failures](docs/developer/runner-lease-troubleshooting.md). |
| `AGENT_TIMEOUT_S` | Hard limit on one running Agent CLI turn. Reaching it interrupts and fails the turn; the chat goes on if the CLI ended the turn itself. It has nothing to do with chat idleness or the sandbox lifecycle. The [admin pages](#sandbox-settings-from-the-admin-pages) override it and give its default and range. |
| `AGENT_RUNNER_HOST` | Execution environment name redeemed by `AGENT_ENROLL_TOKEN` at first registration. After enrollment the credential decides the identity, and changing this value renames nothing; use `AGENT_PHYSICAL_HOST` to group environments for display. |

### Sandbox Manager, runtime and reporting

| Variable | Notes |
|---|---|
| `AGENT_SANDBOX_MANAGER_URL` | How a runner reaches its sandbox manager, normally the Compose service URL. The control plane always finds a sandbox manager through the attempt's enrolled host row, never through this. |
| `AGENT_SANDBOX_MANAGER_ADVERTISE_URL` | The sandbox manager URL the runner reports at enrollment, when it differs from the one it dials. `deploy/host/docker-compose.sandbox.yml` requires it, even on the control plane's machine, because separate Compose networks cannot resolve the service name; only the integrated local stack can omit it. Set it to the far end of the reverse forward (`AGENT_SANDBOX_MANAGER_REVERSE_BIND`/`_PORT`) and never without that tunnel, or every terminal, file listing and Git status answers 503. |
| `AGENT_SANDBOX_MANAGER_TOKEN` | The host's own sandbox manager credential, which its runner and the control plane present to it. The control plane derives it from `AGENT_CONTROL_TOKEN_SECRET` and the host's name and saves it nowhere; server setup writes it into the host's `.env`. No other host's sandbox manager accepts it. After the signing key changes, every host answers 401 until it is set up again. |
| `AGENT_SANDBOX_MANAGER_REVERSE_BIND` / `AGENT_SANDBOX_MANAGER_REVERSE_PORT` | Required reverse listener for a standalone host. Bind the control plane's stable Docker bridge gateway address, never loopback or `0.0.0.0`, and give each simultaneously deployed Host its own port. The advertised URL must match. |
| `AGENT_SANDBOX_MANAGER_REVERSE_TARGET_HOST` / `AGENT_SANDBOX_MANAGER_REVERSE_TARGET_PORT` | Host-side target of that reverse forward, defaults `sandbox-manager` / `8092`. |
| `AGENT_SANDBOX_MANAGER_URL_ALLOWED_HOSTS` | *Initial import.* Comma-separated allowlist of the addresses hosts may register as their sandbox manager, which then receive the control plane's calls and that host's credential. A bare hostname admits that host on any scheme and port; a `scheme://host:port` origin admits only that origin, which separates sandbox managers behind one reverse-tunnel address. Unset accepts any hostname; a production deployment should name its machines. URLs must be bare origins, and link-local addresses, where cloud metadata answers, are always refused. Automatic CloudLab setup expects the bridge address as a bare hostname entry. |
| `AGENT_CONTROL_PLANE_URL` | Runner URL for registration, claims and heartbeats. Standalone Compose derives it from the main-API tunnel alias `AGENT_CONTROL_PLANE_HOSTNAME`, not the MCP alias. Pointing it at the MCP-only listener returns 404 for control requests. If you set another address, let no proxy on the way limit the number of requests: a running turn uploads its output several times a second. |
| `AGENT_WORKER_ID` | Worker-name prefix, default `runner`. The runner appends process identity so concurrent turn children have distinct worker names. Only the complete local stack sets it; the host stack does not pass it on. |
| `AGENT_REPO_CLONE_BASE_URL` | Base the trusted runner builds source clone URLs from, default `https://github.com`; never job input. Only the complete local stack sets it, to its private `git://local-repo` fixture; the host stack does not pass it on. `http`, `https` and `git` work, but a clone token is sent only over HTTPS. An address with a login in it is refused, because each sandbox keeps the address as its Git `origin`. |
| `AGENT_SOURCE_IMPORT_MAX_MIB` | Largest repository a new chat's first turn, an environment test or a prebuild may import, in MiB. It counts the working tree **and** the fetched commit's Git objects, which store most content a second time, so 600 MB of files can already exceed the default. Past it the turn fails before the agent starts with `source checkout … exceeds this host's … retained import size limit`, and a follow-up, a test or a prebuild fails the same way: raise the limit or shrink the repository. The clone stops at the limit, so it never fills the disk. Each concurrent import spools the archive to the runner container's disk, not memory, and the `docker cp` timeout grows by two minutes per GiB. The [admin pages](#sandbox-settings-from-the-admin-pages) override it and give its default and range. |
| `AGENT_TERMINAL_IDLE_TTL_SECONDS` | Closes an interactive terminal after this long with no input or output. It never stops the chat container. The [admin pages](#sandbox-settings-from-the-admin-pages) override it and give its default and range. |
| `AGENT_TERMINAL_HARD_TTL_SECONDS` | Longest lifetime of one terminal, even while in use; it bounds how long a terminal's credentials stay exposed. The [admin pages](#sandbox-settings-from-the-admin-pages) override it and give its default and range. |
| `AGENT_TERMINAL_MAX_SESSIONS` | Interactive terminals the sandbox manager holds open at once across all chats. The [admin pages](#sandbox-settings-from-the-admin-pages) override it and give its default and range. |
| `AGENT_RETAINED_DOCKER_DATA_ROOT` | Expected daemon `DockerRootDir`; host and local Compose default `/var/lib/docker`. A mismatch at sandbox manager startup fails retained mode closed. To keep sandboxes on a data disk, bind `<disk>/docker` onto `/var/lib/docker` and `<disk>/containerd` onto `/var/lib/containerd` and leave this at `/var/lib/docker`; a non-default daemon `data-root` or containerd `root` is rejected ([Retained Docker storage](docs/developer/operations.md#retained-docker-storage-on-a-host)). The path is never mounted into sandbox managers or sandboxes. It is not a checkpoint or an off-node backup. |
| `AGENT_CONTAINERD_CONTENT_DIR` | Where the Sandbox Manager sees containerd's content store, read-only. Code and host Compose default `/var/lib/hybridinference/containerd-content`, bound from `AGENT_HOST_CONTAINERD_CONTENT_DIR` (default `/var/lib/containerd/io.containerd.content.v1.content`, the system containerd Docker uses for its image store). A restorable checkpoint then copies only the commit's new layers; without the store it streams the whole image through `docker image save`, slower but equivalent. Docker's own managed containerd keeps the store under `/var/lib/docker/containerd/daemon/io.containerd.content.v1.content`. |
| `AGENT_UPLOAD_RECEIPT_DIR` | Attachment-import receipts, shared read-write by the runner and sandbox manager. Host Compose sets `/var/lib/hybridinference/upload-receipts` and binds only `${AGENT_HOST_STATE_ROOT}/upload-receipts` into the sandbox manager, not the directory holding the host credential. Keep it durable so imports stay incremental across service replacement. Unset, direct execution uses `upload-receipts` beside `AGENT_HOST_CREDENTIAL_FILE`. |
| `AGENT_SANDBOX_ARCHIVE_STATE_DIR` | Sandbox Manager-only directory for stopped-container exports, deletion receipts and checkpoint state (`checkpoints/`, `checkpoint-spool/`). Code default `/var/lib/hybridinference/sandbox-archives`; host Compose binds `${AGENT_HOST_STATE_ROOT}/sandbox-archives` there. Keep it durable so a replacement sandbox manager can finish a verified deletion, and never mount it into a sandbox. Exports are mode 0600 and hold repository files and native session state, without credential tmpfs. Archives over 100 GiB are refused and the original kept, and so are those that would leave too little of this disk free: 1 GiB, or for an archive over 5 GiB 5% of the disk (at least 1 GiB, at most 20 GiB). At most four requests hold pending archives per sandbox manager. |
| `AGENT_SHARED_RESIDENT_CAPACITY` | Member slots (separate UIDs and private tmpfs) built into each new shared container. Fork reserves a free slot first. It bounds the chats in one group; `AGENT_HOST_SLOTS` bounds the turns a machine runs at once. The [admin pages](#sandbox-settings-from-the-admin-pages) override it and give its default and range. |
| `AGENT_CHAT_IDLE_TIMEOUT_S` | The one inactivity clock for a retained chat group. Turns, file and Git operations and terminal activity all advance it. When it expires, the host runs `docker stop`, releases the group's bridge and keeps the container and its writable layer; it never removes them. Waking rebuilds the bridge and host rules before `docker start`. The [admin pages](#sandbox-settings-from-the-admin-pages) override it and give its default and range. |
| `AGENT_ENROLL_TOKEN` | One-time enrollment token, minted at `POST /admin/agent/runner-hosts/enroll-token` for a named `host` and redeemed once at `POST /v1/agent/host/register` for the host credential. It lasts 15 minutes, is hashed at rest and is shown once: if you lose it, issue another. Registration under any other host name is refused without spending it, so a typo cannot revoke a live machine's credential. |
| `AGENT_HOST_CREDENTIAL_FILE` | Where the host credential persists, written mode 0600. The code default is `/var/lib/hybridinference/agent-host-credential`, but host Compose sets `${AGENT_HOST_STATE_ROOT:-/var/lib/hybridinference/agent-host}/credential`, so **on a deployed host it lives under `AGENT_HOST_STATE_ROOT`**; name that path when rebuilding or re-enrolling. `AGENT_HOST_CREDENTIAL` in the environment wins over the file. |
| `AGENT_DEPLOYMENT_SHA` / `AGENT_SHARED_LIVE_READY_FILE` | The rolling-deployment fence, managed by the deploy scripts; never set them to choose behavior. `deploy/host/deploy.sh` supplies the SHA, and `sandbox_host.sh` writes the marker, `.shared-live-ready`, in the deployment checkout. A runner does not poll for work until the marker holds its commit; it then advertises `shared-sandbox-deployment:<sha>`. |
| `AGENT_HOST_SLOTS` | How many turns this host runs at once until an admin sets a number in the server's settings (`PUT /admin/agent/runner-hosts/<host>/slots`); default 3, accepted 2 to 128 (a fork runs beside its parent). The runner claims only while under the limit and starts one process per turn. A new number arrives on the heartbeat answer and applies without restarting anything; running turns are never interrupted. Lowering applies at once, raising once the host confirms. |
| `AGENT_HOST_CAPACITY_ENABLED` | Whether the runner samples its Docker host's CPU, memory and retained-container count for the Servers page; default on, `0`/`false`/`no`/`off` turns it off (shown as not measured). Host Compose mounts only `/proc/stat`, `/proc/meminfo`, `/proc/sys/kernel/random/boot_id` and an empty directory of `/dev/shm`, whose free space is read whether this is on or off, read-only under `/run/host-metrics`, never all of `/proc` or `pid: host`, because a shared pid namespace would show sandbox neighbours every process on the machine. Sampling is best effort: a missing file is a missing figure. |
| `AGENT_HOST_STORAGE_PROBE` | How the **Storage** figure on a server's page measures the filesystem under the sandbox writable layers. `overlay_root` (default) reads the runner's own root filesystem, which under OverlayFS describes that disk; `off` stops measuring and reaches running replicas only after `up`. The host script refuses any other value. A figure is published only after `sandbox_host.sh` has attested the topology in `.storage-probe/verdict.json`, comparing the container's numbers with `df` of the mount root holding the upper directory. A failed check never blocks a deployment: the runner reports `unverified`. |
| `AGENT_STORAGE_MIN_AVAILABLE_MIB` | Free space a host keeps for new sandboxes, in MiB. The runner reads available space through the attested storage probe before it asks for work. When less remains, it takes only turns of sandboxes it already holds, and the server's page gives the reason. Unknown or unverified capacity never counts as pressure. An admission guard, not a quota ([storage measurement](docs/developer/operations.md#how-full-is-the-sandbox-storage)). The [admin pages](#sandbox-settings-from-the-admin-pages) override it and give its default and range. |
| `AGENT_LOG_LEVEL` | Log level, default `INFO`. uvicorn's lines, its access log included, stay at any level. The control plane imports it once into Admin → Settings and applies changes without restarting; host processes read it at startup. |
| `AGENT_LOG_FORMAT` | `text` (default), each line followed by its structured `extra` fields as `key=value`, or `json`, one object per record with those fields. uvicorn's lines have the same format. The control plane imports it once into Admin → Settings and applies changes without restarting; host processes read it at startup. An unknown value warns and uses text. Pipe `docker logs …` to `jq` to read JSON. |
| `AGENT_OPERATION_PROFILING_RUN` | The static run environment mode collects for, as a JSON descriptor: `run_id`, a non-empty `operations` list, an absolute UTC `expires_at`, a positive `max_operations` and an optional `target` naming `host`, `job_id`, `thread_id` or `sandbox_id`. The operations are `files.list`, `files.open` and `terminal.open`. It can still name `attempt.startup`, for which nothing is collected: every turn records [the stages of its startup](docs/developer/operations.md#the-stages-of-every-startup). An invalid descriptor leaves profiling off with one warning. A run cannot outlast `expires_at`, even across restarts; at expiry its record is emitted as partial (`profiling_stopped: "expired"`). `max_operations` is a per-process budget, not a fleet-wide one. |
| `AGENT_OPERATION_PROFILING_SINK` | Optional JSONL path for finished measurements, which are logged as well. Delivery to Postgres and Admin does not need it. |
| `AGENT_OPERATION_PROFILING_MODE` | Optional override of who controls collection: `admin`, `environment` or `disabled`. Unset or blank means Admin. `admin` ignores `RUN`; `environment` collects only for a valid `RUN`, and both producers (control plane and sandbox manager) need the same descriptor. `disabled`, or an invalid value (which warns), forbids collection in that process, even for work another process already selected; on the control plane it also makes the Admin switch unavailable. Read once per process; turning collection on or off in Admin needs no restart. The control plane and runner sync in the background (about 30 seconds idle, 5 seconds active, 10 seconds after a failed read), and the runner passes the policy to its sandbox manager. Turning collection off stops new selection while in-flight work keeps its deadline. |
| `AGENT_OPERATION_PROFILING_DEPLOYMENT` | Which deployment's control row this control plane commands, default `default`. Set it when deployments share a database (staging and production), so neither can see or stop the other's experiment. It comes from configuration, never from a request; a malformed value falls back to `default` with a warning. |

The Compose files pass these through to each producer, and the mode to the
runner, which hands the Admin's choice to its sandbox manager. Collection starts
disabled on a fresh database. The **Turn on**/**Turn off** switch on
**Admin → Measurements** controls the persisted run without a restart, and a
restart resumes an unexpired run. While collection is disabled no operation
reads the database, though the background policy sync still runs. A run started
from the page collects until it is turned off, with no sample cap
(`budget_scope=unlimited`) beyond bounded export queues, and a host that cannot
sync keeps collecting until sync resumes. A timed run started through the Admin
API is capped per process by `max_operations`
(`budget_scope=producer_instance`).

### Tunnels and relays

A host reaches the control plane only through SSH tunnels, each with its own
narrowly restricted key.

| Variable | Notes |
|---|---|
| `AGENT_MCP_TUNNEL_*` | MCP-only SSH tunnel. Required suffixes: `SSH_DESTINATION`, `SSH_KEY`, `SSH_KNOWN_HOSTS`. Defaults for `SSH_PORT` / `REMOTE_HOST` / `REMOTE_PORT` / `LISTEN_PORT`: `22` / `127.0.0.1` / `8001` / `8000`. Its remote destination must be the MCP-only listener; main API port 8000 serves no tools. |
| `AGENT_MCP_HOSTNAME` | The relay's alias on both container networks. Defaults to `agent-mcp`. |
| `AGENT_SANDBOX_MCP_URL` | *Host only.* The MCP relay as this host's sandboxes reach it. Host Compose derives it from the MCP tunnel (`http://<AGENT_MCP_HOSTNAME>:<LISTEN_PORT>`) for the runner and sandbox manager, which hand it to every member CLI with tools; the host rules admit it. The control plane does not read it. Without it, a turn whose owner connected a tool fails before any container work, telling the owner to ask an admin to finish setting up the site. |
| `AGENT_CONTROL_PLANE_TUNNEL_*` | Runner-only SSH tunnel to the main API. Required suffixes: `SSH_DESTINATION`, `SSH_KEY`, `SSH_KNOWN_HOSTS`. Defaults for `SSH_PORT` / `REMOTE_HOST` / `REMOTE_PORT` / `LISTEN_PORT`: `22` / `127.0.0.1` / `8000` / `8000`. It joins only the runner network and is unreachable from sandboxes. |
| `AGENT_CONTROL_PLANE_HOSTNAME` | That tunnel's alias, on the runner network only. Defaults to `agent-control-plane`. |
| `AGENT_SANDBOX_GITHUB_RELAY_CA_FILE` | *Host only.* The GitHub relay CA's certificate on this host, made by `deploy/control-plane/github-relay-certs.sh`. With it and the `github-relay` Compose profile on this host and the control plane, group bridges resolve `github.com` and `api.github.com` to the host's `github-tunnel` and members trust the CA, so git and `gh` reach GitHub as the conversation's owner through the control plane's GitHub relay. Unset, sandboxes reach GitHub directly and anonymously. See [the GitHub relay](docs/developer/operations.md#the-github-relay). |
| `AGENT_GITHUB_TUNNEL_*` | The GitHub relay's SSH tunnel, started by the `github-relay` profile. Required with it: `SSH_DESTINATION`, `SSH_KEY`, `SSH_KNOWN_HOSTS`. Defaults for `SSH_PORT` / `REMOTE_HOST` / `REMOTE_PORT`: `22` / `127.0.0.1` / `8443`; it listens on 443 under the names `github.com` and `api.github.com`. Its remote destination must be the GitHub relay's listener (`AGENT_GITHUB_RELAY_BIND` / `AGENT_GITHUB_RELAY_PORT` on the control plane, with its certificate and key in `AGENT_GITHUB_RELAY_TLS_DIR`). |
| `AGENT_SANDBOX_MODEL_RELAY_URL` | *Host only; written by Admin → Servers → Add server.* Where this host's sandboxes reach the model relay: `http://` plus the `model-tunnel` alias and port (`http://agent-models:8000` by default), a name, never an address. Set, `sandbox_host.sh` requires the model tunnel's destination, key and known_hosts, every group bridge carries the relay, and the host advertises `model-relay-v1` and receives turns on connections the deployment provides, and on owners' connections to the sign-in provider while the deployment holds a secret for it. Unset, it receives none; turns on owners' own connections are unaffected. See [Provided models](docs/developer/operations.md#provided-models). |
| `AGENT_MODEL_TUNNEL_*` | *Written by Add server.* The model relay's SSH tunnel. Its `model-tunnel` service runs on every host and waits idle without `SSH_DESTINATION`. Required with `AGENT_SANDBOX_MODEL_RELAY_URL`: `SSH_DESTINATION`, `SSH_KEY`, `SSH_KNOWN_HOSTS`. Defaults for `SSH_PORT` / `REMOTE_HOST` / `REMOTE_PORT` / `LISTEN_PORT`: `22` / `127.0.0.1` / `8002` / `8000`; `AGENT_MODEL_RELAY_HOSTNAME` (default `agent-models`) is its name on a group bridge. Its remote destination must be the model relay's listener. Add server gives it its own key, with a `permitopen` for that port only, on its own account on the control-plane machine; set these by hand only on a host Add server did not set up. |

### Physical servers and execution environments

`AGENT_RUNNER_HOST` identifies one enrolled execution environment. Two stacks on
one physical server that talk to one control plane need distinct names,
credentials, state roots and sandbox manager URLs. Do not rename or re-enroll an
existing environment to merge its retained chats with another.

`AGENT_PHYSICAL_HOST` names the physical server in the admin inventory: give
every environment on it the same name, unique within the control plane.
`deploy/host/sandbox_host.sh` defaults it to the short hostname; direct Compose
deployments must set it. Runners send it at registration and on each heartbeat
(`labels.physical_host`). Set it before host activation and follow the
[rolling deployment order](docs/developer/operations.md#rolling-deployment-order).

The Servers table shows, for each physical server, the executor that matches the
new-chat execution policy. Keep one placement executor per physical server, and
retire extra old deployments once their retained conversations are no longer
needed. Slots are an environment's concurrency limit, not GPU counts. The global
sandbox location is described in
[Compute resources](docs/developer/operations-compute.md).

## Sandbox isolation (host agent reads, sandbox inherits)

| Variable | Notes |
|---|---|
| `AGENT_SANDBOX_BACKEND` | Defaults to `kata`, the runtime `io.containerd.kata.v2`. `container` is the explicit trusted-repository downgrade to Docker's default runtime. |
| `AGENT_SANDBOX_IMAGE` | Required sandbox image, with no application default. Use distinct tags for sibling environments, such as `cloud-agent-job:staging` / `:prod`, so one rebuild cannot replace the other's image. This is the job image, distinct from the runner image. |
| `AGENT_SANDBOX_IMAGE_PULL` | `true` makes a source deployment (`sandbox_host.sh`) pull `AGENT_SANDBOX_IMAGE` instead of building it; default `false`. It pulls only by digest, `<repository>@sha256:<digest>`, and refuses a tag, which anyone who can write to the package can move. A deployment template names the image published for the deployed commit by its tag, `ghcr.io/harvardmadsys/cloud-agent-sandbox:sandbox-{deployment_sha}`; the control plane writes the digest behind it into the Host's `.env` only when the publish workflow's Sigstore attestation proves that workflow built it from that commit, and refuses the deploy otherwise ([automatic setup](docs/developer/operations-compute.md#automatic-setup)). A pulled image is recorded by its registry digest, so another host can restore this host's chats from their checkpoints; a locally built image cannot be fetched elsewhere, so its groups stay on this host. Artifact deployments always pull, by the digests their release manifest names. |
| `AGENT_SANDBOX_NAMESPACE` | *Required.* Stable deployment namespace stamped onto retained containers and group bridges, so sibling stacks on one Docker daemon cannot discover, stop or prune each other's chats. It also names this deployment's nftables table and bridge-interface prefix; a runner or sandbox manager without one refuses to start. The host stack uses its Compose project; the complete local stack derives it from `LOCAL_PROJECT_NAME`. |
| `AGENT_EGRESS_CHAT_NETWORK_POOL` | *Required.* This deployment's RFC1918 IPv4 pool; Docker allocates one `/29` per active group bridge (a `/16` holds 8192). No default. It must not overlap another deployment on the machine (the host rules refuse the later of two overlapping pools) or any network the host already routes (LAN, VPN, private services): preflight refuses such a pool, because a bridge there would draw the host's own traffic. Idle and lost stops remove a group's bridge at once; reconciliation removes stale bridges from interrupted creates after five minutes. |
| `AGENT_EGRESS_DNS_SERVER` | *Required.* The one IPv4 resolver sandboxes may use, on TCP and UDP 53. It is the only exception to the protected ranges, so a site resolver on a private address, or on this host, works. Under runc Docker's embedded resolver forwards to it; a Kata guest is given it in `/etc/resolv.conf` by the trusted guest helper. Not loopback: a sandbox cannot reach the host's `127.0.0.53`. |
| `AGENT_EGRESS_PROTECTED_CIDRS` | Comma-separated IPv4 blocks sandboxes must not reach, on top of the built-in host, private, link-local/metadata, CGNAT, multicast and reserved ranges, for example an institution's services on public addresses. It can only add protection. The control plane reads the same variable when it checks an owner's SSH server or model connection, and when its API or MCP relay dials an MCP server or its OAuth endpoints, so set it there to the hosts' value. A control plane or relay that cannot read the value does not start, and the deployment stops before it migrates the database. |
| `AGENT_RELAY_NETWORK` | The route-less network the MCP relay is discovered on; no sandbox joins it. Group lifecycle attaches the relay found here, under its alias, to each group's bridge. The host stack derives `<COMPOSE_PROJECT>-agent-relays`, so sibling stacks never find each other's relays; set it only to name an existing network. |
| `AGENT_COMPAT_CLIENT` / `AGENT_COMPAT_UPSTREAM_URL` / `AGENT_COMPAT_UPSTREAM_KEY` / `AGENT_COMPAT_MODEL` / `AGENT_COMPAT_TOKEN` / `AGENT_COMPAT_REASONING_EFFORT` / `AGENT_COMPAT_UPSTREAM_RELAY` | **Not operator-set.** What a host hands the protocol compatibility launcher when Codex or Claude Code runs on a Chat Completions connection: the CLI's protocol, the upstream URL and key, the model, the member's loopback token from the claim, and the turn's reasoning level (sent upstream as `reasoning_effort`, absent at Auto). `AGENT_COMPAT_UPSTREAM_RELAY=1` marks the host's own model relay as the upstream, for a provided model; only then is a plain `http` upstream accepted, and the key is the member's placeholder. The launcher removes all of them before it becomes the CLI, so the CLI never holds the provider key. |
| `AGENT_LIVE_SESSION_ID` / `AGENT_LIVE_WORKDIR` | *Internal.* Generated by the runtime adapter for the private OpenCode/Kilo stdio bridge. Operators must not set these. They select the already-authorized native session and fixed `/workspace` path inside one member process; neither is a credential or host path. |
| `AGENT_PLUGIN_PATHS` | *Internal.* Generated by the host plugin installer for pi, OpenCode, and Kilo. A JSON array of absolute paths to the selected plugins installed in the member's private home; defaults to `[]`. CLI wrappers load these paths explicitly while retaining disabled project plugin discovery. Operators must not set this; each chat's saved selections determine it. |
| `AGENT_ACTION_UID` | *Internal.* Set by the sandbox manager on a repository environment action it starts in a member's terminal: the scoped UID (31000–31063) the action runs as. Operators must not set it. |
| `AGENT_ENVIRONMENT_SCRIPT` / `AGENT_SCRIPT_STATUS` | *Internal.* Passed by the sandbox manager to the wrapper that runs one repository environment script (`environment_process.py`): the script, and where to record its exit status. The wrapper removes both from its environment before the script starts. Operators must not set them. |

### Kata runtime qualification generation

The supported host deployment mounts `/var/lib/freeinference/kata-runtime`
read-only at `/run/agent-kata-runtime` in the runner. After a verified install,
its root-owned `epoch.json` holds
`{ "version": 1, "state": "ready", "generation": "<UUID>" }`.
`setup_kata_runtime.sh` takes a host-wide lock, publishes `updating` before it
changes the runtime, links or configuration, and publishes a new ready
generation only after installation and verification succeed. A failed update
stays `updating`; rerun the installer to repair it. `--check` only verifies.
Every deployment on the host sees the same generation.

Deployment never writes the marker; runners only read it. A missing epoch
means full probes, and a malformed or `updating` one fails closed. Change the
runtime or its configuration only through the supported installer, so every
runner invalidates qualification before the first changed file.

### Complete local stack database recovery

`deploy/local/dev.sh` keeps the local Postgres password and matching
`AGENT_DATABASE_URL` in the gitignored `deploy/local/.env.local`; back it up with
any retained local Docker volume. If the file is missing while the Compose
project still owns `agent-postgres`, the script refuses to generate a new
password: PostgreSQL applies `POSTGRES_PASSWORD` only when it initializes an
empty data directory, so a new value cannot unlock the old volume. Restore the
original `AGENT_POSTGRES_PASSWORD` and `AGENT_DATABASE_URL`; the script never
deletes the volume or resets its password.

`up` builds the images first. `up` and `start` then start Postgres alone, wait
for it, check the DSN from the control-plane image and run Alembic before
starting the rest.

### Claude inference retry policy

For each resident Claude Code process the runtime adapter sets
`CLAUDE_CODE_MAX_RETRIES=15` and `CLAUDE_CODE_RETRY_WATCHDOG=0`. These are fixed
launch settings, not host `.env` options. The CLI retries transient inference
errors with exponential backoff and jitter within the native turn;
`AGENT_TIMEOUT_S` still bounds the whole turn, and exhaustion fails the turn
but keeps its native context. See
[Runtime boundaries](docs/developer/operations.md#runtime-boundaries).

### Agent CLI version pins (image build)

The six default versions are pinned in both
`deploy/sandbox/Dockerfile.agent-sandbox` and
`apps/backend/cloud_agent_shared/runtime_catalog.py`. The image installs and
labels them, and runners and the control plane use the matching constants to
decide whether `shared-sandbox-v1` may be advertised or claimed, so they are
source pins, not `.env` settings. Change both together and rerun the agent-loop
conformance suite. The Dockerfile checks each exact version against the
installed binary; a dist-tag (`latest`) or range (`^2.1`) fails the build.

npm and uv resolve what these releases and the Claude SDK depend on as of one
instant, `DEPENDENCIES_AS_OF` in the same Dockerfile, so a later build installs
the same versions. A newer release of a dependency, a security fix included,
arrives only when the instant moves: move it with every pin, and on its own when
a dependency needs a fix. A pin published after it fails the build.

**Updating an agent without a rebuild.** Claude Code, Codex, OpenCode and pi can
be updated from **Admin → Agents**, with **Update**. Every host downloads that
exact npm release into a local image beside the
sandbox image, checks it with one real turn against a model on loopback, and
reports progress on its heartbeat. The download's containers and the check are
sized like the host's next sandbox, by its **CPU** and **Memory**
settings as each download starts, with no more CPUs than Docker counts
on the host. Once every online host holds it, new chats use it and existing
chats keep their version; **Go back** returns new chats to the previous one.
Kilo runs only its pin, a source build carrying a reviewed isolation patch.

| Variable | Notes |
|---|---|
| `AGENT_RUNTIME_REGISTRY_URL` | Host side of the control-plane row above: the registry a host uses before its first heartbeat answer. Default `https://registry.npmjs.org`. |
| `AGENT_RUNTIME_DOWNLOAD_NETWORK` | The Docker network the download step runs on. Default `bridge`. Only npm runs there, with install scripts disabled and `/bin/false` as its script shell, so a script npm would run all the same, such as a git dependency's `prepare`, fails the download instead. On `bridge` the step runs under the sandboxes' runtime, as the later steps do. A Kata guest can neither join the host's network nor resolve names on a network you create, so on any other network the step runs on Docker's default runtime, as it can with no package code in it. The packages' own scripts and the check run later with no network, under the sandboxes' runtime. Name another network only when the host's default bridge cannot reach the registry. |

Changing a pin claims that the new version's event stream still fits its adapter
in `cloud_agent_host/runtimes/`. `tests/external/test_runtime_stream_conformance.py`
tests that claim for `claude-code` only; the other runtimes have contract
fixtures or adapter unit tests alone, so their pin changes need careful review. The
suite reads the candidate from the Dockerfile's `ARG` line and runs that exact
version with `npx` against a fake model provider, so **put the version on the
`ARG` line** first:

```bash
# deploy/sandbox/Dockerfile.agent-sandbox
ARG CLAUDE_CODE_VERSION=2.2.0

# then, from the checkout — no image build and no deployment needed
uv run pytest -m external tests/external/test_runtime_stream_conformance.py
```

A pass shows that the normalizer understands the version's events. It does not
exercise the deployed image, the sandbox or the dropdown.

## Web (`apps/frontend/`)

Frontend configuration is public and may not contain secrets. Build-time routing
settings are baked into the bundle and need a rebuild. Appearance is saved in
Admin → Settings and read by the web server per request. Deployment time and
release identity are runtime metadata.

### Build-time: the image variant

A `NEXT_PUBLIC_*` variable is substituted into the bundle at `next build`, so it
must be an `ARG` in `deploy/control-plane/Dockerfile.web` *and* a key under the
`web` service's `build.args`; `test_web_build_arguments_are_wired` fails
otherwise. Changing one means a rebuild.

The web app is served at the root of its own hostname and calls the control
plane at `/api` on the same origin, which the edge routes. Path-prefix mounting
is not supported. The build rejects a relative API value other than `/api`; an
absolute URL is accepted for cross-origin routing.

| Variable | Compose build argument | Notes |
|---|---|---|
| `NEXT_PUBLIC_AGENT_API_URL` | Set to `/api` | Browser API base, fixed at `/api` on the same origin. A build that needs a cross-origin control plane passes an absolute URL, which needs control-plane CORS with credentials because authentication uses a session cookie. |

### Runtime: the deployment's identity

The main control plane imports the first six variables below into Admin →
Settings when it first initializes its settings: set them before the first
start, then change them in Admin. The web server reads the saved values on every
request through `GET /v1/agent/site-config`, so one image serves any deployment.
A web server without `AGENT_CONTROL_PLANE_URL` reads them from its own
environment, for standalone development.

| Variable | Notes |
|---|---|
| `AGENT_WEB_APP_NAME` | Product name in the header, the document title, the sign-up and waiting-list pages, account mail, and the client name an MCP server's sign-in page shows. Empty shows `Cloud Agent`. |
| `AGENT_WEB_ORG_NAME` | Optional organisation name beside the product name and above the home page headline. Empty hides it. |
| `AGENT_WEB_ORG_URL` | Link target for `AGENT_WEB_ORG_NAME`. |
| `AGENT_WEB_STATUS_URL` | Status page, opened in a new tab from the header and from the notice an admin page shows when it cannot reach the service. Empty hides the link. |
| `AGENT_WEB_DOCS_URL` | The deployment's user documentation, opened in a new tab from Help in the account menu and from the My settings page. Empty hides the link. |
| `AGENT_WEB_CONTACT_URL` | Where users reach the deployment's operators: an http(s) support page, or `mailto:` and a single address (no `?subject=` or other fields). Shown as Contact us under Help in the account menu. Empty hides the link. |
| `AGENT_WEB_DEPLOYED_AT` | ISO timestamp with a timezone, shown as the deployment date under About in the account menu and in the footer of the public pages. The control-plane deploy script sets the activation time in UTC and records it in `.deployed-at` after successful health checks; redeploying the same release keeps it. When starting Compose by hand, supply the real deployment time. Empty shows `Not available`. |

The web service also receives `AGENT_DEPLOYMENT_SHA`. About in the account menu
and the footer of the public pages show its first seven characters, with the
full commit in a tooltip. `GET /deployment` on the web server answers the same
value, and an open page offers a reload when it differs from the one the page
was rendered with. Saved URLs and booleans are validated before an admin update
is committed; the standalone fallback validates them when rendering.

### Site content files

A deployment's Terms of Service, Team page and source link are files in the
deployment's own repository, not environment variables or Admin settings, so a
change is reviewed there and goes live with the next deployment. Copy the
directory to the control-plane host and point `AGENT_SITE_CONTENT_DIR` at it.
The control plane picks up a changed file on the next request, without a
restart. Every file is optional:

| File | Contents |
|---|---|
| `terms.en.txt` | Terms of Service in English, plain UTF-8 text; blank lines separate paragraphs. |
| `terms.zh-CN.txt` | The same in Simplified Chinese. `/terms` shows the reader's language, else English. |
| `confirmations.yaml` | Statements a new account must confirm one by one, besides agreeing to the Terms. |
| `site.yaml` | `source_url`, the GitHub link in About and in the footer, and `members`, the Team page. |

Any Terms file replaces the `AGENT_LOCAL_TERMS_URL` and `AGENT_LOCAL_TERMS_TEXT`
settings, which Admin then shows read-only. Without `site.yaml` About and the
footer hide the Team and GitHub links.

```yaml
source_url: https://github.com/example/cloud-agent
members:
  - name: Ada Lovelace
    website: https://ada.example.org/   # optional
    badge: {en: Lead, zh-CN: 负责人}      # optional
    roles:                               # optional, at most 10
      - {en: Professor, zh-CN: 教授}
      - Visiting scholar                 # one text for every language
```

`confirmations.yaml` is a list of at most 10 statements, each at most 1,000
characters. The sign-up form shows
each with its own box under the Terms, and the server refuses an email or phone
sign-up that leaves one out. Signing in with another service asks only for the
Terms, so the Terms must also say what the statements do.

```yaml
- id: age                                # lowercase letters, digits, - and _
  label:
    en: I confirm that I am at least 18 years old.
    zh-CN: 我确认自己已年满 18 周岁。
```

A label is either text or a mapping of `en` and `zh-CN` to text. URLs must be
absolute http(s). An unknown key, an invalid value or a file over 256 KiB is
logged as `site_content_ignored` and the file is treated as absent, so check
the files before deploying them.

## Infrastructure (not environment variables)

Decide these per deployment; record the answers in the private overlay.

- **Domains**: one host for the web app and the control-plane API, the API
  under `/api`, for example `agents.example.org` and a staging sibling. The
  names go in `AGENT_WEB_BASE_URL` and `AGENT_PUBLIC_API_URL`.
- **What a sandbox reaches**: its MCP relay, the resolver in
  `AGENT_EGRESS_DNS_SERVER` and public IPv4 on TCP 80/443, the same during setup
  and the agent run. Model calls go to each owner's provider over that public
  HTTPS; tool calls stay on the MCP-only listener. A sandbox holds its owner's
  provider key for the turn it runs; that exposure is
  [accepted](docs/developer/operations.md#mcp-prerequisite-and-accepted-owner-key-exposure)
  and limited to the owner's own key and quota.
- **Sandbox image registry**: where hosts pull `AGENT_SANDBOX_IMAGE` from.

## Adding a variable

1. Add a row here, in the right section, marked NEW.
2. Say who provisions it and whether it differs per environment.
3. For a secret, say where it is stored, never the value.
4. Classify it in `tests/support/env_inventory.py`.
   `tests/unit/test_environment_inventory.py` and
   `tests/unit/test_env_classification.py` fail on a variable the code reads
   without a row here or an entry there.

A saved setting in `cloud_agent/settings_pages/` with an environment name gets
its row in the [Saved settings](#saved-settings) table, and a host setting in
`cloud_agent_shared/host_settings.py` its row in
[Sandbox settings from the admin pages](#sandbox-settings-from-the-admin-pages),
from its declaration: run `uv run python scripts/render_environment_settings.py`
instead of writing them. A saved setting still needs its row in its own section,
saying what it does.

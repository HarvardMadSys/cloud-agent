# Restructuring the code: a plan

- **Date**: 2026-11-28.
- **Status**: proposed; nothing has moved yet.
- **Builds on**: the November structural refactor, whose record was deleted in #1186 once its work shipped (`git show fd18c99^:docs/agents/specs/2026-11-05-structural-refactor.zh-CN.md`); [Code structure](../../developer/code-structure.md); [AGENTS.md](../../../AGENTS.md) §2 to §4.

## Decision

The repository has already had its big restructure. Between 2026-11-05 and
today the control plane's top level went from 82 modules to 6, the host's from
116 files to 51, the backend modules over 1,500 lines from 17 to none, and the
functions carrying a `noqa` for #771 from 100 to 30. The three boundaries are
tested and have no exceptions left. A second restructure of that size would be
churn.

What remains is a tail, in four places:

1. **The host's top level** still holds 50 modules. Code structure says it
   keeps the entry points and the modules several packages share, but 17 have
   a single consumer, and 10 serve only the Sandbox Manager. The host's
   subpackages also import 27 underscore-named functions, classes and constants
   from each other (37 imports), left behind by the split.
2. **Three flat clusters in the control plane**: compute's 13 application
   modules (40% of `application/`), the account repository's five mixins (the
   only mixin-composed repository that is not a subpackage), and
   `task_titles.py`, the last module the top-level test still allows.
3. **The map is out of date.** Code structure omits 17 control-plane packages
   and 12 of the 32 schema modules. One module is dead.
4. **Tests do not follow the code.** `tests/unit/` holds 478 modules in one
   directory. On the frontend, the admin pages' shared kit lives inside the
   `runs` route, and one 995-line file holds three hooks whose tests are
   already split by hook.

The plan is six phases of small pull requests, each one move or one rename set,
each passing `make check` on its own. Phases 0 to 4 are recommended, about 15
pull requests touching about 290 files, most of them in one or two import
lines. Phase 5, moving the unit tests, is optional. Nothing changes on the
wire, in the database, in `openapi.json`, in a log name or in a documented
command.

## Where the code stands

The backend is 852 modules: `cloud_agent` 580 files and 161.5k lines,
`cloud_agent_host` 218 and 71.2k, `cloud_agent_shared` 54 and 13.2k. The tests
are 804 files and 328.6k lines.

### What November already did

| Measure | 2026-11-05 | 2026-11-28 |
|---|---|---|
| Backend modules over 1,500 lines | 17 | 0: `BASELINE` in `test_file_size_budget.py` is empty |
| Functions with a `noqa` naming #771 | 100 | 30 |
| Modules directly in `cloud_agent/` | 82 | 6 |
| Files directly in `cloud_agent_host/`, `__init__` included | 116 | 51 |
| `HTTPException` in `application/` | 51 | 0: a test refuses FastAPI and Starlette there |

Most of that record's other items shipped too: `domain/errors.py`,
`ports/errors.py`, `storage/_sql/fences.py`, `domain/sandbox_group.py`,
`container/exact_container.py`, `manager_api/models.py`, the supervisor and
runner splits, one package per CLI, and the agents UI's concern folders. Still
open from it, and not structural: merging the receipt-and-`flock` code in three
host modules (see Duplicates).

### Size and complexity

No module is over the limit; 16 are within 200 lines of it, and these seven
within 100:

| Module | Lines | Largest definition |
|---|---|---|
| `cloud_agent_host/observe/guest_observer.py` | 1,490 | `GuestObserverController`, 374 |
| `cloud_agent_host/archive/sandbox_archives.py` | 1,490 | `SandboxArchiveService`, 1,157 |
| `cloud_agent_host/observe/member_resources.py` | 1,464 | `MemberWindowReducer`, 522 |
| `cloud_agent_host/archive/sandbox_archive_s3.py` | 1,459 | `SandboxArchiveS3Uploader`, 841 |
| `cloud_agent/mcp/transports.py` | 1,458 | `LegacySseTransport`, 265 |
| `cloud_agent/api/worker.py` | 1,443 | `worker_finish`, 139 (34 top-level definitions) |
| `cloud_agent/application/compute_rotation.py` | 1,427 | `ComputeRotation`, 1,236 |

The other nine between 1,300 and 1,399 are `network/chat_sandbox_network.py`,
`source_control/github_app.py`, `providers/compute/host_bootstrap.py`,
`turn/shared_live_attempt.py`, `supervisor/member_sessions.py`,
`archive/sandbox_archive_runtime.py`, `storage/repositories/sandbox/admin_deletion.py`,
`storage/repositories/pending_messages.py` and `settings.py`. The host's
`archive/` is the densest package: 14 modules averaging 601 lines, and three of
the 16.

The 30 functions with a `noqa` naming #771:

| Package | Count | Where |
|---|---|---|
| `cloud_agent/storage/repositories` | 12 | `compute/` 4, `host_pool/` 2, `attempt_commands/` 2, `sandbox/`, `mcp/`, `environments/`, `admin/` 1 each |
| `cloud_agent/application` | 3 | `compute_reconcile.py` 2, `compute_acquisition.py` 1 |
| `cloud_agent/api` | 2 | `mcp_relay.py`, `_mcp_relay_approval.py` |
| `cloud_agent/bootstrap` | 1 | `lifespan.py` |
| `cloud_agent_host/supervisor` | 4 | the stop, reconcile, initial archive and native Fork paths |
| `cloud_agent_host/observe`, `runtimes` | 2 each | `member_resources`, `sandbox_inventory`; the Codex and HTTP-bridge event readers |
| `cloud_agent_host/turn`, `service`, `archive`, `resident_transport.py` | 1 each | |
| `cloud_agent_shared` | 0 | |

Compute and autoscaling carry 9 of the 30 (`storage/repositories/compute/` 4,
`host_pool/autoscaling.py` 2, application 3). One more `noqa` deliberately
names no issue: `api/github_relay.py:337`, `PLR0912`, "one decision per branch".

`TEST_BASELINE` lists 18 test modules over 2,000 lines, 57,050 lines in all,
17% of the test code: host sandbox, supervisor and runner 5 (16,860 lines),
jobs 2 (11,267), compute 3 (7,953), host pool 2 (6,564), MCP connections 2
(5,874), deploy 2 (4,277), goals 1, pending messages 1. By tier: unit 10,
servers 2, integration 6.

On the frontend, `eslint-ratchet.json` lists 116 files: 66 (57%) under
`components/features/agents/` (conversation 14, trajectory 11, sidebar 8, the
top level 6, composer 6, environment 5, mcp 5, job-detail 4, workspace 3,
adapt 2, skills 1, goal 1), 36 (31%) under `app/(agents)/admin/` (hosts 13,
settings 5, measurements 5, sandboxes 4, conversations 3, database 2, runs 2,
usage 1, users 1), 9 under `lib/` and 5 elsewhere. 17 of them raise the line
limit. `eslint-test-ratchet.json` lists 13: agents 6, admin 6, `lib/api` 1; the
largest is `JobDetail.test.tsx` at 6,055 lines.

### Flat and crowded packages

| Package | Modules | Lines | Groups that want a subpackage |
|---|---|---|---|
| `cloud_agent/api/` | 84 | 28,015 | `admin_*` 17; `mcp_*` and `_mcp_relay_*` 9; `auth_*` and `_local_*` 6; 19 private helpers |
| `cloud_agent/application/` | 47 | 17,476 | compute 13 (7,068 lines); `model_connection_*` 6 (1,717); accounts 6 |
| `cloud_agent/storage/repositories/`, top level | 46 | 18,320 | `accounts.py` and its five `account_*` mixins (2,684) |
| `cloud_agent_host/`, top level | 50 | 16,233 | environment 4; CLI updates 4; Sandbox Manager only 10 |
| `tests/unit/`, top level | 478 | 187,202 | none of the source layout |
| `apps/frontend/src/components/features/settings/` | 45 | | model connections 15 |

Every other mixin-composed repository is a subpackage: `compute/`,
`host_pool/`, `mcp/`, `environments/`, `attempt_commands/`, `sandbox/`.
`accounts.py` composes `PostgresLocalAccountRepository` from
`account_broadcasts`, `account_credentials`, `account_policy`,
`account_sessions` and `account_teams`, all flat beside 40 unrelated
repositories.

Of the host's 50 top-level modules, 5 are entry points (`runner`,
`sandbox_manager`, `candidate_check`, `host_capacity`, `storage_attestation`),
`runtime_probe_model` is run as a script, and `protocol_translator` and
`model_passthrough` are packed into the member helper (below). Of the other 42,
17 have one consumer package: 7 are imported only by `manager_api/`
(`action_receipts`, `operation_call`, `resident_launch_config`,
`retained_workspace`, `ssh_access`, `workspace_download`, `workspace_git`), and
with `terminal_session`, `sandbox_manager_profiling_policy` and
`sandbox_incident_routes`, 10 serve only the Sandbox Manager process.

### Private names across package lines

The host's subpackages import 27 underscore-named names from each other, in 37
imports:

| Defined in | Names | Imported by |
|---|---|---|
| `archive/archive_failure_diagnostics.py` | `_archive_failure_diagnostic`, `_record_archive_failure_diagnostics`, `_safe_error_type` | five `supervisor/` modules, 7 imports; no `archive/` module uses the file |
| `control_plane_client.py` | `_log_control_failure`, `_EVENT_RETRY_MAX_DELAY_S`, `_HEARTBEAT_TIMEOUT_S` | `service/attempt_lease.py`, `service/host_control.py`, `turn/shared_live_attempt.py`, `turn/turn_child.py` |
| `service/local_settings.py` | `_chat_idle_timeout_s`, `_local_agent_timeout_s`, `_sandbox_resource_setting`, `_new_sandbox_storage_error` | `runner.py` and three `turn/` modules |
| `service/attempt_lease.py`, `service/measurement_sender.py` | `_retry_control_receipt`, `_retry_lifecycle_receipt`, `_UNRENEWABLE_LEASE_S`, `_enqueue_delivery` | `runner.py`, `turn/` |
| `turn/turn_child.py` | `_serve_turn` | `runner.py` |
| `terminal_session.py` | `_TerminalSession`, `_TerminalLimits`, `_TerminalEvent` | three `manager_api/` modules |
| `manager_api/calls.py`, `manager_api/terminal_manager.py` | `_CommandSlots`, `_EndpointLifecycleCalls`, `_TerminalManager` | `sandbox_manager.py` |
| elsewhere | `_Group`, `_GroupNetworkSnapshot`, `_PopenProcess`, three `runtimes/events.py` helpers | `archive/`, `container/`, `runtime_probe.py`, the Claude and pi adapters |

`tests/unit/test_host_private_access.py` counts cross-module underscore
*attribute* access (`manager._require`, baseline 29), for the reason its
docstring gives: callers that depend on internals end up reimplementing or
skipping checks. It does not count `from module import _name`. The control
plane has one such import (`accounts/settings_registry.py` takes
`setting_definition._numeric`); the shared package's two are its documented
facade, `operation_profiling`.

### Dead and stale code

- **Dead:** `cloud_agent/storage/_sql/attempts.py` (26 lines) defines
  `NEXT_ATTEMPT_START_SQL`, and nothing in the repository names it. It is the
  only one of the 852 modules that the entry points do not reach: the app
  factory, the six control-plane commands, the host's entry points,
  `storage.dsn` for the migrations, and the member helper. Its docstring points
  to `fences.py`, where the lease fence it once held now lives.
- **Stale after earlier moves:** `domain/thread_stats.py:30,128` cite
  `cloud_agent.model_ttft` and the gateway's request log, both gone.
  `deploy/sandbox/Dockerfile.agent-sandbox:20,82`,
  `deploy/sandbox/opencode-freeinference:30,34` and
  `deploy/sandbox/kilo-freeinference:33,37` cite `cloud_agent_host/runtimes.py`,
  a package since the per-CLI split; the constants they track are in
  `runtimes/base.py`. Earlier moves updated imports but not comments outside
  Python, which the checklist below addresses.

### Duplicates

Compared as normalized syntax trees, docstrings removed, four lines or more:

- `_no_store`, the dependency that sets `Cache-Control: no-store`: 15 identical
  copies, 12 of them in `admin_*` routers and the others in `context.py`,
  `file_activity.py` and `owner_usage.py`, while `api/_sensitive_routes.py`
  already exports `no_store`.
- `_moment` in `compute_rotation.py`, `compute_reconcile.py` and
  `compute_acquisition.py`.
- Pairs: `_refresh_lease_seconds` (`source_control/source_control.py`,
  `github_user_token.py`), `_connection` (`repositories/operator_models.py`,
  `model_connections.py`), `_same_key` (`api/admin_operator_models.py`,
  `api/model_connections.py`), `_terminate` (`api/admin_accounts.py`,
  `api/auth_account.py`), and `_downstream_headers` with an identical
  `_HOP_HEADERS` in `api/github_relay.py` and `api/model_relay.py`.
- The receipt-and-`flock` sequence in `environment_preparation.py:190`,
  `action_receipts.py:53` and `upload_import.py:86`, with different rules around
  it in each.

These look alike and are not duplicates: the four frontend `formatBytes`
(KB against KiB, and `null`, `"Unavailable"` or `""` for a missing value),
the three `logging_utils.py` (one per image, on purpose), `tokens.py` against
`accounts/tokens.py` (worker capabilities against account credentials), and the
three random-token helpers in `accounts/tokens.py`, `domain/host_pool.py` and
`mcp/oauth.py`, which belong to unrelated credentials.

### How the tests follow the code

They follow the tiers, not the packages:

- `tests/unit/`: 478 modules in one directory, plus 23 in `deploy/` and
  `protocol_compat/`. Classified by the first-party package each imports most,
  249 test the control plane, 159 the host, 15 the shared package, and 55 the
  repository itself (boundaries, ratchets, CI, deploy files, docs). Names carry
  old prefixes (19 `test_agent_*`).
- HTTP tests sit in two tiers: 59 modules in `tests/servers/` and 52 in
  `tests/unit/` use an HTTP client. The tiers' conftests install different
  autouse fixtures (unit: no real network-guard helper, a stubbed package
  registry, strict group-lifecycle checks; servers: fake provider listings), so
  moving a test between tiers is not a pure move.
- `tests/integration/storage/` (147) and `tests/integration/servers/` (18) are
  the PostgreSQL tier, named by store. `tests/external/` (25) is named file by
  file in `ci.yml` (10 files).
- Pytest runs in its default import mode with no `__init__.py` under `tests/`
  except `tests/support/`, so test basenames must be unique. All 761 are today.

On the frontend, tests sit next to their modules as code structure says,
except `lib/api/__tests__/` (10), `components/ui/__tests__/` (1), and four
tests at the top of `components/features/agents/` named after hooks
(`useAgentJob`, `useAgentSessions`, `useTaskTitle`, `useWorkspaceFiles`) that
all live in `useAgentJobs.ts`.

### Where code structure disagrees with the code

- Its control-plane table covers the layers, `mcp/`, `goals/` and `providers/`,
  and omits 17 packages: `accounts`, `attachments`, `context`, `crypto`,
  `deployment`, `environments`, `file_activity`, `insights`, `measurement`,
  `memory`, `profile`, `profiling`, `sandbox_archive`, `sandbox_manager`,
  `skills`, `source_control` and `usage`. AGENTS.md §2 names five of them.
- Its schema table lists 20 of the 32 modules. Missing: `accounts`,
  `admin_conversations`, `admin_database`, `admin_observability`,
  `admin_sandbox_inventory`, `admin_sandboxes`, `capacity_protocol`, `compute`,
  `model_preferences`, `notification_state`, `operator_models`, `user_profile`.
- The host's top level is not what it describes (above), and `manager_api/`,
  "the Sandbox Manager's HTTP layer", already holds the terminal registry and
  the request plumbing.
- The frontend's feature folders include `landing` and `team` (the public
  people page, beside `teams`, collaboration), which it does not list.

## What constrains a move

### The boundaries, and what enforces them

There is no import-linter. Tests parse every import, relative, deferred and
`TYPE_CHECKING` ones included (`tests/support/import_boundaries.py`):

- `tests/unit/test_import_boundary.py`: the control plane imports nothing from
  the host and the host nothing from the control plane; the shared package
  imports neither, and reaches outside the process only where `IO_EXEMPTIONS`
  says, keyed by path (`git`, `profiling`, `operation_profiling.py`).
- `tests/unit/test_application_boundaries.py`: only `api/` and `app.py` import
  route modules; `domain/` and `ports/` import no storage, API or web
  framework; `application/` and `domain/` import no FastAPI or Starlette; ports
  import only domain, schemas, other ports and the shared package (five listed
  exceptions); imports use the installed names; and `TOP_LEVEL_MODULES` only
  shrinks.
- `tests/unit/test_storage_boundary.py`, `test_storage_ports.py` and
  `test_storage_ports_gate.py`: outside `storage/`, only `storage.assembly` is
  imported, with no exceptions; every repository method belongs to exactly one
  port.

These scan with `rglob`, so a module moved into a subpackage stays covered.
Three checks walk one package level and would silently lose a module moved
deeper: `tests/support/mixed_protocol_wire.py` reads the host-protocol routes
from the direct submodules of `cloud_agent.api`;
`tests/unit/test_schema_package.py` checks the `cloud_agent.schemas` facade;
`tests/unit/test_launch_secret_masking.py` collects the facets in
`cloud_agent_host.launch`.

### What a move must leave unchanged

- **`openapi.json`.** FastAPI names operations from the function, path and
  method, and schemas from class names (none is module-qualified today), so
  moving a router or a model changes nothing.
  `test_the_served_openapi_is_the_committed_contract` checks it in every pull
  request.
- **The wire and the database.** No model, field, table or column is renamed.
  No payload carries a module path, and operation-profiling names are explicit
  strings.
- **Log names.** Most modules log under `__name__`, so a move would rename
  their logger. Earlier moves pinned the old name instead:
  `source_control/github_cache.py` logs as `cloud_agent.github_cache`, and
  thirteen host modules, ten of them in `supervisor/`, as
  `cloud_agent_host.shared_session_supervisor`. 34 lines in the tests name a
  logger.

### Paths read from outside this release

Most moves need no compatibility code: the runner, the Sandbox Manager and
each turn's child run from one image, and the control plane reaches a host
only over HTTP. These paths are read by something that is not this release's
code:

- **Documented commands**, in operator guides and deploy scripts:
  `uvicorn cloud_agent.app:create_app`; `python -m` with
  `cloud_agent.accounts.bootstrap_admin`, `cloud_agent.accounts.import_accounts`,
  `cloud_agent.deployment.deploy_readiness`, `deployment_keys`, `host_fence`
  and `identity_namespace`; `cloud_agent_host.runner` and `candidate_check`;
  and `cloud_agent.storage.dsn`, which `migrations/env.py` and the release
  checks import.
- **Commands run inside running containers, possibly of the previous
  release:** `deploy/host/sandbox_host.sh` runs `docker exec <runner> python -c`
  importing `cloud_agent_host.service.host_capabilities` and
  `cloud_agent_host.container.sandbox`, with fallbacks for the old paths marked
  `COMPAT(remove-after=2026-12-31)`; `deploy/host/storage_attestation.py` runs
  `docker exec <runner> python -m cloud_agent_host.host_capacity describe` and
  `docker run … -m cloud_agent_host.storage_attestation`;
  `deploy/release/smoke.py` imports `runner`, `sandbox_manager`,
  `container.sandbox` and `network.network_guard`;
  `deploy/preflight/check_model_context.py` imports `cloud_agent_host.runtimes`.
- **The mixed-protocol check.** `scripts/check_mixed_protocol.py` runs this
  checkout's `tests/support/mixed_protocol_*.py` against the previous release's
  tree. They import `cloud_agent_host.claimed_job`, `control_plane_client`,
  `runtimes`, `service.enrollment`, `service.host_control` and
  `service.host_service`; `cloud_agent.accounts.tokens`, `accounts.passwords`,
  `app`, `application.model_connections`,
  `storage.repositories.conversation_commands` and
  `sandbox_manager.sandbox_manager_client`; the fakes in
  `tests/unit/test_agent_sandbox_manager.py`; and every direct submodule of
  `cloud_agent.api`. Moved modules are already looked up with `_first(new,
  old)`, which keeps the old name for one release.
- **The member helper.** `member_setup/compat_helper.py` packs
  `protocol_translator.py`, `model_passthrough.py`,
  `cloud_agent_shared/protocol_compat/`, `request_prefix.py` and
  `text_tokens.py` into a zipapp under fixed names and installs it in every
  container, retained ones included; `test_model_protocol_compat_launch.py`
  pins the names.
- **File couplings.** `runtime_probe.py` reads `runtime_probe_model.py` as its
  sibling (`Path(__file__).with_name`), and `member_setup/mcp_helpers.py` finds
  `deploy/sandbox` at `parents[4]`.

### Lists keyed by path

A move updates each list that names its file: `TEST_BASELINE`,
`tests/unit/distribution_neutrality_allowlist.json`,
`tests/unit/test_audit_registry.py`, `tests/support/env_inventory.py`,
`IO_EXEMPTIONS`, and on the frontend `eslint-ratchet.json` and
`eslint-test-ratchet.json` (`eslintRatchet.test.ts` fails on an entry that
names no file). Guides name files too, in links (the docs build fails on a
missing path) and in backticks (nothing checks those).

## How a move is done

Phase 0 adds these rules to [the developer guide](../../developer/development.md#packaging-and-documentation):

1. **One move per pull request**, made with `git mv`. Only import lines and
   path strings change: no renamed symbols, no logic.
2. **Keep the file name.** November's moves did (`context/context_profile.py`,
   `measurement/measurement_ingest.py`,
   `sandbox_manager/sandbox_manager_client.py`), which keeps `git log
   --follow`, searches and string patch targets simple. A rename is its own
   pull request.
3. **Keep the logger name.** A moved module that logs under `__name__` names
   its old logger as a string.
4. **Update every caller in the same pull request**, and leave no re-export
   behind: `api/routes.py` records the later cleanup it took when the route
   split kept them. Add a
   fallback only for a reader outside this release: a `_first(new, old)` in the
   mixed-protocol support, or a fallback in a `deploy/` script marked
   `COMPAT(remove-after=…)`. `test_compat_markers.py` does not scan `tests/`,
   so say in the pull request which release removes a `_first` fallback.
5. **Search the whole repository** for the dotted and the slash spelling of the
   old path: imports, deferred ones included (`test_scripts_import.py` imports
   each script at module level only, and `scripts/bench_operation_overhead.py`
   imports more than a dozen modules inside functions); string patch targets
   (the tests quote about 340 module paths, and a stale one passed with
   `raising=False` fails silently); docstrings;
   comments in `deploy/`; maintained guides and their catalogs. Leave design
   records as written.
6. **Update the lists keyed by path** (above). Regenerate the neutrality
   allowlist with `uv run python scripts/check_distribution_neutrality.py --write`.
7. **Verify:** the gate in CLAUDE.md
   (`env -u CODEX_VERSION PYTEST_ADDOPTS='-n 4 --dist loadfile' make check`
   under `umask 022`); `openapi.json` regenerated with no diff;
   `make test-db-local` when a storage module moves; `make docs-translate`,
   the translation and `make docs-verify` when a guide changes;
   `make ci-frontend` for the frontend. CI's protocol job runs the
   mixed-protocol check for any backend change.

## Phases

### Phase 0: make the map true

**0a. Guides.** Add the 17 control-plane packages and the 12 schema modules to
code structure, state the rule that a repository composed of mixins is a
subpackage, describe the host's top level as it is, and add the move rules to
the developer guide. Risk: none. Verify: `make docs-verify`. Size: 4 files
(two pages, two catalogs).

**0b. Delete `storage/_sql/attempts.py`.** Risk: none; nothing names it.
Verify: `make check`, `make test-db-local`. Size: 1 file.

**0c. Fix the stale references** in `domain/thread_stats.py` and the six
`cloud_agent_host/runtimes.py` comments in `deploy/sandbox/`. Comments only.
Verify: `make check`; CI builds the images because `deploy/` changed. Size:
4 files.

### Phase 1: the host's top level

Four pull requests, in any order.

**1a. `cloud_agent_host/environment/`** gets `environment_preparation.py`,
`environment_process.py`, `environment_tests.py` and `setup.py`.

- Why: one concern, repository environments (preparation receipts, the script
  processes and their identities, environment tests, the setup script), 1,740
  lines, used from `container/` (5 modules), `manager_api/`, `supervisor/`,
  `launch/`, `service/` and `turn/`. A follow-up may rename `setup.py`, which
  reads like a setuptools script, to `setup_script.py`.
- Risk: low. No outside reader. `ENVIRONMENT.md` names `environment_process.py`.
  `environment_tests.py` keeps its logger name.
- Verify: `make check`; `make docs-verify` for `ENVIRONMENT.md`.
- Size: 4 moved, about 35 others (14 backend, 19 tests, `ENVIRONMENT.md` and
  `configuration.po`).

**1b. A subpackage for Agent CLI updates** gets `runtime_downloads.py`,
`runtime_images.py`, `runtime_probe.py` and `runtime_probe_model.py`.

- Why: the host half of Agent CLI updates (the control plane's half is
  `application/runtime_upgrades.py`, `api/admin_runtime_upgrades.py` and
  `schemas/runtime_upgrades.py`), 1,687 lines; a chain with one consumer each
  (`service/` → downloads → probe → probe model), and `runtime_images.py` also
  used by `container/` and `member_setup/`.
- Risk: low. The probe and its model move together.
  `tests/support/env_inventory.py:916` names `runtime_probe.py`. Two modules
  keep their logger names. `runtime_qualification.py`, which proves the Kata
  runtime, stays out.
- Verify: `make check`.
- Size: 4 moved, about 16 others (6 backend, 10 tests).

**1c. `manager_api/`** gets `operation_call.py`, `sandbox_incident_routes.py`,
`sandbox_manager_profiling_policy.py`, `resident_launch_config.py` and
`terminal_session.py`.

- Why: only the Sandbox Manager uses them. `terminal_session.py` is one
  terminal and `manager_api/terminal_manager.py` their registry, and three
  `manager_api/` modules import its private classes. The launch config's
  models are only read by `manager_api/models.py` and `shared_sessions.py`.
- Risk: low. `scripts/bench_operation_overhead.py` imports `operation_call`
  (`test_scripts_import.py` catches it). Two modules keep their logger names;
  the terminal already logs as `cloud_agent_host.sandbox_manager`. Code
  structure's line on `manager_api/` changes with it.
- Verify: `make check`; `make docs-verify`.
- Size: 5 moved, about 26 others (8 backend, 15 tests, 1 script, the page and
  its catalog).

**1d. `cloud_agent_host/workspace/`** gets `retained_workspace.py`,
`workspace_git.py`, `workspace_download.py`, `action_receipts.py` and
`upload_import.py`.

- Why: a member's workspace as the Sandbox Manager serves it (files, Git views,
  downloads, manual-command receipts, attachment imports), 1,216 lines. The
  first four are used only by `manager_api/workspaces.py` and
  `workspace_commands.py`.
- Risk: low. `upload_import.py` also serves `supervisor/`, `turn/` and
  `archive/`; two tests patch `cloud_agent_host.upload_import.credential_path`
  by string.
- Verify: `make check`.
- Size: 5 moved, about 14 others.

**1e (optional).** `platform_instructions.py` into `runtimes/` (its consumers
are `runtimes/member_launch.py` and `runtimes/claude/member.py`) and
`storage_admission.py` into `service/` (its one consumer). About 8 files.

Afterwards the top level holds 32 modules, or 30 after 1e: the 5 entry points,
the 2 helper members, 17 modules two or more packages share, and these
single-consumer modules, kept on purpose: `event_sender.py` (beside its caller
`control_plane_client.py`), `retired_configuration.py` (beside `runner.py`),
`github_relay_trust.py` (paired with the shared `github_relay_env.py`),
`sandbox_browser.py` and `sandbox_mcp.py` (see What not to restructure), and
`ssh_access.py` (an open question).

### Phase 2: the host's private names

After phase 1, because 1c moves `terminal_session.py`.

- **2a.** Make the three names in `archive/archive_failure_diagnostics.py`
  public. About 8 files.
- **2b.** The same for the names shared by the runner, `service/` and `turn/`:
  `_log_control_failure` and its two constants, the four `local_settings`
  getters, the `attempt_lease` and `measurement_sender` names, and
  `_serve_turn`. About 35 files, many of them tests (`_serve_turn` alone
  appears in 11).
- **2c.** The rest, and the ratchet: the terminal and `manager_api` classes,
  `_GroupNetworkSnapshot`, `_PopenProcess` and the `runtimes/events.py`
  helpers. `_Group`, the supervisor's record used in 24 host files, gets a
  narrow Protocol in `archive/sandbox_deletion_diagnostics.py` instead of a
  rename, as code structure asks of callers. Then
  `test_host_private_access.py` also counts `from module import _name` across
  host modules, at zero. About 30 files.

Why: these names are interfaces in practice, and the existing ratchet exists
for the same reason. Risk: low; host-internal, and no name is serialized.
Verify: `make check`. The control plane's one case
(`setting_definition._numeric`) is a one-line rename whenever convenient.

### Phase 3: the control plane's flat clusters

Independent of phases 1 and 2.

**3a. `task_titles.py` into `domain/`.**

- Why: it is the last module `TOP_LEVEL_MODULES` allows, and that set only
  shrinks. Its caller is a repository, which may import `domain/` but not
  `application/`, and `domain/execution_profiles.py` already reads a setting.
- Risk: low. It keeps its logger name.
- Verify: `make check`, `make test-db-local` (a storage import line changes).
- Size: 4 files (the module, `repositories/conversation_commands.py`,
  `test_task_titles.py`, `TOP_LEVEL_MODULES`).

**3b. `storage/repositories/accounts/`.** `accounts.py` becomes
`accounts/__init__.py`, as `host_pool/` and `environments/` keep their class in
`__init__`, so `cloud_agent.storage.repositories.accounts` still resolves; the
five `account_*.py` mixins move in with their names.

- Why: the house pattern, with no exception left.
- Risk: low; the boundary tests prove nothing outside `storage/` imports these.
- Verify: `make check`, `make test-db-local`.
- Size: 6 moved, about 5 others (`repositories/__init__.py`,
  `test_audit_registry.py`, two integration tests, one docstring).

**3c. `application/compute/`** gets `compute_acquisition`, `compute_autoscale`,
`compute_diagnostic_values`, `compute_reconcile`, `compute_release`,
`compute_resources`, `compute_retirement`, `compute_rotation`, `compute_setup`,
`cloudlab_inventory`, `release_inventory`, `superseded_removal` and
`server_queries`.

- Why: 7,068 lines, 40% of the layer; the control plane's complexity hotspot
  (7 of its 18 `noqa`s for #771, and `compute_rotation.py` 73 lines under the
  limit); the storage and provider halves are already packages. The last four
  modules are imported only by compute modules (and `bootstrap/compute.py`).
  `host_commands.py` and `host_pool_view.py` stay: `api/admin_hosts.py` and the
  `host_fence` command use them.
- Risk: low; no documented command or outside reader. Three modules keep their
  logger names (`compute_retirement.py` already logs as `compute_reconcile`).
  Five string patch targets in tests change.
- Verify: `make check`; `make docs-verify` (the developer guide names two of
  them).
- Size: 13 moved, about 29 others (four callers: `api/admin_compute.py`,
  `api/compute_registration.py`, `bootstrap/compute.py`,
  `workers/compute_resources.py`; about 23 tests; the guide and its catalog).

**3d (optional). `api/admin/`** gets the 17 `admin_*` routers.

- Why: the largest group in the largest package, with one audience and one
  policy: the `/admin` prefix and `verify_admin_access`, and 12 identical
  `_no_store` copies that a follow-up could define once. None serves a
  host-protocol route, so the mixed-protocol walker is unaffected.
- Risk: low; the gain is navigation, hence optional.
- Verify: `make check`; `openapi.json` with no diff.
- Size: 17 moved, about 29 others (`app.py`, `api/compute_registration.py`,
  about 20 tests, `tests/support/env_inventory.py`, the AGENTS.md §2 table).

Considered and not proposed: grouping the six `model_connection_*` modules
(cohesive but small, and `application/model_connections.py`, which the
mixed-protocol support imports, is not part of the group), and a package for
the MCP relay's three modules (not crowded; a security boundary named in
AGENTS.md).

### Phase 4: the frontend

Independent of the backend.

**4a. `app/(agents)/admin/runs/shared.tsx`, with its test, to
`app/(agents)/admin/shared.tsx`.**

- Why: it is the admin pages' kit (`CARD`, `BUTTON`, `INPUT`, `AdminRequired`,
  `ErrorNotice`, `RunState`, `dateTime`, `ago`, `number`, `money`, `metric`),
  imported by 17 files in eight other admin folders, including
  `admin/layout.tsx` for its access gate. The admin root already holds the
  other shared admin components (`AdminNavigation`, `AdminPageHeader`,
  `AdminSetupNotice`, `SettingsSection`).
- Risk: none. It is not a route file, so no URL changes.
- Verify: `make ci-frontend`.
- Size: 2 moved, 23 importers.

**4b. Split `components/features/agents/useAgentJobs.ts` by hook** into
`useAgentJob.ts`, `useAgentProjects.ts` and `workspace/useWorkspaceFiles.ts`.

- Why: 995 lines, with a raised line limit (1,019) and complexity (18) in
  `eslint-ratchet.json`; its tests are already split by hook, and code
  structure puts workspace hooks under `workspace/`. Its module-level state is
  constants and pure helpers, so the split follows the exports.
- Risk: low, but it is a split, not a move: review it as one.
- Verify: `make ci-frontend`; the ratchet entries move with the code and none
  rises.
- Size: about 18 files (14 importers).

**4c (optional).** The 15 model-connection modules of
`components/features/settings/` into `settings/models/`, as `agents/` groups by
concern. `web-app.md` links two of them, and the docs build fails on a stale
link.

### Phase 5 (optional): the unit tests follow the code

- **What:** move the modules directly in `tests/unit/` into `control_plane/`,
  `host/`, `shared/` and `codebase/` (the 55 checks of the repository itself),
  beside the existing `deploy/` and `protocol_compat/`, with a second level only
  where a source package has ten or more tests (host: `container/` about 50,
  `runtimes/` 25, `observe/` 11, `archive/` 11; control plane: `domain/` 29,
  `api/` 29, `application/` 26, `mcp/` 25, `storage/` 17, `accounts/` 13,
  `schemas/` 12, `workers/` 11).
- **Rules:** keep basenames and add no `__init__.py`; stay inside
  `tests/unit/`; one target folder per pull request.
- **Updates:** the ten `TEST_BASELINE` keys in `tests/unit/`; the neutrality
  allowlist; test paths named in AGENTS.md, the developer guide, the operations
  guide and `ENVIRONMENT.md`, with their catalogs; a `_first` fallback in
  `tests/support/mixed_protocol_manager.py` for `test_agent_sandbox_manager.py`.
- **Why optional:** search already finds a test by name, and about 480 renames
  conflict with every open pull request that touches a test. Worth it only if
  reviewers want to browse tests by package; the work can stop after any pull
  request.
- **Size:** 6 to 8 pull requests of 40 to 80 renames.
- **Leave:** `tests/servers/`, `tests/integration/` and `tests/external/`.

### Order

Phase 0 first, so later pull requests update one map. Phases 1, 3 and 4 can run
in parallel; their pull requests share only code structure and its catalog,
so merge those one at a time. Phase 2 after phase 1, phase 5 last. Rebase each
move on `dev` and search again before merging: new code may import the old
path. Let the removals forced by the eight markers dated 2026-11-30
(Appendix A) land first; no move here relocates those files.

## Splits the size limit will force

These are not moves, and not part of this plan. Each of the seven modules
within 100 lines of the limit must be split by the first change that needs the
room; the size test enforces it, and RUF100 removes a `noqa` for #771 once a
function is back under. November's pattern applies: a class composed of one
mixin per concern (`ChatSandboxManager`, the compute repository), or a
collaborator with its own module. A split of `api/worker.py` must keep its
host-protocol routes in direct submodules of `cloud_agent.api`. Never combine
a split with a move.

## What not to restructure

- **Alembic migrations**, and anything serialized or stored: model and field
  names, tables and columns, `thread_id` and `job_id`.
- **Paths read from outside the release** (above): the documented commands,
  the modules deploy scripts run inside running containers, what the
  mixed-protocol check imports, and the member helper's files.
- **`cloud_agent_shared/`.** 54 modules, vocabulary both images ship, sound,
  and its I/O exemptions are keyed by path.
- **`schemas/`** stays flat: it is documented as organized by domain, and
  `test_schema_package.py` checks the facade one level deep.
- **`ports/` and `storage/_sql/`.** One port per capability is the design
  `test_storage_ports.py` checks; the 44 SQL modules are private to storage and
  named by table or concern.
- **Package-name stutter** (`context/context_*`, `measurement/measurement_*`,
  `usage/usage_*`, `sandbox_manager/sandbox_manager_*`). Renames buy nothing and
  break searches and string patch targets.
- **The relays' modules**, `api/mcp_relay.py`, `github_relay.py`,
  `model_relay.py` and the two `_mcp_relay_*` helpers: named in AGENTS.md as
  security boundaries, and not crowded. Their identical header filters stay
  separate unless a security review merges them.
- **`sandbox_browser.py` and `sandbox_mcp.py`** stay at the host's top level:
  `launch/` already has facet modules named `browser` and `sandbox_mcp`, every
  unit test patches `cloud_agent_host.sandbox_mcp._known_clean`, and sandbox
  image comments name both paths; the gain is two modules.
- **Small feature packages** (`crypto/` 2 modules, `profiling/` 1, `insights/` 2,
  `environments/` 2): merging them is churn.
- **Frontend route folders.** A folder under `src/app/` is a URL. Components
  colocated with an admin route stay; the hosts folder's problem is size
  (13 complexity and 3 line-limit entries), which splitting on touch fixes.
- **`lib/api/__tests__/`**: its `contract.ts` serves tests across `lib/api/`.
- **Look-alike helpers** (Duplicates, last paragraph).

## Open questions

- **Phase 5 at all?** I lean towards not doing it unless reviewers want it.
- **Phase 3d?** Moderate value; the team's call.
- **Names.** `workspace/` rather than folding workspace I/O into `container/`;
  `runtime_upgrades/` for 1b matches the control plane's word but sits beside
  `runtimes/` and `runtime_qualification.py`.
- **`task_titles.py` in `domain/`**, or accept six top-level modules. The
  test's comment explains why it stayed: a repository is its only caller, and
  it reads a setting at call time.
- **`upload_import.py`** has three consumers outside the Sandbox Manager;
  `workspace/` fits its concern, but it could stay put.
- **`ssh_access.py`** writes member files in the guest and exceptions on the
  host. Neither `network/` nor `workspace/` is clearly its home.
- **No churn data.** The clone is shallow (50 commits since 2026-11-09), so
  priorities come from structure and the ratchets, not from how often files
  change. With full history, rank by churn before scheduling.

## Appendix A: code findings from the documentation cleanup

Verified during the documentation cleanup, and outside that pull request's
scope:

- `PLATFORM_REASONING_EFFORTS` (`apps/backend/cloud_agent/schemas/jobs.py:74`,
  re-exported from `schemas/__init__.py:259` and `:436`) is unused, and its
  comment contradicts the current design.
- The `effort_unknown` message (`apps/backend/cloud_agent/domain/model_connections.py:91`)
  and the composer's `effort.unknown` tooltip
  (`apps/frontend/src/lib/i18n/dictionaries/modelSelection.ts:36` and `:72`,
  shown by `composer/EffortPicker.tsx:37`) tell owners to refresh levels in
  Settings, which a provided connection cannot do.
- `apps/backend/cloud_agent/storage/_sql/accounts.py:13` mentions the removed
  Gateway mode.
- `scripts/convert_legacy_database_copy.py` (its module docstring, and the
  report's `"namespace"` value at line 338) tells operators to adopt the copy,
  which `identity_namespace.py` says is impossible.
- Eight markers dated 2026-11-30 make `tests/unit/test_compat_markers.py` fail
  from 2026-12-01: `api/_mcp_relay_callers.py:143`,
  `application/turn_claim.py:248` and `:565`,
  `sandbox_manager/sandbox_manager_client.py:592` and `:606`,
  `schemas/hosts.py:130` and `:297` (all under `apps/backend/cloud_agent/`),
  and `scripts/check_mixed_protocol.py:68`.

## Appendix B: how the numbers were measured

- Imports: an AST walk of every backend module except migration revisions
  (852), with relative, deferred and `TYPE_CHECKING` imports resolved, the way
  `tests/support/import_boundaries.py` does. Consumers are counted per
  subpackage; reachability starts from the entry points listed above.
- Lines: newline counts, as `test_file_size_budget.py` counts them.
- Duplicates: top-level functions whose arguments and bodies, docstrings
  removed, have identical syntax trees.
- Test classification: the first-party package each test module imports most;
  a module importing none is a check of the repository itself.
- References for sizes: a whole-repository search for both spellings of each
  moved path. Sizes are estimates; each pull request recounts.

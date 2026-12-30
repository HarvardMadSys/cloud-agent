# Developer guide

How to get a checkout running, find the code that owns your change, and choose
its checks. [AGENTS.md](../../AGENTS.md) has the repository rules and
[CONTRIBUTING.md](../../CONTRIBUTING.md) the pull-request workflow.

## Set up a checkout

You need Python 3.12 and [`uv`](https://docs.astral.sh/uv/). From the
repository root:

```bash
make setup-dev
make check
```

`make setup-dev` creates `.venv` and installs the project with its development
dependencies (`uv sync`). CI uses Python 3.12; 3.13 is also supported. Run
Python tools with `uv run`. Package discovery already includes `apps/backend/`,
so you do not need `PYTHONPATH`.

For frontend work, use Node.js 22 and install the locked dependencies:

```bash
cd apps/frontend
npm ci
```

To exercise sign-in, migrations, host enrollment and real Agent CLIs together,
run the [local Docker stack](../../deploy/local/README.md) from the repository
root:

```bash
./deploy/local/dev.sh up
./deploy/local/dev.sh smoke
```

## Find the code that owns a change

The backend is three installed packages under `apps/backend/`:

| Package | Owns |
|---|---|
| [`cloud_agent/`](../../apps/backend/cloud_agent/) | Control plane: HTTP APIs, accounts and admission, scheduling, persistence, and the MCP, GitHub and model relays. |
| [`cloud_agent_host/`](../../apps/backend/cloud_agent_host/) | Host execution: claims, retained sandboxes, the Sandbox Manager, and Agent CLI adapters. |
| [`cloud_agent_shared/`](../../apps/backend/cloud_agent_shared/) | Protocol versions, capability names, shared payloads and errors, profiling collection, and shared Git and archive code. |

[Code structure](code-structure.md) maps the layers inside each package. For
common changes, start with these files (backend paths are relative to
`apps/backend/`):

| Change | Start here |
|---|---|
| Job or conversation HTTP behavior | `cloud_agent/api/jobs.py`, `catalog.py`, `turns.py`, or `threads.py`. `api/routes.py` mounts every agent surface listed in `SURFACE_ROUTERS`. |
| Request or response validation | The owning module in `cloud_agent/schemas/`, imported directly. |
| A new caller of task creation | `cloud_agent/application/messages/job_admission.py`; `api/jobs.py` is an existing caller. |
| Workspace files, terminals, or Git views | `cloud_agent/api/workspace.py` and `sandbox_manager/sandbox_manager_client.py`; host handling is in `cloud_agent_host/manager_api/workspaces.py` and `terminals.py`, which `sandbox_manager.py` assembles into the app. |
| A query or persistent field | The repository in `cloud_agent/storage/repositories/` that owns the data, plus an additive revision under `apps/backend/migrations/versions/` for schema changes. |
| Compute-resource lifecycle | `cloud_agent/application/compute/compute_resources.py`, `compute_reconcile.py`, `workers/compute_resources.py`, and `providers/compute/`. |
| Host claims or worker HTTP calls | `cloud_agent_host/claimed_job.py`, `control_plane_client.py`, and the orchestration in `service/host_service.py` and `turn/turn_child.py`. |
| Retained-container values or lifecycle | `cloud_agent_host/container/chat_sandbox_models.py` for value types; `container/chat_sandbox.py` for Docker lifecycle. |
| CLI behavior or version compatibility | `cloud_agent_host/runtimes/` and `drivers.py`; the facts about each CLI, its version in the image included, are in `cloud_agent_shared/runtime_catalog.py`, and `deploy/sandbox/Dockerfile.agent-sandbox` holds the same versions. |
| Browser UI or a BFF route | `apps/frontend/src/`; browser API clients are in `src/lib/api/agents/`, job-page components and hooks in `components/features/agents/job-detail/`. |

Keep a change in the module that owns the behavior. Extract a flow when it
needs its own test boundary, and a rule when several entry points share it.

## Keep the dependency boundaries

The deployment images ship different packages, so an import that works in a
checkout can fail in production. The
[import-boundary tests](../../tests/unit/test_import_boundary.py) and the
architecture checks enforce these rules, including for relative imports,
imports inside functions and `TYPE_CHECKING` blocks:

- Import the installed package names (`cloud_agent`, `cloud_agent_host`,
  `cloud_agent_shared`), never the checkout path `apps.backend`. The host
  image flattens the packages, so a checkout-prefixed import can work locally
  and fail after deployment.
- The host never imports the control plane, the control plane never imports
  the host, and the shared package imports neither. Runtime discovery facts
  both sides need live in `cloud_agent_shared/runtime_catalog.py`.
- In the shared package, only `cloud_agent_shared/git/` (Git subprocesses and
  archives) and the operation-profiling collector may import process, network
  or background-thread modules. The tests list each exemption.
- Each module imports only from its own layer and the layers below it, and the
  packages of one layer do not import each other in a circle
  ([the layers](code-structure.md#the-layers)).
- HTTP adapters call application flows and the storage capabilities they need.
  Bootstrap, application flows, workers and domain modules never import route
  modules. Application flows and domain rules never import FastAPI or
  Starlette: they raise the domain errors in `domain/errors.py`, which
  `api/errors.py` maps onto HTTP.
- `Depends(get_storage)` returns the `Storage` assembly. Annotate it as
  `Storage` and call a capability's method, such as
  `store.teams.list_teams(...)`. Callers outside storage never import
  `storage/repositories/`, and `ports/` never imports an implementation.
- Nothing depends on the HybridInference Gateway
  ([AGENTS.md §5](../../AGENTS.md#5-permanent-rules)).

A change to sandbox networking, credential scope or isolation also needs review
against [the security boundaries in AGENTS.md](../../AGENTS.md#7-security-boundaries--do-not-relax-without-review).

## Run the relevant checks

While you work, run the focused tests for the behavior you changed. Before a
pull request, run the whole backend gate:

```bash
uv run pytest -q tests/servers/test_agent_jobs_api.py
make check
```

| Command | Checks |
|---|---|
| `make format` | Ruff formatting and automatic lint fixes; changes files. |
| `make lint` | Ruff format check, and Ruff lint without fixes, docstring rules included. |
| `make typecheck` | Mypy over all three backend packages. |
| `make test` | Pytest excluding `external` and `dbtest`, with four workers and each file kept on one worker. |
| `make check` | `format`, `lint`, `typecheck`, then `test`. Review any automatic fixes before committing. |
| `make test-db` | The PostgreSQL-backed `dbtest` tier, against a PostgreSQL you provide. |
| `make test-db-local` | The `dbtest` tier on this machine's shared test PostgreSQL, in fresh databases of this checkout's own; needs Docker. |
| `make test-db-local-clean` | Drop the local test databases of checkouts that no longer exist. |
| `make test-all` | All tests except `external`, including `dbtest`. |
| `make docs` | Build this documentation site, every language, into `docs/build/html`; any warning fails. |
| `make docs-verify` | `make docs`, then check that every translation still matches its English page. CI runs this. |

Beyond `make check`, run what your change touches:

| Change | Also run |
|---|---|
| Storage, SQL, a migration or a database test | `make test-db-local` ([Database tests](#database-tests)) |
| Frontend | [the frontend checks](#frontend-checks), or `make ci-frontend` |
| Environment variables, Compose files, Docker packaging or workflows | The tests that check their wiring; document new variables in [ENVIRONMENT.md](../../ENVIRONMENT.md) |
| A page of this site, or a root guide it includes | `make docs-verify`, after updating the translation ([Translating the docs](translations.md)) |

`make test` and CI run the default tier with four workers, each test file on
one worker; `make check PYTEST_WORKERS=0` runs it serially for debugging.
Tests under `tests/servers/` exercise HTTP without a deployed server. Tests
marked `external` list their prerequisites (Docker, a real CLI or a model
provider) in their module, and CI runs a selection of them. Every test process
runs with CI's umask of `022` and without an inherited `CODEX_VERSION`
(`tests/conftest.py`). Outside the `external` and `dbtest` tiers, a host name
no resolver answers (under `.test`, `.invalid` or `.example`, or a single label
other than `localhost`) fails at once without a DNS lookup; use one for a host
a test only pretends to reach.

### Database tests

`make test-db-local` needs only Docker. It starts one PostgreSQL 15 container
per machine (`cloud-agent-test-postgres` on `127.0.0.1:54339`, data in
memory), creates empty databases for this checkout, and runs the `dbtest` tier
with up to twelve workers. Every run starts from empty databases, two worktrees
never share tables, and two runs in one checkout take turns. The run fails if
any database test was skipped.

- Narrow it with `ARGS`, for example
  `make test-db-local ARGS="tests/integration/storage/test_team_store.py -x"`.
- To run pytest yourself, `eval "$(scripts/test-db-local.sh env)"` creates the
  databases and exports the `TEST_DB_*` values.
- `make test-db-local-clean` drops the databases of removed worktrees.
  `make test-db-local-down` removes the container and every checkout's
  databases; do not run it while anyone else may be testing.

`make test-db` runs the tier against a PostgreSQL of your own. Fixtures read
`TEST_DB_HOST`, `TEST_DB_PORT`, `TEST_DB_NAME`, `TEST_DB_USER` and
`TEST_DB_PASSWORD`; `TEST_DB_NAME` must contain `_test_`, and parallel workers
need separate pre-created databases
([ENVIRONMENT.md](../../ENVIRONMENT.md#database)). Check the result for skipped
tests: an unreachable database makes fixtures skip rather than fail.

### Frontend checks

```bash
cd apps/frontend
npm ci
npm run lint
npm run format:check
npm run type-check
npm run test
```

`npm run type-check` first generates the route types that `next build` checks
(`next typegen`), then runs `tsc`.

CI also runs two build guards. Run the matching one when you change
server-only imports or runtime site configuration:

```bash
node scripts/check-server-only-guard.mjs
node scripts/check-runtime-site-config.mjs
```

`next build` lints the app and checks its types before it compiles it. With
`CLOUD_AGENT_BUILD_SKIP_CHECKS=1` it skips both. CI and `make ci-frontend` set
it for the builds these checks make, since they lint and type-check
separately; a release image and a plain `npm run build` keep both.

VS Code takes more than half of a build's time.
`CLOUD_AGENT_BUILD_WITHOUT_VSCODE=1` leaves it out, and `/vscode/<task>` then
says that the page could not be displayed. `npm run test:browser` with the same
setting skips the tests that open the editor.

Browser recovery tests run the production Next.js build in Chromium:

```bash
npx playwright install chromium
npm run test:browser
```

Run them on a test host with Node 22 and Chromium's system libraries; the
command installs no OS packages, and `PLAYWRIGHT_BROWSERS_PATH` can keep the
browser in a disposable directory. The runner builds the root web variant,
starts up to three Playwright workers, each with a loopback port and an API
fixture of its own (`CLOUD_AGENT_E2E_WORKERS` sets how many), and stops its
servers afterwards; do not run another build against the same `.next`
directory at the same time. Each fixture serves the API and fails the suite on
an unknown request, so these tests cover the browser and its API calls, not the
control plane, database or hosts.

A test whose failed attempt saw `net::ERR_NETWORK_CHANGED` runs once more and
is reported as flaky; shared CI runners change addresses as other jobs start
containers. Any other failure stays a failure
(`apps/frontend/e2e/network-change.ts`). Failures keep screenshots and traces in
`apps/frontend/test-results/` and an HTML report in
`apps/frontend/playwright-report/`. A local run traces every test and keeps the
traces of the failed ones. CI traces none, because that took a quarter of the
suite's time, and runs the first ten failed tests again only to record a trace.
That trace is of the second attempt, so for a test that fails now and then it
may show a passing one. After a successful build,
`CLOUD_AGENT_E2E_SKIP_BUILD=1 npm run test:browser` reruns the specs without
rebuilding; rebuild after app changes. `node e2e/server.mjs --build-only`
builds and verifies the root variant without starting it. It builds without a
site identity, as `scripts/check-runtime-site-config.mjs` does, so the suite
can also run in the root artifact that check leaves; the fixture's name and
control-plane URL reach the app only when it starts.

### Compare the look of two commits

No test sees how a page looks: a class can go missing without one failing.
Before a change that should alter nothing a reader sees, such as a shared part
in place of copies, take a look of the app, and take another with the change:

```bash
cd apps/frontend
npm run look -- /tmp/before
# with the change
npm run look -- /tmp/after
npm run look:compare -- /tmp/before /tmp/after --allow 'type: added "button"'
```

`npm run look` builds the app and opens its screens, before and after sign-in,
with the browser tests' fixtures, in light, in dark and, for the main ones, at
a phone's width. It writes each screen, and each menu, dialog and form it can
open there, as a picture and as HTML with the attributes and classes in order.
The folder must be a new one. The run fails if a screen does not show its
answers, or if a button that `look.screens.ts` names is gone or does nothing.
What follows the folder goes to Playwright, such as `--grep settings`, and
`CLOUD_AGENT_E2E_SKIP_BUILD=1` keeps the last build unless the source is newer.

`npm run look:compare` prints each difference once, with the number of places
and the first of them, and exits with 1 if there is one that is not allowed. It
refuses a folder whose run did not finish. `--allow` names what the change may
do, in the words that the comparison prints: `type` allows every change of that
attribute, `type: added` any value where there was none, and
`type: added "button"` that value alone. Neither command runs in CI.

The comparison does not see:

- the waiting list and the `/setup` page, empty lists, pages that failed to
  load, and what opens only from inside a dialog;
- a change that is only in a stylesheet, where the pictures do not reach: below
  the window, which is 1800 pixels high, or out of view in a pane that scrolls.
  The HTML has the elements and classes there, but not their styles;
- up to 200 pixels of a picture that are off by at most 16 of 255, because the
  browser draws a dotted underline in one of two ways;
- the menus of a list's other rows: only the first control in each place of a
  row is pressed;
- other browsers, and the rules for a finger or for a pointer over a control.

Menu buttons are found on the page and not named anywhere, so one that is gone
does not fail the run: the comparison lists its menu as missing. Add a new
page, or a form that no menu button opens, to
`apps/frontend/e2e/look.screens.ts`.

### Run CI locally

```bash
make ci
# Or select a tier:
make ci-backend
make ci-database
make ci-frontend
```

The launcher runs each gate with check-only formatting and linting. Backend and
database tiers need `uv` and Python 3.12, the frontend tier Node.js 22 and npm,
and the database tier a running Docker daemon. It syncs with
`uv sync --locked` and `npm ci`, and fails when `uv.lock` no longer matches
`pyproject.toml`; run `uv lock` and commit the result.
`./scripts/ci-local.sh [all|backend|database|frontend]` works from any
directory, and `all` is the default.

- Backend: Ruff format and lint checks, mypy, and pytest with four workers and
  `--dist loadfile`, excluding `external` and `dbtest`.
- Database: a fresh PostgreSQL 15 container on a random loopback port, one
  database per worker, removed on exit. It fails on skipped tests or fewer
  than 100 tests.
- Frontend: lint, format check, type-check, tests, both build guards and the
  browser recovery tests.

Logs go to a fresh gitignored `.local-ci/<tier>.XXXXXX` directory, or to
`CI_LOG_DIR`. External regressions, Gitleaks, release-image builds and Kata
qualification run only in hosted CI.

### Continuous integration

[CI](../../.github/workflows/ci.yml) classifies the changed paths and runs the
backend, frontend and image jobs they need. A pull request is compared with its
base, and a push with the newest `agent-*` release, so a released commit has
had every change since the previous release checked. `CI Gate` requires the
classifier to succeed and every other job to succeed or be skipped.

Secret scanning and the default test tier run for every change; the tier's
tests also read the documentation, `ENVIRONMENT.md` and the web app's sources.
Depending on the paths, CI adds Ruff and mypy, the PostgreSQL tier, frontend
checks, Compose rendering, image builds and smoke tests, and selected real CLI,
session and MCP flows. Pull-request image jobs build and smoke-test without
publishing, and a pull request that changes only application source, none of it
named after MCP, skips them and the MCP cases: the push to `dev` after the
merge runs them all before a release. Real-Kata qualification runs only for
trusted `dev` events, after review; for a push, only when the runner or sandbox
image or CI changed since the newest release. [Releases](releases.md) cover
publication.

A new commit on a pull request cancels that pull request's run in progress. A
push to `dev` waits for the run in progress instead, and only the newest
waiting push is kept, so a run that starts finishes, and a burst of merges
makes at most two runs. Every job has a time limit, but no limit covers a job
still waiting for a runner. While no `chameleon` runner is online, the Kata job
and the image jobs that use that pool wait, and GitHub fails them only after 24
hours. Later pushes need the same jobs, so nothing is released meanwhile
either way, but a push that fixes CI itself waits too: cancel the waiting run
with `gh run cancel <run-id>`, and the newest push's run starts.

Every run splits the default tier, the PostgreSQL tier and the frontend unit
tests over two runners each (`Tests (1/2)` and so on), and `Web builds` over
four: hosted VMs for a pull request from a fork or Dependabot, and the general
jobs' runners (see Runners and forks below) for everything else.
`scripts/ci_shard.py` deals whole test files to the pytest shards; Vitest and
Playwright use `--shard`. Each `Web builds` shard runs a quarter of the browser
tests, and the first two each run one of the two build guards as well. To run
one shard locally:

```bash
uv run pytest -m "not external and not dbtest" \
  $(uv run python scripts/ci_shard.py --shard 1/2 -- -m "not external and not dbtest")
```

Within those jobs, a pull request runs only what its changes can affect.
`scripts/ci_affected.py` decides this in `Classify Changes`, and prints each
choice with its reason in the job log and the run summary. When every change is
under `docs/` or `apps/frontend/`, the default tier runs on one runner
(`Tests (1/1)`) and only the test files that read those directories: the ones
listed in `tests/reads_docs_or_web.txt`, every test file whose source names
either directory or imports a module under `tests/` that does, and every test
file below a `conftest.py` that does. The web unit tests are the files that
import a changed module, directly or through other modules
(`apps/frontend/scripts/affected-unit-tests.mjs`), and ESLint and Prettier
check only the changed files their ignore files do not name. The few files
outside `apps/frontend/` that its tests and scripts read (`READ_BY_WEB` in
`scripts/ci_affected.py`) count as part of the web app. `Web builds` is
skipped when the web app's changes are only unit tests, Markdown, the ESLint
ratchets, the OpenAPI snapshot or the shared examples in `tests/fixtures/`. It builds without VS Code, and skips the
browser tests that open it, unless the change is to VS Code's own files, the
package manifest or lock, the build's configuration files and loaders, or the
Content-Security-Policy. What those tests alone would catch therefore shows on
`dev`, after the merge. A push, an image and a run started by hand always have
VS Code.
TypeScript always checks the whole program.

Everything runs whenever these rules cannot tell what a change affects: for a
push to `dev` or `main`, a manual dispatch, a change to CI itself (the
workflows, the selection scripts and the list), a change to the web app's
manifest, lock or configuration files, the test setup, a stylesheet, a deleted
module, or a diff CI cannot read. ESLint checks every file when its
configuration changes at any depth, from the repository root down, a ratchet's
shared limit changes, or a page is added, and Prettier when its own
configuration or `.editorconfig` changes.

Every run of the whole default tier records which test files read `docs/` or
`apps/frontend/` (`tests/support/repository_reads.py`), and fails when one of
them is not selected for such changes. Add the file it names to
`tests/reads_docs_or_web.txt`. To see what a branch would run:

```bash
python3 scripts/ci_affected.py plan --event pull_request --base origin/dev --head HEAD --web true
node apps/frontend/scripts/affected-unit-tests.mjs $(git diff --name-only origin/dev -- apps/frontend)
```

Of the 10 real-CLI MCP cases, Kilo's two run as separate
`MCP conformance (kilo, …)` jobs and the other eight in the sandbox image job,
on hosted VMs for every event. Pull requests only read the Actions cache.
After each push to `dev`, the optional `pr-caches.yml` workflow refills the uv,
npm and sandbox-image layer caches under the `dev` scope, and saves the web
app's `node_modules` and TypeScript build info. A pull request's web jobs
restore that `node_modules` instead of running `npm ci` when the manifest,
lock, Node version and platform match, and its TypeScript check starts from
the newest build info. The workflow runs apart from CI and cannot fail it, but
CI's sandbox builds import its layers on every event, `dev` pushes included,
and without them build from scratch, more slowly.

#### Runners and forks

A pull request from a fork runs every job on disposable GitHub-hosted VMs
(`ubuntu-24.04-arm` for ARM64 artifacts, `ubuntu-24.04` otherwise), and so does
Dependabot's, which brings in other projects' code. Any other from a branch of
this repository runs its general jobs (lint, tests, web checks, web builds and
docs) on the self-hosted `chameleon` pool, and its image jobs, secret scan,
database tests and Docker checks on hosted VMs. The organization gets 20 hosted
VMs at once, and pull requests waited up to 19 minutes for one while the pool
was idle. Those general jobs do not ask whether the pool is online: while it is
down they wait, and a pull request that changes the `general` output of
`Classify Changes` in `ci.yml` back to `ubuntu-24.04`, together with the test
that pins it (`tests/unit/test_ci_workflow_policy.py`), runs hosted itself.

Either kind of pull request gets a read-only token that checkout does not
persist, anonymous registry pulls and no secrets. A job on the pool is still
root on its machine through the `docker` group, and the machine keeps what it
leaves. So anyone who can push a branch here can run unreviewed code there, and
reach what later jobs on that machine hold, those of other repositories
included. That includes this product's own sandboxed agents, whose branches carry
their owner's login. This was accepted for the shorter queue; publication stays
off the pool for that reason. A `dependabot/` branch runs hosted, whoever opens
its pull request.

Pushes to `dev` and `main` and authorized manual dispatches prefer the
self-hosted pools: the first job of each workflow asks the API whether a
`chameleon` or `image-verify-arm64` runner is online, and jobs fall back to
`ubuntu-24.04` or `ubuntu-24.04-arm` when none is. Listing runners needs the
`RUNNER_POOLS_TOKEN` secret (Administration: read); without it the general jobs
use `chameleon` without asking and the ARM64 jobs run hosted. CI's runner and
tunnel image cells and Real-Kata qualification use `chameleon` only. The
sandbox image cell and its Kilo conformance cases run on `ubuntu-24.04` for
every event: the sandbox build, the image loaded uncompressed and the copies
its tests make outgrow the pool's smaller machines. `Real Docker checks` runs
there for every event too, because its tests limit how long a container may
take and Docker on one pool machine stalls past that. So do the database tests:
Docker on the pool's machines has stopped starting containers more than once,
and the job then waits until its limit. CI holds no publishing credential: its
token is read-only, and its one secret on those runners is the Docker Hub login
it pulls with.

Publication never uses the self-hosted pools, and neither does the
[fast-forward to `main`](../../.github/workflows/sync-main.yml), whose push
token can write the repository. Every job of the
[publish workflow](../../.github/workflows/publish.yml) runs on a
GitHub-hosted VM, `ubuntu-24.04` or, for the ARM64 images and the acceptance
that starts them, `ubuntu-24.04-arm`, however many self-hosted runners are
online. Each job holds a publishing credential (the registry token, the OIDC
token that signs the sandbox's provenance, the token that writes the release)
or decides what a later job publishes. A `chameleon` machine runs other
repositories' jobs, outlives each job and keeps a tool cache, and its runner
accounts are in the `docker` group, which amounts to root on it: whatever one
job leaves there runs in a later one, with that job's credentials. The
sandbox's provenance attestation names the workflow that signed it, not the
state of the machine it ran on. A hosted VM is made for one job and deleted
after it. For the same reason, the publish jobs install the uv version CI pins
and restore nothing from the Actions cache, which CI's jobs on the self-hosted
pools can write. The artifact catalog keeps publication's runners apart from
CI's (`publish_runner_labels` beside `runner_labels`) and refuses any but a
hosted Ubuntu VM of the cell's architecture.

Each publish job builds in a fresh builder under its own `RUNNER_TEMP`. The
only layers a release reuses are its own registry cache, stored under a
`buildcache-<artifact>-<ISO week>` tag. On `dev`, the publish workflow signs the
digest of each cache it stores, for that artifact and week. A build takes a cache
only by a digest signed this way, never by the tag. Without one it builds cold,
which only takes longer; the first release each week always does.

The `chameleon` runners are shared: other repositories of the organization
send jobs to the same label, and GitHub gives each job to whichever runner is
idle.
Their accounts have no sudo, so a job cannot install what its machine lacks,
and fails instead. Provision every machine before it takes jobs, and again when
a job needs something new. `sudo deploy/ci-runner/provision.sh` installs the
job tools, Chromium's runtime libraries, Docker with buildx and compose, the
vhost modules and Kata at its pinned version, puts the runner accounts in the
`docker` group, and installs the job-started hook described below. The group
makes an account root, so only the accounts you vouch for get it: each one you
name with `--runner-user`, and the account of each runner service. A runner
directory found under `/home` is no such evidence, since any account can make
one; the report names its owner, for you to name if it does run a runner.
Earlier versions granted the group to any such owner, so the report also counts
one that already has it as a problem: name it, or remove it with
`gpasswd -d <account> docker`. It never restarts Docker or a runner, so it is safe on a busy machine; a runner picks up
its new group and hook when it next starts, so restart each one once it is
idle. `deploy/ci-runner/provision.sh --check` changes nothing: it reports what
the machine still lacks, a missing `/dev/kvm`, less than 40 GiB of free disk or
a runner whose `.env` does not name the hook included, and exits non-zero until
the machine can take every job.

A fork can edit workflow files, so the runner expressions checked in here are
not a security boundary. The boundary is GitHub's runner-group configuration,
which repository tests cannot set or verify; issue
[#464](https://github.com/HarvardMadSys/cloud-agent/issues/464) tracks the
remaining administrator work:

1. Move the persistent pools from the repository into an organization runner
   group.
2. Allow that group only the trusted workflow references on `refs/heads/dev`
   and `refs/heads/main` for CI. Publication and the
   [fast-forward to `main`](../../.github/workflows/sync-main.yml) need no
   self-hosted runner, so leave them out. Deny pull-request merge and head
   refs and every other workflow file. That also shuts out this repository's
   own pull requests, whose general jobs use `chameleon` today, so first change
   the `general` output of `Classify Changes` back to `ubuntu-24.04` for them.
3. Until then, require approval for fork workflows from every external
   contributor, not only first-time ones.
4. Verify with an untrusted fork that edits a workflow to request a persistent
   runner: it must stay ineligible.

If the organization cannot restrict runner groups by workflow reference,
remove the persistent runners from the repository's eligible groups and run
trusted CI in a separate restricted repository, or replace them with
credential-free single-job disposable runners. Fork approval alone is not
enough: approving a test run must never grant access to trusted CI's hosts or
to a credential.

[`deploy/ci-runner/vm`](../../deploy/ci-runner/vm/README.md) sets up such
disposable runners on a server of ours: each job gets a virtual machine of its
own, which cannot reach the server or its network and is deleted when the job
ends. No workflow asks for them yet.

Until the runner groups are restricted, the runners refuse a fork's code
themselves. Every runner that `provision.sh` set up runs
[`deploy/ci-runner/job-started.sh`](../../deploy/ci-runner/job-started.sh), from
a root-owned copy no job can change, before each job's first step, whichever
repository sent the job. The hook refuses a `pull_request`,
`pull_request_target`, `pull_request_review` or `pull_request_review_comment`
job whose pull request comes from another repository or a deleted one, a
`workflow_run` job that such a pull request's run triggered, and either kind
when it cannot read the event payload. A refused job fails, and the hook ends
the runner's worker process so that no `if: always()` step or action pre-step
runs either. Every other job runs: pushes, dispatches, schedules, merge queues,
and pull requests from this repository's own branches, whose authors can push
here anyway and may send jobs to the pools by design.

The hook is an interim measure and protects only the runners that load it. The
`image-verify-arm64` runners, which `provision.sh` does not set up, need it
installed by hand, root-owned, and named in each runner's `.env` as
`ACTIONS_RUNNER_HOOK_JOB_STARTED`. It does not read events that run the default
branch's workflow, such as `issue_comment`, so such a workflow must not check
out a pull request's code on these runners. The administrator work above,
approval for every outside contributor included, remains required.

## Changing an API

`apps/backend/openapi.json` is the committed snapshot of the API this service
serves. The web client's types and contract tests are checked against it, so a
route or schema change shows up in review as a change to this file. After an
intentional change, regenerate it from the repository root and run the surface
tests:

```bash
uv run python - <<'PY'
import json
from pathlib import Path

from cloud_agent.app import create_app

Path("apps/backend/openapi.json").write_text(
    json.dumps(create_app().openapi(), sort_keys=True, indent=2, ensure_ascii=False) + "\n",
    encoding="utf-8",
)
PY

uv run pytest -q tests/unit/test_api_surface_contract.py
```

The web client's schema types, `apps/frontend/src/lib/api/generated.ts`, are
generated from the snapshot. Run `npm run generate:api-types` in
`apps/frontend` and commit the result; the frontend tests fail while the file
differs from what the snapshot generates.

Review the diff and explain its compatibility implications in the pull
request. The surface tests also reject duplicate registrations and overlapping
agent surface routers. The snapshot records a change; the behavioral tests and
review decide whether it is compatible.

The shared protocols in `apps/backend/cloud_agent_shared/` are a separate
contract between the control plane and hosts. When you change them, review the
protocol versions, capabilities and runtime pins together.

## Packaging and documentation

When you add or move a package, review package discovery in `pyproject.toml`,
the mypy and linter roots, Docker `COPY` paths, and the path classifier in
`.github/workflows/ci.yml`. Checkout imports cannot show that a built image has
its dependencies; CI builds and starts selected images, and its classifier
tests derive shared package paths from the Dockerfiles.

Schema changes are explicit Alembic revisions on the chain that starts
at `apps/backend/migrations/versions/0141_schema_baseline.py`
([why it starts there](../../AGENTS.md#2-repo-map)). The baseline and its
parts under `versions/baseline/` are never edited: a change to the schema is a
new revision. Service startup never creates or alters the schema, and there
is no SQLAlchemy model metadata to autogenerate from.
[Database schema](database-schema.md) maps every table and lists the steps of
a change.

Update the guide that owns a changed configuration, command or behavior:

| Topic | Document |
|---|---|
| Environment variables and runtime pins | [ENVIRONMENT.md](../../ENVIRONMENT.md) |
| A new migration | [Upgrade notes](upgrade-notes.md) |
| Operation and troubleshooting | [operations.md](operations.md) |
| Local development stack | [Local-stack guide](../../deploy/local/README.md) |
| Release artifacts and validation | [Release guide](../../deploy/release/README.md) |

This site is built with Sphinx and MyST from `docs/developer/`. List a new page
in a table of contents in `docs/developer/index.md`. A root guide such as
`ENVIRONMENT.md` appears through a one-line `{include}` page registered in
`INCLUDED_PAGES` in `docs/developer/conf.py`. Links to other repository files
may stay relative: the build points them at GitHub, and fails on a missing
path, or on a missing heading in a page of this site. Run `make docs-verify`
after changing a page; CI's Docs Build job runs the same target. The site is
also published in Simplified Chinese, so an English edit needs its translation
updated ([Translating the docs](translations.md)).

Design records go in [`docs/agents/specs/`](../agents/specs/) under the rules in
[AGENTS.md](../../AGENTS.md#4-workflow). When the implementation changes,
update the maintained guide.

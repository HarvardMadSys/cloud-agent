# AGENTS.md

The onboarding guide for anyone working in this repository, human or AI coding
agent. Read it first.

## 1. What this is

Cloud Agent runs coding agents (Claude Code, Codex, pi, OpenCode, Kilo, Grok
Build, Muse Code, Antigravity) in sandboxed containers against a user's
repository. When the owner asks, the agent pushes a branch and opens a pull
request itself, as that owner, through the platform's GitHub relay.

It began inside the HybridInference LLM gateway
(`HarvardMadSys/hybridInference`) and is now a separate service with its own
accounts and database. [§5](#5-permanent-rules) keeps it that way.

## 2. Repo map

```text
apps/
├── backend/
│   ├── cloud_agent/           control plane (FastAPI): API, accounts,
│   │                          scheduler, MCP, GitHub and model relays, storage
│   ├── cloud_agent_host/      host agent: runner, sandbox, runtimes, sandbox manager
│   ├── cloud_agent_shared/    vocabulary both images ship: capability strings,
│   │   │                      protocol versions, pins, sandbox network, shared errors,
│   │   │                      and the operation-profiling collector both sides run
│   │   └── git/               workspace branch names and the source-archive builders
│   ├── migrations/            Alembic migrations (agent-owned database only)
│   └── openapi.json           the committed snapshot of this service's OpenAPI
└── frontend/                  Next.js user UI + admin dashboard
deploy/{control-plane,host,sandbox,local,release,ci-runner,cloudlab,monitoring,preflight}/
tests/{unit,servers,integration,external}/  # plus fixtures/ and support/
docs/{developer,agents}/       maintained guides and design records
```

[Code structure](docs/developer/code-structure.md) maps every module and the
direction of dependencies. Three boundaries hold throughout: neither
implementation package imports the other (shared facts live in
`cloud_agent_shared`), lifecycle wiring must not import HTTP routers, and
callers outside storage must not import repository implementations.

The schema starts at one baseline revision,
`apps/backend/migrations/versions/0141_schema_baseline.py`, which runs the
statements of its parts under `versions/baseline/`, one part per domain. Every
later revision builds on it. The baseline replaced the revisions before it
while the service was unreleased: it creates exactly the schema they left,
under the id of the last of them, so a database already there upgrades from it
unchanged. Neither the baseline nor its parts are ever edited: a change to the
schema is a new revision. The baseline's docstring records the design, git
history keeps the revisions it replaced, and
[Database schema](docs/developer/database-schema.md) maps every table.

The code behind §6 and §7 (paths under `apps/backend/`):

| Module | What it owns |
|---|---|
| `cloud_agent/accounts/` (`agent_access.py`), `application/accounts/owner_termination.py` | The account system: sign-in, sessions, the waiting list, admission (`agent.use`, `agent.admin`), and stopping a revoked account's work ([guide](docs/developer/local-accounts.md)) |
| `cloud_agent/mcp/`, `api/mcp_connections.py`, `relays/mcp/` | Per-user MCP connections, hosting, authorization and the MCP relay |
| `cloud_agent/source_control/`, `relays/github/` | The GitHub relay, its policy, and the GitHub and GitLab credentials behind it |
| `cloud_agent/application/models/model_connection_service.py`, `owner_model_connections.py`, `operator_model_connections.py` | Checking, saving and ending the use of a model connection: the shared steps, and the saves of an owner's own and of the provided ones |
| `cloud_agent/relays/model/`, `api/admin_operator_models.py`, `domain/operator_models.py` | The model relay and the models a deployment provides |
| `cloud_agent/usage/` | What agents reported about their model calls, for the Usage pages; no quota, and cost only as the model relay recorded it for provided models ([usage](docs/developer/operations.md#usage)) |
| `cloud_agent_shared/egress.py`, `cloud_agent_host/network/network_guard.py` | The sandbox network's host rules, and the helper that installs and verifies them |

## 3. Quality gates

```bash
make setup-dev   # uv venv + uv sync
make check       # format + lint + type-check + test — must be green before every PR
```

- `make test` runs everything except the `external` and `dbtest` markers.
- A change to storage, SQL, a migration or a database test also needs
  `make test-db-local` (Docker). It gives the checkout fresh databases on this
  machine's shared test PostgreSQL and fails if any database test was skipped;
  `ARGS="<paths> -x"` narrows it. `make test-db` runs the tier against a
  PostgreSQL you provide ([ENVIRONMENT.md](ENVIRONMENT.md)). Never run
  `make test-db-local-down`: it discards every worktree's databases and fails
  their runs.
- A frontend change needs Node.js 22 and `make ci-frontend` (`npm ci`, then
  lint, formatting, types, tests and build guards). `make setup-dev` installs
  backend dependencies only; if `apps/frontend/node_modules` is missing, run
  `npm ci` there before you report a frontend check as blocked.
- A change to a page under `docs/developer/`, or to a root guide the site
  includes (`ENVIRONMENT.md`, `CONTRIBUTING.md`, `SECURITY.md`,
  `deploy/local/README.md`, `deploy/release/README.md`), needs its Chinese
  translation: run `make docs-translate`, translate what it adds or marks
  fuzzy, then run `make docs-verify`
  ([Translating the docs](docs/developer/translations.md)).

Complexity and size limits only ratchet down (#771):

| Code | Limit | Set in |
|---|---|---|
| Backend functions (`apps/backend`, migration revisions excluded) | McCabe 15, 12 branches, 50 statements | Ruff, `pyproject.toml` |
| Backend modules (every `.py` under `apps/backend`) | 1,500 lines, no exceptions | `tests/unit/test_file_size_budget.py` |
| Python test modules (`tests/`) | 2,000 lines | the same test's `TEST_BASELINE` |
| Frontend functions and files | complexity 15, 800 lines | `apps/frontend/eslint-ratchet.json` |
| Frontend tests (`*.test.*`, `*.spec.*`, `e2e/`) | 1,200 lines, no complexity limit | `apps/frontend/eslint-test-ratchet.json` |

- A backend function over a limit carries a `noqa` naming #771. Never add one
  to new code; `make check` deletes it once the function is back under (Ruff's
  `RUF100`).
- `TEST_BASELINE` and the two ESLint ratchet files list the files over a limit
  at their current value. Lower or remove an entry when its file shrinks. A
  test fails when an entry is looser than its file. A listed complexity
  applies to every function in its file; keep new functions within 15 anyway.
- `tests/unit/test_layers.py` refuses an import against the
  [layers](docs/developer/code-structure.md#the-layers), except the ones that
  `apps/backend/architecture.toml` lists. Delete an exception with its import
  and lower `max_exceptions`; add none. A new top-level package or module needs
  a layer in that file.
- `tests/unit/test_outbound_connections.py` refuses an HTTP client or a socket
  outside `cloud_agent/outbound/`, except in the modules that the same file
  lists. Take a client from `outbound_client`, which asks who names the address.
- `tests/unit/test_distribution_neutrality.py` keeps mentions of one
  particular deployment of this code from growing, per file, against
  `tests/unit/distribution_neutrality_allowlist.json`. After removing mentions,
  run `uv run python scripts/check_distribution_neutrality.py --write`.
- `tests/unit/test_env_classification.py` keeps the variables and Compose
  profiles a deployment must supply itself (`tests/unit/deployment_config_baseline.json`)
  from growing, and fails on a listed one that something now writes or that is
  gone. Put new configuration in Admin, a host setting or what server setup
  writes, and start every service always, with a setting deciding what it
  does. Adding to the list is a decision: say in the pull request why nothing
  else can supply it.

## 4. Workflow

- Branch off `dev` as `<user>/<scope>/<name>`; pull requests target `dev`.
  Keep each one as small as possible: a single feature, fix or documentation
  change, and nothing that it does not need. Split a larger change into several.
- Every pull request gets one or more agent reviews before it merges, and one
  that changes the architecture also gets another core developer's review.
  Address each finding; see
  [development-process.md](docs/developer/development-process.md).
- Label every issue an agent files `agent`, in addition to any other label that
  applies.
- Never commit secrets. This repository is public.
- Maintained guides go in `docs/developer/`. New designs and implementation
  plans go in `docs/agents/specs/` as `YYYY-MM-DD-<topic>.md`. Delete a record
  once its work ships or is superseded and no maintained guide cites it; git
  history keeps it, and `git log --all -- <path>` finds a deleted record that a
  migration still cites. Verification and review evidence goes in the pull
  request, not the repository. Create no other top-level folder under
  `docs/`: tools that default elsewhere, such as the superpowers plugin's
  `docs/superpowers/`, must write to these folders instead.
- The control plane and its hosts are deployed from one commit, but not at the
  same moment. The exact-SHA readiness fence only makes a new control plane
  wait until one host runs its commit. Other hosts finish their turns first and
  are rolled forward after it
  ([Compute resources](docs/developer/operations-compute.md)). So a change to
  what they send each other works for one release in both directions: an older
  host with a newer control plane, and the reverse. Add a field or a route
  first, and remove the old one in a later release. The same holds for a
  migration, since the older control plane can still run while it is applied.
  The runner and the Sandbox Manager of one host are replaced together and
  need no such care.
- Mark code kept for the previous release, such as an old field or route, with
  a comment, `COMPAT(remove-after=YYYY-MM-DD): <what makes it removable>`, and
  keep nothing older. `tests/unit/test_compat_markers.py` fails after that
  date: remove the code, or move the date and give the reason it must stay.

## 5. Permanent rules

Tests and design records cite these rules by number; rules 1 and 2 covered the
move out of HybridInference and are retired.

3. **Never weaken a test to make it pass.** A failing test has found a break:
   fix the cause, or report it. Adapting fixtures and imports is fine; changing
   an assertion to get a pass is not.
4. **No HybridInference secrets here.** This service never sees the
   HybridInference Gateway's `API_KEY_SECRET`, `JWT_SECRET_KEY` or database.
   Its own tokens use its own secrets (`AGENT_CONTROL_TOKEN_SECRET`,
   `AGENT_LOCAL_SESSION_SECRET`, `AGENT_SETTINGS_ENCRYPTION_KEY`). A mail
   transport credential an operator chooses to share (SMTP) is configuration,
   not identity.
5. **No Gateway dependency.** Never import `serving.*` in Python, and use no
   Gateway sign-in, admission, grant or catalog: they were removed. Signing in
   at a model provider to get the owner's own key (`api/model_sign_in.py`) is
   none of these, as long as it meets the four conditions in its
   [design](docs/agents/specs/2026-11-28-model-provider-sign-in.md#agentsmd--5);
   a change that breaks one of them changes this rule. The one secret a
   deployment may send that provider with its requests
   (`application/models/model_sign_in_secret.py`) identifies no owner and is within
   them ([operations](docs/developer/operations.md#models-the-provider-keeps-for-this-deployment)).
   A provider that makes the owner's account itself, in one click
   (`model_sign_in.account_url`), is also sent one random handle per owner,
   made for this alone and the same on every setup, so that it comes back to
   the account it made. It says nothing about who the owner is here, and is
   never matched to anything else there, except an account whose owner signed
   in there and allowed it
   ([design](docs/agents/specs/2026-12-07-model-provider-accounts.md#agentsmd--5)).
   Signing in with the deployment's sign-in provider (`api/auth_provider.py`),
   which a Gateway's identity service may be, is allowed while it meets the
   three conditions in its
   [design](docs/agents/specs/2026-12-06-provider-sign-in.md#agentsmd--5): it
   only proves who is signing in, it links an account only through that
   sign-in or to the account the same service made for the owner
   ([design](docs/agents/specs/2026-12-29-separate-linked-accounts.md#agentsmd--5)),
   and it is optional, configured by URL through a contract any
   service can implement. A change that breaks one of them changes this rule.

## 6. Key concepts

[Code structure](docs/developer/code-structure.md#vocabulary) has the full
glossary.

**Conversation, job, attempt.** A conversation (`thread_id` in code; a chat or
task in the UI) is a series of turns. Each turn is a job: one user message and
the agent's work on it, numbered by `turn_no`, and every job after the first
names its `parent_job_id`. An attempt is one run of a job on one host, under a
lease with a fencing generation. The store rejects a superseded attempt's
writes, which keeps retries safe and prevents duplicate pull requests.

**Model connection.** A turn runs on a model connection (a provider's Base URL,
an API key and verified model ids) or on its owner's own subscription
([§7](#bring-your-own-subscription)). A connection is usually the owner's own, and
the claim and residency of the owner's turn hand its key to the host for the
member's CLI. A deployment may also provide connections: an administrator saves
an endpoint and the deployment's key, every admitted owner may use it, and the
key stays in the control plane behind the model relay
([operations](docs/developer/operations.md#provided-models)). A turn
runs at Auto, which leaves the level to the agent's CLI (Claude Code sends
`high`; the others send none, so the provider's default applies), unless its
owner picks a reasoning level that the provider's model listing declares for
that model and API and that the agent's CLI can send
([guide](docs/developer/local-accounts.md#reasoning-levels)).

**No budget.** There is no per-task dollar budget, no local quota and no
billing: the provider keeps each key's quota and bill, a provided connection's
included. The model relay records the tokens and listed-price cost of each
provided-model request but limits nobody's use; it bounds only what it holds at
once. The Usage pages show the tokens
agents reported for calls attributable to a turn, which
may undercount the provider's bill; the admin Usage page adds the relay's
recorded cost of provided models as an estimate. If a task seems to need a
budget field, stop: having none is a settled decision.

**MCP.** The control plane resolves MCP servers per user, and sandboxes reach
them through its MCP-only relay with a separate scoped credential. A member's
CLI holds its residency's MCP credential, which the relay resolves on every
call to the turn that residency is running, so follow-ups keep the live
process.

**Host.** A machine in the pool running the host agent. It registers with a
one-time enrollment token, heartbeats, and claims jobs it has the capacity and
capabilities for. Hosts are added and removed without redeploying the control
plane. Enrolling a name again replaces its credential and, as removing a host
does, ends the leases of every turn and residency the machine it replaced held.

**Sandbox.** A sandbox group is one retained container and its workspace. Each
chat is a member with its own native session and CLI process; Fork adds a
member to the same group and workspace. Follow-ups resume the native session in
that container, and nothing replays a transcript. If the container or its
native state is lost, the turn is refused, unless the group was stopped cleanly
with a current restorable checkpoint that another host can restore
([recall](docs/developer/context-recall.md)).
Each group has one network, the same for setup and the agent, on a routable
bridge of its own; [§7](#the-sandbox-network) lists what it reaches
([operations](docs/developer/operations.md#the-sandbox-network)).

## 7. Security boundaries — do not relax without review

Each item is a boundary, or a risk accepted on purpose.

### The sandbox network

A sandbox group reaches only:

- public IPv4 on TCP 80 and 443;
- the one named resolver, on TCP and UDP 53;
- on its own bridge, its MCP relay (the MCP-only listener's tools) and, where
  its host has them, the model relay and the GitHub relay's tunnel, which `git`
  and `gh` reach as `github.com` and `api.github.com` on port 443;
- the exact public IPv4 address and port of each SSH server its owner
  registered, checked and enabled for one of the group's chats.

Nothing else: none of the host's addresses; no private, link-local/metadata,
CGNAT, multicast or reserved range; nothing in `AGENT_EGRESS_PROTECTED_CIDRS`;
no other group, other port, UDP 443 or IPv6; and no inbound connection.
Per-group bridges and this deployment's host nftables table enforce it on the
actual packets. `cloud_agent_shared/egress.py` renders the table, and
`cloud_agent_host/network/network_guard.py` installs it and reads it back
before any group joins its bridge; a failed check stops the group, with no
fallback. No relay is a forward proxy a caller can point elsewhere, and there
is no proxy at all. No mode, flag or proxy widens this network: adding one is a
design change, not a configuration.

### Credentials in the sandbox

- MCP tool calls are served only on the MCP-only listener. The public main API
  must not expose them, and the MCP tunnel targets that listener. What a
  sandbox can make it hold at once is bounded: once a request's credential is
  accepted and before its body is read, requests in flight, per residency and in
  all, the body bytes held and the time a body takes to arrive are capped,
  answered 429 with `Retry-After` (408 for a late body). A request is in flight
  until the sandbox has read its answer, and a residency gets one list at a time.
  How long a tool runs is not capped by these.
- Platform-held long-lived account and service credentials never enter the
  sandbox.
- Each member gets its own scoped inference and MCP credentials, which a
  sibling cannot read: distinct UIDs, private provider homes and tmpfs, and no
  credential in a process argument. That stops reading, not writing. Siblings
  share one writable workspace, `.git` included, so code a member plants there
  (a Git hook, `core.fsmonitor`, a build or test script) runs with the
  credentials of whichever member executes it next. An agent CLI runs with umask
  `0002`, so that views, terminals, MCP servers and siblings can use what it
  writes there while its turn runs: what only the member may read belongs in a
  directory closed to the others (its home, its `TMPDIR` inside it, its tmpfs),
  never directly in `/tmp`.
- A member's CLI sends its MCP credential to the sandbox MCP gateway's fixed
  loopback address only after this launch's admission and gateway start
  succeeded, and the gateway does not start while another user listens there.
- Accepted: a member sandbox holds its owner's provider key for the turn it
  runs, and code or instructions it meets may send the key out. It is the
  owner's own key and quota, and grants no MCP or platform-management authority
  ([operations](docs/developer/operations.md#mcp-prerequisite-and-accepted-owner-key-exposure)).
  On a provided model the sandbox holds only a placeholder
  ([Provided models](#provided-models)). So does it on an owner's connection
  to the sign-in provider while the deployment holds a secret for that
  provider ([Owner model connections](#owner-model-connections)). On an
  agent's own subscription the member's CLI holds its owner's vendor login
  instead, and where the deployment keeps that agent's sign-ins, the owner's
  other chats start with the same login
  ([Bring your own subscription](#bring-your-own-subscription)).

### GitHub

No credential that GitHub accepts enters a sandbox. A member's `GH_TOKEN` is
its residency's `agh.` placeholder, which only the GitHub relay accepts. While
the residency serves a running turn, the relay sends requests about the
conversation's repository (in a named project's chat, each of the chat's
repositories), and reads of `/user` and `/rate_limit`, with the
owner's GitHub user token, and any other request with no credential. It
refuses GraphQL, and a path GitHub could route differently from how the relay
reads it: one with a dot segment, a fragment or a control character, or with
an escaped character in the segments that name a repository. In such a
repository it also refuses branch deletion and tags; any other
API write it does not list; a query string on a write whose JSON body it
checks, and such a body in any other type or naming a key twice (GitHub is
sent the checked document, written out again); reads of the repository's
administration, its secrets, variables and secret-scanning alerts, and its
unpublished vulnerability data (security advisories, code scanning, Dependabot
and vulnerability alerts), also with whitespace or a `;` parameter beside the
name; comparing with a branch of another repository, or opening a pull
request from one; an API path with an
empty or a dot segment, also with whitespace or a `;` parameter beside it, or
a backslash; and anything at its Git address but git's smart HTTP protocol, a
Git LFS download, whose answer is withheld if it holds more than signed
addresses, and the list of Git LFS locks. A chat may have 32 requests at GitHub
at once, and requests without a placeholder 500 together; past either, the
relay answers 429 at once. A request counts from before any of its body is
read, and a body the relay holds to check must arrive within a minute. A body
that goes on as it comes ends once its sandbox has sent nothing for a minute, or
kept the relay waiting for an hour in all, and an answer once its sandbox has
read nothing of it for five minutes. Commits are authored as the owner; the
owner's token and refresh token, and the App's private key, stay in the control
plane. Nothing on the
platform scans what goes through the relay: branch protection, GitHub's push
protection and the repository's CI still apply
([operations](docs/developer/operations.md#the-github-relay)).

An agent cannot change a workflow file or dispatch a workflow: the App has no
`workflows` permission, so GitHub refuses a push that creates or changes a file
under `.github/workflows/`, and the relay refuses a dispatch. Accepted: a push
still runs the repository's existing workflows on the pushed code, with
whatever secrets and token permissions those workflows give it, so deploy
credentials belong in protected environments. An administrator who grants the
App `workflows` themselves accepts that a sandbox can then run any workflow it
writes with the repository's secrets.

Accepted: reviewing a pull request is on the relay's allowlist, approving and
dismissing reviews included, so an agent can approve, or dismiss a review of,
any pull request in a repository of the conversation as its owner, another
person's included. Where the owner's approval counts toward required reviews,
an agent's approval satisfies them.

### Owner environment credentials

An owner may deliberately inject personal variables and Secrets through a
frozen environment binding. Accepted: repository code, dependencies and the
agent can read them, send them out, or write them into files or model context.
The platform encrypts stored values, keeps Secrets write-only, filters values
by phase (setup or runtime) and masks known values in durable output, but none
of this prevents deliberate exfiltration. Nothing on the platform scans a push;
GitHub's push protection and the repository's CI are the only checks.

A same-owner Fork inherits the binding; across owners, only a team environment
is shared. Reserved platform and host variable names, the network and the
member credential boundaries still apply. An owner's `OPENAI_*` or
`ANTHROPIC_*` variables never replace an agent CLI's own inference
credentials; a member-private `BASH_ENV` script gives them to the commands the
CLI runs
([operations](docs/developer/operations.md#reusable-cloud-environments)).

### Team environments

A team's owner and admins may save an environment that every active member
uses for their own tasks, in their own sandboxes. Members of a team are one
trust domain for its environments, as for a repository they can all push to:

- Its Secrets are readable by every member who runs it. The write-only editor
  hides them on screen, not between members, and the dialog says so.
- Its installation snapshots serve the whole team, and a member's task or test
  can queue a build from a commit that member checked out, so one member can
  shape what the others' sandboxes start from. Personal globals join only at
  run time, so the installation is the same for everyone.
- A binding records the member's access generation. Every read that hands its
  values to a container (each turn's claim, terminals, actions, Fork,
  preparation, tests) refuses once the member has left or the team is deleted,
  and so does an open terminal's input, resize, list and stream; only closing
  it is still allowed. A value already read cannot be taken back: rotate it.

### Owner SSH servers

An owner may register SSH servers and enable them per chat. The platform
generates one Ed25519 key per server, stores it encrypted, and writes it only
into the enabled member's private tmpfs, with the host key the owner confirmed
pinned. Accepted: the agent, repository code and anything they run can read,
use or exfiltrate the key, and run anything the server account may run. The
owner revokes it by deleting the server, which cuts live sessions and erases
the stored key, and by removing its line from `authorized_keys`.

A key reaches a member only from that member's own turn's claim, and an update
pushed mid-turn only takes access away, so the runner masks every key in a
sandbox in its durable output. The control plane dials a server only when its
owner runs a check, under the same public-address rules, an hourly per-owner
limit and a 64 KB cap on what it reads back
([operations](docs/developer/operations.md#ssh-servers)).

### Owner model connections

An owner may add an inference endpoint (a Base URL, an API key and up to
sixteen model ids) and run their own tasks on it, paying the provider. It is
private to them: never shared with a team or reachable through another owner's
Fork, and every claim, residency, follow-up, waiting message, goal round and
Fork re-reads it as theirs. Login and Agent admission stay with the account
system ([operations](docs/developer/operations.md#owner-model-connections)).

**The key** is encrypted in its own domain and write-only, and reaches a host
only in the claim and residency of its owner's turn on it. The member's CLI
holds it in its environment and activation tmpfs, never in argv, and the runner
masks it in durable output. Accepted: repository code, dependencies and the
agent can read it and send it out. Deleting the connection erases the stored
key, but does not revoke it at the provider.

**Verification.** Nothing is saved unverified, and nobody declares a
connection's APIs by hand. Creating a connection, or changing its key or Base
URL or adding models, verifies each model inside the save, on the owner's
explicit action, and writes nothing (not even a new key) unless every model has
an agent that can use it. Setting up the deployment's own model provider saves
the connection at its first usable model and adds each other one as it passes.
An edit commits only if the row is unchanged since
verification read it, so a late result never undoes a rotation, a disable or a
delete. Verification reserves the owner's hourly checks before any provider
call and has a 240-second deadline. It dials only public IPv4 HTTPS, under the
MCP connection policy and the sandbox's protected ranges, pinned, with no
redirects, and echoes no upstream body. Listing a provider's models to fill in
the form writes nothing and spends one hourly check; it uses the key just
entered, or a saved key only at the exact Base URL it was saved with. Saving
follows the same rule: an edit that changes the Base URL must bring the key
too, the saved one or another, and is refused before any check without it,
so a saved key is never sent to another endpoint.

**Runtimes.** A model without current facts runs on nothing. A runtime uses its
own API when that API is verified for the model (Chat Completions: OpenCode,
Kilo, pi; Responses: Codex; Anthropic Messages: Claude Code). Grok Build, Muse
Code and Antigravity run on no connection, only on their owner's own sign-in.
Codex and Claude Code may also use a model verified only for Chat Completions, through a
member-private translator: a loopback service forked as the same member UID,
bound to that one upstream, key and model, and dying with the CLI. It answers
only a platform-issued token scoped to the owner, member, connection revision,
client protocol and model; the runner masks the token like the key, and a
sibling's token is refused. The CLI never holds the key on this path, and the
service refuses, rather than drops, what Chat Completions cannot carry.
Nothing else is translated, nothing falls back to another connection, model or
API, and a claim and its residency must agree on both the credential revision
and the plan
([operations](docs/developer/operations.md#owner-model-connections)).

**Request meter.** A direct plan's CLI starts behind the same launcher, its
loopback service in passthrough: bound to the connection's one upstream origin,
it forwards the CLI's own requests and credentials unchanged, holds no key and
issues no token. It only adds two records per model request on the CLI's
stderr: the character counts of the system prompt and tool schemas, which the host
reports as a `request_prefix` event, and at its end its times, sizes, status, model
and the provider's ids, reported as a `model_request` event. Neither holds any text
of the request or the answer. The sandbox can forge both, so the platform never acts
on them. It is not a
network proxy: the member's egress and the network rules stay the same, and a
sibling that reaches its port can do nothing through it that the public egress
does not already allow. A CLI pointed at its vendor's own host (Claude Code on
`api.anthropic.com`) is not metered, and a meter that cannot start leaves its
CLI pointed at the provider directly
([operations](docs/developer/operations.md#the-request-meter)).

**The sign-in provider's secret.** A deployment may hold one secret that its
sign-in provider requires with a request (`model_sign_in.secret`), for models
the provider serves to this deployment only. While it is set, every owner
connection whose Base URL is on that provider's origin is *relayed*, however
it was made: the claim carries no key, the member's CLI holds its residency's
`amd.` placeholder, and the model relay forwards the request with the owner's
key and the secret. Neither enters the sandbox, and the control plane's own
calls to that origin carry the secret too, all but one listing of the read
below, and so do the requests about an owner's account there
(`model_sign_in.account_url`, which must be on that origin). It goes to that
origin and nowhere else. Such a turn needs a host with the model relay (`model-relay-v1`).
The relay records nothing for it and passes the provider's answer through.
Accepted: whatever runs in the sandbox during a running turn can reach the
provider through the relay, as with a provided model
([operations](docs/developer/operations.md#models-the-provider-keeps-for-this-deployment)).

**Kept models.** What the provider keeps for this deployment is what it lists
for a connection's saved key with the secret and not without it. While the
secret is set, an owner's Models page and composer read that for at most four
of the owner's live, enabled connections on that origin, and offer each model
none of the owner's connections lists. The read lists twice with the saved key,
at its exact saved Base URL, under the form listing's rules. It runs no model,
writes nothing and spends no hourly check: each connection's answer is kept in
the process for 15 minutes instead. An offer adds nothing. Adding one is the
owner's click, an edit that verifies that model like any other.

**Changes.** A verified new key or Base URL replaces every model's facts. That
change, disabling or deleting closes every process still running on the old
state. A running turn is stopped first, and its process closes when it has
ended, or after 30 seconds. A rename, removing models or enabling makes no
provider call and closes nothing.

### Provided models

An administrator may save a provider's Base URL and the deployment's own key.
The connection offers the models the provider lists for that key (up to
sixteen) to every admitted owner alike, with no setup on their part
([operations](docs/developer/operations.md#provided-models)).

- The key never leaves the control plane. It is encrypted under the settings
  root key in its own domain and write-only, and is in no claim, residency,
  host, sandbox, response, log or audit row. A turn's claim marks the
  connection *relayed* and carries no key. The member's CLI is launched at the
  connection's path on its host's model tunnel and holds its residency's
  `amd.` placeholder, which no provider accepts. The saved key goes only to
  the Base URL it was saved with: an edit that changes the Base URL must send
  the key again, and is refused before any provider call otherwise.
- Only the model relay accepts the placeholder, on a listener of its own that
  serves nothing else, and only while the residency is the chat's hot one,
  serving a running, leased, unstopped turn on an enrolled host, on that
  connection, at the revision its process started on. Stop, a superseded
  attempt, a rotated residency, a removed host, and a connection disabled,
  deleted or moved to another Base URL take effect on the next request, with
  nothing to revoke at the provider. A rotated key closes no process.
- The relay is not a proxy. It dials only the connection's Base URL, under the
  rules of a connection check (public IPv4 HTTPS, pinned, no redirect, no
  proxy). The one exception is a provider for which the operator's environment
  names an address inside the deployment's network
  (`AGENT_MODEL_RELAY_DIRECT_ROUTE`): requests to that provider's exact origin
  go there, pinned too, and no web session can set it. It forwards only the inference and model-listing paths an agent CLI
  calls, matched whole, with only the query parameters those CLIs send. A
  request whose body names a model, a token count included, goes on only for
  a model the connection lists and an agent can use there, and names no
  other, in a tool or plugin either. A body goes on only as JSON,
  typed `application/json` whatever the CLI said; one sent as another type is refused, so no gateway reads it as a
  form naming another model. The relay refuses any credential but its own placeholder, so no
  sandbox presents a provider key here, and sends the key the way the
  connection's check sent it for that API (`x-api-key` to Anthropic Messages, a
  bearer token otherwise), however the CLI carried its placeholder; on the one
  listing path both APIs share (a Base URL ending `/v1`), the way the CLI
  carried it. Of the provider's answer only the headers the CLIs read go back:
  its type, request ids, retry and rate-limit headers, never a cookie or the
  key's organization or project. A provider's `401` marks the key refused only
  when the provider also refuses it on its model listing, which nothing from
  the sandbox is part of and which one key's `401`s ask at most once a minute.
  Nothing falls back between a provided connection and an owner's own.
  The one owner connection it serves is a relayed one, with that owner's own
  key ([Owner model connections](#owner-model-connections)).
- Nothing is limited per owner: the provider's own budget and limits on that
  key bound what the deployment spends. What a sandbox can make the relay hold
  at once is bounded instead: a request's turn is checked before any of its
  body is read, and requests in flight, per residency and in all, the body
  bytes held and the time a body takes to arrive are capped, answered 429 with
  `Retry-After` (408 for a late body). A large body is decoded in a process of
  its own, so none pauses the relay's other answers.
- Accepted: an owner can relay their own running turn's requests to something
  outside the sandbox, under their own name and up to the key's own limits;
  one owner's heavy use spends the key's budget for every owner; a sibling can
  cause a member's placeholder to be used, as with the other residency
  credentials; and provided-model requests and answers pass through the
  control plane, which stores and logs none of their content.
- Saving, editing and reading the listing again verify the models like an
  owner's connection, on the administrator's explicit action, and write nothing
  unless at least one model has an agent that can use it. Every change is in
  the admin audit trail, without the key.

### Bring your own subscription

An administrator may let owners run an agent on their own vendor subscription
(Claude Code on a Claude plan, Codex on a ChatGPT plan, Grok Build on a Grok
plan, Muse Code on a Meta account, Antigravity on a Google account) instead
of a model connection. Each agent is off by default, and the vendor's terms
decide whether a deployment may turn it on
([operations](docs/developer/operations.md#bring-your-own-subscription)).

- The owner signs in with the agent's own, unmodified CLI and its own login
  command, run as the chat's member in a terminal the platform only relays.
  Unless it keeps an agent's sign-ins (below), Cloud Agent never reads,
  stores, copies or forwards the login. It never takes a token pasted into a
  form, and never calls a vendor with it. A subscription
  turn starts the CLI with no key, Base URL, relay, meter or translator, and
  without any variable that would outrank the login.
- The login is kept on the member's own tmpfs, never on the sandbox's disk, so
  no checkpoint, archive, deletion backup or Fork copy carries it out of the
  sandbox. Claude Code is pointed there with `CLAUDE_SECURESTORAGE_CONFIG_DIR`;
  Codex's `auth.json` is a link there, which holds only because Codex writes
  that file in place; Grok Build is given its file there with `GROK_AUTH_PATH`;
  Muse Code is pointed there with `XDG_CONFIG_HOME`, and Antigravity with
  both `--gemini-dir` and `XDG_CONFIG_HOME`.
  A pinned CLI that moves its login, or renames a new file over the link,
  breaks this boundary: check both on every upgrade.
- Before the CLI starts, the host runs the CLI's own status command as the
  member and reads only its exit status. Grok Build, Muse Code and
  Antigravity have none: each one's session refuses to open without a login. For
  Grok Build the host also checks first that its login file is there and not
  empty, never what it holds.
- No setting lists a subscription's models: each owner is offered what their
  signed-in CLI listed when it last started, kept per owner and agent, else
  the vendor's defaults (`cloud_agent_shared.subscription_models`).
- Grok Build runs on nothing else, from a release the image pins by the SHA-256
  of each architecture's binary, with `GROK_DISABLE_API_KEY_AUTH=1` so it
  refuses any key. It never trusts the workspace folder, so a repository's own
  Grok settings cannot redirect its requests or its login. Its protocol (ACP)
  has no fork: its chats offer none, and the control plane refuses one.
- The deployment never pays for subscription use and never shares one owner's
  login with another; a slot keeps only its current chat's login.
- Kept sign-ins
  ([design](docs/agents/specs/2026-12-09-kept-subscription-sign-in.md)): for
  Codex, Grok Build and Muse Code, Cloud Agent keeps each owner's sign-in
  across their chats wherever an administrator offers that agent on owners'
  subscriptions. Keeping has no switch of its own, so offering the agent
  accepts it. Never for Claude Code or Antigravity, whose vendors forbid a
  platform storing or using their sign-ins. Only the one login file travels,
  encrypted under `AGENT_SOURCE_CONTROL_ENCRYPTION_KEY` in its own domain, one
  row per owner and agent.
  - Once a login in the chat's Terminal succeeds, or else at the end of the
    chat's next turn under that turn's lease, the host reads that file as the
    member and gives it to the control plane, which keeps it by
    compare-and-swap.
  - Before a later chat's CLI starts, the claim carries it back and the host
    writes it into that chat's tmpfs.
  - A marker beside the login says where the login comes from. Only a sign-in
    made in a Terminal while the agent's sign-ins were kept, or a refresh of a
    kept one, is ever given. A login with no marker is the chat's own: it was
    signed in under "this service never receives it", and it never is.
  - Forget (Settings → Models) deletes the copy and leaves a tombstone. Pausing
    the agent's subscription deletes nothing, but no copy is handed out while
    it is paused. Either way, a chat holding the copy drops it at its CLI's
    next start.
- Accepted: anything that runs as the member during a turn can read the
  owner's login and send it out, as with an owner's own key. Where the
  sign-in is kept, it can also change the login that the owner's other chats start with. A
  login that is not kept is lost when the sandbox stops, and the owner signs
  in again.

### Memory imported from the sandbox

- On for each repository and each named project until its owner turns it off
  (`native_import`, under **Settings > Memory**). At the end of each settled
  turn of a Claude Code chat with such a repository or project, the host reads
  Claude Code's own notes (its auto memory) as the member, never following a
  link, and the control plane imports them into that repository's or project's
  memory alone: never the owner's user memory, never from a chat with neither
  ([design](docs/agents/specs/2026-12-12-sandbox-memory-import.md)). Each
  imported memory waits, `pending`, until the owner approves it: no task
  receives it before then. The claim tells the host whether to read the
  notes, and the import checks the switch again. The notes are the whole sandbox group's: a note holding a secret
  given to any live member of the group is not sent, and text with a
  credential pattern, a credential this deployment mints or a value assigned
  to a `*TOKEN`, `*KEY`, `*SECRET` or `*PASSWORD` name is not imported.
- Accepted unless the owner turns it off: anything that runs as the member can
  write a note, and it is offered to the owner as a pending memory. Only once
  the owner approves it do the owner's later tasks in that repository or project
  receive it, as data without system authority. The owner sees each imported memory,
  marked as imported, and can discard or later remove it.

### VS Code extensions

Owners have the VS Code extensions an administrator lists, from Open VSX, which
run in the owner's browser. A few are listed by default, and one of those needs no
install ([operations](docs/developer/operations.md#extensions)).

- An extension runs in a frame with an opaque origin (`extensionHostPolicy`), so
  it never holds the owner's session or reads the page. VS Code's own modules
  fetch addresses for an extension, so they are built with `editorNetwork.ts` in
  place of the browser's `fetch`. An upgrade of VS Code must keep both.
- Accepted: an installed extension can read and change the open chat's workspace
  and open its terminals, as repository code can.

### Archive storage

No host holds an S3 credential, and the access key an administrator saves never
leaves the control plane: no heartbeat, sandbox marker or container carries it.
The control plane signs each archive request a host makes, for one exact
operation on one object and for at most 5 minutes
([operations](docs/developer/operations.md#archive-requests)), and only for
what the host is entitled to now:

- checkpoints: written for groups it holds, and read only to restore the group
  assigned to it, from that exact object and version, under the attempt's live
  lease;
- environment snapshots: written by the build it runs, under the build's live
  lease, read by a live attempt whose job may start from one, and deleted under
  its deletion lease;
- for hosts of earlier releases, lifecycle archives of sandboxes they hold, at the
  generation they hold them. No host of this release takes them. The namespace in
  their keys is a digest of the host's Compose project name, which is not secret, so
  it is the sandbox check that keeps hosts apart.

It refuses and logs (`archive_request_refused`) everything else, and a removed
or revoked host's `aht.` credential signs nothing. Within that, a host can still
write any number of checkpoints for a sandbox it holds, complete a multipart
upload larger than its metadata declares (up to about 51 GiB), replace a
sandbox's old final lifecycle archive (versioning keeps the older versions), have
writes signed for up to a minute after bucket versioning is suspended (the
control plane reuses an `Enabled` answer for 60 seconds), and use the URLs it
was given for up to 5 minutes after it is removed or revoked. The
Sandbox Manager, which does the archive I/O and holds no control-plane
credential, asks for signatures only through its host's archive relay, which
carries batches of archive operations and nothing else and holds no Docker
socket. In the host stack, only the runner and the relay mount the host's
credential, the relay read-only; the deployment tests pin both.

### Isolation and the Docker socket

- Public multi-tenant use requires Kata isolation, non-root, dropped
  capabilities, seccomp and resource limits. Plain Docker containers are for
  trusted internal repositories only.
- The Sandbox Manager is one process for every group on a host. What it
  reads back from a sandbox is held to a byte bound: a bounded exec
  (`exec_capture`) keeps at most 1 MiB of each stream, unless its caller names
  the larger bound its honest reply needs, and stops a command that writes
  past it. All that the host keeps in memory of a live CLI's output, from
  answer text and questions to the ids of its calls, is capped too
  (`HeldOutput`, 32 MiB for each accumulator), and so are the questions a turn
  leaves unanswered (32); passing a cap fails the session. A script that walks
  a tree the sandbox controls names only that tree when it fails, never what
  it met there.
- The Docker socket is the host's authority. Only the runner and the Sandbox
  Manager mount it, and `:ro` on that mount does not narrow the Docker API:
  either can start a privileged container, so a flaw in either is a host
  compromise. No other service may mount it; the deployment tests and CI's
  Compose check pin the holders.

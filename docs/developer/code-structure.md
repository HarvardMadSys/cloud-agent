# Code structure

Where behavior belongs, and how to follow it through the repository. The
[developer guide](development.md) covers setup, checks and the import rules;
[AGENTS.md](../../AGENTS.md) covers the service and security boundaries.

## Start with the deployment boundary

```text
apps/
  backend/
    cloud_agent/          Control plane and its HTTP APIs
    cloud_agent_host/     Host execution and retained sandbox management
    cloud_agent_shared/   Contracts and algorithms shipped in both images
    migrations/           Agent-owned database schema, managed by Alembic
    openapi.json          The committed snapshot of this service's OpenAPI
  frontend/              Next.js browser UI and backend-for-frontend routes
deploy/                  Image builds and deployment entry points
scripts/                 Development, qualification, and release tooling
tests/                   Backend behavior, integration, and boundary checks
docs/                    Maintained guides and design records
```

The control plane and the host are deployed separately and never import each
other. Shared code holds the facts and contracts they agree on, and imports
neither.

## Vocabulary

The code and the wire use the names in the second column; documentation and new
code use the terms in the first. A job is one turn of a conversation, not the
user's whole task.

| Term | In code and on the wire | Meaning |
|---|---|---|
| Conversation | thread, `thread_id` | One user session, made of turns; a chat or task in the UI |
| Turn | job, `job_id`, `turn_no` | One user message and the agent's work on it; every turn after the first names its `parent_job_id` |
| Attempt | `attempt_id`, `attempt_no`, `lease_generation` | One execution of a turn on one host; it carries the lease fence |
| Sandbox group | `agent_sandboxes`, `sandbox_id`, `sandbox_generation` | One retained container and its workspace |
| Member | membership, member | One conversation in a group, with its own native session and CLI process |
| Activation, residency, process | `activation_generation`, `residency_generation`, `process_generation` | A member's three layers: its activation in the container, the residency that lets one live CLI process serve later turns, and that process. A stale generation is refused at its layer |
| Placeholder credential | `amr.` (MCP), `agh.` (GitHub), `amd.` (Model relay) | A bearer that names one residency. Only its relay accepts it, and the relay resolves the fence again on every request |

Never name a new field a bare `generation`: say what it counts, as in
`sandbox_generation` or `residency_generation`.

## The layers

A module imports only from its own layer and the layers below it, and the
packages of one layer do not import each other in a circle, nor do the packages
and modules directly in `application/`. Imports inside functions and for types
count too.
[`apps/backend/architecture.toml`](../../apps/backend/architecture.toml) names
the layers. No import breaks these rules, and `tests/unit/test_layers.py`
refuses one that does. After a change to a layer, run
`uv run python scripts/render_layers.py`, which writes this picture and table.
In the picture, `container` stands for the modules of `container/` that no other
layer names.

Only `outbound/` builds an HTTP client or opens a connection to an outside
address. The same file lists the modules that still open their own, and
`tests/unit/test_outbound_connections.py` refuses a new one.

<!-- layers:begin: generated, edit apps/backend/architecture.toml instead -->

```text
CONTROL PLANE  cloud_agent/
  programs      app  bootstrap
  routes        api  metrics  relays  workers
  application   application  deployment
  adapters      providers  sandbox_manager  storage
  capabilities  accounts  attachments  context  environments  file_activity  insights  mcp
                measurement  memory  profile  profiling  sandbox_archive  skills
                source_control  usage
  ports         ports
  schemas       schemas
  settings      settings  settings_pages  tokens
  domain        domain  task_titles
  foundation    crypto  logging_utils  outbound  processes  setting_definition

HOST  cloud_agent_host/
  programs      archive_relay  candidate_check  claimed_job  cli_versions
                control_plane_answers  control_plane_client  ephemeral_sign_in  event_sender
                manager_api  question_change_signals  runner  sandbox_manager
                sandbox_manager_client  service  source_prefetch  source_preparation
                terminal_session  turn  turn_log
  supervisor    archive  member_manifest  supervisor
  sessions      cli_connection  drivers  environment  kept_logins  launch  launch_record
                loopback  member_setup  native_memories  native_process_input
                platform_instructions  resident  runtimes  sandbox_browser  sandbox_incidents
                sandbox_mcp  ssh_access  subscription_sign_in  workspace  workspace_history
  sandbox       container.chat_sandbox  container.chat_sandbox_create
                container.chat_sandbox_exec  container.chat_sandbox_listing
                container.chat_sandbox_members  container.chat_sandbox_observation
                container.chat_sandbox_writers  container.environment_process
                container.github_relay_trust  container.guest_observer_warmup
                container.install_locks  container.member_preparation
                container.retained_backend  container.sandbox_commands
                container.sandbox_files  container.sandbox_markers
                container.sandbox_preflight  container.sandbox_terminals
  network       network  observe
  engine        action_receipts  container  host_capacity  local_settings  memory_room
                network.network_guard  network.network_guard_helper  storage_admission
                storage_attestation
  foundation    atomic_file  bounded_output  driver_errors  error_pages  github_relay_env
                guest_json  harness_event  host_credential  line_guard  logging_utils  loops
                normalized_event  refused_call  reply_preview  request_meter
                session_lifecycle  shared_client  shortened_record  stream_deltas
                stream_redaction  unreadable_fields  upload_receipts
```

| Program | Layer | What it holds |
|---|---|---|
| Control plane | `programs` | The listeners, and what starts and stops with a process |
| Control plane | `routes` | HTTP routes, background loops and the metrics listener |
| Control plane | `application` | Flows: use cases that need several of the layers below |
| Control plane | `adapters` | Access to PostgreSQL, to hosts and to outside providers |
| Control plane | `capabilities` | The rules and services of one feature each |
| Control plane | `ports` | Interfaces that a layer above implements |
| Control plane | `schemas` | The wire models of the API, the hosts and the workers |
| Control plane | `settings` | The administrator's settings: declared by page, saved, checked and read, and the tokens signed with one of them |
| Control plane | `domain` | Rules and vocabulary, without I/O |
| Control plane | `foundation` | Requests to outside addresses, encryption, logging, what declares a setting, and work in a process of its own |
| Host | `programs` | The runner and the Sandbox Manager: their commands, routes, claims and turns |
| Host | `supervisor` | The life of a sandbox group, with its archives and checkpoints |
| Host | `sessions` | Live CLI sessions, the adapter of each CLI, and what a member gets before and beside its CLI |
| Host | `sandbox` | The container of one group: its members, files, terminals and markers |
| Host | `network` | The network of a group, and the observers of a sandbox |
| Host | `engine` | Docker and Kata, the host's network rules, and facts about the host |
| Host | `foundation` | Helpers that need nothing else of the host |

<!-- layers:end -->

## Follow a control-plane request

```mermaid
flowchart TD
    App[app.py: listener and route assembly] --> API[api/: HTTP adapters]
    API --> Flows[application/ and services: orchestration]
    API --> Assembly[storage/assembly.py: every stored capability]
    Flows --> Assembly
    Flows --> Domain[domain/: rules and vocabulary]
    Bootstrap[bootstrap/: resource and lifecycle assembly] --> Workers[workers/: background loops]
    Workers --> Flows
    Workers --> Assembly
    Bootstrap --> Assembly
    Assembly --> Storage[storage/repositories/: SQL and transactions]
    Storage --> Domain
```

`app.py` mounts the four listeners (the owner and admin API, the MCP-only
listener, the GitHub relay and the model relay) and installs the shared
response and exception policies. On the API and MCP listeners,
`api/_parameters.py` refuses with a 422, before any route runs, what Postgres
cannot store: NUL or an integer beyond `bigint` in a path or query parameter,
and NUL, a lone surrogate or a number that is not finite (`NaN`, or `1e999`,
which reads as infinity) in a JSON body a person sends: an owner, an
administrator, or anyone on an account route such as sign-up or sign-in.
Host and sandbox reports have NUL and surrogates replaced instead. The same
check also refuses a person's JSON body holding more than 10,000 keys and list
items in all, before FastAPI validates it. `bootstrap/lifespan.py` builds the
resources, and starts and stops the background loops that `bootstrap/loops.py`
lists; route modules own no startup or shutdown. What routes share in memory is
a field of their listener's class in `workers/process_services.py`,
`api/services.py` or `relays/model/services.py`, and a route reads it with
`services_of`. A field that nobody fills stops the listener from starting.

| Directory or module | Owns | Put a change here when |
|---|---|---|
| `api/` | HTTP parsing, dependencies, authorization entry points, response mapping | The request or response behavior changes |
| `relays/` | The three relays that a sandbox reaches, one package each, and the parts they share | What a sandbox may reach, or how, changes |
| `schemas/` | Pydantic request, response, and host/worker wire models | A transport field or validation rule changes |
| `application/` | Admission, follow-ups, Fork, delivery, reconciliation, and other flows | A use case coordinates several capabilities |
| `domain/` | Execution state, request identity, and business vocabulary | A rule is independent of persistence and HTTP |
| `ports/` | Contracts with several implementations, and the storage port still to be removed | Such a contract changes |
| `storage/assembly.py` | Construction of Postgres repository capabilities | A storage capability is wired into the service |
| `storage/repositories/` | SQL, transactions and fencing, and the contract of each method in its docstring | A caller needs a new query or mutation, or one changes |
| `workers/` | Scheduled work and recovery loops | Work continues independently of a request; queue and goal recovery cannot hold up attempt lease recovery |
| `bootstrap/` | Resources and lifecycle | A component must be constructed, started, or closed |
| `metrics/` | The private Prometheus listener and what it measures | An operator needs another metric |
| `mcp/` | MCP hosting, transport, policy, and process-local runtime | Protocol or upstream session behavior changes |
| `application/compute/` | A server's setup, lease, move and release, the pool's scaling, and the administrators' commands over hosts | A step in a server's life changes |
| `application/goals/` | Goal orchestration and retry policy | Goal scheduling or progress policy changes |
| `application/models/` | Connecting models: checking, saving and ending a connection, signing in at a provider, and kept vendor sign-ins | What a model connection or a sign-in for models does changes |
| `application/integrations/` | Connecting MCP servers and SSH servers, and creating the deployment's GitHub App | What may be connected, or how a connection is checked, changes |
| `application/workspace/` | Opening a chat's files and terminals for one request of its owner, which repositories the owner may still see, and the incidents of a chat's sandbox | Who may open a workspace or a terminal, or what a chat is told about its sandbox, changes |
| `application/messages/` | Rewriting a draft, admitting a new task or message, sending waiting messages in order, and delivering one into a running turn | What a sent message must pass, or when it is delivered, changes |
| `application/turns/` | Starting a chat's next turn, handing a claimed one to its host, stopping it, and native Forks | What starts, or what a turn is given at its claim, changes |
| `application/accounts/` | Accounts and teams: sign-in, mail to owners, termination and erasure | What an account or a team may do, or what ends with it, changes |
| `providers/` | External provider implementations, compute adapters in `compute/` | A provider's integration behavior changes |

The other packages each own one feature or concern, which the flows and routes
call:

| Package | Owns |
|---|---|
| `accounts/` | Sign-up, sign-in, sessions, the waiting list, admission and account mail |
| `attachments/` | Which uploaded files a turn takes, and how its prompt names them |
| `context/` | A conversation's context: its requests, timing, events, insights and views |
| `crypto/` | Domain-separated encryption for stored credentials |
| `deployment/` | Deployment commands and setup: keys, readiness, the first administrator, imported accounts, the host drain fence, pgAdmin, alerts and site content |
| `environments/` | Owner environments: their domain failures and repository facts |
| `file_activity/` | A conversation's recorded file operations, grouped per file |
| `insights/` | Work insights for the home page, from the owner's own requests |
| `measurement/` | The operation measurements: taking in hosts' reports, finding each one's root operation, and storing them with the control plane's own |
| `memory/` | Durable memories, the memory tools, and memories made from an agent's own notes |
| `outbound/` | The HTTP clients for addresses outside the deployment, and the check and the pinned dial of an address that a person names |
| `processes/` | A process that does one piece of work on untrusted bytes at a time, apart from the event loop |
| `profile/` | An owner's display name, picture, avatar and model preference |
| `profiling/` | Which deployment's operation-profiling settings this process controls |
| `sandbox_archive/` | Sandbox deletion archives in S3, the encrypted access key, and signing hosts' archive requests |
| `sandbox_manager/` | The client for hosts' Sandbox Managers, its routing and its pools |
| `settings_pages/` | Every administrator setting, declared on the Settings page that shows it, one module for each page |
| `skills/` | User-owned, versioned instructions for conversations |
| `source_control/` | GitHub App and user credentials, repository access, and the GitHub relay's policy |
| `usage/` | What agents reported about their model calls, and its sums |

The modules at the top level are `app.py`, `settings.py` (the saved values of
the administrator settings), `setting_definition.py` (what declares one),
`tokens.py` (the capability tokens this control plane signs), `task_titles.py`
and `logging_utils.py`.

Storage and errors follow four rules:

- Routes, application flows and workers take `Storage` from
  `cloud_agent.storage.assembly` and call `store.<capability>.<method>`, as
  `api/teams.py` does. The repository's method and its docstring are the
  contract. Nothing outside `storage/` imports a repository module, names a
  repository's `Postgres` class or reaches through the assembly to its pool.
- A package below storage, such as `skills/` or `sandbox_archive/`, never
  imports `Storage`, because storage imports it. When it needs a few stored
  operations, it declares a small Protocol of its own and its caller passes the
  capability, as with `_ArchivePolicySource` in
  `sandbox_archive/sandbox_archive.py`. `insights/`, `mcp/`, `measurement/`,
  `providers/` and `sandbox_manager/` follow the same rule, although storage
  does not import them all.
- A port stays in `ports/` only if it has several implementations, as
  `ChangeWakes` and the adapters in `ports/external/` do. The storage port in
  the table below repeats one repository and is to be removed. A port
  imports only `domain/`, `schemas/`, `cloud_agent_shared`, other ports and
  libraries, because its callers and its implementations depend on what it
  names.
- Application flows raise the domain errors `Refused` and `Unavailable`
  (`domain/errors.py`), never HTTP errors; `api/errors.py` maps them to a
  status, headers and body. A test refuses FastAPI and Starlette imports in
  `application/` and `domain/`.

This storage port is left only because other work is changing it.
`tests/unit/test_storage_ports.py` lists it as well and refuses a new one.

| Port of | The work that changes it | It can be removed when |
|---|---|---|
| `subscription_logins` | The remaining quota of a person's subscription is shown | The quota is shown |

A test gives a route or a flow `partial_storage(teams=...)` from
`tests/support/storage.py`, a `Storage` with only the capabilities it names.
`capability_mock("teams")` is a mock of one capability that refuses a call the
repository's method would not take.

`mcp/runtime.py` owns MCP sessions: lazy host construction, fenced reaping,
maintenance and closing. The relay's handlers and bootstrap both call it
directly. `application/messages/send_now.py` owns the eager send-now handoff tasks;
crash recovery stays with the durable delivery rows and their recovery worker.

`application/workspace/chat_workspace.py` opens a chat's workspace for one request of its
owner. `ChatWorkspace.open` checks the owner's access to the repositories, finds
the host, registers the chat's group there and hands out a client that takes the
start fence as it sends the first request that may start the container. The
routes for files, Git, downloads and restores use it;
`application/workspace/chat_terminals.py` adds what a terminal needs. A new route about a
chat's workspace starts from one of the two.

`application/conversation_access.py` answers whether a chat may go on for its
owner: `Allowed`, `Denied` with a reason, or `Unknown` when GitHub or the
database did not say. It is asked for the account, the repositories and the
environment's team. The claim, a goal's round, a waiting message, a new
message and an open terminal each act on the answer in their own way. New code
that goes on with a chat asks there, handles `Unknown` apart from `Denied`, and
holds no transaction while it asks. What reads an environment's values has the
team checked in the same transaction instead.

## API schemas are organized by domain

Import each model from the module that owns it, such as
`cloud_agent.schemas.jobs`. The package itself exports nothing.

| Modules | Models for |
|---|---|
| `jobs`, `conversations`, `messages`, `goals` | Tasks, sessions, queues, questions, and goals |
| `events`, `resources`, `workspace` | Event streams, measurements, files, terminals, and Git views |
| `workers`, `hosts`, `admin_hosts`, `capacity_protocol` | Worker requests, enrollment, heartbeats, admin host controls, and the capacity a host reports |
| `accounts`, `user_profile`, `model_preferences`, `notification_state` | Accounts, the waiting list and their administration; an owner's display profile, last-used model, and notification cursors |
| `admin_overview`, `admin_security_checks`, `admin_observability`, `admin_conversations`, `admin_database`, `admin_tokens` | The admin Overview, the security checks, stored observations, conversation metadata, the database browser, and named admin tokens |
| `admin_sandboxes`, `admin_sandbox_inventory` | Admin sandbox inventory and controls, and the inventory's synchronization |
| `compute`, `operator_models`, `model_connections` | Servers and provider accounts, the models a deployment provides, and what a check found of a connection's model |
| `prompt_rewrite` | Draft rewriting |
| `weather` | The weather the mascot shows |
| `configuration` | The admin Settings pages: every setting's place, rules and words |
| `archive_settings`, `archive_requests`, `audit`, `config` | Archive settings, the archive requests the control plane signs for hosts, admin audit, and advertised configuration |
| `runtime_upgrades` | Agent CLI updates started from Admin → Agents |
| `integrations`, `mcp`, `session` | Source control, MCP selection, identity, and user preferences |
| `teams` | Teams, members, invitations, and join requests |
| `_host_reports`, `_prompts`, `_datetimes` | Private helpers: bounds for host and worker reports, the prompt text rule, and `UtcDatetime`, the type for a time in a request body |

Keep model names and serialized behavior stable in a structural refactor, and
make cross-domain annotations resolve right after import. An intentional wire
change needs [a contract update](development.md#changing-an-api).

## Follow a host execution

The host package groups its modules by concern. Paths below are relative to
`cloud_agent_host/`.

| Package | Owns |
|---|---|
| `service/` | The long-lived host service: enrollment, heartbeats, the claim loop, draining, what the host advertises, the proof of its Kata runtime, environment tests and prebuilds, and starting each turn's child |
| `turn/` | One claimed turn in its child process: reservation, the import of attachments and of a CLI's notes, the attempt's stages, and the stream it relays |
| `container/` | The Docker/Kata boundary: retained chat containers, their models and markers, the commands and scripts run in them, the images of downloaded CLI versions, and the exact-container identity gate |
| `network/` | The sandbox network: this deployment's host rules, and per-group bridges |
| `supervisor/` | The shared-session supervisor: one group's lifecycle, registration and reconciliation, its members and their native sessions, the check of every container behind the host rules, and the verified deletion of a stopped sandbox |
| `archive/` | Sandbox archives, restorable checkpoints, the upload a deletion makes, and the S3 client whose requests the control plane signs |
| `observe/` | The guest observer, member execution windows, tool windows, and Docker resource samples |
| `member_setup/` | What the trusted host installs into a member before its CLI starts: plugins, MCP helpers, runtimes, trusted files |
| `loopback/` | The service beside a member's CLI, which meters the CLI's requests and translates their protocol |
| `workspace/` | Workspace files, Git views, downloads, and the commands behind them |
| `resident/` | Live CLI processes in retained containers, and how each is launched and reused |
| `environment/` | Repository environments: preparation, the group of a test or prebuild, and the setup script |
| `cli_versions/` | Agent CLI versions downloaded on demand and their checks |
| `launch/`, `runtimes/`, `manager_api/` | Launch facets, the Agent CLI adapters, and the Sandbox Manager's HTTP layer, with its copy of the profiling policy and what it measures of a call |

The top level keeps the process entry points (`runner.py`,
`sandbox_manager.py`, `archive_relay.py`, `candidate_check.py`, and the
`host_capacity` and `storage_attestation` commands that deployment runs inside
a runner) and the modules several packages share, such as `claimed_job.py`,
`control_plane_client.py`, `drivers.py` and `session_lifecycle.py`:

| Top-level modules | Own |
|---|---|
| `drivers`, `driver_errors`, `harness_event`, `normalized_event`, `reply_preview`, `unreadable_fields`, `line_guard`, `cli_connection`, `native_process_input` | The Driver, Session and Turn contract, its errors and stream items, the events they become, what a CLI is connected to, and its stdin |
| `launch_record`, `session_lifecycle` | What each launch of a CLI records, and the calls about a group that the runner and the Sandbox Manager share |
| `member_manifest` | What the supervisor and the archives keep of one member |
| `claimed_job`, `control_plane_client`, `event_sender`, `question_change_signals`, `turn_log` | A turn's claim, its worker HTTP calls and its event uploads |
| `sandbox_manager_client`, `refused_call` | The runner's client for the Sandbox Manager, and the manager's answer when it declines a call |
| `request_meter` | A member's model requests, as its loopback service reports them |
| `subscription_sign_in`, `kept_logins`, `github_relay_env`, `ssh_access` | A member's vendor sign-in, its way to the GitHub relay, and its SSH servers |
| `source_preparation`, `source_prefetch` | The trusted Git work that prepares the source of a chat or of an environment's test |
| `action_receipts` | What became of each manual command of an environment |
| `upload_receipts`, `terminal_session` | Which attachments a container has, and terminals |
| `sandbox_browser`, `sandbox_mcp`, `native_memories`, `platform_instructions` | The sandbox's browser and MCP servers, the notes a CLI keeps, and what the platform tells an agent |
| `sandbox_incidents`, `storage_admission` | Sandbox incidents, and refusing new sandboxes when storage is short |
| `host_credential`, `local_settings` | Where a host keeps the credential it enrolled with, and its own values for the settings |
| `loops` | When each background loop of the Sandbox Manager last succeeded, and what is logged while one fails |
| `stream_deltas`, `stream_redaction`, `bounded_output`, `shortened_record`, `error_pages`, `guest_json`, `atomic_file`, `logging_utils` | Merging and masking streamed text, bounded reads of what a sandbox writes, durable files and logging |

`sandbox_manager.py` builds the Sandbox Manager's app: it starts and stops the
app's dependencies in order, and binds the route classes in `manager_api/` to
one shared `ManagerContext`. The app checks the host's token before any route's
own dependencies, so a route added later is refused without it. Routes run
blocking work through `ManagerContext.endpoint_calls`, which shutdown seals and
drains before it stops anything else. A call to the shared supervisor goes
through `ManagerContext.supervisor_call`, which answers 503 until the archive
policy arrives and turns the failures its route names into HTTP answers.

A route of the Sandbox Manager is declared once, as a `Call` in
`cloud_agent_shared/contract/`: its method and path, its request and answer
types, its refusals and what each tells the caller, how long the caller waits,
whether the request may be sent again, whether it may start the container of the
chat's sandbox, and which places it waits for. The route's handler names that
`Call` with `serves`, and the client of the runner or of the control plane sends
it, so the two sides cannot differ in any of them. A turn is answered with a
stream: its `Call` answers with `Lines`, and its handler names it with
`streams`. So do the download of a workspace and a terminal's output, with
`Bytes`. Three routes still name their path on each side, with `route`: the
initial archive, its status, and the health check. The control plane asks an
error which refusal it is with `refused_with`, which also knows what a host says
that is not updated yet. It sends a chat's requests about files and Git through
`ChatWorkspace.ask`. What takes more than one request, such as the start of a
terminal whose environment is prepared first, is in
`sandbox_manager/sandbox_commands.py`. The client counts a start of the
container for exactly the calls that may start it.

The programs in a sandbox decide how long a call into it takes. An owner's file
and terminal requests therefore go through `ManagerContext.owner_request`: they
run on a pool of their own, at most eight of one chat at a time, and the others
wait without a thread. Docker can also take half a minute to give up on one
container. So a turn's own steps and the reads of containers run on
`ManagerContext.container_pool`, and a read that a page repeats goes through
`ManagerContext.joined_reads`: while one waits, the next takes its answer. Only
what never waits for a container uses the event loop's default executor, such as
Stop and the health check. The control plane takes a place of the same kind
before it takes a connection (`SandboxManagerPoolLease.borrow`). Before such a
request it registers the chat's group with the server, and these registrations
have places of their own (`registered_host`), a few for each chat
and for each server. So neither ever holds all of its connections to a server.

`runner.py` is the command line. The host service (`service/host_service.py`)
enrolls the host, heartbeats, claims turns up to its limit and drains on
SIGTERM; `service/host_capabilities.py` holds what it advertises and the proof
each claim carries. Each claimed turn runs in a child process,
`turn/turn_child.py`, under the lease that `service/attempt_lease.py` renews:

- `turn/group_reservation.py` checks and reserves the turn's sandbox group;
- `turn/shared_live_attempt.py` runs the attempt as a sequence of stages;
- `turn/startup_stages.py` tells of the stages of its startup, in every turn;
- `turn/startup_requests.py` repeats the requests made before the prompt, and
  asks the control plane whether a turn that could not start is tried again;
- `turn/turn_stream.py` relays the admitted turn;
- `source_preparation.py` does the trusted Git work on the chat's source,
  outside the sandbox.

`claimed_job.py` defines claim payloads and lease errors.
`control_plane_client.py` owns attempt-scoped worker HTTP calls, deadlines and
event replay; it queues a turn's events on the ordered sender in
`event_sender.py`, which uploads them in batches. `stream_redaction.py` masks
the pieces of a streamed text together, so a secret split across two rows is
stored in neither. `turn_log.py` reads what is told of a turn as the records of its log,
by the rules in `cloud_agent_shared/trajectory/events/`; no host uploads them yet.

### Containers and the group lifecycle

- `container/chat_sandbox_models.py` holds retained-container specs,
  inspection and status values, ownership labels and identity bounds.
- `container/sandbox_commands.py` composes the `docker exec` commands of a
  sandbox and runs the ones that end by themselves. Its `SandboxCommands` is what an
  installer or a launch step takes, as the manager's `commands`, and it shares
  the manager's one `ExactContainer`.
- `container/sandbox_files.py` keeps the shared workspace and the members' home
  folders, and copies trees in and out. `container/sandbox_markers.py` reads
  and writes the manager's private markers in a container's layer.
  `container/sandbox_terminals.py` opens and ends terminals. All three run
  their commands through `SandboxCommands`.
- `container/chat_sandbox.py` manages retained groups and their members. Its
  `ChatSandboxManager` holds these four parts, as `commands`, `files`,
  `markers` and `terminals`, and is otherwise assembled from one mixin per
  concern: container creation (`chat_sandbox_create.py`), member processes
  (`chat_sandbox_members.py`) and the guest observer
  (`chat_sandbox_observation.py`). `chat_sandbox_listing.py` lists the host's
  containers, and names the ones Docker cannot read instead of leaving them
  out or failing. The retained backend, in `retained_backend.py`, runs one
  chat's commands and terminals through the manager.
- `network/chat_sandbox_network.py` owns group bridges, relay membership, Kata
  guest routes, and network proof and release, through a narrow container
  protocol. Exact container identity, bounded exec and fail-stop operations
  stay with the manager. The in-guest network check is
  `network/guest_network_check.py`.
- `container/sandbox.py` owns the container and process boundary.
  `container/sandbox_inventory.py` is the retained-container inventory the
  capacity report reads. `container/sandbox_preflight.py` checks, before a host
  claims work, its backend, a real sandbox group under Kata and the network.

Stop, orphan recovery and archive deletion reserve the group's lifecycle
before any Docker or marker I/O, then check the group, member, container and
lifecycle identities again before accepting the result. The supervisor's
metadata lock protects in-memory ownership only.

A group's lifecycle is one value, `GroupLifecycleState`
(`supervisor/group_lifecycle_state.py`): which start, stop, exclusive workspace
operation and lifecycle check hold it, the barriers still owed (a final
archive, an orphan finalization), and the run's fence label. Only that module's
transitions change it, and a test refuses any other assignment.
`supervisor/group_lifecycle.py` is the admission table that decides what may
run now.

### Agent CLI adapters

The adapters live in `cloud_agent_host/runtimes/`, one package per CLI
or shared protocol. A package lists its CLIs in its `cli` module, each with its
adapter, live session class and launch steps, and `registry.py` finds the
packages by itself:

| Module | Responsibility |
|---|---|
| `base.py` | Adapter contracts, capabilities, MCP configuration, and runtime errors |
| `member_launch.py` | The steps one CLI adds to a member's launch, with a CLI-free default |
| `claude/` | Claude Code: its launch and event parsing (`adapter`), live session (`session`), background tasks (`background`), plugins (`plugins`), and member config, launch steps and native Fork (`member`) |
| `codex/` | Codex: its app-server launch (`adapter`), notification readings (`app_server`), live session (`session`), MCP relay policy (`mcp`), plugins (`plugins`), and member home, launch steps and Fork recovery (`member`) |
| `pi/` | pi: its launch and event parsing (`adapter`), live session with its native Fork (`session`), and launch steps (`member`) |
| `http_bridge/` | OpenCode and Kilo: the launch they share and each CLI's name, wrapper binary and catalog entry (`adapter`), the bridge's records and live session (`parts`, `session`), Kilo's MCP runtime (`kilo_mcp`), and member home, launch steps and server locks (`member`) |
| `acp/` | Grok Build, Muse Code and Antigravity, over the Agent Client Protocol: their launch (`adapter`), live session (`session`), and launch steps (`member`) |
| `registry.py` | The CLIs that the packages list, and construction of their adapters |
| `live.py` | The driver that opens a CLI's live session, and lookup of its launch steps |

`drivers.py` holds the generic Driver, Session and Turn contract and the base
classes the sessions share. `resident/resident_transport.py` opens member processes and
journals native Forks without branching on the CLI: each CLI's `member` module
defines its launch steps (member config or private home, trusted helpers,
plugin installer, where platform instructions go, Claude's commit
attribution, and how a native Fork is made), and the factory calls them.
`member_setup/member_homes.py` holds the private provider homes of Codex,
OpenCode and Kilo members.

Callers import `cloud_agent_host.runtimes`, which exports the public dialect
API; sessions, `live` and the `member` and `cli` modules build on `drivers.py`, so
import them by module name. Each CLI has one entry in
`cloud_agent_shared/runtime_catalog.py`, with every fact that the control plane
or the host asks for, such as the API it speaks, its reasoning efforts, whether
it reports on goals and its version in the image, which the image's build
arguments repeat. Other code asks the entry and does not compare runtime ids.
[`test_agent_cli_names.py`](../../tests/unit/test_agent_cli_names.py) lists the
files that still name a CLI, and why.

## Shared contracts

`cloud_agent_shared/` holds what both images must agree on:

| Modules | Own |
|---|---|
| `shared_protocol`, `runtime_catalog`, `runtime_downloads` | Protocol versions and pins, the runtimes and what each supports, and CLIs downloaded on demand |
| `contract/` | The calls one program makes to another, each declared once for both sides |
| `egress`, `ssh_access` | The sandbox network's rules, and the SSH servers a group may reach |
| `host_settings`, `host_capacity`, `host_loops`, `owner_requests`, `sandbox_manager_wire` | Host settings and capacity, a host's loops and their report, how many owners' requests a host takes at once, and a group's identity as the Sandbox Manager's callers send it |
| `environment`, `environment_snapshots`, `plugins`, `sandbox_mcp` | User environments and their snapshots, plugin selections, and MCP servers run in the sandbox |
| `model_connections`, `subscriptions`, `subscription_models`, `kept_logins` | Model connections, and an owner's own subscription: its vendors, models and kept sign-in |
| `protocol_compat/`, `request_prefix`, `model_request` | Responses and Anthropic Messages clients on a Chat Completions upstream, the size a model request sends ahead of the conversation, and how each request went |
| `sandbox_archive_keys`, `sandbox_archive_settings`, `s3_bucket_name`, `sandbox_restore` | Archive object keys and policy, bucket names, and moving a stopped group to another host |
| `sandbox_incidents`, `sandbox_resources`, `turn_resources`, `operation_profiling`, `profiling/` | Incidents, resource readings and operation profiling |
| `event_payloads`, `secret_redaction`, `storable_text`, `storable_fields`, `json_values`, `text_tokens`, `native_memories`, `workspace_browser` | Bounded event previews, masking, storable text, counting a JSON text's values, token estimates, a CLI's own notes, and safe workspace paths |
| `trajectory/` | The records a turn's log is made of, the spans they add up to, the rules between the two, and the stages of a startup with what times them |
| `git/` | Branch names, the source-archive builders, and a temporary workspace's first commit |
| `errors`, `logging_utils`, `log_context` | The error both sides raise, the one logging setup with its formats, and the ids of the work under way on each log line |

## Shared operation profiling

Producers import `cloud_agent_shared.operation_profiling`, a facade over
`cloud_agent_shared/profiling/` ([its guide](../../apps/backend/cloud_agent_shared/profiling/README.md)).
Put new profiling logic in the matching concern module, not in the facade.
Clock access goes through its replaceable `time` object, which keeps tests
deterministic and the default-off path intact.

## Follow a browser action

Next.js routes live under `apps/frontend/src/app/`. Shared feature UI is under
`components/features/` (`agents` for tasks and conversations, `settings`,
`teams`, `profile`, `auth`, `admin` for the admin navigation, `landing` for the
public home page, and `team` for the page about the people behind a deployment),
reusable presentation components under
`components/`, and browser utilities and API clients under `lib/`. Server-only
integrations belong in the existing server modules; a browser component must
not pull server credentials into its import graph.

`lib/api/agents.ts` is the public API facade over the modules in
`lib/api/agents/`: jobs, threads, sessions, goals, configuration,
integrations, resource and usage reads, workspace files, terminals and event
streams. Keep endpoint paths, retries, credentials, cursors and notifications
with the operation that owns them.

`lib/trajectory/` holds a conversation's spans, and applies each record of a
stream to them by the rules of `cloud_agent_shared/trajectory/spans.py`. Both
are tested on the cases in `tests/fixtures/trajectory/`.

Inside `components/features/agents/`, each concern has its own folder:

| Folder | Responsibility |
|---|---|
| `adapt/` | The Job and Thread API-shape adapters, Chat's rows of a turn's spans, and the event, diff and job-state readers they share |
| `conversation/` | Transcript, turns, tool activity, turn navigation and the side chat |
| `composer/` | Message input, the new-task composer, model and repository pickers, queued messages |
| `reading/` | The shown turn as the page reads it: its row and stream, the conversation's older turns, and the workspace's Git status |
| `sidebar/` | Conversation list, folders, search, archive and getting started |
| `workspace/` | Workspace files and tabs, terminals, recorded diffs, temporary workspaces |
| `trajectory/` | Trajectory view, step inspector, and the steps made of a turn's spans |

Feature areas such as `context/`, `environment/`, `fork/`, `goal/`, `mcp/`,
`models/` and `skills/` follow the same rule. The top level keeps what several
folders share: `types.ts`, the job and conversation records, and the read and
push providers. Tests sit next to the module they test.

An import goes down this order, or to a folder of the same layer from which no
import leads back:

```text
app        routes and the admin console
screens    task page, sidebar, settings, usage, teams, sign-in, landing
parts      composer, conversation, trajectory, workspace and the like
task       task records and reads that several parts share
ui         controls, without feature code
platform   API client, session, text, theme, browser storage
design     colours, fonts and the styles of controls
```

`src/config/layers.json` in the web app lists the folders of each layer and the
imports that stay against the order, each with why it stays and what would have
to change for it to go. The test beside it fails on an import that is not
listed, on a line without such a reason, and on a line whose import is gone. A
feature has no index file, so that a page loads only the modules it names.

Instead of adding a line, move what both sides need to a lower layer, or pass it
in. A new line has to show three things:

1. Moving the file, or the piece that is read, does not help. Look at what it
   imports and at what imports it: from its new folder, at least as many of
   those imports would be against the order.
2. The import is only of a type, or loads its part on demand, or stands in the
   one place where two features meet. It adds nothing to what a page downloads
   first.
3. The reason names what would have to change for the line to go.

`JobDetail.tsx` in `job-detail/` composes the job page from the modules beside
it:

| Module | Responsibility |
|---|---|
| `JobDetailHeader` | Page header and conversation actions |
| `JobTranscript` | Transcript projection and navigation |
| `JobComposer`, `useJobComposerSettings` | Message input and composer settings |
| `RunOutcome`, `GitPanel` | Outcome, pull request, and Git interaction |
| `JobDetailSidePanels`, `LazyPanels` | Workspace/inspector rendering and lazy loading |
| `useJobDetailPanels` | Panel selection, focus, resizing, and retained panel state |
| `useJobConversation` | Turn navigation, transcript scrolling, and reading position |
| `useJobRunActions` | Stop, Fork, and restore actions with request guards |

Keep state with the concern that owns it. Retained panels keep terminals, file
previews and drafts while hidden, and a scope change must reset the state it
affects. Keep hook dependencies explicit, and keep lazy loading when you
extract a component.

### What a page downloads first

The shell, the task list and the composer ship with every page, and so does
everything their modules import. Give a small piece that they share with a
feature a file of its own. Put a dialog or panel that only some readers open
behind `onDemand` ([`onDemand.tsx`](../../apps/frontend/src/lib/onDemand.tsx)),
and load its code when the control that opens it appears.
`e2e/first-load.spec.ts` fails when the scripts of New task or of a task page
grow past their limit.

The root layout, the shell under `(agents)` and the layout of the admin console
each have one file with their modules, which every page in them loads.
`sendLayoutsOnce` in `next.config.js` puts them there. Without it, Next.js sends a
module that a layout shares with a page in the files of both, and
`e2e/first-load.spec.ts` fails.

The English strings are in `lib/i18n/dictionaries/`. `shell.ts` lists the
dictionaries that every page needs, and `agents.ts` those that every page under
`(agents)` needs. Each of the others wraps its strings in `english()` and ships
with the code that says them, which imports it, as in
`import '@/lib/i18n/dictionaries/teams'`. `englishStrings.test.ts` names every
string that a page could show without its dictionary, which would appear as its
key. Chinese is one chunk that only its readers download.

## Add a feature without losing the structure

1. Find the service and concern that own the behavior in the maps above.
2. Add a domain rule, wire model or port only where the behavior needs one, and
   implement durable operations inside storage.
3. Put orchestration in an application flow or owning service, call it from the
   HTTP adapter or worker, and wire new resources through bootstrap.
4. Export from a public facade on purpose; inside a package, import
   implementation modules directly.
5. Test the observable behavior and the boundaries it crosses, run the gates,
   and update the guide that owns any changed ownership, command or behavior.

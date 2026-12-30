# Layers and platform

- **Date**: 2026-12-29.
- **Status**: accepted. Five agents reviewed the architecture independently, each from one specialty, objected to single lines and agreed on this version. The steps under [Order](#order) are being built.
- **Builds on**: [the November plan](2026-11-28-code-restructure-plan.md), whose phase 1 (the host's top level) step 4 here replaces, and whose other phases stay; [the web app's plan](2026-12-29-web-app-one-owner.md), which decides the web part; [One trajectory](https://github.com/HarvardMadSys/cloud-agent/pull/2909), which this leaves as it is; [Code structure](../../developer/code-structure.md).

## Summary

The set of programs is right and almost no code is dead. Three things are wrong:

1. **Decisions without an owner.** Ten statements in seven modules end a turn or put it back in the queue. Four loops work out what a conversation does next. Each feature opens a chat's files, maps errors and caches reads in its own way.
2. **Imports against the layers.** 104 of 4,482 pairs of modules: 32 of 3,194 in the control plane and 72 of 1,288 on the host. In the web app no order is written down, and 30 of its 44 folders are in one import cycle.
3. **Parts with too many jobs.** `ChatSandboxManager` has 81 public methods. `application/` holds 79 modules in one folder. Two host programs work on the same container.

This is a targeted refactor. Behaviour stays the same except where this document names a change.

## The programs

Solid lines stay. The dashed line exists today; whether it goes is an [open decision](#open-decisions).

```mermaid
flowchart TB
    Browser[Browser] -->|pages, REST, event streams| Web[Edge proxy and web app]
    subgraph CP[Control plane]
        Web -->|/v1| API
        subgraph Main[Main process]
            API[Owner, admin and worker API]
            Loops[Background work]
        end
        Relays[MCP, GitHub and model relays<br/>one process each]
        DB[(PostgreSQL)]
        API --> DB
        Loops --> DB
        Relays --> DB
    end
    subgraph Host[Host, one per machine]
        Service[Runner: claims turns,<br/>one child process for each]
        Manager[Sandbox Manager:<br/>owns every sandbox]
        subgraph Box[Sandbox, one container per group]
            CLI[Agent CLIs]
            Files[(Workspace)]
            CLI --> Files
        end
        Service -->|sandbox and turn calls| Manager
        Service -.->|today: resets, imports, prepares files| Box
        Manager -->|exec| CLI
    end
    Service -->|claim, heartbeat, records| API
    API -->|files, terminals, Fork, Stop| Manager
    Loops -->|clean-up, archives| Manager
    CLI -->|placeholder credentials| Relays
    CLI -->|public Internet on ports 80 and 443,<br/>model providers with the owner's key| Outside[Outside services]
    Relays --> Outside
    Loops --> Cloud[Compute providers]
    Loops --> S3[(S3)]
    Manager -->|checkpoints| S3
```

The picture leaves out three things:

- **Tunnels.** The API and the relays are reached from a host through tunnels that the host opens, and the API reaches the Sandbox Manager back through the same one.
- **Signatures for S3.** The Sandbox Manager has no S3 credential. It gets each request signed by the control plane through its host's archive relay.
- **The main process's own calls to the outside**, such as checking a model connection or reading a repository's branches.

## The layers

A module imports only from its own layer and the layers below it. Packages in one layer do not form a cycle.

```text
WEB            app (routes) > screens > parts > task > ui > platform (API client)

CONTROL PLANE  one main process, three relay processes
 routes        owner, admin and worker API; relays
 application   turns  workspace  models  compute  projects  environments  accounts
               integrations  goals  deployment
 adapters      storage (repositories and shared SQL)   providers   host_client
 capabilities  mcp  source_control  context  usage  memory  skills  account rules  sandbox_archive ...
 core          schemas   ports with several implementations
 settings      the declarations, the saved values and what is read of them, tokens
 domain        rules and vocabulary, without I/O; reads no setting
 foundation    outbound   crypto   logging

SHARED         contract, trajectory model, agent CLI catalog, egress rules, masking

HOST           two programs, replaced together
 runner        claims, leases, Git credentials, event upload; one child process for each turn
 manager       routes > supervisor and archive > sessions and CLI adapters
                      > sandbox (one group) > network guard > engine (Docker, Kata)
```

- **A route** parses, authenticates and makes one call: a flow, or one repository method where there is no flow.
- **Adapters are above capabilities.** Storage imports a capability's rules to run them over rows. With storage below, 81 pairs would be against the order instead of 32.
- **On the host**, only the sandbox layer and the network guard import the engine.
- **`host_client`** is the new name of the control plane's package `sandbox_manager`, which is the client for hosts.

`apps/backend/architecture.toml` names the layers and lists each import that is against them. A test beside `test_import_boundary.py` reads it. A new import against the order fails, and so does an exception that is no longer needed, so the list only gets shorter. The test prints the counts for each layer, and the picture in Code structure is written from the same file.

### What the 104 exceptions are

Most are one type or one function in the wrong place.

| Where | What | Change |
|---|---|---|
| `ports`, `schemas` to a capability (18) | A port or a wire model names a capability's type | The type moves to `domain/` or `schemas/` |
| `settings` to `domain`, `accounts`, `ports` (6), and to `source_control` (1) | The registry imports each owner's list of settings | The registry gets a layer of its own above `domain`, which reads no setting. A registration at assembly would leave the registry empty in a program that skips it |
| `accounts` to `application`, `storage` (4) | Two command-line programs | They move to `deployment/` |
| Three single ones (3) | `storage` to `goals`, `mcp` to `application`, `schemas` to `ports` | One type or function moves down |
| Host, `container` upward (27) | The container manager installs CLIs, names checkpoints and builds the network guard | See [The container](#the-host) |
| Host, `agents` and the rest upward (45) | Mostly plain data declared beside the code that uses it. 34 of the host's 72 are for types only | The data moves down |


## Who owns what

| State or decision | Owner |
|---|---|
| Turn, attempt, host slot | **Turn ledger** in storage: `enqueue`, `copy_ended` for a Fork, `claim`, `admit`, `end_turns`, `end_attempt`, `request_stop`. Nothing else writes the state of a turn |
| How a turn ends and whether it is tried again | **Turn rules** in `domain/`: functions over facts, without I/O |
| What a conversation does next | **Conversation advancer** in `application/turns` |
| Sandbox group and member state | `sandbox_transitions`, as today |
| A call between programs | One `Call` value in the shared contract |
| Whether a chat may run | `ConversationAccess`: allowed, refused with a reason, or unknown. Asked wherever it is asked today |
| Opening a chat's files, Git and terminals | `ChatWorkspace` |
| Model connections of owners and of the deployment | One `ModelConnections` service with a scope. The two tables stay, which keeps the deployment's keys out of a claim |
| Requests to outside addresses | `outbound`, with the address policy as a required argument |
| Errors as HTTP answers | `Refused` and `Unavailable`, mapped in one place |
| Containers | The Sandbox Manager, with the open decision below |
| The record of a turn | The trajectory redesign |

### The end of a turn

`end_turns` and `end_attempt` take rows that their caller has locked, since the ways differ: a fence for the runner, `SKIP LOCKED` for expired leases, `NOWAIT` for the queued turns of a group that a claim may still take. They write in the order that `storage/__init__.py` documents. The reason an attempt ended is stored on the attempt, so a claim no longer reads it from the events. The [vocabulary](../../developer/code-structure.md#vocabulary) explains attempt, member, group and residency. A prompt is *admitted* when it is given to the agent CLI, and a turn *settles* when the control plane has stored the state in which the turn left the CLI's session.

| Cause | The turn becomes | Its attempt | Its sandbox member | Its goal |
|---|---|---|---|---|
| Finished by the runner, or refused by the control plane as it is claimed | What was reported | `finished` | Released. Its context is lost if the turn never settled and either its prompt was admitted or the group has no container | Is woken, and decides |
| Handed back before it began | Queued. Cancelled if a Stop waits. Failed once the checkpoint is given up as invalid, which takes more than one report | `aborted` | Released, and the restore with it | Pauses if the turn ended and was its round |
| Lease expired, and at most a restore had begun | Queued, or failed after the last try. Cancelled if a Stop waits | `superseded` | A group that was being restored goes back to its checkpoint | As above |
| Lease expired after the member was reserved or the prompt admitted | **Failed, and never run again.** Cancelled if a Stop waits | `superseded` | Its context is lost | As above |
| Lease expired after the turn settled | What the settlement said. Without that, failed. **Never run again.** Cancelled if a Stop waits | `superseded` | Released, context kept | As above |
| Lease expired on an attempt that is no longer the turn's, or whose turn has ended | Unchanged | `superseded` | As its own rows say | Not touched |
| Stopped in the queue | Cancelled | | | Is woken, and pauses if the turn was its round |
| Chat deleted, access ended | Cancelled. A running turn is asked to stop | | Its residency ends | Pauses |
| Goal round withdrawn | Cancelled | | | Its caller decides |
| Context lost, sandbox lost | Failed, for every queued turn of the chat | | | Pauses |


The host reports what happened, as a code with a sentence for the owner. The control plane decides whether to try again.

**One change of behaviour.** A settlement also stores the outcome that the host has decided. The finish follows once the turn's events are uploaded, as today. If the lease lapses between the two, the reaper, the loop that ends attempts whose lease has expired, applies the stored outcome, with the goal report unavailable. Before, it failed a turn whose agent had completed it. If a message that was sent into the turn has no stored event yet, the queue pauses as today, so the agent does not get it twice.

### What a conversation does next

`advance(thread_id)` runs after the commit, sends a waiting message or judges the goal, and returns the turn it started. Goal wakeups keep their rows, because an owner's edit and the end of a round can both be pending and decide differently.

One sweep finds the conversations that no request advanced, by reading their turns, messages and goals. It replaces the three loops for waiting messages and goals. It looks at four conversations at a time, since GitHub can be slow to answer for one. Its cursor moves before it looks, and begins at a random place in a new process, so that no conversation is always first and none is always last.

The sweep runs every 30 seconds. The reaper wakes it when it has ended a turn, and so does the recovery of a "Send now" when it gives a message back to its queue. Neither calls `advance` itself: GitHub can be slow to answer for one conversation, and the leases of the others must not wait for that. A wake during a sweep starts another one after it, and several wakes start one.

The first design had a mark for each conversation that says when to look at it. It is left out. With 400,000 conversations, 4 million turns and 20,000 due wakeups, the sweep reads its first page in 0.56 seconds while 20,000 queues are paused, and in 2.6 seconds while 100,000 are. A mark would be written by each transaction that ends a turn or adds work, and the sweep would still have to find the marks that are missing. The question comes back near 100,000 paused queues: whether a queue has seen the end of its newest turn compares a conversation with another table's row, which no index can hold.

A failure of `advance` is logged and left to the sweep. It never becomes the answer to a request whose turn has ended.

### Calls between programs

```python
SETTLE = Call(
    "POST", "/v1/agent/worker/jobs/{job_id}/sandbox/settle",
    request=SettleRequest, answer=ThreadSandbox, refusals=(...),
    timeout_s=10, repeatable=True,
)
```

A call also says three things that the control plane acts on: whether it may start the container of the chat's sandbox, which places it waits for, and the largest answer to read if that is more than the usual limit. The control plane counts a start for exactly the calls that may start a container. The rules:

- The caller says how long to repeat it. A settlement is repeated while the lease holds. A repeatable route answers a repeat with what the first try stored. A test sends each one twice.
- The host's client masks secrets in what it sends to the control plane. A call that must not be masked says so with the reason. Calls to the Sandbox Manager are never masked, since that would corrupt prompts and launch credentials.
- A refusal has a code and an optional sentence, and never repeats a value of the request.
- The receiver validates and the sender does not.
- Between the control plane and hosts, a change is additive for one release in both directions, because hosts finish their turns and roll forward after the control plane. A receiver ignores unknown fields, and an unknown code is read as `unknown`. The runner and the Sandbox Manager are replaced together and need no such care.

Of the runner's 28 requests to the Sandbox Manager, 25 are declared, in `cloud_agent_shared/contract/`:

| Declared | Module |
|---|---|
| The turn, the acquire of a member, the start of its agent's CLI | `manager_start` |
| A member's eleven other steps: settle, abandon, interrupt, wait for a sign-in, kept login, native memories, point before the run, forgotten installation, lost residency, idle stop, whether its sandbox was made | `manager_members` |
| The host's settings, archive policy and profiling policy, stored incidents, inventory | `manager_host` |
| Installation snapshots: capture, list, delete | `manager_snapshots` |
| The preparation of an environment and its cancellation, the owner's SSH servers | `manager_environment` |

The turn is answered with a stream. Its lines have no shared type: both sides are tested with the same recorded ones, and a check on reading would change what becomes of an incomplete line. It is never repeatable.

Three are not declared:

| Request | Why not |
|---|---|
| `archive-initial`, `archive-initial/status` | Whether the initial archive stays is one of the [open decisions](#open-decisions) |
| `/health` | The control plane and the host's update script read it too. The runner reads one field, and takes an answer that it cannot read for a manager that serves |

The control plane's own requests are calls as well. Those about files and Git are declared in `manager_files`: open, save and download, the artifacts' images, the comparison with an earlier state and the restore, and Git's views. `manager_terminals` has those about a chat's terminals and the sign-ins that have a sandbox of their own. `manager_environment` has the preparation of an environment and its state, and the owner's SSH servers. `manager_deletion` has the steps that delete a stopped sandbox, with an archive and without, and the state of a chat's sandbox. `manager_sessions` has what is asked about a chat's agent session: its registration, its Forks, and Stop, messages and answers for the turn that runs. The control plane sends the preparation, the servers, the inventory and the end of a residency as the runner does. The download and the output of a terminal are answered with bytes, which the control plane passes on. The refusals of all requests about a chat's workspace are in `manager_workspaces`. The control plane acts on three. It still understands two of them from a host that sends the sentence and no code, until every enrolled host is newer. The third has a status of its own.

### Opening a chat's workspace

`ChatWorkspace.open(job, user)` checks access, finds the host and arms the start fence. The transport takes the fence just before it sends, and only for a call that may start the container, so listing terminals counts no start. Files, Git, terminals, archives and restores use it, and none imports another's private helpers.

### Storage

57 of the 72 ports have exactly the methods of their one repository. They go, with the Protocols of single modules that name them. The contract becomes the docstring of the repository's method. Routes and flows take `Storage` from the assembly and never import a repository. A capability below storage declares a small Protocol of its own. Ports with several implementations stay.

### Background work

Every loop is one definition in one list: its name, interval, needs, place in the shutdown order and the process memory it shares with routes. All are cancelled together before any is awaited, as today. The main process is not split into two now, and the list makes that possible later.

| Queue | Who holds it | Until | In this design |
|---|---|---|---|
| Compute operations | `worker_id`, `generation` | `lease_expires_at` | Shares the fence, the backoff and the loop |
| Sandbox deletions | `deletion_claim_token` | `deletion_claim_expires_at` | Shares the fence, the backoff and the loop |
| Goal wakeups | `lease_owner` | `lease_expires_at` | Figures only: the advancer uses them |
| Announcements | `claim_token` | `claimed_at` and a fixed time | Shares the fence, the backoff and the loop |
| Environment runs | `host`, `lease_generation` | `lease_expires_at` | Figures only: a host claims them, with its slots |
| Snapshot deletions | `deletion_host` | `updated_at` and a fixed time | Figures only: the host that has the image claims them |
| Forks | `coordinator_token` | `coordinator_lease_expires_at` | Figures only: a request drives them, and the claim only recovers one |
| Messages sent now | `updated_at` is later than the request | `updated_at` and a fixed time | Figures only: the claim is one step of sending |

Each of the eight gets three figures: how many wait, how long the oldest has been due, how many were given up. Rows and columns stay where they are.

### Relays

The three relay processes stay and move from `api/` to `relays/`. They share parts that each one composes: the placeholder check, the check for a live turn, limits, the body policy and forwarding. A push to GitHub stays streamed, and a GitHub request without a placeholder uses fewer parts. A placeholder works only at its own relay, and the turn is checked again after a wait.

### The host

The runner and the Sandbox Manager stay two programs. The program that runs Git on a repository's content and holds one turn's secrets should not also hold every live session.

`ChatSandboxManager` is split into the exact identity of a container with its commands, the life of a group, member processes, files, terminals, and observation. All share one `ExactContainer`. Commands, labels, and the paths of markers and journals stay as they are, since containers outlive releases.

The suspension of terminals goes from the runner to the Sandbox Manager directly, keyed by the turn and its activation. The marker, the replay and the control plane's own suspension stay until the Sandbox Manager is shown to end the suspension of a dead attempt by itself.

The Sandbox Manager notes each turn's suspension with the lease under which the turn asked. It ends the suspension when the turn resumes the terminals, or when the turn settles or abandons its lease, also if the Supervisor had already ended that lease. While a step that the Sandbox Manager runs still holds the workspace, the suspension stays. If the turn is done by then, it ends when the workspace is released. A later turn of the chat ends what an older one left behind, once it has prepared the workspace.

The first design also had the runner report a turn whose process died, so that its terminals go on at once. This was built and taken out again, because the process's commands go on without it. Docker unpacks a checkout whose copy has begun, and no process in the container shows that. A `docker exec` whose client was killed leaves its command running. A test with stand-ins for Docker, killed in the middle of each, showed all remaining files written afterwards. Ending the clients stopped only the copy, and only after what Docker had already received. The terminals must not run beside such a command, so they wait for the control plane's replay, as before: the rest of the lease, the reaper and the replay, which was 149 to 172 seconds in measurements.

This is what still needs the control plane's own suspension, the marker and the replay. `cloud_agent_host/turn/terminal_suspension.py` lists the conditions for removing them.

### An agent CLI

One entry in the shared catalog and one package under `runtimes/`. The catalog holds every fact that both sides and the web app need. A test adds a made-up CLI and fails if any other file has to name it.

### The web app

[The web app's plan](2026-12-29-web-app-one-owner.md) decides the web app's layers and how it keeps what it reads.

## What goes

No program reads these, so they go: unused functions and constants, resets of goal reports that are always empty, columns that only the baseline migration names, and the tables `agent_native_session_edges` and `agent_model_connection_scan_keys`. `ProcessBackend`, which the host builds only for a test setting, moves to the tests that use it.

## Open decisions

Each removes data, a feature or a public route, or changes a security boundary written in `AGENTS.md`, so the owner decides. Until then each stays as it is.

| Decision | For | Against |
|---|---|---|
| Stop taking the initial and final archives of a sandbox | Nothing reads them back, and the first prompt waits for the initial one | They are kept for export and forensics |
| Remove the move of a whole server | Moving chats out through checkpoints does the same job in about a fifth of the code | Groups without a checkpoint cannot move |
| Remove operation profiling | About 7,000 lines and five tables, off by default | Stage times for each sample |
| Replace the admin's sandbox change feed and the copy of recent requests with plain queries | Fewer triggers on every heartbeat | A page reads more at a time |
| Take the Docker socket from the runner | One owner of containers | It changes how every turn starts, and environment tests, downloads and capacity counts move too |
| Give the Sandbox Manager a credential for archive requests only, in place of the archive relay | One process less on each host | One more kind of credential |

## Order

Pieces of one step can be built at the same time unless the text says otherwise. Each is one or more pull requests, and the work can stop after any of them.

| Step | Pieces |
|---|---|
| 0 | The layer map and its test. A test on PostgreSQL that records what each way of ending a turn leaves: rows, rows written by triggers and the order of locks. After it, the order of locks in `release_claim`. Unused code. The rule for ports. `AGENTS.md` on mixed versions |
| 1 | `outbound`, then `relays/`. Definitions of loops and services. The splits on the host. One mapping of errors. The figures for queues |
| 2 | The turn ledger, first for running turns and then for queued ones. After it, one after another: the stored outcome, decisions to retry, the advancer. The `Call` contract between runner and Sandbox Manager. The suspension of terminals |
| 3 | `ChatWorkspace`, `ModelConnections`, `ConversationAccess`, the shared parts of queues |
| 4 | Ports, one capability at a time. After them, packages in `application/`, compute first, and folders for the host's 65 loose modules. Agent CLI facts in the catalog |
| 5 | What the owner decides above. `agent_sandboxes`, with 61 columns, split into state, readings and deletion |

| Piece | What it shows before it merges |
|---|---|
| Splits on the host | Commands, labels and paths byte for byte the same |
| Turn ledger | The recorded endings are identical, `test_lock_order.py` is unchanged, and finish, reaper and Stop are raced on PostgreSQL |
| Stored outcome | A lost finish and a runner lost during the upload both end as decided. A message that the turn took is not sent again. An older runner and an older control plane each still work |
| Advancer | No goal gets two rounds while old and new loops run together. The sweep finds what the old loops found |
| `ChatWorkspace` | The order of registration, fence and request. A run on a real host |
| `ModelConnections` | Both sets of API tests unchanged. No claim carries a key of the deployment |
| Ports | The SQL text is unchanged |

Moves are made when few open pull requests touch the files, and an open pull request is never asked to wait.

## Rejected

| Idea | Why not |
|---|---|
| A new code base or new services | The programs are right. 96.2% of the pairs between two packages already follow the order |
| One program on the host | It would put each turn's secrets and all live sessions in one process |
| One folder per feature | It moves most files and removes no duplicate. The median change touches one area already |
| One table of jobs, or a workflow engine | Constraints on the rows would be lost, and a second system would need to be run |
| Settle and finish as one request | The turn's events are uploaded between them. A runner that died meanwhile would lose the chat's context |
| gRPC, a dependency injection framework, an ORM | A shared value, a dataclass and tested SQL do the same with less |

## How this was measured

At `96063407b9`. Import pairs are pairs of first-party modules and include imports inside functions and for types only. Calls, queues and turn ends were counted by reading the code.

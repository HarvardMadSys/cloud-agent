# Layers and platform

- **Date**: 2026-12-29.
- **Status**: Proposed. Nothing here is built, and it changes the architecture, so each step needs another core developer's review.
- **Builds on**: [the November plan](2026-11-28-code-restructure-plan.md), whose phase 1 (the host's top level) step 2 here replaces, and whose other phases stay; [the frontend plan](2026-12-20-frontend-refactor.md), whose Wave D becomes part of step 9; [One trajectory](https://github.com/HarvardMadSys/cloud-agent/pull/2909), which this leaves as it is; [Code structure](../../developer/code-structure.md).

## Summary

Can this code be drawn as a layer diagram? Not truthfully today, and it is close.

| | Import pairs between modules | Against the order below |
|---|---|---|
| Control plane | 3,194 | 32 |
| Host | 1,288 | 72 |

In the web app no order is written down, and 30 of its 44 folders are in one import cycle.

This calls for a targeted refactor and no rewrite. The design has three parts:

1. **One order.** Each program is a stack of layers, and imports go down. A test holds it, and the diagram is made from the same file as the test.
2. **Seven shared parts** for what is written many times today: calls between programs, the end of a turn, background work, wiring, the container, requests to the outside, and the definition of an agent CLI.
3. **Nothing else moves.** [What stays](#what-stays) and [Rejected](#rejected) list the rest.

## The whole system

Solid lines are the design. The dashed line exists today and goes away if the last step is taken ([The container](#5-the-container)).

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

**A module imports only from its own layer and the layers below it. Packages in one layer do not form a cycle.** In a layer with several lines, a lower line is also below the ones above it.

```text
CONTROL PLANE (cloud_agent)                       HOST (cloud_agent_host)

entry         app  bootstrap                      programs     runner: service + turn
              api  workers  metrics                            sandbox_manager: manager_api
flows         application  goals  deployment      sandboxes    supervisor
adapters      storage  providers  host_client                  archive
capabilities  accounts  mcp  source_control       agents       session (resident_*)
              context  usage  memory  skills                   cli (runtimes, drivers, launch)
              environments  attachments                        member (member_setup, workspace files)
              sandbox_archive  profile  insights  containers   group container
              measurement  profiling                           network  observe
              file_activity                                    engine (Docker, Kata)
core          ports                               foundation   bounded output, atomic files, logging
              schemas
              domain
foundation    outbound  settings  tokens  crypto
              logging

                  SHARED (cloud_agent_shared): contract, catalog, egress rules, masking
```

The picture is the target. This is how far each layer is from it:

| Control plane | Lines | Imports up | Host | Lines | Imports up |
|---|---|---|---|---|---|
| entry | 39,794 | 0 | programs | 20,099 | 0 |
| flows | 29,024 | 0 | sandboxes | 20,932 | 8 |
| adapters | 59,901 | 1 | agents | 28,699 | 31 |
| capabilities | 29,678 | 5 | containers | 18,633 | 27 |
| core | 27,293 | 19 | foundation | 2,069 | 6 |
| foundation | 1,979 | 7 | | | |

Three things about the picture:

- **Adapters are above capabilities.** A capability package holds rules, such as how usage is summed, and storage imports them to run them over rows. With storage below the capabilities, 81 pairs would be against the order instead of 32.
- **The two host programs use different layers.** Only the Sandbox Manager uses the supervisor and the archive. The runner uses containers and agents today, because its turn child works on the container itself.
- **`host_client` is a new name** for the control plane's package `sandbox_manager`, which is the client for hosts. Today the same name also means a program and a module on the host.

**Why packages matter when no module has an import cycle at load time.** 24 control-plane packages form one cycle, and so do 45 packages and top-level modules of the host. The host also has a cycle of 37 modules, which imports inside functions hide. Nothing in a cycle can be read, tested or loaded alone: the runner's client for the Sandbox Manager is 875 lines, and importing it loads 203 of our modules, 58,609 lines.

### The map is a file

`apps/backend/architecture.toml` names the layers, and lists each import that is against them today:

```toml
[control_plane]
layers = [
  { name = "flows",    packages = ["application", "goals", "deployment"] },
  { name = "adapters", packages = ["storage", "providers", "host_client"] },
]

[[control_plane.exceptions]]
from = "mcp.pictures"
to   = "application.process_lane"
```

One test reads it, beside `test_import_boundary.py`, which holds the boundary between the images. A new import against the order fails, and so does an exception that is no longer needed, so the list only gets shorter. Imports inside functions and under `TYPE_CHECKING` count too. The diagram in Code structure is written from the same file, and the test fails if the two differ.

The test also refuses a cycle between packages of one layer. These are left today and are listed in the same way:

- Control plane: `application`, `goals` and `deployment` (11 pairs); `mcp` and `source_control` (2).
- Host: nine modules of `container/`; `drivers`, `launch` and `runtimes`; two pairs of two modules; and one of ten, which joins `service`, `turn`, `manager_api`, both clients and `environment_tests`.

### What the 104 exceptions are

Most are one type or one function in the wrong place.

| Where | What | Change |
|---|---|---|
| `ports`, `schemas` to a capability (18) | A port or a wire model names a capability's type | The type moves to `domain/` or `schemas/` |
| `settings` to `domain`, `accounts`, `ports` (6), and to `source_control` (1) | The registry imports each owner's list of settings | Owners hand their lists to the registry at assembly |
| `accounts` to `application`, `storage` (4) | Two command-line programs | They move to `deployment/` |
| Three single ones (3) | `storage` to `goals`, `mcp` to `application`, `schemas` to `ports` | One type or function moves down |
| Host, `containers` upward (27) | The container manager installs CLIs, names checkpoints and builds the network guard | See [The container](#5-the-container) |
| Host, `agents` and the rest upward (45) | Mostly plain data declared beside the code that uses it. 34 of the host's 72 are for types only | The data moves down |

`cloud_agent_host/` also has 65 modules, 21,714 lines, directly at its top level. They move into folders named after the layers, so that a path says which layer a module is in.

## The shared parts

### 1. Calls

**Today.** The control plane, the runner and the Sandbox Manager make 107 calls to each other. None has one definition of both the request and the answer: 12 share the request, and in the others the sender types the field names of a dict by hand. No route of the Sandbox Manager declares its answer. `sandbox/settle` has nine fields, spelled in `control_plane_client.py` and again in `schemas/workers.py`.

A failed turn has a reason, and the host sends it as a sentence. Two programs read the sentence back: `domain/turn_failures.py` has 21 regular expressions for the admin's Runs page, and `adapt/jobState.ts` in the web app matches the host's exact words to choose what the owner reads. Rewording a message on the host changes both.

**The design.** A call is a value that both sides import, in `cloud_agent_shared/contract/`. It is data only, since the shared package does no I/O:

```python
SETTLE = Call(
    "POST", "/v1/agent/worker/jobs/{job_id}/sandbox/settle",
    request=SettleRequest, answer=ThreadSandbox, refusal=Refusal,
    timeout_s=10, repeatable=True,
)

# The host sends it. The caller says how long to repeat it.
control_plane.call(SETTLE, SettleRequest.model_construct(...), repeat=while_leased(heart))

# The control plane serves it.
@serves(router, SETTLE)
async def settle(job_id: str, body: SettleRequest) -> ThreadSandbox: ...
```

- **Two clients**, a synchronous one in the host and an asynchronous one in the control plane. They own the credential, the deadline, the largest answer read, repeating, and turning a refusal into an error.
- **The call says whether it is safe to repeat, and the caller says for how long.** A settlement is repeated while the lease holds, because an admitted turn whose settlement is never stored is marked lost. Asking to repeat a call that is not repeatable is an error. This replaces about ten retry rules on the host.
- **A repeatable call is safe on the serving side.** Its route answers a repeat with what the first try stored and changes nothing, as `settle_thread_sandbox` does today, keyed on the turn, its attempt and the lease generation. The test of the calls sends each repeatable one twice.
- **The host's client masks secrets in every body**, as `ControlPlane._post` does today. A call that must not be masked, such as a kept sign-in, says so in its definition with the reason.
- **A refusal has a type**: a code from one enumeration and an optional sentence. A call may add fields, since the Sandbox Manager's refusals say today whether the checkpoint is valid, which action the container needs and which models exist. The sentence is for logs unless the call marks it as written for the owner.
- **A failed turn sends its reason as a code**, which the admin's page and the web app read. The two parsers stay for turns stored before.
- **The receiver validates, the sender does not.** Each side treats the other as untrusted, as today, and an unvalidated `model_construct` is how the host already builds the bodies it shares.
- **Old and new code meet during a deploy**, since a new control plane is up before its compute hosts have rolled forward, and a page stays open longer than that. So a new field of a request has a default where it is received, a receiver of an answer ignores fields it does not know, and an unknown code is read as `unknown`, which has a general sentence.
- **A test walks the calls**: each has one route with the same models, each route between the programs has a call, and the three rules above hold for its models.

Streams keep their own code for the frames and take their path and deadline from the contract.

### 2. The end of a turn

**Today.** Ten statements in seven modules end a turn or send it back to the queue. Each caller puts together the rest: the attempt, its event, the sandbox member, the group, the goal, the messages that wait, the host's slot. Three of them do most of it (`transition`, `release_claim`, `_reap_attempt`), each in its own order and with a comment on why it differs. The work after the commit differs too: the finish route and the cancel route each send the next waiting message, the worker that reaps leases closes processes, and a sweep repairs what a path left out.

**The design.** One function writes it, and each cause is a type with only the fields that it has. The [vocabulary](../../developer/code-structure.md#vocabulary) explains attempt, member and group. A prompt is *admitted* when it is given to the agent CLI, and a turn *settles* when the control plane has stored the state in which the turn left the CLI's session.

```python
ended = await end_turns(conn, locked, LeaseExpired(reached=Reached.ADMITTED, tries_left=False))
...                                   # the repository commits and returns `ended`
await after_turns(services, ended)    # in the application layer
```

| Cause | The turn becomes | Its attempt | Its sandbox member | Its goal |
|---|---|---|---|---|
| Finished by the runner, or refused by the control plane as it is claimed | What was reported | `finished` | Released. Its context is lost if the turn never settled and either its prompt was admitted or the group has no container | Is woken, and decides |
| Handed back before it began | Queued. Cancelled if a Stop waits. Failed once the checkpoint is given up as invalid, which takes more than one report | `aborted` | Released, and the restore with it | Pauses if the turn ended and was its round |
| Lease expired, and at most a restore had begun | Queued, or failed after the last try. Cancelled if a Stop waits | `superseded` | A group that was being restored goes back to its checkpoint | As above |
| Lease expired after the member was reserved or the prompt admitted | **Failed, and never run again.** Cancelled if a Stop waits | `superseded` | Its context is lost | As above |
| Lease expired after the turn settled | **Failed, and never run again.** Cancelled if a Stop waits | `superseded` | Released, context kept | As above |
| Lease expired on an attempt that is no longer the turn's, or whose turn has ended | Unchanged | `superseded` | As its own rows say | Not touched |
| Stopped in the queue | Cancelled | | | Is woken, and pauses if the turn was its round |
| Chat deleted, access ended | Cancelled. A running turn is asked to stop | | Its residency ends | Pauses |
| Goal round withdrawn | Cancelled | | | Its caller decides |
| Context lost, sandbox lost | Failed, for every queued turn of the chat | | | Pauses |

A Stop and the end of access also pause the messages that wait. Sending the next one is left to `after_turns`.

- **The boundary of a turn is three calls**, and all three belong here: settle or abandon the member, then finish. Today `repositories/sandbox/members.py` has the first two and `lifecycle.py` the third.
- **The caller still locks**, because the ways differ: a fence for the runner, `SKIP LOCKED` for expired leases. `end_turns` takes locked rows, any number of them, and writes in the order that `storage/__init__.py` documents.
- **Every path returns the turns it ended, and `after_turns` takes them.** It handles the waiting messages, the goal and the processes to close. A request runs it before it answers, because the page stops polling when it sees no next round. The reaper only wakes the loops that do the same, since sending a waiting message can call GitHub, and one slow owner would hold up every other lease. When it fails, that is logged and left to the sweeps. It never becomes the answer to the request, whose turn has ended.
- The transition tables in `domain/` stay, and so do the tests that compare them with the SQL. The table above becomes data beside them, and a test goes through every row.

### 3. Background work

**Today.** Eight queues have a similar life: claim a row that is due, do something outside the database, store the result, try again later. Each has its own columns, claim statement and backoff. The metrics say that a loop runs, and nothing says how much waits.

| Queue | Who holds it | Until | In this design |
|---|---|---|---|
| Compute operations | `worker_id`, `generation` | `lease_expires_at` | Yes |
| Sandbox deletions | `deletion_claim_token` | `deletion_claim_expires_at` | Yes |
| Goal wakeups | `lease_owner` | `lease_expires_at` | Yes |
| Announcements | `claim_token` | `claimed_at` and a fixed time | Yes |
| Environment runs | `host`, `lease_generation` | `lease_expires_at` | Figures only: a host claims them, with its slots |
| Snapshot deletions | `deletion_host` | `updated_at` and a fixed time | Figures only: the host that has the image claims them |
| Forks | `coordinator_token` | `coordinator_lease_expires_at` | Figures only: a request drives them, and the claim only recovers one |
| Messages sent now | `updated_at` is later than the request | `updated_at` and a fixed time | Figures only: the claim is one step of sending |

**The design.** Rows and their columns stay where they are. The first step is the figures, for all eight: how many wait, how long the oldest has been due, how many were given up. Then the four queues that the control plane works on itself share one fence, one backoff and one loop:

```python
GOAL_WAKEUPS = Queue(
    table="agent_goal_wakeups", holder="lease_owner", lease=Until("lease_expires_at"),
    due="state = 'pending' AND not_before <= NOW()", order="not_before, created_at",
    retry=Retry.from_settings("goals.wakeup"),   # first wait, longest wait, tries
    lanes=(Lane(workers=1),),
)
```

- `claim`, `renew`, `done` and `failed` are written once, each fenced by the holder. `done` takes a connection, so that a result and the row's new state are one transaction.
- A lease is a column that says until when, or one that says since when with a fixed time: announcements use `Since("claimed_at", minutes=...)`. So no column is added.
- Table names, columns and conditions are constants in the code and never input. A test checks that each queue's claim uses an index.
- A queue may give its own query for candidates. Compute keeps its long condition, which holds back a second operation on one server.
- A queue has lanes. Compute has four workers, one of them kept for work with a deadline, and a fifth for short reads, so a release that updates every server never holds up the rest.
- A loop wakes when something is put in a queue, and at the time the next row is due.

There is no single table of jobs. A deletion is a state of a sandbox, and constraints on that row protect it.

### 4. Wiring

**Today.** `bootstrap/lifespan.py` sets 36 names on `app.state`, which has no types. A listener that lacks a service has `None` there. Six more names are made on first use inside route modules, and others are globals of a module: the settings, the MCP host, the pools of connections to Sandbox Managers, the measurement writer and the relays' limits. A background loop is wired in three places, one of them a tuple of 23 names in shutdown order.

**The design.** Each listener has a frozen dataclass of what it has:

```python
@dataclass(frozen=True, slots=True)
class OwnerServices:
    storage: Storage
    owners: OwnerDirectory
    source_control: SourceControlRuntime
    hosts: HostClients
    signals: Signals
    outbound: Outbound
```

- A relay has a class of its own, without the fields it does not have, so no route checks for `None`.
- One stack closes what was opened, in reverse, and collects errors as the lifespan does now.
- A loop is one entry in a list: its name, its interval and what it needs. The list is one entry of the stack, since all loops are cancelled together before any is awaited, as today.
- `build_compute_runtime` works this way already and is the pattern.

Only one process may run the background loops today, and this does not change that.

### 5. The container

**Today.** `ChatSandboxManager` has 81 public methods. It is the Docker client, the installer of CLIs, the runtime of members and the place where other code finds things. The lowest class, `ContainerBackend`, imports the network guard, the Kata qualification and this manager. Docker is reached through two API clients and at least six places that start `docker`.

Two programs work on one container. The Sandbox Manager owns its life, and the runner's turn child resets the workspace, imports the source and prepares files through a manager of its own (`turn/group_reservation.py`). Locks and proofs of identity are held per process, so only the lease keeps the two apart. No race was found.

**The design, first half: three objects, each with one job.** Recommended.

| Object | Knows | Does not know |
|---|---|---|
| `Engine` | Docker and Kata: run, exec, copy, inspect, stop | Chats, members, CLIs |
| `Sandbox` | One group: its container, network, members, workspace, checkpoints | Which CLI speaks |
| `Session` | One member's live CLI process and its turns | How a container is made |

This removes most of the 27 upward imports of the containers layer and changes no behaviour.

**Second half: one owner.** An [open decision](#open-decisions). The Sandbox Manager alone would have an `Engine` for chats. The runner would prepare the source outside the sandbox as now, place it in a volume that both programs mount, and ask for it to be put in place with one fenced call. An import can be 64 GiB, so it cannot be the body of a call. The gain is a truthful picture and one holder of each lock. Before it is chosen, the volume needs rules:

- The Sandbox Manager makes a directory for each group and lease, and names it in its answer. The runner writes nowhere else.
- The Sandbox Manager deletes it when the call has placed it, when the lease is lost, and at its own start for what a crash left.
- It copies the files without following links and sets their owner, since another program wrote them.

It is a gain in security only if the runner also gives up the Docker socket, and `environment_tests.py` uses that too.

### 6. Requests to the outside

**Today.** The code that keeps a request away from private addresses, bounds the answer and checks certificates is in `mcp/` (`net_policy`, `http_body`, `tls`, `network_failure`). 17 modules outside `mcp/` import it from there, among them model connections, compute providers, source control and the client for hosts. 26 places build an HTTP client with their own limits.

**The design.** These modules move to `cloud_agent/outbound/`, in the foundation. A target is declared once, with its deadline and limits:

```python
MODEL_LIST = Target("model list", addresses=Addresses.PUBLIC, timeout_s=10, max_bytes=2 * MIB)
```

`addresses` has no default, so whoever adds a target has to choose between public addresses only, one configured service, and our own hosts. The two classes named `RelayLimits` become one.

The three relays stay three. They are about 4,500 lines, and most of it is what each protocol needs. Sharing how they read a body and apply their limits would save an estimated 300 to 450 lines.

### 7. An agent CLI

**Today.** Adding Antigravity changed 19 back-end files, four in the web app and the image. It is named in 28 files now, among them the container's models and eleven files of the web app.

**The design.** An agent CLI is one entry in the catalog and one package:

- `cloud_agent_shared/runtime_catalog.py` has every fact that both sides need: name, publisher, efforts, sign-in, terms, where its state is kept.
- `cloud_agent_host/runtimes/<cli>/` has what it does, and exports one `AgentCli`: launch, session, member steps, sign-in, plugins, failures. It is thin. What CLIs have in common is in a package for each protocol, such as `acp` and `http_bridge`, and the definition picks one.
- The web app gets the facts from the API. It keeps the picture and the words in its dictionary.

A test adds a made-up CLI and fails if any other file has to name it.

### The record of a turn

[One trajectory](https://github.com/HarvardMadSys/cloud-agent/pull/2909) is a further shared part and the largest. It is designed and under way, and nothing here changes it. It removes most of what is scattered in the web app: about 18 modules there read the same event list, each in its own way, and some repeat rules of the server.

## The web app

```text
app        routes
features   agents  settings  teams  usage  ...      each with one public entry
data       reads, cache, push                       one way to read and to refresh
domain     trajectory, jobs, models                 plain TypeScript, no React
ui         buttons, dialogs, tables
platform   API client, i18n, storage
```

- An ESLint rule holds the order, with a list of exceptions that only gets shorter, like the complexity ratchet.
- `features/agents` and `features/settings` import each other 75 times. What both need moves to `domain` and `data`.
- [The frontend plan](2026-12-20-frontend-refactor.md)'s Wave D moves pieces that both share, and goes first. Where the two name different folders, the order above decides.
- This waits for step 4 of the trajectory, which removes many of the files it would move.

## What stays

- **The two images and their boundary.** Neither imports the other.
- **Ports, repositories and the storage assembly**, and the tests that hold them.
- **`GroupLifecycleState`**, its admission table, `ExactContainer`, and one package per CLI.
- **The attempt fence** in `_sql/fences.py`. Seven statements still spell it by hand and should use it.
- **Background loops' supervision**, the periodic pass, the settings registry, the relays' credentials, the triggers that wake streams.
- **Names on the wire and in the database.**

## Rejected

| Idea | Why not |
|---|---|
| A new code base or new services | 97.7% of import pairs already follow the order, and 96.2% of those between two packages. The faults are in the rest and in what is written many times |
| One folder per feature, holding its API, flow, rules and SQL | MCP is in six packages and compute in nine, so it is tempting. It moves most files, conflicts with every open pull request, and removes no duplicate. The median change touches one area already |
| One table of jobs, or a workflow engine | Constraints on the rows would be lost, and a second system would need to be run |
| gRPC or generated clients | Both sides are Python in one repository. A shared value is enough |
| A dependency injection framework, an ORM | A dataclass does the first. The SQL is tuned by hand and tested |
| A unit of work for every flow | What must be in one transaction is the end of a turn, and part 2 gives it one owner |

## What it gives

- **Fewer faults of one kind**: a rule changed in one copy and not in the others. The end of a turn, the calls and the queues are where that can happen today.
- **Smaller changes, for some.** In the last month 315 changes touched the path of a turn, and 38 of them crossed four or more of its 15 parts. Calls and the CLI definition shorten those. The other changes gain little.
- **A backlog that can be seen.** The figures for the queues are new.
- **Speed is not the main reason.** Work starts on a wake-up instead of the next pass, and the runner's processes load less. The large gains in speed are in the trajectory's storage, measured there.

## Order of work

Each step is a few pull requests, leaves the product working and can be the last one.

| Step | What | Needs |
|---|---|---|
| 0 | **The order of locks in `release_claim`**: it takes the host's row before the group's, against the documented order. No deadlock was seen or proven | |
| 1 | **The map and its test**, with 104 exceptions, and the diagram in Code structure | |
| 2 | **Moves** that shorten the list, and folders for the host's 65 modules. One subject per pull request, no change of behaviour | 1 |
| 3 | **The end of a turn** | 0 |
| 4 | **Calls**: failure codes, then runner to Sandbox Manager, then host to control plane, then control plane to Sandbox Manager | 1 |
| 5 | **Background work**: the figures, then announcements, goal wakeups, sandbox deletions, compute | |
| 6 | **Wiring** and **requests to the outside** | 2 |
| 7 | **An agent CLI** | 2, 4 |
| 8 | **The container**, first half | 2 |
| 9 | **The web app's order** | Trajectory, step 4 |
| 10 | **The container**, second half, if chosen | 4, 8 |

Steps 0, 3 and 5 are independent of the others. Step 10 has the most risk, since it changes how each turn starts, so it is measured before and after with real containers.

Moves conflict with open pull requests. Each is made when few open ones touch its files, and an open pull request is never asked to wait.

## Open decisions

1. **Does the runner stop touching containers (step 10)?** Recommended only together with taking the Docker socket from the runner. Without it, the dashed line stays in the picture and the map lists it.
2. **Do old turns get a stored failure code?** Recommended: no. The two parsers stay for them.

## How this was measured

At `96063407b9`. Import pairs are pairs of first-party modules, whatever the number of names, and include imports inside functions and for types only. The test of step 1 prints these counts for each layer, so they can be taken again at any commit. Calls, queues and turn ends were counted by reading the code. Changes are the commits on `dev` since 2026-11-28. A second reviewer checked the design against the code; the corrections are in this text.

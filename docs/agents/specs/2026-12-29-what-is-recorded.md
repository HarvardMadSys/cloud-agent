# What the service records, and where

- **Date**: 2026-12-29.
- **Status**: Proposed. Nothing here is built.
- **Beside**: [One trajectory](2026-12-29-trajectory.md), which decides how a turn is recorded. This record decides what else is recorded, and what does not belong in a trajectory. [The stages of a turn's startup](2026-12-29-startup-stages.md) joins the two.

## Summary

Three questions, in this order, say where something is recorded. The first yes wins.

| Question | Place | What a reader can rely on |
|---|---|---|
| 1. Does it belong to one turn alone, and would the owner or a researcher read it there? | A span of the **trajectory** | Kept, and what was cut at a limit is marked. Holds the owner's text. The sandbox reports most of it and can forge it, so nothing is decided by it |
| 2. Will a person or the service rely on it later? | A row in a **table named for what it is** | Written by the control plane, in the transaction of the change where there is one |
| 3. Neither | A **log line**, and a metric if an alert or a graph reads it | May be lost, cut or expired. Holds no owner's text. Nothing is decided by it |

What the service decides by is a row in a table, even when it belongs to one turn. The trajectory may show it, and is never read for the decision.

**There is no observability component, and none is proposed.** Logs, metrics and alerts each have one place already. Two things are missing, and this design adds them:

- **The same ids on every log line.** Code that starts a piece of work names it once, and every line that the work causes has its ids.
- **A report from the host.** Its loops say whether they work, as the control plane's loops do.

## Which place

| To record | Place |
|---|---|
| A tool call, a request to a model, a stage of a turn's startup, a retry by the agent's CLI | Trajectory |
| The tokens an agent reported | Trajectory. The Usage pages add them up from there |
| A server drained, a sandbox deleted, a member removed, a refused sign-in | A history table |
| The tokens the model relay counted for a provided model, the days a sandbox ran | A usage table |
| How a deletion, a file restore or an environment run went | That operation's own table, while it runs and after |
| A process that the host found killed for lack of memory | `agent_sandbox_events`, as a host's report, because several chats can share a sandbox. The line in a turn is a span that names this row |
| A retry by the service itself, a slow query, a pass of a loop that failed | A log line |

- **A fact has one place.** A page that needs it elsewhere reads it there.
- **The trajectory's code and the logging code do not import each other.** The metrics may count rows of a turn's tables in their one read of the database, as they count turns today.

Three rows are less than their table promises, and stay so:

- **An audit row can be missing.** If `agent_admin_audit_log` cannot be written, the change goes through without it, and `agent_admin_audit_write_failures` counts it, which the Audit log shows.
- **An incident is a host's word.** `agent_sandbox_events` marks it with `source = 'host'`, and the sandbox can cause it. It is shown, and the next prompt tells the agent about it. The service decides nothing by it.
- **The days a sandbox ran** come from its host's heartbeat.

## What is wrong today

- **A turn cannot be followed through the logs.** Of about 640 log calls, about 185 name a job, an attempt, a conversation or a sandbox, and 8 name the attempt. Each call has to pass the ids itself, so most do not.
- **Some failures of the host's loops are not reported.** The control plane's loops report whether they work, through metrics and alerts. Most of the host's loops report nothing outside their log, and some do not log a failed pass either.
- **A server that dies while it drains is never marked offline.** Only one that is enrolling or online is. An offline server also leaves the metrics, so no alert can name it.
- **A host that fails every turn raises no alert.** Its queue is empty and its heartbeat is fresh.
- **Two processes log uvicorn's lines in another format.** The sandbox manager and the archive relay start uvicorn after setting up their logs, and uvicorn then replaces the setup for its own lines. In the text format no process adds a time to them.
- **A claim decides by the trajectory.** It counts how often a turn went back to the queue from the turn's events. The count belongs on the rows of its attempts.
- **"Trajectory" also names the history of a sandbox**, in `_record_trajectory_event` and in the admin API.

## The ids on every log line

```python
# cloud_agent_shared/log_context.py
class LogIds(TypedDict, total=False):
    job_id: str | None
    attempt_id: int | None
    thread_id: str | None
    sandbox_id: str | None

def bind(**ids: Unpack[LogIds]) -> ContextManager[None]: ...   # until the block ends
def add(**ids: Unpack[LogIds]) -> None: ...                    # for the rest of this request, or of a bind in it
def carry(function): ...                                       # for work on another thread
def bind_process(**ids: Unpack[LogIds]) -> None: ...           # for a process that serves one turn
class RequestLogContext: ...                                   # ASGI middleware, first on every listener
```

```python
with log_context.bind(sandbox_id=group.sandbox_id):
    logger.warning("sandbox_checkpoint_failed", extra={"error_type": name})
    # sandbox_id is on this line, and on every other line that this work causes
```

- **The names are those the log lines already have**, so a search that works today still works.
- **The list is closed**, and the type checker holds callers to it. There is no text in it and no owner.
- **The line's own id wins, then the context's, then the process's.** `None` adds nothing and hides nothing.
- **If a given id differs from the one held, the held ids that are not given again are dropped**, because they belong to other work. A missing id is acceptable, a wrong one is not. This holds wherever ids are joined: in `bind`, `add` and `bind_process`, for the process's ids with the context's, and for the context's with a line's own.
- **It is for logs only.** The trajectory and the tables have ids as columns, which their writers pass and the database checks. No code reads the context to decide anything.

A filter on the process's log handler adds the ids, so no call changes. The `asyncio` logger is left out: it reports a lost task when the garbage collector finds it, in whichever context that happens.

**One log setup.** The control plane and the host each have a nearly equal `configure_process_logging`. It becomes one function in `cloud_agent_shared/logging_utils.py`, beside the two formats, and takes the filter for URLs that each side has. It also takes over uvicorn's loggers in both formats, so access lines and unhandled errors get the ids and a time. The sandbox manager and the archive relay start uvicorn with `log_config=None`, because uvicorn would otherwise replace this setup after it was made. The text format will strip the newline at the end of uvicorn's error message, which would otherwise put the ids on the next line.

**The text format leaves out an id only if the message has the same id with the same value.** Today any `job_id=` in the message is enough, and an access line contains the caller's query string.

### In a request

`RequestLogContext` starts every request with an empty context, marked as a request's, and does not restore the old one, for two reasons:

- uvicorn starts a pipelined request in the context of the one before it, so ids would pass from one request to the next. This was reproduced with both of its HTTP parsers.
- uvicorn logs an unhandled error after the application has returned. A context that had been restored by then would leave that line without ids.

`add` puts ids in once they are known to belong to the caller: after the worker's token is verified, or after the store has confirmed that the caller may use the conversation. An id taken from the path before that would put a stranger's lines into the search for somebody else's conversation. Outside a request `add` does nothing, because on a pooled thread its ids would stay for the next piece of work. It is called in the route's own coroutine or in an asynchronous dependency: from a child task or a thread its ids do not come back.

Work that several requests share is logged under the request that started it.

### Between threads

`asyncio.to_thread` and new tasks take the context along. A new thread, an executor's `submit` and `map`, and `run_in_executor` do not.

- **Work that ends before its caller returns uses `carry`.** The function it returns may run many times and at once. Each run has the caller's ids, and the thread's own come back afterwards. `contextvars.copy_context().run` cannot do this: it refuses a second run at the same time.
- **A thread that outlives its caller starts empty** and binds only what lasts: the conversation and the sandbox, never the attempt. The threads of a resident agent process and of a terminal are such threads.
- **A turn's frames are read on two threads of their own** in the sandbox manager, `shared-turn-frames` and `shared-turn-events`. Both use `carry`.
- **No `bind` around a `yield`**, except in a context manager. The consumer's lines would get the generator's ids. A test over the source checks this, and that no `bind` is called without `with`.

### Between processes

| From | To | How the ids get there |
|---|---|---|
| Host service | A turn's process | It already receives the claimed turn. It calls `bind_process`, and again once it knows its sandbox |
| A turn's process, control plane | Sandbox manager | One header, `X-Agent-Log-Context`, set by their two clients for each request and read after the shared token is checked |
| A turn's process | Control plane | From the verified worker token, as today |
| Sandbox | The relays | From what the relay itself verified for the call |

Only the sandbox manager believes the header. Every other listener ignores it, because a sandbox or a browser could send any id. The header is at most 512 bytes. `attempt_id` is a whole number from 1 to 2^63 - 1, and every other id is 1 to 128 characters of `A-Z a-z 0-9 _ -`. Anything else in it, or a second header, drops the whole header, and the request goes on. It is read with `getlist`, since FastAPI's `Header()` returns the first of two and says nothing. `bind` and `add` hold ids to the same rule, and drop one that breaks it.

### The logs are personal data

They are today, and the ids make them easier to join. A conversation's id leads to its owner, through other log lines and on GitHub, where its branch is named after it. Erasing an account does not reach the logs. They end when Docker rotates them, or when whoever keeps them longer deletes them. The guide to erasing an account will say so.

### Cost

Measured with the repository's formatters on a shared machine, for a short line and four ids:

| Format | Time for one line | Length |
|---|---|---|
| JSON | 10.8 to 13.0 µs | 155 to 322 bytes |
| Text | 9.8 to 14.0 µs | 66 to 211 bytes |

Docker keeps five files of 100 MB for each service, so longer lines are kept for less time.

## The host reports its loops

A loop keeps its own schedule. It says where a pass begins and ends:

```python
while not self._stop.wait(self._sweep_interval_s):
    with self._loops.run("network_guard") as this_pass:
        if self.guard_network().unproven:
            this_pass.failed()
    with self._loops.run("lost_turns"):
        self.close_lost_turns()
```

A pass fails if it raises an `Exception`, which ends there, or if its work says so. A fault of one sandbox is logged and does not fail the pass; a fault of the whole host does. `guard_network` will say for this whether the host's rules were proved. A clean end is a success. `self._loops` holds the time of each loop's last success. The control plane's `domain/loop_passes.py` stays as it is, because it follows asyncio tasks.

**What it logs.** The first failed pass, a change of the error's type, every tenth minute with the number of failed passes, and the first success after a failure. It logs the types of the errors and the lines of code they came from. It never logs their messages, which can quote Docker or an archive provider.

**What it reports.** For each loop in its row below, started or not, the seconds since its last success, or that it had none since the process started. An age is safe between machines whose clocks disagree.

| Process | Loops |
|---|---|
| Runner | `claims` |
| Sandbox manager | `network_guard`, `lost_turns`, `idle_sweep`, `member_samples`, `run_recorder`, `checkpoint_retry`, `terminal_reaper`, `sign_in_reaper` |

- **Each of these passes at least once a minute when it has nothing to do**, so one limit of 15 minutes fits all. `checkpoint_retry` and `idle_sweep` handle sandboxes one after another, and one can take 12 minutes, so each sandbox they finish counts as a pass, whether or not its archive was stored: the report says that the loop works, and nothing about the archive. The download of runtimes passes less often, and its page already shows each failure. The heartbeat needs no report of its own.
- **`claims` succeeds** when a claimed turn's process accepted it, when none was waiting, and when the host is full or draining. It does not succeed while the host reports a `launch_error`, or while anything else holds it back, such as a runtime that failed its check.
- **A loop that ended because its process is stopping** counts as passing until the process is gone. Heartbeats go on until the last turn ends.
- **The names are one `Literal`** in `cloud_agent_shared`, so the type checker finds a wrong one.

**How it travels.** The sandbox manager's report is in the answer that the runner already reads for its heartbeat, and the heartbeat carries both. No port is opened on a host. The control plane keeps the reports in one column of the server's row, in the update that the heartbeat makes anyway:

- It stores its own time minus the age.
- A report changes only the loops it gives a valid age for, or says had no success. Any other loop keeps the time it had and so grows old, as all of a sandbox manager's do when it gives no answer. `/metrics` serves only names on the list, so a loop that no longer exists ends there.
- A loop without a success since its process started keeps the time it had, since a restart is not a success. One that never had a time gets the time of this first report.
- A name outside the list, or an age that is not a whole number from 0 to 2^31 - 1, is dropped. So is a boolean. The heartbeat is accepted, because a refused one would cost every chat on the host its lease. One bad number in `/metrics` would make every scrape fail.
- Enrolling again empties the column.

**What `/metrics` serves.** One new metric, for every server that has sent a heartbeat and was not disabled, whatever its state:

`cloud_agent_host_loop_last_success_timestamp_seconds{host,loop}`, where the loop `heartbeat` is the server's last heartbeat.

| New sample rule | Fires when |
|---|---|
| A silent host | The last heartbeat is older than 5 minutes, for 2 minutes. This also finds a server that died while it drained |
| A failing loop | Another loop's last success is older than 15 minutes, for 5 minutes, and the host is not silent |
| A failing host | At least five turns failed on one host in 30 minutes, and they are more than half of those that finished there. `cloud_agent_turns_finished_total` gains the label `host` for this. It is a warning. Its text says to look first whether other hosts fail too, which points to a model provider, and whether the turns are one chat's, which points to its model key |

The waits keep a control plane that was down for some minutes from calling every host silent when it returns. A comment on the second rule advises grouping by host, because one dead sandbox manager stops eight loops. Every server that the first read of the finished turns finds, or a later read adds, starts with 0 for each result, because `increase` does not count the value a series first appears with.

The webhook also reports a server that became offline, since it needs no Prometheus and Compose starts none. It is sent if the server is still offline at the next pass, and at most once in each reminder interval. One that died while it drained is found only by the metric.

## The queue keeps both of its rules

A first draft replaced the sample rule on the age of the oldest waiting turn with the webhook's `queue_alarm`. That was wrong. The age rule asks whether somebody has waited too long. `queue_alarm` asks what stops turns from starting, such as a server that is missing, outdated or short of storage. Its alarm for a queue that does not move without such a cause is silent on purpose while any turn runs. With 50 turns waiting for busy slots and one running, only the age rule fires. Both stay. The one change is that the monitor logs why it could not read the queue.

## The history tables stay apart

Merging these five was considered and is not proposed. They differ in what may happen to a row:

| Table | Who reads it | What ends a row |
|---|---|---|
| `agent_admin_audit_log` | Administrators | Nothing, erasing the account included |
| `agent_sandbox_events` | Administrators, the owner's usage, notices in Chat | Erasing the owner. A trigger refuses anything else |
| `agent_team_audit_events` | The team's owner, administrators | Not removed today |
| `agent_ssh_server_events` | Only the hourly limit, which counts it | Erasing the owner. A check is one row, which changes when the check ends |
| `agent_local_login_events` | Administrators | Erasing the account, or an administrator's purge |

One table would need all these rules at once, and no page needs them together. What changes is the name: the history of a sandbox stops being called a trajectory, in the code, the admin API and the page.

## The count of returned turns

A turn goes back to the queue when its sandbox manager could not serve it, and a claim gives up after a while. It counts those returns from the turn's `attempt_aborted` events today.

`agent_attempts` gains `release_reason`, which `release_claim` writes with `aborted`. A claim counts the turn's attempts with the reason `sandbox_manager_unavailable`, and measures from their `finished_at`. For an aborted attempt without a reason it reads the attempt's event, so turns queued during the upgrade, or released after a rollback, count as before. The event is still written. The queue's status reads the same column. The fallback goes in step 6 of the trajectory's plan, whose migration first copies the reasons still missing.

## What is not proposed

- **A service of its own for observability.** It would be one more thing to deploy and to secure, and it would hold nothing that the logs and `/metrics` cannot give to an existing tool.
- **A place to keep logs.** Finding a turn's lines still takes one `docker compose logs` for each service and machine. With `AGENT_LOG_FORMAT=json` and the ids, the lines are ready for whichever store an operator runs.
- **OpenTelemetry, for now.** It needs a collector to be of use, and it would not replace the ids: it adds its own, not the job's. Its spans could replace the profiler, which is the expensive part that we maintain ourselves. That is the question to ask when the profiler's future is decided.
- **One folder for logs, metrics and alerts.** Moving them would change about 70 files and give no caller anything.
- **An id for each HTTP request.** Nothing would show it, and it would join a browser's address to the account that signs in.

## Order of work

Each step is one pull request or a few. Steps 1, 2, 5, 6 and 7 do not wait for each other.

| Step | What | Shown to work by |
|---|---|---|
| 1 | **Every failed pass is logged.** The sandbox manager's loops and the queue monitor log a failed pass, and the runner's `print` calls become log lines | A pass that raises is logged by type, without its message, and the next step still runs |
| 2 | **The ids in the control plane**: `log_context`, the one log setup, every listener, and the sentence in the erasure guide | Two pipelined requests, an unhandled error in both formats, and a query string with a forged id each show the right ids |
| 3 | **The ids on the host**, with the header and the threads. One line for each attempt names its job, conversation, sandbox and host together. The troubleshooting guide says how to go from a turn to its logs | Two turns at once, and a second turn on the same agent process, never have each other's ids. A forged header changes no line. An unhandled error in the sandbox manager is logged in the process's own format, with its ids |
| 4 | **The host's loops**, from the pass to the sample rules. After step 1 | A loop whose every pass fails makes its rule fire, and a restart does not silence it |
| 5 | **Turns by host**, their rule, and the webhook for an offline server | A host that fails five of six turns makes the rule fire |
| 6 | **The name of a sandbox's history.** Its admin route is read only by the web app. The old address answers for tabs that were open before the upgrade | The page shows what it showed, and the old address gives the same answer |
| 7 | **The count of returned turns** | A turn is retried and given up exactly as before, also when it was queued before the upgrade |

[The stages of startup](2026-12-29-startup-stages.md) have their own order.

## Open questions

- **The profiler, once startup has left it.** It would time three operations: opening a terminal, listing files and opening a file. The metrics already time their requests, but not the stages inside them. Keeping it costs more than 10,000 lines with its page. Removing it takes figures away from Admin → Measurements, so this is the owner's decision.
- **Checkpoints that fail on a whole host.** Each failure is logged with its sandbox, and no figure adds them up by host, so an archive provider that refuses everything raises no alert of its own.
- **How long the history tables are kept.** Most have no limit today. That is a decision about privacy, and is not made here.

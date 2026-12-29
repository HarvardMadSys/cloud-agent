# What the service records, and where

- **Date**: 2026-12-29.
- **Status**: Proposed. Nothing here is built.
- **Beside**: the redesign of the trajectory ([#2909](https://github.com/HarvardMadSys/cloud-agent/pull/2909)), which decides how a turn is recorded. This record decides what else is recorded, and what does not belong in a trajectory.

## Summary

The service records four kinds of thing. Each has its own promise, so each has its own place.

| Kind | Question | Promise |
|---|---|---|
| **Trajectory** | What did the agent do in this turn? | Complete and kept. Holds the owner's text. Reported by the sandbox, so nothing is decided by it |
| **Journal** | Who changed what in the service? | Written by the control plane, with the change where there is one. May be acted on |
| **Usage** | How much was used, by whom, on which day? | Counted by the service itself. Shown, and limits nobody |
| **Telemetry** | Does the service work, and how fast? | May be lost, cut or expired. Holds no owner's text. Nothing is decided by it |

Telemetry is the observability component. It is a small package inside the service, not a service of its own. The trajectory is outside it: Chat is drawn from the trajectory and research reads it, so losing part of one is a fault of the product.

One new part joins them. A **scope** holds the ids of the work being done, is set once, and is added to every log line. From any turn, one search then finds what every process logged about it.

## Which one to use

| To record | Use | Because |
|---|---|---|
| A tool call, a model request, a stage of a turn's startup | Trajectory | It is part of one turn |
| A server drained, a sandbox deleted, a member removed | Journal | Somebody may ask who did it |
| Tokens the model relay counted for a provided model | Usage | It is an amount that adds up by day |
| A retry, a slow query, a pass of a loop that failed | Telemetry | Only an operator needs it, and only for a while |
| Where a running operation stands | None of these | It is the operation's own state, in its own table |

Two rules follow from the promises:

- **The trajectory and telemetry do not import each other.** The metrics may count rows of a turn's tables in their one read of the database, as they count turns today.
- **A fact has one place.** A page that needs it elsewhere reads it there.

## What there is today

| Kind | Where |
|---|---|
| Trajectory | `agent_job_events` and the tables that #2909 replaces |
| Journal | `agent_sandbox_events`, `agent_admin_audit_log` with its outcomes, `agent_team_audit_events`, `agent_ssh_server_events`, `agent_local_login_events` |
| Usage | `agent_operator_model_usage`, `agent_sandbox_usage_days` |
| Telemetry | The logs, `cloud_agent/metrics/`, `cloud_agent_shared/profiling/` with `agent_operation_measurements`, `agent_host_capacity_history`, and the alerts of `operational_health.py` and `deploy/monitoring/` |

These are the faults, as found by reading the code:

- **A turn cannot be followed through the logs.** Of 642 log calls, 184 name a job, an attempt, a conversation or a sandbox, and 8 name the attempt. Each call has to pass the ids itself, so most do not.
- **A turn's startup is described twice.** `turn/shared_live_attempt.py` marks each stage for the profiler and also writes its own events. The times of the stages exist only while an administrator has measurement turned on, so a slow start that has already happened cannot be explained.
- **The host's loops say nothing.** The control plane's loops report whether they work, through three metrics and three alerts. The host has no metrics. Three loops of the sandbox manager's supervisor drop an exception that leaves a pass, without a line or a count.
- **A server that goes offline leaves the metrics.** Only online and draining servers are listed, so its series end and no alert can name it.
- **Two rules decide whether the queue is stuck.** The webhook uses `queue_alarm`, which knows several causes and an adjustable wait. The Prometheus sample has a fixed limit on the age of a turn. They can disagree.
- **"Trajectory" also names the history of a sandbox**, in `_record_trajectory_event` and in the admin API.

## Scope

```python
@dataclass(frozen=True, slots=True, kw_only=True)
class Scope:                          # cloud_agent_shared/telemetry/scope.py
    job_id: str | None = None
    attempt_id: int | None = None
    thread_id: str | None = None
    sandbox_id: str | None = None
    request_id: str | None = None     # one HTTP request to one of our listeners

def bind(**ids) -> ContextManager[None]: ...     # adds ids until the block ends
def add(**ids) -> None: ...                      # adds ids for the rest of this request
def bind_process(**ids) -> None: ...             # for a process that serves one turn
def carry(function) -> Callable: ...             # keeps the caller's scope on another thread
```

Code that starts a piece of work binds its ids, and nothing below it passes them on for logging:

```python
with scope.bind(sandbox_id=group.sandbox_id):
    logger.warning("sandbox_checkpoint_failed", extra={"error_type": name})
    # ... sandbox_id=... is on the line, and on every other line of this work
```

**The names are those the log lines already have**, so a search that works today still works. An id that a line gives itself wins over the scope's. A filter on the process's log handler adds the scope, so both formats have it and no call changes.

**The fields are a closed list of ids.** There is no owner in it: the conversation leads to its owner in the database, for those who may read that. There is no text either.

**The scope is for telemetry only.** The journal and the trajectory have ids as columns, which their writers pass and the database checks. No code reads the scope to decide anything.

### Between threads

A `ContextVar` holds the scope. `asyncio.to_thread` and new tasks take it along. A plain `Thread` and `run_in_executor` do not, as a test on Python 3.13 confirmed. The sandbox manager uses `run_in_executor` in two places (`manager_api/calls.py` and `manager_api/shared_sessions.py`), and both will use `carry`. A long-lived thread binds the ids of each item it works on.

### Between processes

| From | To | How the ids get there |
|---|---|---|
| Host service | A turn's process | It already receives the claimed turn, and calls `bind_process` |
| A turn's process, control plane | Sandbox manager | One header, `X-Agent-Scope`, set by their two clients and read after the shared token is checked |
| A turn's process | Control plane | From the verified worker token and the route, as today |
| Sandbox | The relays | From what the relay itself verified for the call |
| Browser | Any listener | Only `request_id`, which the listener makes and answers with in `X-Agent-Request-Id` |

Only the sandbox manager believes the header. Every other listener ignores it, and the relays do not pass it on, because a sandbox or a browser could send any id. A header that cannot be read is dropped, and the request goes on.

### Cost

Measured with the repository's formatters on a shared machine, for a short line and four ids:

| Format | Time for one line | Length |
|---|---|---|
| JSON | 10.8 to 13.0 µs | 155 to 322 bytes |
| Text | 9.8 to 14.0 µs | 66 to 211 bytes |

Docker keeps five files of 100 MB for each service, so longer lines are kept for less time. A line whose message already names an id does not repeat it in the text format.

## Startup becomes part of the trajectory

A turn's startup is one `event` span named `startup`, from the claim to the prompt reaching the agent. These are the bounds of today's `attempt.startup` measurement. Its stages, such as `container_create` or `checkout`, are spans whose parent it is.

- **Every turn has them**, whether or not measurement is on.
- **A stage is one record**, written when it is over, so a turn gains a few dozen small records. A start that fails ends in the stage that failed.
- **The runner writes them all**, as the one writer of its attempt. The sandbox manager returns the stages of a call in its answer, as it does today for a measured one.
- **The Trajectory view shows them inside the setup step** and does not count them as steps.
- **Admin → Measurements reads startup from the spans.** Every figure it shows stays, and its switch is then for terminals and files.

After that the runner starts no measurement. Its delivery of measurements, their handover to the turn's process and the route that takes them in can go. The profiler keeps `terminal.open`, `files.list` and `files.open`, which the control plane starts and which belong to no turn.

This needs hosts that write records, step 5 of the trajectory's plan.

## The host reports its loops

One helper runs every loop of the host. It logs a pass that fails, with its traceback at first and then once per hour while it goes on, and notes when a pass last succeeded.

```python
run_passes("idle_sweep", every=interval, work=self.sweep, stop=self._stop)
```

The sandbox manager's loops travel in the answer the runner already reads for its heartbeat. The heartbeat carries both processes' loops, the control plane keeps the last report on the server's row, and `/metrics` serves it:

| Metric | Meaning |
|---|---|
| `cloud_agent_host_loop_last_success_timestamp_seconds{host,loop}` | When a pass last ended without a failure |
| `cloud_agent_host_loop_failures_total{host,loop}` | Failed passes since the host's process started |
| `cloud_agent_host_up{host}` | 1 for a server that is online or draining, 0 for one that is offline. One that is enrolling or was disabled has none |

- **No port is opened on a host.** The heartbeat is an authenticated channel that every host already has.
- **The names of loops are a closed list** in `cloud_agent_shared`. A name outside it is dropped, since a label holds nothing that a caller made up.
- **A report is the last word of its host.** When `cloud_agent_host_up` is 0 the loops' values are old, and their alert leaves that host out.
- The sample rules gain one alert for a host's loop and one for a host that is down.

## One rule for a stuck queue

`queue_alarm` stays the one place that decides. The monitor already asks it at every pass, in the process that serves the metrics, so `/metrics` serves its last answer without another query:

`cloud_agent_queue_alarm{alarm}`: 1 for the alarm that holds now.

The sample rule on the queue reads this metric. The age of the oldest turn stays as a graph. The webhook stays as well, because it needs no Prometheus, and Compose starts none.

## The journal keeps its tables

Merging the five tables was considered and is not proposed. They differ in what may happen to a row:

| Table | Who reads it | What ends a row |
|---|---|---|
| `agent_admin_audit_log` | Administrators | Nothing, erasing the account included |
| `agent_sandbox_events` | Administrators, the owner's usage, notices in Chat | Erasing the owner. A trigger refuses anything else |
| `agent_team_audit_events` | The team's owner, administrators | Not removed today |
| `agent_ssh_server_events` | The owner | Erasing the owner. A check is one row, which changes when the check ends, and the hourly limit counts it |
| `agent_local_login_events` | Administrators | Erasing the account, or an administrator's purge |

One table would need all these rules at once, and no page needs them together. If one ever does, it gets a reader over the tables. What changes is the name: the history of a sandbox stops being called a trajectory, in the code, the admin API and the page.

## Where the code goes

| Part | Place |
|---|---|
| The scope, and the two log formats | `cloud_agent_shared/telemetry/`, new. The formats move there from `cloud_agent_shared/logging_utils.py`, which only the two log setups import outside of tests |
| `get_logger` and the log setups | Where they are |
| The passes of a loop | The names and the report's form in `cloud_agent_shared/telemetry/`, the helper in the host |
| Metrics | `cloud_agent/metrics/`, where they are. Only the control plane ships the Prometheus client |
| Operation timings | `cloud_agent_shared/profiling/`, which moves under `telemetry/` when startup has left it |
| Alerts | `cloud_agent/deployment/operational_health.py` and `deploy/monitoring/`, where they are |

`tests/unit/test_import_boundary.py` gains the rule that `cloud_agent_shared/trajectory` and `cloud_agent_shared/telemetry` do not import each other.

## What is not proposed

- **A service of its own for observability.** It would be one more thing to deploy and to secure, and it would hold nothing that the logs and `/metrics` cannot give to an existing tool.
- **OpenTelemetry.** Its context, traces and exporter would replace the scope and the profiler. It needs a collector to be of use, and the trajectory, which is the trace that matters most here, has to stay in our own database. With the scope in place, a later change to it touches one module. This is worth asking again if the profiler needs more than its three operations.
- **A place to keep logs.** `AGENT_LOG_FORMAT=json` with the scope's ids is ready for whichever one an operator runs.
- **One clock for all kinds.** Each line and row has its writer's UTC time, and the trajectory has its own `TurnClock`. As today, only durations cross between machines.

## Order of work

Steps 1 to 4 do not wait for the trajectory or for each other. Each is one pull request.

1. **The scope**, on every log line of the control plane, the relays, the runner and the sandbox manager.
2. **The host's loops**, in the heartbeat, the metrics and the sample rules.
3. **One rule for a stuck queue.**
4. **The name of a sandbox's history.**
5. **Startup in the trajectory**, after step 5 of the trajectory's plan. Then the page of measurements reads it.
6. **The runner's part of the profiler goes**, and the rest moves under `telemetry/`.

How each is shown to work:

| Step | Test |
|---|---|
| 1 | A turn runs through the control plane, a turn's process and the sandbox manager. Every line that a request or a turn caused has its attempt or its request. Two turns at once never have each other's ids. A forged header changes no line |
| 2 | A loop whose every pass fails is reported as failing, and the alert's expression selects it |
| 3 | For each answer of `queue_alarm`, the metric and the webhook name the same alarm |
| 5 | For the same turn, the spans and the measurement agree on each stage, for as long as both exist |

## Open questions

- **Startup measurements already stored**: keep showing them beside the spans, or delete them once the page reads spans.
- **How long the journal is kept.** Most of it has no limit today. That is a decision about privacy, and is not made here.

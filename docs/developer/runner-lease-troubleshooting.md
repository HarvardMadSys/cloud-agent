# Runner lease failures

A retained sandbox can outlive the lease of the worker driving its turn. Start
from the attempt records and runner logs: a container that still exists does not
prove that its native session can safely continue.

## Lease timing and retries

| Setting | Default | Purpose |
| --- | --- | --- |
| Attempt lease | 120 seconds | Fences the worker's authority to write. |
| Heartbeat interval | 30 seconds | Renews that authority on a separate thread. |
| Heartbeat HTTP timeout | 10 seconds | Limits each renewal request. |
| Retry delay after heartbeat failure | 5 seconds | Retries while the current lease remains valid. |
| Agent execution timeout | 7,200 seconds | Limits the turn itself. |
| Ordinary control RPC timeout | 30 seconds | Default for other control requests. |

Renewal does not depend on model output, tool activity or progress events, so a
quiet call can span many lease periods. The first heartbeat goes out as soon as
the turn's process starts, because the lease runs from the claim. With repeated
ten-second read timeouts, retries start at 0, 15, 30 … 105 seconds, which leaves
chances to reconnect before a 120-second lease ends but guarantees nothing; an
outage longer than the remaining lease loses it. A successful heartbeat restores
the normal interval.

The runner stops the agent, so that it cannot write to the shared workspace
after the reaper has superseded the attempt, when:

- a heartbeat answers HTTP 409: the lease is gone for good;
- the control plane refuses the worker credential (HTTP 401, 403 or 404, which
  no retry changes);
- its last acknowledged renewal is a whole lease old.

A lease must therefore outlast one heartbeat interval plus one request timeout
(40 seconds): the **Move a turn after silence of** setting takes 41 seconds or more, and an
`AGENT_LEASE_TTL` outside its range is ignored in favour of the default. A
cancellation does not stop renewal; the lease is kept while the runner releases
or drains the turn.

## Diagnose from positive evidence

Tell a renewal timeout apart from an execution timeout, a cancellation or the
agent exiting. `lease_expired` proves only that the database saw no timely
renewal. Missing error events prove nothing: the outage that blocks renewal can
block error reporting too. Use these log records:

| Record | Evidence |
| --- | --- |
| `agent_attempt_claimed` | Job, attempt, worker and host identifiers. |
| `agent_attempt_placed` | Job, attempt, conversation, sandbox and host identifiers, once the sandbox is reserved. |
| `agent_control_failure` | Failed operation/stage, job ID, exception class and HTTP status when available. |
| `agent_heartbeat_retry` | Consecutive failures, time since the last acknowledgement (or heartbeat start), and next retry delay. |
| `agent_heartbeat_recovered` | Renewal succeeded after failures. |
| `supervisor_acquire_conflict` | The sandbox manager refused the turn's sandbox request with a conflict: job ID, the kind it named (`transition` for an operation in progress, `changed`, `busy` for one that lasts, `lease_lost`, or `unknown` when it named none), whether the runner asked again, whether a Stop or a lost lease cut the pause before asking short, and seconds since its first request. Only `transition` and `changed` are asked again, for up to 10 seconds from the first conflict. The sandbox manager's own `shared_acquire_conflict` record names the refusal. |
| `shared_acquire_unanswered` | Sandbox manager: the runner stopped waiting before its sandbox request was answered: chat and attempt. The lease the request took is released at once. |
| `shared_member_superseded_lease_released` | Sandbox manager: a chat's next turn ended a lease that an older one had left behind: chat, and the activation generations of both. |
| `shared_member_process_not_reused` | Sandbox manager: a chat's live agent process could not serve its next turn, so the turn starts a new one: chat, activation generation, and in `differs` the names of the launch fields that differ. The list is empty if none differs and the process took no further turn. |
| `shared_turn_interrupt_failed` | The runner's interrupt of a running turn did not reach the sandbox manager: job ID, why it interrupted (`stop`, `timeout` or `lease_lost`), exception class and HTTP status when available. After a Stop or a timeout it is sent again every 5 seconds until the turn ends or the 180-second drain does. |
| `agent_stop_interrupt_failed` | Control plane: the owner's Stop was recorded but the host's sandbox manager did not take the request to interrupt the turn: job ID, exception class and HTTP status when available. The runner still interrupts the turn once it hears of the Stop. |
| `supervisor_acquire_repeat_failed` | A repeated sandbox request failed with HTTP 503 (the sandbox manager was unreachable, or the request failed there): job ID, status and seconds since the first request. The turn goes back to the queue, as the conflict before it would have sent it. |

They carry no request URLs, tokens, response bodies or exception messages, and
the exception class and status are logged once per outage. Correlate them with
the attempt's `lease_owner`, `lease_expires_at` and event timestamps. Collect
runner and control-plane logs outside their containers: replacing a container
can delete its Docker logs.

An `attempt_superseded` event does not mean another attempt ran. A retained
session can become lost without a replacement, for example when activation
ownership was uncertain during preparation. The UI shows another attempt only
when its events exist.

## From a turn to its logs

Each line that a turn causes names the turn, as far as the process that logs it
knows it: `job_id`, `attempt_id`, `thread_id` (the conversation) and
`sandbox_id`. A line can lack an id. It never has the id of another turn.

1. Open the turn from its conversation in the admin pages. Under its title is its
   ID, which is its `job_id`. **Session** is its `thread_id`, and **Sandbox** and
   **Server** say where it ran last.
2. On that server, search the runner's log for the `job_id`. The record
   `agent_attempt_placed` names the job, attempt, conversation, sandbox and host
   of one attempt in one line. A turn that went back to the queue has one for
   each attempt that got a sandbox, on the server of that attempt.
3. Search each service below for the `job_id`. To see one attempt of the turn,
   search for its `attempt_id`: a request of the owner has none, because it is
   about the turn.

| Service | Where | What it logs of a turn |
| --- | --- | --- |
| `runner` | The turn's server | Its handover, all that its own process logs, and its end. |
| `sandbox-manager` | The turn's server | The requests of the turn's process, and what they did to the sandbox and the agent. |
| `control-plane` | The control plane | The requests of the turn's process and of its owner, and what the control plane did about it later. |
| `mcp-relay`, `github-relay`, `model-relay` | The control plane | The agent's calls. |

On the control plane, run this beside its Compose file, for each service. The
second command is for `AGENT_LOG_FORMAT=json`:

```bash
docker compose logs --no-log-prefix control-plane | grep -w job_id=ajob_0123456789abcdef
docker compose logs --no-log-prefix control-plane | jq -Rc 'fromjson? | objects | select(.job_id == "ajob_0123456789abcdef")'
```

On a server, find the container by its service first:

```bash
container=$(docker ps -q --filter label=com.docker.compose.service=sandbox-manager)
docker logs "$container" 2>&1 | grep -w job_id=ajob_0123456789abcdef
docker logs "$container" 2>&1 | jq -Rc 'fromjson? | objects | select(.job_id == "ajob_0123456789abcdef")'
```

A server that runs several deployments prints several containers: take the one
whose `docker inspect` names your Compose project. In the text format, an
access line also contains the address that its caller wrote, which can hold any
id. Only the fields after the status are the line's own.

Work that outlasts a turn names no turn, also while one runs: reading what the
agent's process writes, a terminal, archiving a stopped sandbox. Search for the
`thread_id` or the `sandbox_id` instead.

**When the log has rotated.** Docker keeps five files of 100 MB per service, and
deletes them all with their container, which a deployment can replace. The first
line of a log says how far it goes back:

```bash
docker logs "$container" 2>&1 | head -n 1
```

If it is later than the turn, these lines are gone. Look at the services that
log less, whose logs go back further. The database still has the turn's log,
the error it ended with, and the times and host of each attempt: the turn's
page shows them. To have the lines next time, ship the logs elsewhere
([Request logs](operations.md#the-edge-and-request-logs) says how).

## Reporting and acknowledgement failures

Uploads of the turn's log and the terminal `finish` request are independent: the
runner attempts `finish` even if uploads fail, and the reaper is the last
backstop.

The turn loop masks each event, reads it as records of the turn's log and queues
them. One sender thread posts the queue in order to
`POST /v1/agent/worker/jobs/<job>/records`, up to 1,000 records or 256 KiB per
request. Each streamed text (an answer's preview, Codex reasoning and command
output, OpenCode and Kilo reasoning) has a redactor of its own. It holds back an
ending that may begin a secret until the next piece, the end of that item or the
end of the attempt. What the control plane acts on, such as that the prompt was
handed over or that the turn waits for a sign-in, stands beside the records in
`turn`. Only the host says it: a record tells what the agent did, and nothing is
done because of one.

An upload is sent again whole **for as long as the lease holds**, on transport
failures and HTTP 408, 429, 500, 502, 503 and 504, with delays doubling from one
second to eight. It keeps its number, so the control plane stores it once. A
lease that runs out during the retries ends the turn, as a 409 does. Once a
renewal is answered, the control plane is back, and an upload that it still
refuses 60 seconds later fails the turn before it settles. The runner then goes
on to the next upload, which leaves a gap in the numbers. `finish` says which
number was the last. The control plane notes what is missing in the turn's log
as `records_lost`, and so it does a record that it cannot read or store. Past
4,000 queued records or 4 MiB the turn loop waits, so a CLI whose output cannot
be recorded stops being read. `finish`, the release and terminal suspend and
resume wait for the records queued before them.

A streaming turn therefore survives a control plane that is away for less than
what is left of its lease. A renewal goes out every 30 seconds, so with the
default lease of 120 seconds that is at least 75 seconds. For longer
interruptions, raise **Move a turn after silence of**. A turn whose server is gone then also takes
that much longer to be given up on. An agent whose model is reached through the
control plane also depends on how long it repeats a model request, which for
Codex is about 70 seconds.

The runner waits 180 seconds for the Agent CLI to start, or 960 when its plugin
packages are installed first. Ten seconds before that, the sandbox manager kills
a CLI that has not answered and reports why. A start that still waits then for
another call of the same chat, such as an earlier start, is refused as busy
(HTTP 409).

A failure in post-claim preparation, such as image inspection or manifest
validation, still attempts a terminal failure before heartbeat renewal stops,
unless the lease was rejected. A failed upload of the final
`shared_workspace_settled` notice does not fail a turn that the supervisor and
control plane both settled.

The control plane's admission and settlement receipts are retried **for as long
as the lease holds**, with ten-second timeouts and delays doubling from one
second to eight, which rides out a recreated control-plane container. A turn the
control plane admitted but never saw settle is marked LOST, even if the
supervisor settled it, unless the runner can still report it as an
[interrupted run](operations.md#interrupted-runs). Retries stop when the heartbeat loses the lease, or after
a whole lease of failures from a control plane that keeps renewing it; a failed
receipt never tears down a session the supervisor settled. Supervisor settlement
is repeated for one lease length while the sandbox manager does not answer in
time, and gets three attempts, five seconds apart, when it cannot be reached.
Only transport failures and HTTP 408, 502, 503 and 504 are retried; 409 and 410
are final. The prompt is sent exactly once, after its admission acknowledgement.

The requests a turn makes **before its prompt** are retried in the same way:
reserving the sandbox group and recording that it runs, suspending and resuming
terminals, reading uploads, opening the residency and recording the agent's
process. The control plane may carry out each of them twice. A Stop or a lost
lease ends the wait at once. When a whole lease of failures passes without an
answer, the runner abandons the activation and releases the turn back to the
queue with the reason `control_plane_unavailable`. It does the same when the
turn's log cannot be stored before admission. A release spends none of the
turn's retries, so the third attempt fails instead of going back again. An
outage longer than the lease still ends in the reaper, which marks the
conversation LOST if its activation was reserved.

A message whose **sandbox manager is away** before its prompt goes back to the
queue as well, with the reason `sandbox_manager_unavailable`: the connection was
refused or broke, the manager answered that it is stopping or still waits for
the archive policy, it restarted and no longer knows the turn's activation
(conflict `activation_unknown`), or a step failed or timed out and the manager's
health check gives no answer. Any other failure is the turn's own and is recorded. No host
claims the turn for 30 seconds, a wait that doubles with each of these
hand-backs up to four minutes. They count toward no other limit; 15 minutes
after the first one the turn fails. A pause of more than ten minutes between two
of them starts the 15 minutes again. The runner asks the health check before
each claim and claims nothing while it gets no answer; the host then reports a
launch error.

Repeating a settlement returns the recorded boundary for the same live attempt
and activation, without moving the workspace epoch or the native turn ordinal. A
sandbox manager restart loses its in-memory receipt, so an uncertain completion
across a restart fails closed.

The settlement also stores how the runner has decided that the turn ends
(`agent_jobs.settled_outcome`), in the words of the `finish` that follows it. If
the lease ends before that `finish` arrives, the reaper **ends the turn as the
settlement said**, so a turn whose agent completed it is not shown as failed, and
the chat keeps its context. The last events of the turn may be missing then:

- The report of a goal's round counts as unavailable, which pauses the goal.
- If a message was sent into the turn and no event says that the agent took it,
  the queue pauses and the message goes back into it. Its owner decides whether to
  send it again.

A Stop that nobody has answered still cancels the turn. The reaper fails the turn,
as before the outcome was stored, when a runner of an older release did not send
one, and when the database refuses it: `agent_settled_outcome_not_stored` in the
log says that the settlement was recorded without it, and
`agent_settled_outcome_refused` that the reaper could not apply it.

## Whether a turn that could not start is tried again

The runner says why the turn did not start, and **the control plane decides**
what becomes of it. `POST /v1/agent/worker/jobs/<job>/start-failed` names the
reason and changes nothing. If the answer is `goes_back`, the runner releases
the turn to the queue. Otherwise it finishes the turn as failed, with the
sentence that it wrote for the owner. The control plane logs each decision as
`agent_turn_start_failed`. The rules are in `domain/turn_endings.py`:

| Reason | The turn fails | Otherwise no host claims it for |
|---|---|---|
| `control_plane_unavailable`, `sandbox_manager_timeout`, `sandbox_stopped` | On the third attempt | 30 seconds |
| `sandbox_out_of_processes` | On the fifth attempt | 30 seconds |
| `sandbox_manager_unavailable` | 15 minutes after the first hand-back | 30 seconds, doubling up to four minutes |
| `sandbox_restore_failed`, `sandbox_checkpoint_invalid` | Once its checkpoint is given up | 30 seconds, and until the restore is due |
| `sandbox_busy`, `sandbox_disk_full`, `source_stopped`, `launch_failed` | Never | 30 seconds |
| `claim_failed`, `credential_unavailable` (the control plane gives its own claim back) | Never | 30 seconds |
| `host_not_online`, `fork_in_progress` (the control plane refuses the reservation) | Never | No time: a claim refuses the turn until the reason has passed |

Every attempt counts, whatever ended it, except those that were handed back for
`sandbox_manager_unavailable`. A runner that gets no decision uses the same rules
itself, as it did in the release before. The host service releases a turn that its
child never accepted (`launch_failed`) without the question.

A report of `failed` is refused with 503 when the turn's prompt was never sent and
its sandbox manager gives the control plane no answer. The turn is then left to
its lease, whose end returns it to the queue while it has attempts. So a turn can
go back once more after its 15 minutes.

## When a retained conversation can continue

A reported preparation failure **before admission** leaves the conversation
usable: the runner abandons the activation and reports a failed turn, and the
next message resumes the retained native session. That needs a known retained
container; a failure before its identity was recorded gives no such proof.

An admission request with no acknowledgement is different. The database may have
committed it although the prompt was never sent, so the membership records the
job as admitted. `abandon` and the release only apply to pre-admission turns
(`admitted_job_id IS NULL`). When the retries run out, the runner asks for both.
If the admission was not committed, the turn goes back to the queue. If it was,
the control plane refuses, the turn fails and the terminal transition marks that
context LOST. The runner never replays an unconfirmed admitted prompt.

Recovering after an expired activation or a killed runner would need a further
protocol: quarantine the member, fence the old runner's preparation commands and
sandbox manager token, verify the exact container and native turn boundary, then
resume the session or report it unrecoverable. A sandbox manager `busy=false` is
not enough, because workspace setup commands run outside its agent-turn
transport. Never requeue a turn just because its admission field is empty, clear
a lost flag, or replay an admitted prompt to repair what the UI shows.

Owners see plain-language messages for interrupted responses and unavailable
conversations; infrastructure details stay in API records and operator logs.
LOST memberships stay disabled.

## The safe release case: a child never accepted its turn

The host runs each turn in a child process. It releases a claim back to the
queue only when it can prove that the child never accepted the turn: the process
could not be created, the payload could not be delivered, or the child closed
its handover descriptor without accepting, for example after a failed read-only
Docker or network preflight. A silent child that is still alive is never
released. After acceptance, crashes, kills and lost acknowledgements belong to
the lease protocol, and the conversation may become lost rather than repeat the
turn.

The release is `POST /v1/agent/worker/jobs/<job>/release` with the turn's worker
token. The control plane requires the same running attempt and lease generation
**and** no membership that admitted the job. The database statement enforces
that, so a wrong host observation cannot requeue admitted work.

Consecutive launch failures stop claims on that host and back off. Heartbeats
report `launch_error`, which appears on the server's page under Admin → Servers.

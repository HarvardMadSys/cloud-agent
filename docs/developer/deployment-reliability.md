# Deployment failure checks and queue monitoring

Every activation must pass the exact-SHA readiness fence. The control-plane
wait allows 900 seconds (`SHARED_READY_TIMEOUT`) for cold host builds; host-local
checks keep a 120-second budget after the build. When an Actions deployment sets
`DEPLOY_PEER_JOB`, [`deploy/watch_peer.py`](../../deploy/watch_peer.py) watches
the peer host job in the current run attempt during the read-only readiness
wait. A failed or cancelled peer ends the wait and removes its one-off
container; if the Actions API is unavailable, the bounded wait continues. The
watcher never interrupts migrations or service replacement.

## Drain through both activations

A single-host rollout that must not interrupt work drains one named host through
a database-backed admission fence. The orchestrator runs on the control-plane
machine, outside the pool:

1. It reads the host's current owner token and `drain_fence_epoch` and asks the
   API to replace that pair with a fresh opaque owner token. The database
   accepts only if both are still current, and rotates the epoch on commit.
2. It waits until the host reports `draining` and `slots_used=0`, which counts
   turns, environment tests and prebuilds. A test or a prebuild holds its slot
   for at most 30 minutes. A claim committed just before the drain finishes; no
   later claim can commit while the host is draining.
3. It activates the host with the fence in place, then the control plane with
   `AGENT_DEPLOY_DRAINING_HOST` set to the host's enrollment name. The readiness
   check then accepts only that draining host, with zero occupied slots, the
   target deployment capability, a fresh heartbeat and a successful reverse
   sandbox manager probe, and rereads them after the network wait. If new-chat
   placement is pinned to another host, that host must be online at the target
   commit. Ordinary readiness accepts only online hosts.
4. It releases the fence with the same owner token, which puts the host back
   online.

Acquire and release retries are idempotent, even after a lost response. A
successor takes over only from the exact token and epoch it observed; an
operator action, a lifecycle, credential or placement change, or a competing
rollout rotates the epoch, and the stale request fails. The database refuses to
delete a host while its fence is active, so drain safety does not depend on
deployments being serialized or on operators leaving the row alone.

On cancellation or an uncertain result, fail closed: leave the host draining and
retry with the same owner. Queued work waits; a running turn is never killed or
replayed.

### Reaching the fence without a credential

The orchestrator can read the pool and hold the fence through the admin API
(`GET /admin/agent/runner-hosts`, `POST …/<host>/drain` and `…/undrain`), which
needs a [named admin token](local-accounts.md#admin-tokens) with the `deploy`
scope, or `ADMIN_TOKEN`, every use of which is recorded and alerted. On the
control-plane machine it can instead run the same
operations in the control-plane container, which already holds the database
credential, so the deployment needs no static administrator credential:

```bash
docker exec <project>-control-plane-1 python -m cloud_agent.deployment.host_fence snapshot
docker exec -i <project>-control-plane-1 python -m cloud_agent.deployment.host_fence drain <host> < acquire.json
docker exec -i <project>-control-plane-1 python -m cloud_agent.deployment.host_fence undrain <host> < release.json
```

`drain` and `undrain` read the API's request body on standard input, never as
arguments, which any process on the machine can read. Each command prints the
`GET /admin/agent/runner-hosts` document. A refusal prints
`{"status", "code", "detail"}` on standard error, with the status the API would
answer, and exits 2. The audit trail records `agent.runner_host.drain` and
`agent.runner_host.undrain` with the actor `service:deployment-drain`.

## Before stopping a serving runner

Source and artifact deployments resolve the candidate runner image through
Compose and run `cloud_agent_host.candidate_check` before stopping the old
runners. The candidate has no network, enrollment state, sandbox manager token
or live stack mounts besides the Docker socket. It creates and removes a
temporary guest on network `none`, checks kernel isolation and the guest
observer, and compares the **built image's** runtime and helper labels with its
pins. If it fails, the old readiness marker and runners stay in place. The new
runners, relays and sandbox manager must still pass their live checks before
`mark-ready`; a later failure uses the recorded-generation recovery path.

Before a source deployment builds the new host images, `sandbox_host.sh prepare`
gives each image that a serving runner or sandbox manager runs a second name,
`<project>-serving:<image id>`, and `activate` removes it once the new containers
pass their readiness check. The serving containers start helpers from their own image. Docker's
containerd image store can [forget an image whose name a build takes
over](https://github.com/moby/moby/issues/48907), and the sandbox manager's
[network check](operations.md#the-sandbox-network) would then fail and stop every
running sandbox. If `prepare` cannot keep an image, it stops before it builds. If
Docker has already lost the image, it warns and goes on, because replacing the
containers repairs that.

A source deployment that builds the sandbox image holds the image it replaces in
the same way, as `<sandbox repository>:<project>-serving-<short image id>`. Until
`activate`, the host starts each new chat from the image it read when it started.
An update that fails before `activate` leaves the images held, and the next update
that passes its readiness check releases them. Docker refuses to remove an image
that a container uses, so the image of an existing chat stays until an update after
its container is gone.

The stop signal drains the host service: it stops claiming and waits for each
turn child to finish its turn, without forwarding the signal to the children. A
turn that only [waits for its owner to sign
in](operations.md#bring-your-own-subscription) holds the drain too, for up to 15
minutes.

### Host runtime qualification

The host service runs the full Kata probe at startup, whenever the sandbox image
or the runtime epoch changes, and at least every 30 minutes; a Docker restart
also restarts the runner, which probes again. A failed qualification stops
claims, logs once and retries after five seconds, backing off up to five
minutes. Updating or malformed epoch evidence blocks acceptance (see
[Kata runtime qualification generation](../../ENVIRONMENT.md#kata-runtime-qualification-generation)).
Probe containers carry `org.freeinference.chat-probe-created`, so the sandbox
manager never adopts them as chats, and each probe removes abandoned probe
containers in its namespace that are over an hour old.

The host passes its verdict to each turn child. The child rereads the epoch,
declines during an update, probes for itself if the epoch changed, and checks
the host network before accepting the turn. Without an epoch, every turn runs
the full probe, as do deployment canaries.

### Network verification and startup work

The host service keeps the network guard verification from its startup check
fresh, renewing it between claims once it is 35 seconds old (or at a handover
once it is 45 seconds old), and passes it to each turn child. The child declines
the turn unless that verification is present and successful. A child that
starts after the guard's one-minute window logs
`network_guard_verification_aged_out` and installs and reads back the rules
itself. The sandbox manager verifies a group's bridge when it starts a turn
activation and returns `network_verified`, which the runner trusts for one
minute; terminals and workspace operations always check. The sandbox manager
also installs and reads back the rules before any group joins its bridge.

A new chat's repository is cloned and archived on the host while its container
starts; the `checkout` measurement includes the remaining clone wait
(`source_wait`) and import (`source_import`). Startup measurements cover claim
request through prompt dispatch, with qualification under `preflight`, and
exclude queue wait and model time. A host at capacity claims again as soon as a
turn's child exits or an environment test ends; failing that, it checks after a
second, or five seconds while an environment test holds one of its slots.

### Empty-queue waits and CI evidence

After an empty claim, the host calls `/v1/agent/worker/wait`, which returns when
Postgres reports queued, requeued or ended work for the host, or after two and a
half to five seconds, a length drawn at random for each wait; the host then
claims again. Work only one host can take, such as a retained chat's next turn,
or a new chat while new chats are pinned to one host, wakes that host. Work any
host may take, such as a new chat, wakes one waiting host: the one that would have
the most CPUs for each turn if it ran one more, and among equals the one whose wait
ends soonest. A host that has not reported its CPUs counts as having one. If the
woken host's claim finds nothing, the next waiting host is woken, until a claim
takes the work or every waiting host has claimed since; a woken host that has not
claimed within a second is passed over. A host that was woken for a turn another
host then took is woken after the others for a minute, or until it takes such a
turn, so a large host that is slow or paused does not hold up every new chat.
Changes the triggers cannot see, such as a moved placement pin or a finished Fork,
are still found within five seconds. A wait that fails costs the host the same two
and a half to five seconds before it claims again.

For reviewed `dev` commits that change the runner or sandbox image, or CI,
since the newest release, CI runs the candidate check on the real Kata host
before `CI Gate` permits a release, using uniquely tagged images and never the
deployed stack. Any other commit builds both images from the same repository
files as a release that passed it. The packages those builds download are not
pinned; a deployment's `prepare` runs the same check on the published images, on
its own host, before it drains anything. The workflow sends no pull request from
a fork to that machine, but a fork can edit the workflow; until the runner groups
are restricted, the machine's job-started hook is what refuses it
([Runners and forks](development.md#runners-and-forks)). A local Docker test is
not evidence that the Kata-host check passed: use the named CI job's result,
from the newest run that did not skip it.

## Detection after deployment

The main API runs one queue monitor; the MCP listener runs none. After two
consecutive observations a minute apart, it reports queue heads at least ten
minutes old:

| Event | Meaning |
| --- | --- |
| `execution_unconfigured` | The server signing key the control plane reads is empty, so every claim is refused and no turn can start, queued or not. It is also logged once, as an error, when the monitor starts, and shown on every admin page. The saved setting is the one read: a value only in `AGENT_CONTROL_TOKEN_SECRET` does not count, and the alert's `control_signing_key_in_environment` says when that is the case. Save it in Admin → Settings. |
| `queued_without_host` | Waiting work has no enrolled, fresh, compatible host, accounting for retained ownership and the new-chat placement pin. A turn of a `cold` sandbox counts any Host that restores, but not the Host it left while that one still holds its container. |
| `queue_not_starting` | Old queue heads remain, not counting those in `storage_low`, and no job is running, even if host heartbeats look healthy. |
| `queued_for_server_update` | Some of the waiting turns can only run on a host that is online and takes no turn until it is updated, because it refuses its new sandbox manager credential. `update_outstanding` counts them. The log and the notice in Admin name the hosts. Other hosts go on. |
| `queued_without_storage` | Some of the waiting turns need a new sandbox, for a new chat or a restore, and every host that could run them is below its [storage reserve](operations.md#how-full-is-the-sandbox-storage) or [short of memory](operations.md#when-a-server-runs-short-of-memory). `storage_low` counts them. Turns of sandboxes those hosts hold go on. |
| `sandbox_restore_failing` | Restores of at least one `cold` sandbox that a turn waits for have failed three times or more. `restore_failing` counts these sandboxes. The queue goes on; see [Restores on another host](operations.md#restoring-a-removed-hosts-sandboxes). |
| `queued_for_removed_host` | At least one waiting turn belongs to a chat whose sandbox is on a host that was removed before the sandbox was saved. `host_removed` counts these turns, and no other count includes them. The admin console and the log line (`removed_servers`) name the hosts. Such a turn starts only if that host is enrolled again, and its owner is told so. Other alarms are reported first. |
| `queue_health_unavailable` | Repeated database observations failed. |
| `queue_recovered` | A reported problem cleared. |
| `sandbox_restore_not_waited_for` | `sandbox_restore_failing` ended: no turn waits for such a sandbox any more. A restore worked, its checkpoint was found invalid, or the waiting messages were cancelled. In the last case the sandbox is still `cold`, and its page still shows the failed restores. |
| `removed_host_not_waited_for` | `queued_for_removed_host` ended: no turn waits for a removed host any more. The host was enrolled again, or the waiting messages were cancelled. |

Follow-ups waiting behind an earlier turn are excluded, and occupied slots with
running work are normal backpressure. So is a turn held back by its user's limit
on [running turns](operations.md#running-turns-per-user): it waits for the
user's own turns, and counts only once the user has been below the limit for ten
minutes. A turn waiting for the next try of a failed restore is left out the same
way unless no host can run it. The limit hides no turn that lacks a host: `queued_without_host` reports
one that no host can run as soon as the turn is ten minutes old, whatever else
its user runs. The monitor only reports: it never claims jobs, restarts hosts,
changes scheduling or relaxes isolation. A dead API cannot monitor itself, so
keep external process and HTTP monitoring.

Events are always logged. For notifications, set **Webhook** in
Admin → Settings → Alerts and logs (initially `AGENT_ALERT_WEBHOOK_URL`) to a receiver
you own; the alert timings are under Advanced there. Queue alerts send JSON with
`text`, `event`, `deployment_sha` and aggregate `queue` counts, never prompts,
repository names, job IDs, credentials or logs; chat providers may need an
adapter. The receiver must be on a public address: a URL whose host resolves to
loopback, a private or link-local network, the cloud metadata service or a block
in `AGENT_EGRESS_PROTECTED_CIDRS` is refused when it is saved and before every
delivery, and each delivery connects only to the addresses just checked.
Redirects are refused, a delivery fails after 30 seconds in all, and a failed one
is logged with the reason but without the URL and does not affect requests.
Notifications follow state changes, repeat at most every 30 minutes while
unchanged, and retry a failed delivery the next minute.
Deployment-workflow alerts belong to the downstream distribution.

`POST /admin/agent/settings/test-alert` sends one test message (`event` is
`test_alert`) to the saved URL in the same way and answers in words what came
back: whether it was delivered, the HTTP status, or why nothing arrived. It
neither replaces nor delays another notification. The Audit log records it with
that answer; a test whose control plane stops before the answer has no record. A
deployment sends at most 5 in each ten-minute period and 30 in each day, UTC.

### A server that goes offline

A host that has sent no heartbeat for 90 seconds is marked `offline` and logged
as `agent_hosts_offline`. If the next check, 30 seconds later, still finds it
offline, the alert webhook receives the event `host_offline` with the host's
name in `details`. Each time a host goes offline is reported once, and a host at
most once in the time that **Remind every** sets: one that goes offline again
sooner is reported when that time ends, if it is offline then. A failed delivery
is tried again at the next check. If the control plane restarts between the two
checks, the event is not sent.

These hosts send no event:

- one that an administrator disabled or removed;
- one whose server its provider ended during a release, or an autoscaled server
  past the end of its lease. While a release still waits, the host is reported
  like any other, also when the release has stopped its runner and then cannot
  go on;
- one that a [move to another server](operations-compute.md#automatic-cloudlab-node-replacement)
  has stopped. If the move fails then, `compute_rotation_failed` says so;
- one that was draining when its heartbeats ended. It stays `draining` and is
  never marked `offline`.

### An empty signing key

The control plane starts without a server signing key, and an
administrator can clear it while turns run. Until one is saved, nothing it signs
can be verified, and every request that needs it is refused:

- Worker requests of running turns, and the MCP, model and GitHub relays, answer
  503 with `Retry-After`. A runner retries an upload of the turn's log for up to
  60 seconds and its lease renewal until the lease runs out, 120 seconds by default after the
  last one. If the same key is saved again before either ends, the turn goes on;
  otherwise it ends as failed or lost.
- Host requests answer 503 with `Retry-After`. A host gets no work, but keeps
  sending heartbeats and claims. When the same key is saved again, it takes work
  within about a minute, without a restart. An environment test or build that
  was running is cancelled if one of its reports is refused.
- Registering a host answers 503 and does not spend the enrollment token.

Saving a different key is a replacement: running turns end at their next
heartbeat, and every host must be set up again.

## Readiness and background loops

`GET /healthz` answers 200 while the API process serves requests. `GET /readyz`
also checks what the control plane needs to do its work, and answers 503 when a
check fails, or 200 when none does:

| `failed` contains | Meaning |
| --- | --- |
| `database` | The database gave no answer within two seconds, the wait for a free connection of the API's pool included. |
| `background_loops` | `reaper_task` (ends the attempts of hosts that went away), `settings_task` (applies saved settings to this process) or `account_access_task` (stops the work of an owner whose access ended) is not running, crashed more than once in a row and has not yet run for five minutes since, or runs without a successful pass for longer than [its limit](#loops-that-run-and-fail). |
| `execution` | The server signing key is empty, so every claim is refused and no turn can start. The log event `agent_not_ready` names it, and the alert `execution_unconfigured` says where to save it. This holds however the deployment was rolled out, `deploy.sh` or not. |

```json
{"status": "unavailable", "failed": ["database"]}
```

Point external monitoring at it, and alert after a few failures in a row: a
restarting loop or a busy pool can fail one check. Through the edge its path is
`/api/readyz`. It needs no credential, names only the check, and asks the
database at most once a second however many callers there are. The log event
`agent_not_ready` names the loops, `stopped_loops` or `failing_loops`. A single
crash fails the check only until the loop restarts, a second later.

Use `/readyz` to tell a person. Do not restart the API when it fails: a restart
does not repair a database or a failing loop, and a crashed loop is restarted
without it. Do not let a load balancer stop sending requests on it either: open
chats, sign-in and the hosts' reports are still served while a background loop
fails. Nothing in this repository's deployment does either. The edge routes
without asking, and Compose has no health check on the control plane.
`deploy.sh` waits on `/healthz`: the API does not start without its database,
and the first answer after a start comes before the loops have done a pass.

Every listener restarts a background loop that crashes, after 1 second and then
twice as long for each crash in a row, up to 60 seconds. A loop that ran for
five minutes before it crashed starts again at 1 second. Each crash is logged as
`agent_background_task_failed` with its traceback and each restart as
`agent_background_task_restarted`. The alert webhook described above receives
the event `background_loop_failed` with the loop's name in `details`, and never
the error. Each process sends it for a loop at most once in the time that
**Remind every** sets. A loop that keeps crashing needs its cause fixed: read the
traceback.

### Loops that run and fail

Most loops log a failed pass and go on, so they never crash. Each therefore
records when a pass last ended without a failure, and the metric
`cloud_agent_background_loop_last_success_timestamp_seconds` reports it. The
three loops that `/readyz` checks may run this long without a successful pass:

| Loop | One pass every | Limit |
| --- | --- | --- |
| `settings_task` | 5 seconds | 5 minutes |
| `reaper_task` | 30 seconds | 10 minutes |
| `account_access_task` | 30 seconds | 10 minutes |

A pass of the reaper is five steps, and counts as successful when none of them
failed. A single attempt or account that cannot be handled is logged and does
not fail the pass. The time starts when the process does, so one that has just
started is ready. Time in which the process did not run, such as while its
virtual machine was paused, does not count.

One read of the settings ends after 30 seconds and one step of the reaper after
60, so a slow database can delay these loops and not stop them. When the
database machine disappears without closing its connections, the API process and
the relays replace a quiet connection after about a minute without an answer,
and the one of a pass that ran out of time within 10 seconds. A statement that
never reached the database, in work without a time limit, waits until the kernel
gives up, on Linux up to about 15 minutes.

### The loops of a host

A host's runner and sandbox manager work in loops too. After a failed pass a loop
goes on with the next one. Each heartbeat reports the seconds since each loop's
last success, and the control plane keeps the times, by its own clock. Each loop
passes at least once a minute when it has nothing to do.

| Loop | Process | What waits while it fails |
| --- | --- | --- |
| `claims` | Runner | New turns. It succeeds when a turn's process accepted the turn, when no turn waited, and when the host is full, but not while the host reports why it claims nothing. A draining host always succeeds. |
| `network_guard` | Sandbox manager | The check of the host's network rules between turns. |
| `lost_turns` | Sandbox manager | Ending turns whose connection to the runner was lost. |
| `idle_sweep` | Sandbox manager | Stopping idle sandboxes, so their memory stays in use. |
| `member_samples` | Sandbox manager | Measuring the running chats. It fails when none of them can be measured. With one running chat, it cannot tell a sandbox that does not answer from a fault of the host. |
| `run_recorder` | Sandbox manager | Noting on disk what a running sandbox's next checkpoint must cover, without which another host cannot take the sandbox over if this sandbox manager is killed. It fails when nothing can be noted. |
| `checkpoint_retry` | Sandbox manager | Taking the checkpoints that could not be taken when their sandbox stopped. One that fails again is reported on its sandbox and does not count here. |
| `terminal_reaper` | Sandbox manager | Closing terminals that nobody uses. |
| `sign_in_reaper` | Sandbox manager | Removing the containers of sign-ins that ended. |

A failed pass is logged as `host_loop_failed` with `loop` and `failed_passes`, the
number of failed passes since the last logged success. A pass that ended with an
error adds `error_type` and `errors`, the types of the errors and the lines of
code they came from, without their messages, which can quote Docker or the archive
provider. Any other failed pass adds `reason`. The first failure is logged, then a
change of its cause, then one record every ten minutes. The first success after a
failure is logged as `host_loop_recovered`. A loop that fails and succeeds in turn
writes the same record at most once a minute.

For `claims`, `reason` is one of these:

| `reason` | Meaning |
| --- | --- |
| `launch_error` | The host reports why it claims nothing, and the Servers page shows it. After several turns in a row did not start, this ends with the next turn that starts, so a host that has nothing to do keeps it. |
| `runtime_unqualified` | The [check of the runtime](#host-runtime-qualification) failed. |
| `deployment_not_ready` | The checks of a deployment have not passed yet. One record during a deployment is normal. |
| `sandbox_manager_away` | The sandbox manager did not answer, or does not serve chats yet. |
| `control_plane_unreachable`, `claim_refused`, `claim_failed` | The control plane gave no answer, refused the claim, or answered with something the runner cannot use. The runner's log has the details. |
| `turn_not_accepted` | A claimed turn's process did not take the turn. |

For `network_guard`, `host_rules` means that the host could not show its network
rules, and `running_sandboxes` that its running sandboxes could not be listed.

A host also claims nothing until its sandbox manager has confirmed the archive
settings. A failed confirmation is logged as
`agent_sandbox_archive_settings_apply_failed`.

A loop without a success since its process started keeps the time it had, since a
restart is not a success. If the sandbox manager does not answer, its loops keep
their times too, and the runner claims nothing, so all nine grow old together. A
runner that is stopping reports its loop as passing until its last turn has ended.

## Metrics

The control-plane API process serves metrics in Prometheus's text format at
`/metrics` on port 9464, a listener of its own beside the API's port 8000. The
API has no route for them, the edge forwards only to port 8000, and Compose
publishes 9464 nowhere, so only a container on the control plane's Compose
network (`cloud-agent`, or `AGENT_NETWORK_NAME`) can scrape it.

The MCP, GitHub and model relays are separate processes, and each serves its
own request and database pool metrics the same way, on port 9464 of its own
container. The hosts' tunnels forward only to the relays' own ports, so no
sandbox reaches 9464. If your Compose override attaches a relay's container to
a network that sandboxes share, set its command back to the application without
metrics, as `deploy/local/docker-compose.yml` does for the MCP relay:
`create_mcp_app`, `create_github_relay_app` or `create_model_relay_app`.

**Keep it private.** No listener asks for a credential, and the API's answer
names your Hosts and shows how busy they are and how many of their turns fail.
Never publish the port on a public address or add it to a proxy. No label holds an account, task, repository name
or raw path, or anything else a user supplies.

To scrape them, run Prometheus on that network, with one job for each process:

```yaml
scrape_configs:
  - job_name: cloud-agent
    static_configs:
      - targets: ["control-plane:9464"]
  - job_name: cloud-agent-mcp-relay
    static_configs:
      - targets: ["mcp-relay:9464"]
  - job_name: cloud-agent-model-relay
    static_configs:
      - targets: ["model-relay:9464"]
  # Only with the github-relay profile.
  - job_name: cloud-agent-github-relay
    static_configs:
      - targets: ["github-relay:9464"]
```

The metric names are the same in every process, so select or group by `job`.

A Prometheus that runs on the machine but outside Docker needs the port on
loopback. Add it in your own Compose override:

```yaml
services:
  control-plane:
    ports:
      - "127.0.0.1:9464:9464"
```

A relay needs the same, with another port of the machine for each, such as
`127.0.0.1:9465:9464`.

| Metric | Meaning |
| --- | --- |
| `cloud_agent_queued_turns` | Queued turns that wait for a Host. A turn behind an unfinished one of its own chat is not counted, nor is one that only a removed host could run (`queued_for_removed_host`). Of a user with a limit on [running turns](operations.md#running-turns-per-user), only as many turns count as the limit lets start. |
| `cloud_agent_oldest_queued_turn_age_seconds` | How long the turn that has waited longest for a Host has waited; 0 when none waits. A wait begins no earlier than when the turn's user was last at their limit on running turns. |
| `cloud_agent_turn_start_wait_seconds` | Histogram: from when a turn could start (it was sent, the turn before it ended, or its user was last at their limit on running turns, whichever is latest) to when a Host first took it. |
| `cloud_agent_turns_finished_total{result,host}` | Turns that ended as `succeeded`, `failed` or `cancelled`, by the Host of their last attempt. `host` is empty for a turn that ended without an attempt, or after its Host was deleted. Sum over `host` for the whole deployment. |
| `cloud_agent_host_slots_total{host}`, `cloud_agent_host_slots_used{host}` | The slots each Host may fill, and those filled, environment runs included. Only `online` and `draining` Hosts are listed, and a draining one takes no new turns. |
| `cloud_agent_host_loop_last_success_timestamp_seconds{host,loop}` | When a pass of a [host's loop](#the-loops-of-a-host) last succeeded, in seconds since 1970. The loop `heartbeat` is the Host's last heartbeat. Every Host that has sent a heartbeat and is not disabled is listed, offline ones too. |
| `cloud_agent_http_requests_total{route,method,status_class}` | The process's requests by route template, method and status class (`2xx`). Requests that no route matched share `unmatched`. An upload its client abandoned counts as `client_disconnect` if no response had begun, and never as `5xx`; an abandoned upload counts as `4xx` if the process was reading a whole JSON body. A streamed answer counts by the status it began with, also when its client stops reading. The GitHub and model relays have one route for everything they forward, `/{path:path}`; a model request whose caller leaves before the provider answers counts as `4xx`. |
| `cloud_agent_http_request_duration_seconds{route,method}` | Histogram: the time until the response starts, for requests that got one, so an event stream counts as fast however long it stays open. Hosts' long polls wait on purpose. |
| `cloud_agent_db_pool_connections_in_use`, `cloud_agent_db_pool_connections_max` | The process's database connections taken, and how many there can be. |
| `cloud_agent_db_pool_acquire_wait_seconds` | Histogram: how long callers waited for a connection. |
| `cloud_agent_background_loop_up{loop}` | 1 while a [background loop](#readiness-and-background-loops) runs; 0 when it stopped, waits to be restarted, or crashed more than once in a row and has not yet run for five minutes since. |
| `cloud_agent_background_loop_restarts_total{loop}` | How often a loop was started again after a crash. |
| `cloud_agent_background_loop_last_success_timestamp_seconds{loop}` | When a pass of the loop last ended without a failure, in seconds since 1970, or when the loop was first started if none has. |
| `cloud_agent_background_queue_waiting{queue}` | Work in a [background queue](#background-queues) that nobody has taken up, due now or later. |
| `cloud_agent_background_queue_oldest_due_age_seconds{queue}` | Age of the oldest due work, which can include time when something else held it back; 0 when none is due. |
| `cloud_agent_background_queue_given_up{queue}` | Work of the queue that is not tried again unless a person asks for it. |
| `cloud_agent_github_relay_certificate_end_timestamp_seconds` | When the certificate that the GitHub relay serves ends, in seconds since 1970. Only that relay has it. |

The queue, turn and Host values come from one database read, at most every 10
seconds and only while something scrapes. When the read fails or takes over 5
seconds, the scrape still answers, without the queue and Host values. Alert on
`absent(cloud_agent_queued_turns)` too, since an alert on a missing value never
fires.

The values of the [background queues](#background-queues) come from a second read,
which runs beside the first and may take 3 seconds. When it fails, only these
values are missing. An empty queue reports 0, so a scrape without them means that
this read failed or took too long, and says nothing about the queues. The control
plane logs `background_queues_read_failed` when that begins. Alert on
`absent(cloud_agent_background_queue_waiting)` as well.

When a user was at their limit is worked out from when their turns ran and the
limit they have now, since earlier limits are not recorded. After a limit is
changed, the waits that began before the change can be too long or too short. A
turn that was handed back before its agent started did not run.

While a user is at their limit, the queue values leave out all their waiting
turns, also one that no Host can run, such as a follow-up whose Host is gone. The
queue monitor reports that one as `queued_without_host`
([above](#detection-after-deployment)), so set its webhook as well.

The loop values list only the loops the API process started, and need no
database. A loop that logs a failed pass and goes on counts as running, and only
the time of its last success shows the failures. The listener opens when the API has finished starting and closes before the loops
stop, so a scrape during a restart fails instead of showing loops as down. The
relays run a few loops of their own, which no metric reports: a crash of one is
in the relay's log and goes to the alert webhook.

Counters and histograms start from zero when their process restarts, which `rate()`
and `increase()` allow for. Turn counts come from comparing one read with the
next, so they miss a turn that ended between the last scrape of one process and
the first of the next, and a turn deleted before a scrape saw it end. After more
than an hour without a scrape they also miss turns that both began and ended
more than an hour before the next one.

`increase()` does not count the value that a series first appears with. The
counts of a new Host are therefore 0 in the first scrape that shows them, and a
turn that ended there before that scrape is counted in the next one.

The relays serve only the `cloud_agent_http_*` and `cloud_agent_db_pool_*`
metrics, and the GitHub relay the end of its certificate. The queue, turn and
Host values describe the whole deployment and, like the background loop values,
come from the API process alone, so nothing is counted twice. The GitHub and model
relays pass answers through, so their status classes and times are largely
GitHub's and the model providers' own.

### Background queues

Besides turns, eight kinds of work wait in the database until a pass of the control
plane, a host or a request takes them. Work is due when it would be taken now.

| `queue` | What waits | What was given up |
| --- | --- | --- |
| `compute_operations` | An operation on a server, such as adding, updating or releasing it. While another operation holds the server, it is not due. | One that ended as `blocked`, `failed` or `unknown`. |
| `sandbox_deletions` | The deletion of a stopped sandbox, with its archive. | One that failed, used up its eight tries or its 24 hours, or whose sandbox changed after the request. For some sandboxes of deleted chats the control plane asks again by itself. |
| `goal_wakeups` | The decision on the next round of a goal. While the goal's owner is at the limit on [queued turns](operations.md#queued-turns-per-user), it is not due. | A goal that was paused because its next round could not be scheduled. |
| `announcements` | Mail that an administrator sends to many accounts. Nothing takes it while no mail provider is configured. | Mail that the provider accepted for nobody. |
| `environment_runs` | A test of an environment, or a build of its snapshot. | One that failed after ten claims. |
| `snapshot_deletions` | A stored snapshot that a host has to delete. | None: it is tried until a host confirms it. |
| `forks` | A Fork whose request stopped before the end. | A Fork that no request goes on with. Its host or the control plane ends it, and the owner can fork again. |
| `messages_sent_now` | A message sent into a running turn that the turn's host does not have yet. | None: it goes back to the chat's own queue. |

Work that somebody holds under a claim that has not run out does not wait and is not
due. Such work is in none of the three values, except a Fork: it counts as given up as
soon as that is decided, also while the request that decided it still holds it.

The age counts from the time the work itself names: its schedule, its next try, or
the end of the last claim. Work that something else held back can therefore show a
long age for the short time until it is taken.

Finished rows are kept, so a failed environment run or announcement stays in
`cloud_agent_background_queue_given_up`. To hear of new ones, alert on
`delta(cloud_agent_background_queue_given_up[1h]) > 0`.

## Sample dashboard and alerts

`deploy/monitoring/` holds two samples for the Prometheus metrics of the control
plane and its relays. Copy them and adapt the copies; no deployment script loads them, and
Compose starts no Prometheus or Grafana.

| File | Use |
| --- | --- |
| [`prometheus-alerts.yml`](../../deploy/monitoring/prometheus-alerts.yml) | List it under `rule_files` in your Prometheus configuration. A comment above each rule explains its limits. |
| [`grafana-dashboard.json`](../../deploy/monitoring/grafana-dashboard.json) | Import it in Grafana, then pick your Prometheus data source, the job of the API or of one relay, and the node exporter's job at the top. For a relay, the panels on turns, hosts and background loops stay empty. |

The rules expect these names for the scrape jobs:

- `cloud-agent` scrapes the API process, `control-plane:9464`.
- `cloud-agent-node` scrapes the standard
  [node exporter](https://github.com/prometheus/node_exporter) on every host and
  on the database machine. The disk alerts and the disk panel need it. Keep its
  port private too.

The relays' jobs are optional, under any other names, such as those above. The
alert on the end of the GitHub relay's certificate needs that relay's job.

Before you rely on the alerts:

1. Run `promtool check rules prometheus-alerts.yml` after each edit.
2. Route the `severity` label, `critical` or `warning`, to your own receivers in
   Alertmanager. The sample names none.
3. Watch your normal load for a week, then adjust the limits. The API error
   alerts need at least ten failures in ten minutes, for host requests on one
   route, and the slow API alert needs at least 100 requests in 15 minutes, so a
   very quiet deployment may never reach them. The database pool alert needs at
   least 100 uses of a connection in ten minutes, and background work counts.
4. Keep a check that runs on another machine. Prometheus cannot report that its
   own machine is down.

`CloudAgentBackgroundLoopFailing` fires when a loop has run for 15 minutes
without a successful pass. It leaves out three loops: `mcp_catalog_task` and
`agent_memory_task`, which work once an hour, and `account_broadcast_task`, whose
pass can take an hour when an administrator writes to many accounts. The
dashboard shows those too.

`CloudAgentBackgroundQueueStuck` fires when the oldest due work in a
[background queue](#background-queues) stays older than an hour. It names the queue.
It cannot fire while the values are missing, which
`CloudAgentBackgroundQueueMetricsMissing` reports.

`CloudAgentHostSlotsFull` counts the free slots of a draining host, which takes
no new turns, so it can stay silent while one drains.
`CloudAgentQueuedTurnTooOld` still reports the turns that wait.

`CloudAgentHostTurnsFailing` fires when at least five turns failed on one host in
30 minutes and they are more than half of the turns that ended there. A turn that
failed on one host and was run again on another counts only for the last one.
When it fires, look in this order:

1. The dashboard shows the failed turns of each host. If other hosts fail too,
   the cause is probably a model provider.
2. If the failed turns are all of one chat, the cause is probably that chat's
   model key.
3. Otherwise look for the cause on the host, in the logs of its runner and
   sandbox manager.

`CloudAgentHostSilent` fires when a host's last heartbeat is over five minutes
old. It also finds a host that died while it drained, which is never marked
`offline`. If you retired the machine, remove the host to end the alert.
`CloudAgentHostLoopFailing` fires when a [loop of a host](#the-loops-of-a-host) has
not succeeded for 15 minutes while the host still sends heartbeats. It is a
`warning` for `member_samples`, `terminal_reaper` and `sign_in_reaper`, which hold
up no turn, and `critical` for the others. For `claims` with the reason
`launch_error`, it can last until the next turn that starts. Group these alerts by
`host` in Alertmanager: a sandbox manager that is down stops all nine loops at once.

The API error alerts do not count the errors that a route already had when its
first error was scraped, so a single short burst can go unreported. Errors that
continue are counted. Requests that the client abandoned (`client_disconnect`)
are left out of the share of failed requests.

`CloudAgentApiErrors` and `CloudAgentApiSlow` read only the job `cloud-agent`.
A relay that you scrape under another job does not trigger them when the model
provider or GitHub behind it fails or is slow. `CloudAgentDatabasePoolWaiting`
covers every process you scrape, each with a pool of its own, and names the job.
`CloudAgentMetricsDown` watches only `cloud-agent`: to hear of a relay that stops
answering scrapes, add a copy of the rule with that relay's job.

## Recovery boundaries

The [backup and recovery runbook](disaster-recovery.md) covers retention and
recovery targets, coordinated database and host recovery sets, encryption keys,
restore drills and recovering a previous artifact release.

After a failed deployment, inspect both machines' deployment markers and the
failure reason, then retry the same verified target. A failed host rollout is a
failed rollout even if it restored the recorded generation. A control-plane
failure leaves compatible migrations in place; there is no automatic database
downgrade. A hard-cancelled host activation may leave the readiness marker
pending while Docker finishes the graceful runner stop; running turns still
finish, and the host stays unavailable until activation is rerun for the same
target. Do not publish readiness by hand. If the host succeeded and the control
plane failed, the exact-SHA gate can keep new work queued until the retry
succeeds; the queue monitor reports it.

### Push and pull-request failures

The platform does not publish workspaces, so there is no publication to retry.
A push or pull request the agent could not make is part of its turn: the
transcript shows what git or `gh` printed, and the owner asks again once the
cause is fixed. The GitHub relay logs each request it refuses as
`agent_github_relay_refused` (`agent_github_relay_push_refused` for a push) with
the conversation and job, and each pull request it records as
`agent_github_relay_pull_request_recorded`. A record it could not write is logged
as `agent_github_relay_pull_request_retry` at each failed try, and as
`agent_github_relay_pull_request_lost`, with the pull request's number, once the
relay gives it up. A refusal from GitHub itself, such as branch protection, push
protection or a missing App permission, appears only in the transcript. See
[the GitHub relay](operations.md#the-github-relay).

# The stages of a turn's startup

- **Date**: 2026-12-29.
- **Status**: Steps 1 to 3 of the order of work are built, and of step 5 the reads and the page. The Trajectory view is not, and the profiler still times startups.
- **Builds on**: [One trajectory](2026-12-29-trajectory.md), whose spans, records and storage it uses. Beside [What the service records, and where](2026-12-29-what-is-recorded.md).

## What is wrong today

A turn's startup is recorded in two places, and neither shows why a particular start was slow.

- **The profiler times each stage**, but only while an administrator has measurement turned on. A slow start that already happened cannot be explained.
- **The turn's own events** say a few milestones, such as `checked_out` and `environment_prepared`, for every turn. They give a coarse picture without the stages between them.

## The design

**A stage is a span of a new kind, `stage`.** The stage `startup` covers everything from the claim to the prompt reaching the agent, which are the bounds of today's `attempt.startup` measurement. The runner's stages, such as `checkout`, have it as their parent. The sandbox manager's, such as `container_create`, have the runner's stage whose call made them. A parent is still a cause, as in the trajectory.

- **`startup` and the runner's stages open when they begin and end when they are over.** A parent must be older than its child, so a span written only at the end could not be one. The stage in which a process died also stays visible: it is still open, and reads as `lost`. A start that fails or goes back to the queue ends its open stages as `failed` first.
- **The sandbox manager's stages are one record each**, parents first. It returns them in its answer, and in its answer to a call that failed as well. If no answer comes, such as after a timeout, the runner's stage ends as `failed` with its length, and has no stages under it. The sandbox manager's log has the rest, under the same ids.
- **The runner writes them all**, as the one writer of its attempt.
- **Every turn has them**, whether or not measurement is on. One small recorder without a run, a deadline or a switch serves both the trajectory and the profiler. It keeps when each stage began, which today's does not. The runner and the sandbox manager share one machine and its clock.

**A kind of its own keeps the present figures true.** The model's time is the attempt's recorded time without its tools, and the rate of output tokens divides by it. A startup counted as an `event` would add the making of a container to every turn's model time. The kind `stage` is left out of these sums and of the count of steps, as `process` is. The present statistics begin a turn at its first event, and skip a stage.

**A stage has a name from a closed list, a state, its times and a few facts from the trajectory's closed list**: the path the start took, and what was done to the container, the agent's process and the workspace. The end of `startup` holds the facts, since the path is known only when the agent's process is there. A stage has no output, because a failed stage's could hold Docker's words, which the owner is not shown today. It has no container id.

**The names are corrected before they become kept data.** Today the owner's environment scripts are timed as `agent_network`, an upload counts under the stage before it, and only the end of a clone is timed. The list gains `environment`, `uploads` and `clone`. A clone may overlap other stages, so the measurement, whose stages follow one another, has the first two and not the clone.

### Turns without a startup

- The host service claims a turn before its process exists. It hands over two values with the turn: when the claim began and how long it took.
- An attempt whose process never started has no stages. Its row says `superseded` if its lease ran out, and `aborted` if the host handed it back. The reason, `launch_failed`, is in its event today and on the row once `release_reason` exists (step 7 of the other record).
- An attempt that went back to the queue keeps the stages it had.

## Before hosts write records

Hosts write records only from step 5 of the trajectory's plan. Startup does not wait for it, because turns are kept as data for research, and the stages of every turn until then could not be recovered. Records beside events are not an option: an attempt's records are made again from its events, which would delete them.

Until then the runner sends one new type of event, `stage`: one as each of its stages begins or ends, and one with the list of the sandbox manager's, sent before the end of the stage they ran in. The reader of events turns them into spans, as it does for a model request. That method goes when the events go.

- **No upload is added before the prompt.** A `stage` event goes with the next event that is sent anyway, and nothing waits for it. One that has waited for five seconds goes by itself, in the background, so that the stage in which a process died is known. What ends an attempt delivers those that still wait.
- **The claim says that the control plane reads stages**, and a runner sends them only then. A host that is upgraded first, or that stays after the control plane went back a version, sends none.
- **No output of an agent's CLI can become a `stage` event.** The adapters turn a CLI's lines into a fixed set of types, and anything else is `raw`. Only the runner's own recorder makes a `stage`, as only its request meter makes a model request.
- Chat folds the new events into its setup step in the same release, and the statistics of a turn begin where they begin today.
- Chat's milestones stay as they are while events exist. With records, each stays an `event` span that holds its details. Those the runner writes have the stage they ended as their parent.

## Admin → Measurements

The owner decided on 2026-12-29 that the page reads startup from the spans. What changes with that:

| Figure today | From spans |
|---|---|
| The length of startup and of each stage, their percentiles, and the path of the start | The same, for every turn, over a range of time |
| The sandbox manager's stages, told apart from the runner's | The same |
| Startup on a run's page in Admin → Runs, linked to its stages | The same, for every run |
| What was done to the container, the agent's process and the workspace | The same, as facts of the stages |
| What a sample covered, its boundary version and when it was received | Gone |
| The number of samples lost before they were stored | Gone for startup. A failure to record is logged |
| Turns by outcome | A lost lease and a process that died are both `lost` |
| One profiling run against another | Not possible. One range of time against another is |
| Stages under a millisecond | Shown as 0 ms, because spans count whole milliseconds |
| "Partly measured", and the parts that are missing | Gone. A stage that did not end is `lost` |
| Attempts whose process never started | Counted from the attempts, without stages |

The page reads the stages themselves, and does not wait for an attempt's totals to exist. The runner then stops measuring startup, and its delivery and the route for it go. The profiler goes on timing the opening of terminals and files, which are no part of a turn. Startup samples that it stored stay in its table and stay readable. Nothing is deleted.

### How startups are read

`GET /admin/agent/startups/summary` sums up the startups of a period, `GET /admin/agent/startups` lists them, and the admin route for the trajectory of an attempt returns the stages of one when it is asked for the kind `stage`.

- **A period is one of the attempts' `started_at`.** That is the control plane's clock, where a stage has its host's, and every attempt has it, also one without stages. It never changes, so an index on it costs nothing after the row is written.
- **No index holds a state or a length.** Postgres updates a row in place, without touching an index, only while no index of the table uses a column that changed. A span ends in such an update, so an index with its state would make the end of every span of every kind write to every index of the table. The indexes name an attempt's startup and its stages, and the figures come from the rows.
- **Counts and lengths are exact.** On a made-up month of 300,000 attempts with 125 spans each, on a busy machine, they took 0.9 seconds for seven days (70,000 attempts) and 3 seconds for all thirty. A period past five seconds is refused.
- **Above 3,000 startups the stages are those of a part of them**, and the answer says of one in how many. There are 25 rows for each startup and they are only shown as percentiles, for which that many are enough.
- **The parts of a startup are never added up.** A clone runs beside the other stages.

## Order of work

1. **The kind `stage`**, in the trajectory's list, in its table before that is merged, and in the sums that leave it out. In its own document, "setup" moves from the kind `event` to `stage`, and the clock `read` covers what the host measured itself.
2. **The reader turns the events into spans**: in step 3 of the trajectory's plan before that is merged, or else in one pull request with the next step, never after it. A log made without it would keep each stage as an `event`.
3. **The runner sends the stages**, with the recorder and the corrected names, and Chat folds them.
4. **The Trajectory view** shows them inside the setup step, after step 4 of the trajectory's plan.
5. **The page of measurements**: first the reads, then the page, and last the profiler, which stops timing startups.

Tests: a CLI's line in the form of a `stage` event makes no span, and a runner sends no stage to a control plane that does not read them. For as long as both exist, the spans of a turn agree with its measurement, stage by stage.

# The stages of a turn's startup

- **Date**: 2026-12-29.
- **Status**: Proposed. Nothing here is built.
- **Builds on**: [One trajectory](2026-12-29-trajectory.md), whose spans, records and storage it uses. Beside [What the service records, and where](2026-12-29-what-is-recorded.md).

## What is wrong today

A turn's startup is told twice, and neither account answers why one start was slow.

- **The profiler times each stage**, but only while an administrator has measurement turned on. A slow start that already happened cannot be explained.
- **The turn's own events** say a few milestones, such as `checked_out` and `environment_prepared`, for every turn. They give a coarse picture without the stages between them.

## The design

**A stage is a span of a new kind, `stage`.** The stage `startup` covers everything from the claim to the prompt reaching the agent, which are the bounds of today's `attempt.startup` measurement. The runner's stages, such as `checkout`, have it as their parent. The sandbox manager's, such as `container_create`, have the runner's stage they ran in.

- **`startup` and the runner's stages open when they begin and end when they are over.** A parent must be older than its child, so a span written only at the end could not be one. The stage in which a process died also stays visible: it is still open, and reads as `lost`.
- **The sandbox manager's stages are one record each**, parents first. It returns them in its answer, and in its answer to a call that failed as well.
- **The runner writes them all**, as the one writer of its attempt.
- **Every turn has them**, whether or not measurement is on. One small recorder without a run, a deadline or a switch serves both the trajectory and the profiler. It keeps when each stage began, which today's does not. The runner and the sandbox manager share one machine and its clock.

**A kind of its own keeps the present figures true.** The model's time is the attempt's recorded time without its tools, and the rate of output tokens divides by it. A startup counted as an `event` would add the making of a container to every turn's model time. The kind `stage` is left out of these sums and of the count of steps, as `process` is.

**A stage has a name from a closed list, a state, its times and a few facts**, such as which path the start took. It has no output, because a failed stage's could hold Docker's words, which the owner is not shown today. It has no container id.

**The names are corrected before they become kept data.** Today the owner's environment scripts are timed as `agent_network`, an upload counts under the stage before it, and only the end of a clone is timed. The list gains `environment`, `uploads` and `clone`. A clone may overlap other stages.

### Turns without a startup

- The host service claims a turn before its process exists. It hands over two values with the turn: when the claim began and how long it took.
- An attempt whose process never started has no stages, and its own row says why.
- An attempt that went back to the queue keeps the stages it had.

## Before hosts write records

Hosts write records only from step 5 of the trajectory's plan. Startup does not wait for it, because the stages of every turn until then could not be recovered. Records beside events are not an option: an attempt's records are made again from its events, which would delete them.

Until then the runner sends one new type of event, `stage`: one as each of its stages begins or ends, and one with the list of the sandbox manager's. The reader of events turns them into spans, as it does for a model request. That method goes when the events go.

- No upload is added before the prompt.
- Chat folds the new events into its setup step in the same release, and the statistics of a turn begin where they begin today.
- Chat's milestones stay as they are while events exist. With records, each becomes the end of its stage, and its details become that stage's facts.

## Admin → Measurements

The page keeps reading the profiler, and nothing on it changes, until the owner has decided this:

| Figure today | From spans |
|---|---|
| The length of startup and of each stage, their percentiles, and the path of the start | The same, for every turn, over a range of time |
| The sandbox manager's stages, told apart from the runner's | The same |
| Turns by outcome | A lost lease and a process that died are both `lost` |
| One profiling run against another | Not possible. One range of time against another is |
| Stages under a millisecond | Shown as 0 ms, because spans count whole milliseconds |
| "Partly measured", and the parts that are missing | Gone. A stage that did not end is `lost` |
| Attempts whose process never started | Counted from the attempts, without stages |

If the owner accepts the right column, the page reads the length and the path of startup from each attempt's totals, the runner stops measuring, and its delivery and the route for it go. If not, the profiler keeps timing startup when it is turned on, beside the spans.

## Order of work

1. **The kind `stage`**, in the trajectory's list and its table, before that table is merged.
2. **The runner sends the stages**, with the recorder and the corrected names, and Chat folds them.
3. **The reader turns them into spans**, after step 3 of the trajectory's plan.
4. **The Trajectory view** shows them inside the setup step, after its step 4.
5. **The page of measurements**, once the owner has decided.

For as long as both exist, a test compares the spans of a turn with its measurement, stage by stage.

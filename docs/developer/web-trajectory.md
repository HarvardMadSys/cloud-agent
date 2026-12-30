# Trajectory and Context

## Opening Trajectory and Context

Neither tab's code is part of the task page's first load. The page loads both
once it has read the conversation and is idle, or as soon as the reader points
at the tab or moves focus to it (`viewPreparation.ts`). A tab whose code has
loaded draws in the update that opens it. A panel whose code is still loading
draws when the code arrives, and shows its **Loading** line only after 150 ms
(`lazyPanel.tsx`). Each of the two opens at its top, whatever offset Chat had;
the Trajectory of a live run then goes to its end.

Pointing at **Context** or moving focus to it also starts the tab's read, and
an opening within 4 seconds shows that read instead of making its own. A read
that no opening follows is dropped, and so is one for a task the reader has
left. Opening Context later, or another way, reads as it opens
(`threadContextData.tsx`).

## Conversation numbers

The composer's status line shows two numbers for the whole task after the
to-dos, such as `Elapsed 3m 44s · 12 tool calls`, and they open the Context
tab, which has the rest. No turn's own line repeats them. The status line
stays on one line: with the workspace open beside the chat it is cut short,
not wrapped. It keeps that line's height while it has nothing to show. A
screen narrower than 640 px, such as a phone, does not show the numbers,
because the composer's controls already take more rows there. The Trajectory tab shows the elapsed
time on every screen as **Elapsed**, and lists each tool call; Context's
Timing stats shows it over its share bar. A run's length has this one
number wherever these tabs show it. A number shown in more than one place
comes from one function, and two numbers that measure different things have
different names. Each number's hover text,
from [`metrics.ts`](../../apps/frontend/src/lib/i18n/dictionaries/metrics.ts),
says what it counts:

| Number | Shown in | Source |
|---|---|---|
| Elapsed time | The composer's status line, **Elapsed** in the Trajectory, and the total of Timing stats in Context | Each attempt's start to its end, summed by `attemptTotal` over the attempts of the trajectory (`attemptTimings.ts`), or over the turn's row while its attempts are not read. It covers the turns the page has loaded. A running attempt counts from the start its turn's row records to now, once a second, in both places from one value (`liveAttempts.ts`), and the Trajectory marks it with a pulsing dot. Its tooltip says that runs are left out while an attempt whose row records no start has not ended, or while the steps include a turn the page has not loaded. **Measurements** in a run's details splits each attempt's own time. |
| Using tools, other work | The parts of **Elapsed** in the Trajectory, and each attempt's time split under **Measurements** in a run's details | The times of the tool calls (`tool_time_ms`), overlapping calls once: as the sandbox measured them, or for a call it did not measure, as the host read them from the agent's output. Other work is the elapsed time minus it. The Trajectory's card draws the two as shares of one bar under **Elapsed**; its folded strip names them in the tooltip of **Elapsed**. What a total leaves out, what `—` means, and that some tool calls are timed from messages, is in each number's tooltip. |
| Call to result, Duration | A tool call's row in the Trajectory, and its details | **Duration** is the tool's own run as the sandbox hooks measured it, and is the one a row shows. **Call to result** is the time from the call to its result as the host read them from the agent's output, and stands beside **Duration** in the details. For a call without that measurement, **Duration** in the details is the call to its result, and the row's tooltip names it so. |
| Timing stats slices | The share bar and the strip of Timing stats in Context | Each attempt's time from the prompt's handover (`turn_started`) to the last thing recorded of the agent, divided by `GET /v1/tasks/{task_id}/context/timing` into tool runs, thinking, answers, tool arguments and model + harness. **Start-up and wrap-up** is the rest of the elapsed time. It is drawn only when every turn is loaded, every attempt has ended and has its length, and the elapsed time is longer than these times; only then does the bar add up to the total over it. Otherwise the bar is these times alone, and on a partly loaded page the total's tooltip says that runs are left out. The strip draws the recorded spans in order; its axis marks no end, since its length is not the elapsed time. |
| Tool runs | Timing stats in Context | The times of the tool calls, overlapping calls once, from the same spans as **Using tools**. |
| Tool calls | The composer's status line | The tool calls of the trajectory, from every turn, loaded or not. A call is one span on every runtime, so the count means the same for each. |
| Steps | The step count in the Trajectory | One for each prompt, answer and tool call, and for each event that `eventStep.ts` counts. A runtime that does not tell its answers apart makes one step for each text and each thought, so the same work can give different counts on different runtimes. Each step is on one of the overview's lanes, **User**, **Assistant**, **Tools** or **Other**. The rows listed without a number, such as **Sandbox setup**, are not steps and are not in this count (see [The platform's records in the Trajectory](#the-platforms-records-in-the-trajectory)). They are not model requests. The tool-call count is lower than **Tools** when the Tools lane holds diffs or results whose call is not known. |
| Model requests | The figures under **What the agent sees now** | The main agent's requests, with the subagents' given apart. |
| Recent growth | The figures under **What the agent sees now** | `recentGrowth` in [`insights.ts`](../../apps/frontend/src/components/features/agents/context/dashboard/insights.ts): the mean change of the reported input over the last ten requests, or since the last compaction where that is nearer, and how many more requests like them fit the reported window. It needs four requests with a reported size, and says so when there are fewer. |
| Reported tokens, cache hit, output speed | Token stats in Context, **Reported** (the default) | `GET /v1/tasks/{task_id}/stats`, which adds up what the latest run's **Run N usage** line in Context shows of one run (see [Usage](operations.md#usage)). The speed is over the same time as the Timing stats slices, less the tool runs, so a sandbox's start does not slow it. Token stats splits the input into uncached input, cache reads and cache writes. |
| Input tokens | **Run N usage** in Context, the Usage tab of a run's details, and the **Usage** page | Cache reads and cache writes included: `prompt_tokens`, read by `reportedInput`. An agent whose counters do not say whether its input includes the cache has no input tokens; the Usage tab shows its own count as **Input, as the agent counted it**. |
| Estimated tokens | Token stats in Context, **Estimated**, and the Context browser | Stored text priced from its characters. A turn a Fork copied counts in neither the totals nor a request's composition: its text belongs to the conversation it was copied from. |
| A request's composition | The parts under **What the agent sees now** and the Context browser | One read of `GET /v1/tasks/{task_id}/context/requests/{span_id}` and one ledger of it, `requestLedger`: the system prompt and tool schemas the request meter measured, the text the platform added around the runs' prompts (`platform`), and the recorded texts by category. Both cards show the same total, and each category has the size the trend's hover gives it for that request. A part nothing measured is named as not recorded. A request of the newest turn is read again with each read of the view, because its measured prefix can arrive after it is listed; one with nothing to read yet is read again when it is shown again. |

Token counts are written by `formatTokens` in
[`metricFormat.ts`](../../apps/frontend/src/lib/metricFormat.ts): uppercase K,
M and B, and at most one decimal (`523.3K`, `5.8M`). An estimate is
written the same way: no number carries an approximation or lower-bound sign.
Durations are written by `formatDuration` in the same file, in at most two units:
`4.2s`, `2m 5s`, `1h 48m`, `2d 3h`. A duration of an hour or more is cut in rows,
headings and headline figures, and the details that open from there say it to
the second in their text: a tip cannot be reached with a finger or a key. Where
no details open, the duration is written whole where it stands. The
[`Duration`](../../apps/frontend/src/components/ui/Duration.tsx) component does
both, the second with `whole`.
The size of a file is written by `formatFileSize`, memory and disk in Admin by
`formatBinaryBytes`, and other counts by `compactCount`. The tool-call count is
taken from the trajectory the page holds, and follows a running turn.

Sources: [`ComposerStatusLine.tsx`](../../apps/frontend/src/components/features/agents/job-detail/ComposerStatusLine.tsx),
[`conversationMetrics.tsx`](../../apps/frontend/src/components/features/agents/job-detail/conversationMetrics.tsx),
[`attemptTimings.ts`](../../apps/frontend/src/components/features/agents/trajectory/attemptTimings.ts),
[`TokenStats.tsx`](../../apps/frontend/src/components/features/agents/context/dashboard/TokenStats.tsx),
[`reportedInput.ts`](../../apps/frontend/src/components/features/agents/conversation/reportedInput.ts)
and [`requestLedger.ts`](../../apps/frontend/src/components/features/agents/context/dashboard/requestLedger.ts).

## The Trajectory overview

The overview above the Trajectory's step list opens folded to a strip one line
high: the lanes drawn small, **Elapsed** as the time breakdown writes it, and
the step count. The tooltip of **Elapsed** names its parts, tool time and
other work. In a narrow column the strip keeps only the chevron of its
heading. Its heading button, or a click on the small lanes, opens the full
card, and its heading button folds it again. The choice is kept in the browser for every task
(`agents.trajectory.overview.expanded`, `overviewPreference.ts`).

The open card is at most 224px high, so the step list keeps its room, and what
does not fit scrolls inside it. That height shows its four lanes, their axis
and the heading of the time breakdown, which says that there is more below.

The card's axis counts steps in **Steps** and elapsed time since the run's
first record in **Time**. A short run keeps the width of ten steps, so one
step does not fill the track, and a mark in **Steps** is at least 4 px wide.
In **Time** each tool call runs from its call record to its result, and each
model request from the last record of its attempt before its first output to
its last output (`trajectoryClock.ts`). The platform stores no record of a
request leaving or of a first token, so a model bar's ends are receipt times
and its tooltip says when its start or end is not recorded. Time between
records is drawn as it passed. **Compress
gaps** leaves out idle time longer than a second, meaning time in which no
step is drawn, and marks each place with a break whose tooltip gives the time
left out; the axis labels past a break go on from the real clock
(`trajectoryTimeline.ts`, `trajectoryAxis.ts`).

[`trajectory-overview.spec.ts`](../../apps/frontend/e2e/trajectory-overview.spec.ts)
checks in a browser that the folded strip leaves several step rows in sight
at 1046x685, with or without a side panel, and that model requests are bars
in **Time**.
[`context-details.spec.ts`](../../apps/frontend/e2e/context-details.spec.ts)
checks that Context's Timing stats and the strip show the same **Elapsed**.

## Reading the Context tab

The tab reads top to bottom, from how full the context is to why: **What the
agent sees now**, four figures of the whole conversation, the trend beside the
browser of the selected request, the token stats (with the latest run's usage)
beside the timing stats, and **Diagnostics**, which folds the context events,
the file activity and the commands. Diagnostics starts closed and reads nothing
until it is opened; the browser stores the choice
(`agents.context.diagnostics.open`). The pairs stand on two equal columns, and
one above the other where the page is narrower than `TWO_COLUMNS_PX`.

A category has one color in every card
([`palette.ts`](../../apps/frontend/src/components/features/agents/context/dashboard/palette.ts)).
Pointing at one in the bar, the trend's legend or a row of the browser dims the
others in the bar, the trend and the browser.

Each card shows at most one short caption. The (i) beside a card's title opens
its notes: how each number is made and what it does not cover. A click, a tap
or Enter opens them, and Escape closes them. A term used in its own sense, such
as **Areas**, **DNA**, **Delta**, **Adaptive**, **Model + harness**, **Rest of
the input, not itemized** and **not recorded**, also has a dotted underline and
the same explanation as hover text, which only a mouse reaches. A run's details
in the Trajectory explain **Continuity** in hover text alone.

The Context trend always offers per request or per run, and **Overview**. Its
views for a closer look are behind **Advanced**: **Total** or **Delta**,
**Areas** or **DNA**, the **Duration** lane and the **Adaptive** scale.
While it is closed, the button counts the ones set away from their default that
apply to the plot, as **Advanced (1 on)**; DNA kept on while the trend shows
runs is not counted. **Largest jumps**, under the trend, lists the five requests
that added the most to the reported input, each with the category that grew the
most. Pressing one selects it.

The trend's axis is in tokens. A dashed line marks the context window over the
requests whose agent reported one, and the legend gives each window's size. The
reported line has a gap at a request whose size was not reported, and the legend
counts them. A window over ten times the largest request is left above the
scale, as the legend then says. The hatched area up to the reported line is
input that no area itemizes. It includes the system prompt and tool schemas,
which the areas never show. The scale of **Delta** leaves out the drops at
compactions, which run off the plot, so that the other changes stay visible. A
line marks where each run begins, and the runs are named under the plot. A card
beside the column under the mouse gives its numbers. After an arrow key or a tap
it stands beside the selected column, until Escape or a press elsewhere.

**What the agent sees now** is the latest request reported, never a live
reading, because no agent CLI streams how full its window is. It shows the
reported size, the share of the window where the agent reported one and the
room left in it, and the request's parts as one bar. The bar stands for the
reported window, so its empty end is the room left. The key under it names the
largest parts, and pressing a part there or in the bar opens it in the Context
browser, which lists all of them. The card's notes say how the parts' estimated
total relates to the reported size. Until a new request's parts are
read, the ones read before stay under their own request's number. Once the agent
has compacted the conversation after that request, the card is titled **Last
request before the compaction**. While a run is live, a line under the
conversation's figures repeats the latest request's size.

The card's notes say what the next request will carry if the conversation
continues: the same parts again, with this request's reply and what came after
it, unless the agent compacts the conversation first. Nothing records the next
request, so the notes give it no size. From 70% of a reported window
(`COMPACTION_WARNING_SHARE`), the card warns that the agent may then compact
the conversation, and the notes say what that removes. A finished run can still
get a follow-up, so both stay after it ends. With an earlier request selected,
the card is titled **Selected request** and offers **Show the latest request**.

The Context browser lists the parts of the selected request, the largest first,
with each one's change since the compared request, its size and its share. Two or
more parts beyond the six largest are behind one line, which gives their sum. A
part that nothing measured stays in the list, and so do the tool schemas while
they offer **Tool permissions**. A part opens to its items. **Items of this request in order** draws every
stored item in the order it was sent, and **Largest items** lists the five that
take the most room, whatever their category. **Tool permissions**, on the tool
schemas' row, opens the task's per-tool Allow and Deny; an archived task and one
whose session is lost do not offer it.

The **System prompt** row opens to say what is known about the prompt: its size and number of parts where the request meter
measured it, or why nothing did. The platform records only the size, never the
text, so the row cannot show the text.

A request, an item of a request and a context event each open their own step in
the Trajectory, which they name by its span (`openContextPoint`). A run's prompt
opens its run, and so does what the platform added to a prompt, which the
Trajectory does not list (`turnSteps.ts`).

Sources: [`TrendControls.tsx`](../../apps/frontend/src/components/features/agents/context/dashboard/TrendControls.tsx),
[`WindowCard.tsx`](../../apps/frontend/src/components/features/agents/context/dashboard/WindowCard.tsx),
[`PartsTable.tsx`](../../apps/frontend/src/components/features/agents/context/dashboard/PartsTable.tsx),
[`PrefixRows.tsx`](../../apps/frontend/src/components/features/agents/context/dashboard/PrefixRows.tsx),
[`Diagnostics.tsx`](../../apps/frontend/src/components/features/agents/context/Diagnostics.tsx),
[`InfoPopover.tsx`](../../apps/frontend/src/components/ui/InfoPopover.tsx)
and [`Term.tsx`](../../apps/frontend/src/components/ui/Term.tsx).

## A run's plan in the Trajectory

A run whose agent recorded to-dos reads as its plan. Below the run's prompt is
the checklist, as the run's last attempt that recorded one left it. The steps
that ran while one to-do was in progress are a section under that to-do's name,
with how many there are, how many failed and how long they took, from the first
step's recorded start to the last recorded end. The section a live run is on
shows no time. A card ends the run: its outcome (`runOutcome.ts`), the main
agent's last message, and the files and pull request the run recorded. The
message is called final when the run completed and no call came after it. A
long one is cut, with **Show more** below it.

The to-do in progress is read only from the main agent's recorded task calls,
by the projection behind the [To-dos and subagents](web-chat-steps.md#to-dos-and-subagents)
window (`planSections.ts`). The call that starts a to-do, and the message that
made it just before, begin its section. Steps that ran with no to-do in
progress, or with more than one, are in no section, and each attempt starts
with none in progress.

The agent keeps its to-dos from one run to the next, since a later run resumes
its session, so a run's checklist goes on from the runs before it. Being given
a number that was used before means that the agent began a new list. The
checklist counts how many are done only when the loaded calls account for the
whole list: the agent numbers its to-dos in turn, so a number without a create
call, or a run that is not loaded between two that are, leaves the count out.

A run without to-dos, and the steps of one subagent, are
a plain list.

Sections start folded, except the one a live run is on. After that only the
reader folds one, and a section also opens when a key, a link, the overview,
**N new steps** or **Open step** reaches a step in it (`useSectionFolds.ts`). A
search or a filter shows its matches in open sections, says how many of each
section's steps match, and hides the checklist and the card. Opening or folding
a section keeps its header where it is on screen, and counts no step as new.
**Show more** and the changed files on the card keep their place the same way,
also at the end of the list (`toggledBy` in `useTrajectoryScroll.ts`).

[`trajectory-plan.spec.ts`](../../apps/frontend/e2e/trajectory-plan.spec.ts)
checks in a browser that the list keeps its place.

Three or more calls of one tool in a row, made by one message, are a group
(`callGroups.ts`): one line with the tool's name, how many calls, how many
failed and how long they took. Its calls are rows under it once it is open. A
group starts folded, unless one of its calls failed or has not ended, or a
live run is on it. It opens the way a section does, when anything reaches a
step in it (`useCallGroups.ts`). Calls of different to-dos, turns or messages
are never one group, and a search or a filter lists its matches as rows.
[`call-groups.spec.ts`](../../apps/frontend/e2e/call-groups.spec.ts) checks
the group's line and its rows in a browser.

## The platform's records in the Trajectory

Most of the platform's own records are not steps, and the list leaves them out:
they are in **Raw** in a run's details. A few of them are rows of the list
without a step number (`platformRecords.ts`). They are in no count of steps, on
no lane of the overview and in no to-do's count, so they change no step's
number:

- **Sandbox setup**: one row for each attempt, before its first setup record.
  It says how many stages the setup had, or how far it got, and how long it
  took, by the same clock as the **Sandbox ready** row in Chat.
- **Agent finished**: the agent's closing record, with the facts its runtime
  gave. A subagent's own closing record is not listed.
- **Agent ready**: an agent announcing itself outside a setup, such as again
  after its first step.
- **Some tools encountered errors**: the notice of a shared agent session, with
  its count.

The details of **Sandbox setup** list every stage in the order it was recorded,
with two times. **At** counts from the host claiming the run, or from the first
stage when the claim is not recorded. **Took** is the time since the stage
above it, because most stages are recorded when they end. The scripts of the
task's environment are below the stage that ran them, each with its result and
its own time; a script that ran in an earlier run keeps both from then. **Raw**
has the spans of all stages.

No stage records its own failure. The host records the environment's scripts
only after all of them succeeded or were skipped. A setup that failed therefore
says after which stage it did, with the reason in the attempt's own `error`
record, or the run's recorded reason when the attempt has none. For a script
that failed, that reason names the script, its exit code and the end of its
output ([operations](operations.md#reusable-cloud-environments)). An attempt that a later one replaced is
**Failed** when it has such an `error` record, and **Errors** then keeps its
row. Without one the row says that the attempt did not finish. When the record
of its end (`attempt_superseded`) gives an expired lease as the cause, the
details say so.

What the host and the agent say about a failure are steps with a number: the
reason a runtime reports, such as Claude Code's `[ede_diagnostic]` line, and the
host's count of failed calls, which the run's outcome shows. Each update of the
agent's to-dos is the step of the call that made it.

Sources: [`platformRecords.ts`](../../apps/frontend/src/components/features/agents/trajectory/platformRecords.ts),
[`sandboxSetup.ts`](../../apps/frontend/src/components/features/agents/trajectory/sandboxSetup.ts)
and [`SetupStepDetails.tsx`](../../apps/frontend/src/components/features/agents/trajectory/SetupStepDetails.tsx).

## Finding steps in the Trajectory

Chips above the step list keep only the **Errors** steps or the steps of one
lane, **User**, **Assistant**, **Tools** or **Other**, and each shows its
count. **Errors** is red while any step failed. A chip goes by what the
records say about a step, together with the search: **Errors** keeps every
step whose status is failed, whatever its text says, and a skipped call is not
one of them. Each lane chip keeps the overview's lane of the same name, and
the overview's lane names apply the same chips. **User** keeps each run's
prompt and the messages steered into a running turn; **Other** keeps the run's
outcome and the platform's records.

With a chip or the search on, the list also shows the step before and the step
after each match, dimmed, and screen readers hear that they are context. Two
matches close together share these rows. The counts and the keys below go by the
matches only. Turning the chip off or clearing the search keeps the selected
step where it was on screen, or, with none selected, the row at the top.

The list's role labels use the same names for
the user's and the assistant's steps, and a tool's step is named by its tool; a step on **Other** keeps
the label of what recorded it, such as **Runtime** or **Workspace**. The lane
chips count every row of the list once, so they add up to the step count and
the rows without a number. A failed step's row has a red left edge and a light red tint. When the
step open in the inspector does not match the chip, the inspector says so and
offers **Show all steps**, as it does for the search.

The chips, the search and the log's button share one row in a column wide
enough for them. In a narrower one the button shows its icon alone, then the
chips take a row of their own and scroll sideways.

[`trajectory-reading.spec.ts`](../../apps/frontend/e2e/trajectory-reading.spec.ts)
checks in a browser that the list follows, holds and keeps its place when a
filter goes or an agent is chosen.

Outside text fields, dialogs, menus and the workspace, the Trajectory tab
answers to single keys: `j` and `k` select the next and previous listed step,
`]` and `[` the first step of the next and previous run, `e` the next failed
step, `c` copies the selected step's spans as JSON, one a line, and `?` lists
the keys. `/` focuses the step search. `f` and then, within a second and a
half, `e`, `t` or `m` turns the **Errors**, **Tools** or **Assistant** chip on,
or off again. `o` opens or folds one to-do's section: the one with focus, else
the selected step's while it is in view, else the one at the top of the view or
the first below it with its header in view. `O` opens every section, or folds
them all when all are open. `1`, `2` and `3` show Chat, Trajectory and Context,
from any of the three (`singleKeys.ts`). None of them takes a modifier, so the
Ctrl and Command chords keep working, and Escape closes the key list before the
step inspector. **Settings → Keyboard shortcuts** lists them as well, and its
**Single-key shortcuts** switch turns all of them off for the account in this
browser (`singleKeysPreference.ts`). The `?` button still opens the list, which
then says that they are off.

The step open in the inspector is in the page's address as a fragment, such as
`#run-2/step-12:3`: the run number, then the step's key, which is its attempt's
id and the number of its span, or `user` for the run's prompt. A step's display
number changes when history backfills, so the fragment uses the key. Selecting
a step replaces the fragment without adding a history entry, and closing the
inspector removes it. An address with a step's fragment opens the Trajectory
tab and selects that step once the page has read its run, unless the reader
selects another step first. Once the page has read the whole trajectory and no
step matches, it removes the fragment and says that the linked step is not in
this task. **Copy link to step** in the inspector's header copies the address.
The path changes to the newest run's job when a run starts (see [The turn the
page shows](web-task.md#the-turn-the-page-shows)), and the fragment stays, so a copied
link still opens the step after later runs.

Sources: [`trajectoryNavigation.ts`](../../apps/frontend/src/components/features/agents/trajectory/trajectoryNavigation.ts),
[`TrajectoryFilters.tsx`](../../apps/frontend/src/components/features/agents/trajectory/TrajectoryFilters.tsx),
[`useTrajectoryKeys.ts`](../../apps/frontend/src/components/features/agents/trajectory/useTrajectoryKeys.ts),
[`keyboardShortcuts.ts`](../../apps/frontend/src/lib/keyboardShortcuts.ts)
and [`useStepLink.ts`](../../apps/frontend/src/components/features/agents/job-detail/useStepLink.ts).

# A task's page

## The turn the page shows

A task page shows its conversation up to the newest turn. Its address names
one turn's job (`/{job_id}`). When that is an earlier turn, as in a bookmark or
a link copied before a follow-up, the page puts the newest turn's job in the
address, keeping the query and the fragment, and loads that turn instead. When a follow-up, a
goal round or another tab starts a newer turn, the page moves to it the same
way. Each move replaces the browser history entry, so Back leaves the
conversation, and a reload opens the newest turn with the footer's counts and
**Changes** read for it.

## Opening a task

Every task has the same page: its route's answer holds nothing of the task. So
a move from one task to another changes the page's address in place, with a
history entry as a link leaves, and asks for no route (`showTask` in
`turnAddress.ts`). The router still has the task the page was loaded for, and
would mount the page again even for the task on screen, so every move to a
task, from a row, a link, a notification or code, goes through `taskMove.tsx`.
It also gives up a section that was on its way. From any other page the link
navigates, and that page stays until the task's route has answered.

On a task's page the click replaces the conversation at once with the task
being opened: its title and repository from the sidebar row, an outline of the
transcript, and a composer that takes no text, so nothing typed goes to the
task being left. After **Run** the outline starts with the message just sent,
and the conversation's first message then takes its place. The page draws the
same outline while the task's first read is under way, without a title when the
address was opened directly (`taskOpening.ts`, `TaskOpeningView.tsx`). The
transcript's outline is drawn only after 300 ms, so a task that is read sooner
goes from its title straight to its conversation. Until the address reaches the opened task or goes somewhere else, the sidebar marks
the row being opened rather than the one the reader left. After a second click,
the first click's page arriving late keeps the second row marked
(`useActiveRowKey.ts`).

A task shown before needs no outline. Its page keeps it when the reader leaves:
the turn's row, the conversation, its trajectory and the workspace's changes. A
click on its row, Back and Forward then show it on the first render, and the
page reads what was added since. The copy is found by any turn of its
conversation: if another turn has started meanwhile, the page shows the copy
and goes on to that turn in one step, as after a follow-up. A running turn's
stream opens after that read, from the last record the page holds. The copies
belong to the account's read scope and go with it on sign-out or a change of
account. There are at most 20, with at most 24 million characters in all: the
conversations shown last, and those read ahead. One is dropped when its
conversation is deleted, archived or restored, and when the server answers 404
or 403 for it (`shownTasks.ts`, `shownTaskState.ts`).

A first click finds such a copy too. While the task list is shown and the
browser is idle, it reads the 12 conversations with the newest activity, two at
a time with a pause after each, and keeps them as if the reader had left them.
A conversation whose turn has ended since, or that has a new turn, is read
again from where its copy stops. These are plain reads of the turn's row, the
conversation and its trajectory: none marks a conversation read, wakes its
sandbox or opens its stream. The ones read ahead are the first to be dropped,
so they take no room from the tasks the reader left. A conversation with more
than four pages of steps is left to its page. Nothing is read ahead while the
tab is hidden or the list is collapsed, or for a reader whose browser asks for
little data (`tasksAhead.ts`, `useTasksAhead.ts`).

A proxy in front of the service may limit the requests of a browser, and reading
ahead must leave the page's own room. So it reads the next task only while there
is room for it among 100 requests in 10 seconds, those of the page and of the
browser's other tabs included. That is enough for one page, all its tasks and
some clicks, so a click soon after a page has loaded finds its task read;
several reloads or tabs in a row wait. After an answer with the status 429 it
reads nothing ahead for a minute, and for a day it keeps to 24 requests in 10
seconds. A row that the pointer rests on or presses is read at once in any case.
The browser's own record of requests is what is counted, and the tabs share the
count in its storage (`readsPace.ts`).

A reader who clicks quickly through the list passes most tasks. On a task
opened within 700 ms of the one before, the page shows its copy at once and
waits 300 ms before it reads the task again, or reads what stands beside the
conversation: usage, timings, connections, waiting messages and the workspace's
changes. A page left before then sends none of these (`onceRested` in
`taskOpening.ts`). A read that a page makes only for something beside its
conversation belongs in `onceRested` too.

A long conversation opens at its end, so the turns that surely lie above the
view are drawn after the others, one by one and the nearest first. Until then
each is as tall as the browser takes a skipped turn to be, so nothing in view
moves. One that comes near the view before its time is drawn at once
(`laterTurns.ts`).

The click starts the task's reads: its turn, the conversation page it opens on
and the newest page of its trajectory, all at once. A mouse resting on a row
for 150 ms or pressed on it reads them ahead, the trajectory only once the
turn's row is here and only for the row the reader is still on, because a page
of it can be large. The keyboard's focus resting for 150 ms, or a finger held
for 50 ms, reads all but the trajectory, because focus stops at every row on
its way down the list and a finger rests before it scrolls. Moving along the
list reads nothing. On a page that is not a task's, the task's route is asked
for as well, and the new-task page loads the task page's code once it is idle
(`TaskPageAhead.tsx`). A read made ahead answers one opening within 10 seconds,
and a change the owner's change stream reports drops it sooner. While that
stream is not live, as on a deployment without it or while it reconnects,
nothing would drop it, so a read made ahead that has already answered is not
used and the click reads again (`AgentReadScope.prefetch`, `useRowOpening.ts`).

The page reads the trajectory beside the turn's row. A turn's steps and texts
stand over its reply and would push it down if they were drawn later, so the
page waits up to 100 ms for the newest page of them and draws it with the
conversation. Older pages are drawn as they come, the newest attempts first
(`stepsRead.ts`). Of a task shown before, the page reads only the attempts
after the last one it holds whole. When the row tells of more than was read,
because the turn ended or began again between the two reads, the page reads
those attempts once more.

A running turn's stream opens once all of that is held, so it brings only what
is new (`useTurnStream.ts`). The page draws its records together, at most ten
times a second (`useTrajectoryLog.ts`), and each adds to its span by the rules
that the server follows (`lib/trajectory/`). When the turn is over the page
reads the task again. A stream that fails is opened again after a pause that
grows to 30 seconds, and the page reads the task again meanwhile. After one
refused with a 429 it reads only the turn's row.

## The header's controls

The header has two rows: the title, the status pill and the task menu above,
and the view tabs and the controls below. Where the header is wide enough it
puts the title beside the controls on one row, which leaves the conversation
more of a short window's height, and there the repository name shortens before
the title does (`useHeaderRows.ts`). The header's own width decides, since the
sidebar beside it can be from 180px to 520px wide. One row needs 72rem
(1152px), which holds every control that can show at once, the status pill and
a title of 12rem; a header in two rows takes one row from 74rem, so a header
that only just fits does not flip as it is resized. While the sidebar moves,
the header is judged at the width it will have once the sidebar stops: it takes
two rows as soon as an opening sidebar would leave the row too little room, and
one row only once a closing sidebar has gone, so the rows never change while
the sidebar moves. A font that draws the controls wider than these widths allow
for would cut the title short, so a title left less than 10rem in one row sends
the header to two rows, and it takes one again only where the title has its
10rem. The header judges its rows again when fonts finish loading or the root
font size changes. The outline shown while a task loads has the rows its header
will have. In two rows the title's row is two lines tall whether it needs the
second one or not, so the view tabs are at one height in a fork and in any
other task. The repository, a fork's source and its badge are one line, beside
the title or under it, and the names are cut short where they do not fit; only
in a header narrower than 26rem do they wrap onto more lines. The
view tabs are plain words; the current one is drawn in the foreground's ink
with a rule under it. All three have one weight, so a tab
keeps its width when it becomes current. With forced colours (Windows High
Contrast), which drop the rule's fill, the rule is drawn in the system's
highlight colour.

The controls after the view tabs are the to-dos and subagent toggles, the
activity control, **Changes**, **Stop** and the workspace toggle, and each
keeps its place when the tab or the run changes (`HeaderControls.tsx`). The
activity control, which only Chat has, shows only its icon, with **Activity:**
and the level as its accessible name and tooltip, and keeps its place on the
other tabs. The to-dos toggle and the subagent toggle, which opens the subagent
pane from 1024px and the to-dos window's list of subagents below, show on Chat
once the turn has to-dos or subagents, each with its count, in places as wide
as counts of two digits. **Changes** keeps its place before the turn has
changed a file, as wide as a rounded count of thousands, and **Stop** keeps its
place while no run is live, as wide as the wider of **Stop** and **Stopping…**.
A control that comes or goes fades in or out over 160 ms. A hidden control is
inert. When the control that has focus goes, focus moves to the next control in
the header that shows, not to the page. While the run stops, **Stop** is marked
unavailable rather than disabled, so it keeps focus, and a press or Esc does
nothing more. The header is a size container (`conversation-header` in
`task-header.css`), so the sidebar beside it narrows it too. Below 42rem **Stop**
drops its Esc hint, which its tooltip still gives; there Stop's place keeps the
width of **Stop** alone, and Changes' place the width of a count of hundreds. A
narrow header keeps no place for a control that is not shown. Below 42rem the
to-dos and subagent toggles take no room before the turn has to-dos or
subagents; they lead the row, so the controls after them stay put when they
come. Below 34rem, as beside the open sidebar on a 768px screen, **Changes**
takes no room before the turn has changed a file, and below 22rem, as with a
large font beside the sidebar, neither do the activity control on another tab
nor **Stop** between runs. Below 38rem the controls keep one row whatever the task records,
so the header takes no second row of controls as a task's data arrives, and the
outline shown while it loads needs no more than that row. The view tabs give up
the width the controls need: first the space between them, then the ends of
**Trajectory** and **Context**. Below 34rem **Stop** shows its square alone,
with its name for a screen reader and in its tooltip, **Changes** comes before
**Stop** and is as wide as its own count, and the to-dos toggle is left to the
line on the message box, which has the same one; while a subagent's
conversation is shown there is no message box, so the header keeps the toggle,
and the controls wrap onto a second row where the whole tabs do not fit beside
them. Otherwise they wrap only in a header so narrow that they would leave the
tabs less than 5rem.

The title row ends with one status pill for the shown turn's run
(`RunStatusPill.tsx`). It reads **Queued**, **Setting up**, **Starting agent**,
**Awaiting reply**, **Thinking**, **Retrying**, **Running tool**, **Needs review**, **Finishing**, **Stopping**, **Done**, **Stopped**,
**Waiting for sign-in** or **Failed**, followed by the run's time: from the
message being sent while it is queued, from its start while it runs, and from
its start to its end once it has ended. A turn that ended because its agent
was not signed in to its owner's own plan reads **Waiting for sign-in** while
it is still the conversation's latest turn, as its sidebar row does: signing
in is the owner's next step, and the turn's card offers it. While the agent waits for an answer to a
question it reads **Needs review**. From the model provider refusing a request
until the model answers it reads **Retrying**. Its dot has the colour of the state
(blue while the run is under way, green when done, amber when waiting for a sign-in or an
answer, red when failed, grey when stopped, queued, retrying or stopping; `stateTones.ts`) and pulses while the run is
live, except under reduced motion. The pill keeps one width whatever it says,
12rem, so the title does not move as the run goes from one state to the next.
Below 42rem it shows the time while the run is live and the state once it has
ended, and the rest is its tooltip and accessible text. In English
**Waiting for sign-in** is the one state wider than the pill: with a time of
hours, and below 42rem. The pill grows for it once, as the run ends. The pill,
the status line in the transcript and the message box, and the sidebar row's
icon all read one state, derived from the turn's row and its records (`runState.ts`). The run
is **Finishing** from the agent CLI's closing `result` record until the job
ends, while the platform saves the workspace. **Stop** is a secondary button
with a square for its icon, so it does not compete with the message box's send
button, and it stays until the run has ended. A phone has no such header, but
one bar ([On a phone](web-phone.md#on-a-phone)).

Left of the pill, the context meter shows the input size of the main agent's
latest finished request, such as `38.8K / 200K · 19%`, and opens the Context
tab (`ContextMeter.tsx`). The window and the share show only when the agent
reported a window. Claude Code reports its windows when a turn ends, so until
then a run takes the window last reported in the conversation by a run of the
same agent on the same model, and the tooltip says that an earlier run
reported it. A window is never carried across a change of agent or model, or
from a run whose model is unknown, so a task's first run has a size alone
until it ends. OpenCode and Kilo report no window. From 70% of the window the
meter is amber and says **High**, and from 90% it is red and says **Nearly
full**. After the agent has compacted the conversation it keeps the size
without the warning, and its tooltip says so, until the next request finishes.
Its name and tooltip say that it is the latest request and not what the window
holds now, which no agent reports. The meter keeps one width, also while
nothing is recorded. Below 42rem it shows the size and the share, with a
triangle in place of **High** and a filled octagon in place of **Nearly
full**, and the rest is in its name. Below 22rem the header has no meter, so the
title stays readable.

Some endpoints report no input size, or count it as 0. No request has an empty
input, so the size is then unknown. The Context tab and Context insights say
**Not reported** for such a request, and the meter keeps the size of the one
before it. The meter itself says **Not reported**, beside the window where one is
known, only while no request of the conversation has a size. An endpoint
translated from chat completions counts the input only as an answer ends, so
until then the size of the request before it stays too.

Where the header is one row, the meter shows what fits in the room the controls
leave beside a title of 10rem, so it never sends the header to two rows. With
42.5rem of that room it shows everything. From 36rem it shows the size, the
share and the mark, and from 32.5rem the share and the mark alone, the size
when no window was reported, or a dash when the size was not. A header that takes one row leaves at least that.
Below 32.5rem, as in one that keeps its one row while it is narrowed to 72rem,
there is no meter.

The meter reads the usage in the trajectory the page already holds and streams
(`latestRequest.ts`), so it follows the run with no request of its own. It
stays empty until the whole trajectory has been read once, also when a read of
it failed part-way. It does not read the Context tab's endpoint. The two find
the latest request, its window and the compactions after it by the same rule, so
a change to `storage/_sql/context_steps.py` can also belong in
`latestRequest.ts`.

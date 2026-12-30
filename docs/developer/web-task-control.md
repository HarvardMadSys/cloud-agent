# Stopping, forking and restoring a task

## Stopping a run

**Stop** in the header, or Escape, stops the running turn. Escape stops it from
outside every field, and from the message box while the box is empty; a box
holding text or a staged attachment keeps the key, and so does a key that ends
an IME composition. Open layers take Escape first: a tooltip, a menu, a
dialog, a turn preview and the step inspector each close before a later Escape
stops the run, and an Escape inside the workspace pane closes the pane.

The button reads **Stopping…** from the moment it is pressed until the turn
has ended, and the status pill reads **Stopping**. The state comes from the
job's `cancel_requested`, so it is the same after a reload or a visit to
another chat, and a second Stop is not sent.
**Run stopped** appears once the job is `cancelled`. When the agent CLI ended
the interrupted turn itself, the conversation keeps its context and the
message box takes a follow-up at once (see
[context recall](context-recall.md)). When it did not, the session is lost and
the task continues in a new task, as the next section describes.

The card of the conversation's newest run, when that run stopped or failed,
offers **Resume**, **Retry** and **Fork from run N**. Resume asks the agent to
continue, and Retry sends the run's message again. Both send by themselves and
leave the draft alone, with the skills, model and reasoning effort chosen in
the message box. Like Watch PR and merge, each is an idle-only message bound to
that run, so the server refuses it once a newer turn or a waiting message
exists. Retry is not offered for a goal round or for a message the page holds
only in part, and a message with files stays on the card disabled, since the
files cannot be sent again. Fork from run N forks at the last earlier run a
fork can start from and asks in the same dialog as Fork from here. It is shown
and unavailable where that run's Fork from here is, with the same reason, as
the next section describes. A failure that another message would meet again,
such as a repository that is too large, offers none of these. When the
workspace has changes, the card has **View changes**, and the (i) beside its
title says that it shows the whole workspace and not only this run's changes.

The card also says what the run left, only from its recorded calls: how many of
the agent's edit and write calls succeeded and in which files, such as **2
edits to wordstats.py were saved.** It names three files and counts the rest,
and leaves out files outside `/workspace`. What a command changed is in no
record, and a command may also have undone an edit, so the line is in the past
tense and the same (i) adds that commands may have changed files too. An agent
whose edits are not recorded as edit or write calls, such as Codex, gets no
such line. Neither does a workspace that a read found without changes, a task
whose session is lost, since its workspace may be gone, or a run with a later
one, which may have changed the files again. Commands left in the background
are listed in the same card, as [Commands left in the
background](#commands-left-in-the-background) describes. The card says nothing
of what the run did not do, which no record holds.

In the message box, `/stop`, `/retry`, `/fork`, `/model`, `/diff` and `/export`
stop the run, send the newest run's message again by Retry's rules, fork the
turn on screen, open the model picker, open the Git view and download the task
log. Each is a command only when it is the whole message: `/diff is wrong` is
sent to the agent as written. A command that cannot act now stays in the menu
with its reason, and choosing it shows the reason under the box until the
reason changes or the owner types.

Sources: [`useJobRunActions.ts`](../../apps/frontend/src/components/features/agents/job-detail/useJobRunActions.ts),
[`escapeStopsRun.ts`](../../apps/frontend/src/components/features/agents/composer/escapeStopsRun.ts),
[`runRecovery.ts`](../../apps/frontend/src/components/features/agents/job-detail/runRecovery.ts),
[`savedEdits.ts`](../../apps/frontend/src/components/features/agents/job-detail/savedEdits.ts)
and [`useJobCommandActions.ts`](../../apps/frontend/src/components/features/agents/job-detail/useJobCommandActions.ts).

## Forking a task

**Fork** in the task menu forks the turn on screen, **Fork from here** on a
reply forks at that reply's turn, and **Edit & rewind** on a prompt forks at
the settled turn before it and carries the prompt
([Sandbox groups and Fork](context-recall.md#sandbox-groups-and-fork)). Each
asks first, in the page's own dialog, and nothing is sent before the owner
confirms. The new task gets
[a copy of the files](context-recall.md#files-of-its-own), and this one stays as
it is. The dialog says that the files are those of that point only where a run
followed and has `files_saved`. Where a run followed without it, a note says that
they are copied as they are now. If the answer says `now` although the dialog
said otherwise, the toast says so.

**New chat in this workspace** in the task menu also goes on from the turn on
screen, but on the same files. Its dialog warns that the two tasks can overwrite
each other's edits. It is for a second conversation about the same live work,
such as a question on the side or an agent that reviews while another writes. It
is unavailable when Fork is, for the same reason.

While the fork is created, the control that asked shows a spinner and is named
**Creating fork…**, or **Starting chat…** for a new chat in the same workspace.
The other Fork controls wait, and a toast says so. When the
fork is ready, the toast links to it and the page opens it. A page the owner
left meanwhile does not move, and the toast's link is the way there. The page
tells the task list about the new conversation, so it is listed without a
reload; after a failed request the list reads again, because a lost response
can hide a fork the server made. Edit & rewind's message is saved as the new
conversation's draft, so the message box has it however the fork is opened,
and after a reload.

The task menu's Fork stays on screen when it cannot fork the turn on screen.
It is marked `aria-disabled`, so it keeps focus, and its tooltip says why: the
run is still going, a fork is being created, the task is archived, or the
server's reason. A job's `native_fork_unavailable` is that reason
(`workspace`, `running`, `forking`, `not_succeeded`, `runtime`,
`subscription`, `host` or `session`, in the order the server checks them), and
it is null exactly when `native_fork_available` is true.

Fork from here and Edit & rewind are unavailable in the same way, with the
reason in their tooltip, which a tap opens too, while a run or a fork is going in the conversation's
workspace and while the task is archived. A message offers neither control at
a turn the server cannot fork for a lasting reason (the turn did not succeed,
its agent, subscription or host cannot fork, or its session is not ready), and
a task with no workspace offers neither on any message. For the turn on
screen, the task menu's Fork says why.

A task that works in the same sandbox as the task it came from has a **Shared
workspace** badge in its header, whose tooltip names that task; in a header of one row, or one of 26rem to 56rem, the badge shows
only its icon. A fork copies its source's turns but not what was done in them,
so its Trajectory reads that from the tasks that ran them:
`GET /v1/agent/jobs/{job_id}/thread/trajectory` for the turn it was forked from
(`fork_anchor_job_id`), then up a chain of forks, at most four tasks. The
inherited steps come first, faded, above a divider that says **Forked from
“title” at turn N** and links to that task. If an earlier task in the chain
cannot be read, or the chain is longer than four tasks, the divider says that
the earliest steps are missing. If the read fails, the divider offers
**Retry**, and opening the Trajectory again also reads again. Run details is
offered for the fork's own turns only. Context's notes on copied runs link to
the same task.

Sources: [`useJobRunActions.ts`](../../apps/frontend/src/components/features/agents/job-detail/useJobRunActions.ts),
[`ForkConfirmDialog.tsx`](../../apps/frontend/src/components/features/agents/fork/ForkConfirmDialog.tsx),
[`forkAvailability.ts`](../../apps/frontend/src/components/features/agents/fork/forkAvailability.ts),
[`useForkLineage.ts`](../../apps/frontend/src/components/features/agents/fork/useForkLineage.ts)
and [`fork-lineage.spec.ts`](../../apps/frontend/e2e/fork-lineage.spec.ts).

## Restoring files

Where an admin keeps restore points
([Restore points](operations.md#restore-points)), every run that has ended has
**Restore files** in its footer. It asks in a dialog that first compares the
files with those before the run, and lists what is deleted, what goes back to
earlier contents, what comes back and what stays as it is. Nothing can be
confirmed before that list is there. It is made anew after a refusal, and after
a run that started meanwhile. The dialog also says that the restore
covers other tasks' changes to these files and the owner's own.

Restore files is `aria-disabled` with the reason in its tooltip while a run goes
on, while the task is archived, and where the files before that run were not
saved (`files_not_saved`). A conversation whose runs have no `files_saved` shows
nothing of this and asks the server nothing.

Under the footer of the run it followed stands a line for each restore, those
that another task on the same files made included. The last one has **Put back**,
which undoes it through the same dialog, and an undone one **Restore again**. A
restore whose answer never came says that its outcome is not known. Until
another run or restore came after it, **Retry** compares the files and sends the
same request again, which the server does not do twice. One that changed nothing
has no line.

A task whose agent session is lost can still restore its files. The host first
ends everything that the task's agent left running, commands in the background
of its earlier runs included, such as a development server. A sign-in that is
open in the Terminal stays. Until the lost run has ended on the server, the
restore is refused (`files_in_use`) and can be tried again.

After a restore, the page reads its count of changes, Changes and Files again.

Sources: [`useFileRestores.ts`](../../apps/frontend/src/components/features/agents/restore/useFileRestores.ts),
[`RunFiles.tsx`](../../apps/frontend/src/components/features/agents/restore/RunFiles.tsx),
[`RestoreFilesDialog.tsx`](../../apps/frontend/src/components/features/agents/restore/RestoreFilesDialog.tsx)
and [`restore-files.spec.ts`](../../apps/frontend/e2e/restore-files.spec.ts).

## Idle sandboxes and tasks that can't continue

A sandbox stops after `AGENT_CHAT_IDLE_TIMEOUT_S` without activity and keeps
its files and the agent's session (see
[the idle clock](operations.md#the-idle-clock-and-safety-watchdogs)). While a
task's sandbox is stopped (`resident_state` is `stopped` and `native_state` is
`ready`) and no turn is queued or running, a line under the message box says
that sending restarts the sandbox with its files. It shows once the
owner types something other than spaces, and then stays for the visit. It sits
in the margin the composer always has under the box, so it moves neither the
box nor the transcript. A screen reader reads the whole sentence with the box,
as its description, before and after the line shows.

A task whose agent session is lost (the job's `native_state`, or its newest
attempt's `context_status`, is `lost`) can't take more messages. The run's
card keeps its own message, so **This response was stopped at your request**
appears only after the owner's Stop, and adds a line on what lost the session:

| Line | When |
| --- | --- |
| The agent was stopped before it could save its session | The attempt's `context_status` is `lost` and the job is `cancelled` |
| This run ended before the agent could save its session | The attempt's `context_status` is `lost` and the job failed or was interrupted |
| The sandbox was deleted, or lost with its server | The turn kept the session, no later turn ran, and `native_state` is now `lost` |
| The agent session was lost | Any other case, such as a turn that never ran or one with a later turn after it |

A sandbox group in state `lost`, such as one whose checkpoint is
invalid, reports `native_state: lost` for each of its chats, since the server
refuses their follow-ups with `sandbox_context_lost`.

**Continue in a new task** takes the place of the message box. It opens New
task on the same repository with the task's agent, model, reasoning effort and
branch: the conversation's branch when its agent opened a pull request from
it, and the branch the task started from otherwise. Text already in the New
task box and its plugins stay. The new task does not get this conversation or
changes that weren't pushed, and a task in Scratch continues in a new task in
Scratch, whose sandbox starts empty. The panel says this.

Sources: [`TaskContinuity.tsx`](../../apps/frontend/src/components/features/agents/job-detail/TaskContinuity.tsx),
[`RunOutcome.tsx`](../../apps/frontend/src/components/features/agents/job-detail/RunOutcome.tsx),
[`conversationJob.ts`](../../apps/frontend/src/components/features/agents/conversationJob.ts)
and [`lost-task.spec.ts`](../../apps/frontend/e2e/lost-task.spec.ts).

## Commands left in the background

When the turn being read has settled and started commands in the background
with no end recorded, a note under it lists them: each command, the file its
output goes to when the runtime named one, and **Open terminal**, which opens
the chat's Terminal tab. The note says a command started and may still be
running, never that it runs, because the platform does not watch the process.
When the commands are known to have ended it says that instead: Stop ended the
run, or the sandbox has stopped. On an archived task it says that archiving
stops them. A lost session or a restarting agent process does not prove an end,
because a command can outlive the process that started it.
For a run that stopped or failed, the list is a part of its card, and **Open
terminal** is one of the card's actions.

A command that Claude Code runs in the background keeps running after its turn,
and through later turns, until it exits or one of these ends it:

- **Stop** ends the commands that the stopped run started. Commands from
  earlier runs keep running, unless the run is stopped before its message
  reached Claude Code: the host then closes the process, and all commands end
  with it. The same happens when such a run goes back to the queue.
- Archiving or deleting the task ends them all. Deleting it does so at once.
  An archived task's agent process is closed at the host's next heartbeat,
  within about 30 seconds, and only once no turn or Fork is using it, so a turn
  that is running finishes first. A task unarchived before then keeps its
  commands. A goal that is reached ends none, because the conversation goes on.
- Claude Code ends a command at its own time limit: 30 minutes, or up to
  2 hours when the agent asked for it.
- Claude Code itself closes. That happens when the sandbox stops, including
  after `AGENT_CHAT_IDLE_TIMEOUT_S` without activity, which a running command
  does not extend, and when its server is updated, which waits for running turns
  but not for commands. It also happens when the chat is forked, when its model or
  connection changes, and after a turn in which Claude Code had to retry a model
  request or opened a turn of its own that did not end in time. The host then
  ends the commands it left, which the end of its process alone does not. After a
  crash of the sandbox manager they can go on, also in an archived task, until
  the chat's next message or until the sandbox stops.
- The session is lost and the task's [files are restored](#restoring-files).

A process that a command detached (`&`, `nohup` or `setsid` in a call that has
returned) ends with the turn, and so does a `Monitor`. When a command ends
between turns, Claude Code starts a turn of its own to answer it. No run would
show that turn, so the host stops it at once, and the agent reads that the
command ended with the next message.

A run in which Claude Code started a background agent or a workflow goes on
until that has ended. Claude Code cannot set a prompt for later: the host
launches it without its scheduler, so a schedule that the repository brings
(`.claude/scheduled_tasks.json`) does not run either.

With Grok Build, Muse Code and Antigravity a command left in the background ends
with its turn. They too start a turn of their own when a command ends or a
schedule is due. Between two turns the host stops such a turn at its first sign,
and the agent reads what happened with the next message. The next run shows the
tool calls that the stopped turn made, and past 1 MB only their number. Its text
and the permissions it was refused are not recorded. A message sent at that
moment waits until the agent is quiet, for about 5 seconds at most. After such a
turn or the end of a command the host also stops the agent just before it sends
the next message, because a turn that waits for the vendor shows no sign. It
does the same when Antigravity resumes a session, because Antigravity then takes
up a command that the end of its last process cut off. An agent that takes this
stop for the message itself gets the message a second time, unless it has begun
to work on it. If Grok Build's own turn is ahead of the message, its tool calls
are shown and its text is not, and **Stop** ends both.

A run in which Grok Build or Antigravity started a subagent or a workflow goes
on until that has ended. Grok Build takes the results in turns of its own, which
are part of the run: if the last of them fails, the run fails. When a run fails
or is stopped, its subagents end with it. Muse Code's workflows would go on
unseen after the run, and Stop would not end them, so the host launches it
without them.

Only Claude Code records enough to tell. A `Bash` call that runs in the
background, because the agent asked (`run_in_background`) or because its timeout
or a message moved it there, answers with `backgroundTaskId` in its structured
result, and from 2.1.334 with `backgroundOutputPath`. The host stores Claude
Code's `task_notification` that a task ended as a `background_task_ended`
lifecycle event with the task id, the call id and the status. The call's span in
the trajectory has the task's id and ends when the task does: with that event,
with a `TaskStop` call, or with a `TaskOutput` read that reports the task ended,
which leaves its length unknown. A command that ends between turns is recorded
in the next turn, so its call stays open and earlier turns show no note. A
command that a subagent started keeps running in the same way, but the note does
not list it, because its result names no task. Codex, OpenCode, Kilo, pi and
Grok Build record nothing that tells a command in the background from a call
whose result was lost, and show none.

In the command list of the Context view, an end that is recorded in a later turn
counts for the command that started the task.

The output file is under `/tmp/claude-<uid>/`, which Claude Code makes
readable by its member only. The Terminal runs as another user, so the
note says that only the agent can read the file.

Sources: [`TurnBackgroundCommands.tsx`](../../apps/frontend/src/components/features/agents/conversation/TurnBackgroundCommands.tsx),
[`backgroundCommands.ts`](../../apps/frontend/src/components/features/agents/adapt/backgroundCommands.ts),
[`adapter.py`](../../apps/backend/cloud_agent_host/runtimes/claude/adapter.py),
[`session.py`](../../apps/backend/cloud_agent_host/runtimes/claude/session.py)
and [`left_commands_reaper.py`](../../apps/backend/cloud_agent_host/container/left_commands_reaper.py).

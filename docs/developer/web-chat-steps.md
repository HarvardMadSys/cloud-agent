# Steps in Chat

## The three levels of Chat

The activity control in the header opens the menu **Show in chat**, with three
levels. **Standard** is the level of an account that has chosen none. Choosing a
level in a task makes it the account's default, for every task, unless **This
task only** is on, which keeps the choice to that task. Both are kept in the
browser (`transcriptPresentation.tsx`). A level changes what Chat draws, not how
the agent runs.

| In Chat | Compact | Standard | Detailed |
| --- | --- | --- | --- |
| Messages the user sent, the final answer, changed files | Shown | Shown | Shown |
| Questions, an error that ended the run, commands left in the background | Shown | Shown | Shown |
| Steps | One line for each stretch of work | One row each, with its result; a long group folds after five | Every row, open |
| Steps that failed | Counted in the line | A red row with the reason, or counted in the line that folds it | The end of the output too |
| What the agent says as it works | In the line | Shown | Shown |
| Sandbox setup | In the line once ready, else a row | One row | One row |
| Reasoning | Not shown | Not shown | Its first line, which opens in full |
| A link to the run's measurements | Not shown | Not shown | Shown |

Going up a level only adds: what one level draws is at every level above it, in
the same order. The rows are made once from the turn's spans
(`adapt/turnRows.ts`), the same for every level, and the level then decides how
they are drawn (`steps/chatRows.ts`). Request payloads, process figures, IDs,
diagnostics and each update of the to-do list are in the Trajectory instead.

**Compact** folds each stretch of work into one line that counts its steps,
such as "15 steps, 2 failed and recovered" (`steps/WorkStretch.tsx`). What the
agent says along the way is in the line too. Only a turn that completed says
**recovered**; in any other the line reads "15 steps, 2 failed". While the
agent works, the line of the current stretch says what it is doing, and after
how many steps. A stretch that has only the agent's words and no step reads
**Agent notes**. Work folds the same way in running, completed, failed and
stopped turns. The line opens to the rows **Standard** draws, with no group
folded. The final answer is what the agent says after its last step, so an
answer shows as it is written. While a question or a plan of the agent's waits
for the owner, what it said just before stays in view too.

Steps with no message between them are one group, on a ground of their own
(`steps/StepGroup.tsx`). In **Standard**, a group of more than six rows draws the
first five, and its last line says how many steps follow and how many of them
failed, such as "4 more steps · 1 failed". Pressed, the line opens them above
itself: the first of them takes its place on screen (`data-opens-above` in
`heldDisclosure.ts`), and the line, now **Show fewer steps**, ends the group.
A row the reader pressed or moved the focus to is not folded as more steps come.
After a group, the line that says what the agent does is the last row on the
group's ground, where the next step will stand. It names a running call whose own
row is folded, too. **Detailed** folds no steps, and has the reasoning between
two of them in their group.

A step is one row (`steps/StepRow.tsx`): an icon for the kind of call, a title,
its result and how long it took. The title is the description the agent wrote
for a command, and otherwise words made from the call, such as "Edit
wordstats.py"; the command itself is in the open row. The result is a few plain
words, such as "5 failed, 1 passed", an exit code, or the lines an edit adds and
removes (`steps/stepReading.ts`). A row says nothing of a result that was only
received, since receiving one does not mean the call worked. A question to the
owner reads as what was asked and the recorded answer, and opens to its options
(`steps/questionReading.ts`).

Two or more neighbouring edits of one file are one row with their count.
Reasoning or a to-do call between two edits does not separate them, but a
message or another step does. A call that writes a whole file has a row of its
own. A step count is the number of calls its rows stand for, so a row of six
edits counts as six. To-do calls draw no row and are not counted, since the
to-do list opens from the line above the message box. A subagent's own calls
are not counted in the main agent's line.

Only a failed call is red, with the reason as its result. A call the owner's
Stop ended reads **Stopped by you** in grey: the owner asked to stop the turn
(`cancel_requested`), the call belongs to the turn's last attempt, and the call
was cancelled or had no result when that attempt ended. A call stopped any
other way, such as when a turn runs out of time, reads **Cancelled**, also
grey. A call whose runtime answered that it had nothing to do reads
**Skipped**, also grey ([Reading a tool call](#reading-a-tool-call)).

What a step did opens under its row: a command with the last 10 lines of its
output, or 20 when it failed, and an edit with the first 12 lines of its diff.
A button there shows the rest, and **Open in Trajectory** opens the call's own
step in the inspector. **Detailed** starts with every step open, and the other
levels with every step closed. Any row opens at any level, and one the reader
opened or closed stays so when the level changes or new steps arrive
(`steps/rowDisclosure.tsx`).

Reasoning is one line in **Detailed**, which opens in full
(`steps/ReasoningLine.tsx`). The [mark of reasoning](#the-mark-of-reasoning)
stands where a step has its icon. A row carries the reading anchor of each span
it stands for, so a change of level keeps the reader's place.

Sources: [`transcriptPresentation.tsx`](../../apps/frontend/src/components/features/agents/conversation/transcriptPresentation.tsx),
[`chatRows.ts`](../../apps/frontend/src/components/features/agents/conversation/steps/chatRows.ts),
[`StepRow.tsx`](../../apps/frontend/src/components/features/agents/conversation/steps/StepRow.tsx)
and [`WorkStretch.tsx`](../../apps/frontend/src/components/features/agents/conversation/steps/WorkStretch.tsx).

## The mark of reasoning

An open book, from Harvard's arms, which carry three (`ReasoningMark.tsx`). It
stands before recorded reasoning, in the ink of its words, and before
**Thinking…** in Chat, Side chat and the line above the composer, in the accent
colour. The Trajectory keeps its dot there.

While the agent thinks, the mark plays one loop of 3 seconds. Three leaves turn
close behind one another over a faint book, and open as a fan. The book then
fills, which is the mark at rest, and holds before the next loop. Only opacity
and transforms change, so nothing around it moves. With reduced motion the mark
at rest is drawn instead.

## Reading a tool call

The inspector's **Hierarchy** leads from a call's step up to the message that
made it (`useJobDetailPanels.ts`). Trajectory's rows and the inspector read a
common call by what it asked for. A command shows its description, if it has
one, and `$ command`; a file read shows the file and the lines it asked for; a
write or an edit shows the file and how many lines it adds and removes. This
covers Claude Code's, OpenCode's, Kilo's and pi's command, read, write and edit
tools, Codex's commands, and an ACP agent's call whose recorded `kind` is
`execute`, `read` or `edit`. An MCP call and any other tool show their
arguments as JSON. A trajectory row stays one line. A command's row ends with
the last line of its output that has a letter or a digit, and a file call's row
shows its result only when the call failed. A message or a to-do shows its
inline code in the code font, without the backticks (`inlineCode.tsx`). The
inspector shows a write or an edit as a diff of up to 200 lines, and a
command's exit code when the host recorded one, as for Codex and pi, or the
`Exit code N` line that starts a failed Claude Code result. A command's output
shows its last 12 lines in the inspector's summary, whose **Result** tab has
the rest. For a failed command whose result recorded its stderr apart, the
inspector shows the end of the stderr instead (`toolCallReading.ts`,
`ToolCallReadingView.tsx`, `toolStepReading.ts`).

Claude Code reports a call it stopped as a failed result whose text tells the
model so, such as "[Request interrupted by user for tool use]", or, for a call
stopped while it ran, "The user doesn't want to proceed with this tool use…"
followed by a note that corrects it. The host's Claude adapter records such a
result with `native_tool_status: cancelled`, and the host does not count it
among a turn's failed tool calls. That text is written for the model and is not
the call's output. A call's details say no output was recorded before it
stopped; the text itself is in the inspector's **Result** tab. A subagent's
reply leaves it out too, and Trajectory's timeline does not draw a cancelled
call as an error. A cancelled result that is not an error, as Codex records an
interrupted call, is the call's own output and shows as output
(`stopNotice.ts`). Results stored before the host recorded them as cancelled
still read as failed.

Claude Code also answers an edit that would change nothing, such as an **Edit**
whose old and new text are the same, with an error result: `<tool_use_error>No
changes to make: …`. The file is already as the agent wanted it, so the call
did not fail. The host's Claude adapter records an error result whose text,
leading whitespace aside, starts with `<tool_use_error>No changes to make:`
with `native_tool_status: skipped`, and the host does not count it among a
turn's failed tool calls. The web app reads that recorded status, never the
result's words: the call's row in Chat reads **Skipped** in grey, the
Trajectory's row says **Skipped** in grey with no red edge, and the **Errors**
chip, the `e` key and the overview's red marks pass over it
(`turnSteps.ts`, `adapt/turnRows.ts`). In the Context tab's **File
activity** such an edit reads **skipped** in grey, and a cancelled call
**cancelled**; neither counts as a write or as failed
(`file_activity/operations.py`). Claude Code checks for identical strings before
it looks for the file, so an edit whose two strings are the same reads as skipped
even when its path was wrong. Results stored before the host recorded them as
skipped still read as failed.

## To-dos and subagents

The **To-dos and subagents** pane shows the selected turn and attempt's
latest to-do list and delegated agents, when either has recorded data. Every
task loads with it closed, and it opens only from the header's toggle or the
status line's to-dos, never on its own when a task records to-dos. From 1024px
it sits beside the conversation, which narrows to make room; its width is
resizable, from 300 to 640px, and kept in the browser
(`agents.activity.width`). Below 1024px it is a sheet over the page. Leaving
Chat closes it. It shares the right-hand region with the workspace, the
inspector and the subagent pane: opening it closes the workspace and the
inspector, and the subagent pane gives way to it.

The to-do list has one heading, the name of the call that recorded it, with
its progress (**6 of 6**), and each to-do has one mark: a check once done, a
dot while in progress and an empty ring while pending. Any other recorded
state, such as **Blocked**, keeps a chip, and a to-do with no recorded state
shows none. A disclosure in the list turns the app's chevron in place of the
browser's triangle, as every disclosure does
([Shared components](web-parts.md#shared-components)).
Sources: [`JobActivityPane.tsx`](../../apps/frontend/src/components/features/agents/job-detail/JobActivityPane.tsx)
and [`ToolActivityDetails.tsx`](../../apps/frontend/src/components/features/agents/conversation/ToolActivityDetails.tsx).

A subagent's reply, under **Returned to the main agent**, comes from:

- Claude Code's Agent or Task, and OpenCode's and Kilo's task: the call's own
  result, without the text the agent's program wraps it in (Claude also records
  the agent's status);
- Codex: the message of the agent state its `wait` call reports;
- pi: nothing, since it has no subagents.

A tool from an MCP server is never shown as a task list or subagent, whatever
its name. Trajectory links a child step to its delegating step through runtime
ownership records: Claude Code records the delegating call, and Codex the
subagent's thread.

In Chat, a call that started a subagent is a row like any step's, with a plum
mark (`steps/SubagentStep.tsx`). It names the subagent's task, its type, how
many calls it made and its recorded status, or how the starting call ended when
no status is recorded, and how long the starting call took. The instructions the
subagent was given and what it returned open under the row. When Chat shows the
subagent's own calls, they are rows there too rather than among the main agent's
steps.

## The subagent pane

From 1024px wide, a turn with subagents opens the **Subagents** pane beside
Chat, with one box for each subagent of the shown turn and attempt; the
header's toggle counts them. A box shows the subagent's title, status,
duration, number of calls, type and model, the instructions it was given, and
its own transcript, drawn at the level Chat shows. Each box scrolls on its own
and follows its newest record while the reader is at its end. While the pane
shows, Chat leaves the subagents' own calls to it, keeping the calls that
started them. A box's arrow opens the subagent's conversation in Chat, and the
box shows **Current** while it is open.

The workspace, the inspector and the **To-dos and subagents** pane take the
right-hand region while they are open; opening the subagent pane closes them.
Closing the pane lasts while the conversation stays open; the next
conversation, or a reload, opens it again. Its width is resizable and kept in
the browser (`agents.subagents.width`). On a narrower screen the **To-dos and
subagents** pane lists the subagents instead
(`SubagentPane.tsx`, `JobSubagentPane.tsx`).

## Tool calls

Agents run in dangerous mode. Every agent CLI runs without its own permission
prompts, and an MCP call runs without asking the owner: there is no Approvals
inbox and nothing waits for a decision. **Tool permissions**, in the
composer's MCP servers menu, offers **Allow** or **Deny** for each capability
in that conversation; a rule saved as `confirm` before this change runs like
**Allow**. The relay side is in
[MCP servers](operations.md#authorization-and-routing).

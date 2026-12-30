# Chat

## The width of Chat

Chat's transcript and its message box share one column, 48rem (768px) wide
and centred. It does not grow where Chat has more room, and it takes all of
Chat where Chat is narrower. A reply's paragraphs, lists, headings and quotes
stop at 46rem, the text width of the column, so prose, code blocks and tables
end on the same edge as the prompt above them and the message box below. Code
and tables wider than the column scroll inside it. Where Chat is at least
64rem wide, which is the column and 8rem on each side, the turn rail sits in
the margin beside the column. Below that the column leaves the rail 2.5rem on
its right. These widths are of Chat, not of the window: the sidebar, the
workspace and the panes beside Chat narrow it.
Trajectory takes all the width the inspector leaves
([`TranscriptOverlays.tsx`](../../apps/frontend/src/components/features/agents/job-detail/TranscriptOverlays.tsx)).

## The turn rail

The rail sits in the Chat column's right gutter when the conversation has at
least two visible turns, the column is at least 720px wide, the reading area
at least 200px high, and the pointer is fine. Trajectory and Context have
none, and the rail hides while a subagent's conversation is open. The current mark shows the turn being read, not
the running one; it is the longest and has the most contrast. Mark length
shows interaction state only, never message length, duration or tokens. Marks
stay 24px apart; when they do not fit, the rail scrolls on its own and fades
at each end that has more marks. While the pointer or keyboard focus is on
the rail, its other marks darken so they are easy to see.

Each mark is one turn, however many attempts, messages and tool calls it
holds. The rail lists the turns the page has loaded, and **Load older history**
adds earlier turns.

A mark's preview shows the question as sent and, once the turn has ended, the
attempt's last visible reply, capped at 50 and 120 characters, without
reasoning or tool output. Clicking a mark puts the turn's first question about
24px below the top of the reading area, without changing the URL, the
selected attempt or the workspace. Hovering and jumping send no request. The
rail is a named navigation region of buttons with one mark in the tab order;
arrow keys, Home and End reach the others, and the current mark has
`aria-current`.

A hovered mark's preview closes within 100ms after the pointer leaves the
rail and the preview. Tab enters the rail on the current mark, and a focused
mark shows its preview as a hovered one does. Arrow keys only move focus;
Enter or Space jumps and leaves focus on the rail. Escape closes a preview
without also stopping a running task. The preview gives screen readers the
turn's state and, while the transcript shows an older attempt, that attempt's
number; marks look alike whatever the state. After a jump, a polite live
region names the turn; when the turn is not on the page, the position stays
and a visible notice says it could not be located.

## Reading position

The transcript either follows new output or holds the reader's text in place.
It opens following, and follows again after **Back to bottom**, a scroll to
the live end, or a follow-up the reader sent. Scrolling up, jumping through
the rail or selecting an older attempt holds the position; new content then
marks **Back to bottom** with a dot, named **New content below** in the
button's label and the dot's tooltip, without pulling the reader back. Switching to
Trajectory and back keeps the position, and reloading opens at the end.

The reading area is the visible transcript above the sticky composer. Its
reading line lies 20% of the way down, at most 96px from the top. The turn
being read is the last one that starts above that line, or the newest one when
the transcript is at its end.

Only wheel, touch, scrollbar drag and scroll keys outside a text field count
as the reader scrolling. They cancel a pending jump at once, and reaching the
end with them is the only scroll that resumes following, so a jump to the
newest turn holds even when it lands at the end. When anything else, such as
focus, scrolls the transcript away from the end while it follows, it holds
where it landed. While holding, a reflow keeps the row at the reading line
where it was; if that row is gone, the transcript goes to the start of the
row's turn, or of the nearest remaining turn. A disclosure the reader opens or
closes in a turn, such as a step's row, instead stays where it is on
screen while what it opens or closes lays out, for half a second or until the
reader's next scroll or jump (`heldDisclosure.ts`). That holds while the
transcript follows the end too, where following would carry the toggle off
the top of the view: what it opened lays out below it, and the transcript
then holds its position. Where what it opened is short enough to leave the
toggle on screen, the transcript keeps following, and output streaming in
meanwhile does not count toward that. A press while a jump is still landing
holds nothing.
[`transcript-scroll.spec.ts`](../../apps/frontend/e2e/transcript-scroll.spec.ts)
checks this, **Back to bottom**'s place and the rail's hover in a browser.
The transcript's own scrolling is instant, never animated: an animation would
race the reader and the output that keeps moving its target.

While the transcript follows, output is followed in the task that adds it to
the page (a `MutationObserver` in `useConversationScroll`), so the status line
under a reply stays where it is on every frame and nothing counts as a layout
shift. Growth that adds nothing to the page, such as a late font, is followed by
the `ResizeObserver`, after the frame's own callbacks and before it is painted.

A reply arrives in pieces while it is written, at most five a second. The words
of each piece are drawn over the time the next one takes to come, at most 0.4
seconds (`useTextReveal.ts`), so the transcript moves up mostly a line or two
at a time. A piece is parsed once, when it arrives, and the place reached is
cut out of the parsed text (`markdownReveal.ts`); a line of code and a table's
row are drawn whole. **Copy** takes all the text that has arrived. The complete
message is drawn at once, and so is every piece with reduced motion, on a
hidden page, and where more than 2,000 characters arrive together. A reply that
defines a reference link or a footnote is parsed as one block, so from the piece
with the definition on, each piece is drawn at once. Where frames come later
than the screen usually draws them, the words are drawn in fewer steps.
[`streamed-reply.spec.ts`](../../apps/frontend/e2e/streamed-reply.spec.ts)
checks both in a browser.

The Trajectory's step list follows the same rules (`useTrajectoryScroll.ts`).
While a run is live the list opens at its end and follows new steps. Scrolling
up holds the reader's place, and so does opening a step, from a link too. The
button **N new steps** then counts the listed steps that arrived below, and
goes to the end; pressing it, or scrolling there, follows again. Reading the
conversation again, choosing another agent's steps or a completed answer makes
no known step new. Steps the other agents take while one subagent's list is
read are new once every agent's list is back. A search without a match keeps
the place, and following. A list whose run has ended opens where the page's scroller is, and until the
reader scrolls or opens a step, a fork's inherited steps join above without
moving it.

The transcript and the rail render from the same turn descriptions
(`conversationTurnNavigation.ts`), so every mark has a body to land on.
`useConversationScroll` makes every write to the transcript's scroll position,
and pauses while another view takes the transcript's place; the rail and
**Back to bottom** only ask it to move, and a **Side chat** tab uses it too.
It finds turns by `data-turn-key` and rows by `data-block-key`, keyed by job
id and the row's durable message or span, so a new kind of row needs a
`data-block-key` to serve as an anchor. `useJobConversation` derives the rail's
entries again whenever the trajectory changes, and `sameNavigationEntries`
hands the memoized rail its previous array when no mark changed, so a field
added to an entry must be compared there too.

## Run status in the transcript

Rows that report the run's progress, rather than the agent's work, take one
row each (`StatusRows.tsx`, `transcriptStatus.ts`):

- Sandbox setup is one row. While the sandbox is prepared it reads **Setting
  up sandbox…** with the seconds since a host claimed the run, as the header's
  pill counts them, and it settles as **Sandbox ready** with how long setup
  took on the same clock once `workspace_ready` or the agent's `init` arrives.
  Its tooltip gives the two parts: starting the container, which ends at the
  `started` phase, and preparing the workspace. The claim is the attempt's
  `started_at`. Where no claim is known the row counts from the first phase and
  names the figure **workspace prepared in**. The time before the claim is the
  queue's and shows as **Queued**. The row carries every phase's reading
  anchor. **Compact** has it in the line of the work it belongs to. A setup
  that never got ready, because it failed or was stopped, keeps one row per
  phase at every level, so the step that failed stays visible.
- The model provider's retries of one request (`api_retry` lifecycle events)
  fold into one row that updates in place, such as "The model provider is
  busy. Retrying (6 of 15), next try in 18s." OpenCode and Kilo say why the
  request failed, and the row gives their words. The countdown runs from the
  latest notice's recorded time and delay. Once anything follows the row, it
  reads in the past tense: "The model provider was busy. Retried 6 times." A
  503 reads as temporarily unavailable. The row has no Stop button; the
  page's Stop applies.
- Diagnostics show in the Trajectory and at no level of Chat: a Claude Code
  `[ede_diagnostic]` reason in an error result, the host's count of a turn's
  failed tool calls ("1 tool call failed") and the
  `shared_tool_errors_observed` milestone. A failed call says so on its own
  row. When an error result also has other reasons, Chat shows those.
- While the selected attempt runs, one line says what the agent is doing. In
  Chat it is said in one place (`steps/liveSpeaker.ts`): on the running call's
  own row, which counts its time; in **Compact**, on the line of the current
  stretch of work; and otherwise on a line of its own, the last of the
  transcript. While a tool call runs, the line names it: a command by its text
  (**Running** `npm test`), another call by its summary. A row and the line of
  **Compact** name it by the step's title instead. Otherwise it reads
  **Thinking…** or **Receiving LLM response**. A blue dot stands before the
  words, and the [mark of reasoning](web-chat-steps.md#the-mark-of-reasoning) while it reads
  **Thinking…**. While a request that the model provider refused is tried again,
  it reads **Retrying the model request…**. Before the sandbox is ready it
  reads **Setting up sandbox…**, and the line is hidden while a setup row says
  the same. From there to the agent's first output it names two steps,
  described below. From the agent's closing `result` record until the job ends
  it reads **Finishing…**, and after Stop **Stopping…**. The closing record
  itself, **Agent finished**, is in the Trajectory and not in Chat. The line's
  timer counts from the recorded start of the named call or of the step it
  names, during setup from the run's start, and otherwise from when the page
  first showed the line. The words are a polite live region; the timer and the
  output below are not announced. The Trajectory shows the line as the last row
  of its step list, Context above the composer, and Side chat after its turns.
  In the Trajectory, a running call or a streaming answer that is already the
  list's last step counts the time on its own row instead, so the list does not
  name it twice (`TrajectoryLiveRow.tsx`). While the list shows one subagent's
  steps, the line is above the composer. The line hides while a retry row is
  the last row of Chat, since that row says what is happening.
- Below that line, or with the running call's own row, is a running command's
  latest output: its last line that is not empty, cut to the width, with the
  lines before it in the tooltip (`LatestOutputLine.tsx`). It changes at most
  once every 300 ms. Below the line above the composer its place is kept for
  the whole run, so output that appears or ends moves nothing. In Chat the line
  has no such place: it is as tall as a step's row, so the next call's row takes
  its place and moves nothing. The Trajectory's own row shows the last three
  lines in a box of fixed height. Three agents' events carry a
  command's output while it runs, at most about five a second for each command.
  Codex sends each piece (`item/commandExecution/outputDelta`), and the host
  joins the pieces between two events. OpenCode and Kilo send all of the output
  again with each piece, so the host skips all but the newest piece between two
  events, and it keeps the first 4,000 characters of each. The host stores what
  waited within about half a second, also when the command prints nothing more.
  Once a command has printed more than fits, the host stores no more events of
  its output, and the line says that the output shows when the command ends
  (`liveStatus.ts`). For every other agent the line has no place, since no
  stored event carries a call's output before the call ends.

Between **Sandbox ready** and the agent's first output, the status line and
the header's pill name each step from the attempt's spans, never from a timer
(`liveStatus.ts`):

- **Starting Claude Code…**, with the name of the turn's agent, counts from
  `workspace_ready`, after which the host starts the agent's CLI. For Claude
  Code it lasts until the CLI's `init` record: the host hands over the prompt
  and records `turn_started` while the CLI may still be starting. Every other
  CLI has answered a handshake by then, so for those it lasts until
  `turn_started`. The pill reads **Starting agent**.
- **Waiting for the first response…** counts from that record until the
  agent's first recorded text, reasoning or tool call. The pill reads
  **Awaiting reply**. A follow-up whose CLI process still runs
  (`resident_state` is `live` in the attempt's `started` record) goes
  straight to this step at `workspace_ready`.

The line gives no prompt size, because nothing reports one before the first
response.

In the Trajectory, the host's count of failed tool calls is the last step of
its attempt, and it names how the run ended, read from the turn's row as Run
details reads it: **Completed** · "2 recovered tool errors", **Failed** · "2
tool calls failed", **Stopped by you** when the owner stopped the turn, or
**Cancelled**. Only a failed run is red, in the step list and on the
overview's **Other** lane. A run that completed or was stopped is grey there,
and each failed call keeps its own red mark. While the row does not say how
the attempt ended, because the turn is still settling or a later attempt
replaced it, the step reads **Tool errors** in grey (`runOutcome.ts`).

## The turn footer

Every turn ends with the same row, whether it is stored or the newest and
whatever its state. Once the turn settles, the row has its reply's **Copy** and
**Fork from here**, as icons with their names in a tooltip, then
**Restore files** ([Restoring files](web-task-control.md#restoring-files)) and **View
execution**. The last turn's row starts with the actions on the workspace,
always in this order: **View changes**, **Download**, **Open PR**, **Review**
and **Watch PR and merge**. A card that says why
a turn stopped or failed, or that a first pull request is ready, sits above
the row. The card of a turn that stopped or failed has actions of its own,
**View changes** among them, which the row then leaves out
([Stopping a run](web-task-control.md#stopping-a-run)).

The answer and its files come first, so the row is quiet: muted 12px words and
thin icons at one height, with no border and no fill until the pointer or the
keyboard is on one (`ui-button-quiet`). Its first word or icon starts on the
column's edge. In a narrow window the words lose their icons, which keeps a
chat's row on one line, and under a finger each action is a 44px target of its
own that reaches into the space above and below the row. On a phone **View
changes** says how many files changed, on a grey ground, and **Download** is an
icon. While a download is prepared, a spinner takes its icon's room, or in a
narrow window its word's, so nothing in the row moves; an error takes a line
under the row.

The reply draws its own Copy and Fork from here, since it knows its text, and
puts them in the row
([`replyActions.tsx`](../../apps/frontend/src/components/features/agents/conversation/replyActions.tsx)).
When the turn is stored and another row takes this one's place, the same
buttons move into it, with the focus and Copy's tick.
Where a reply has no such row, as in a subagent's conversation, they stand
under it and show when the pointer or the keyboard is on it.

The row says nothing of the host's process figures, and Chat does not read
them. The task's time and tool calls are on the composer's status line. What
was measured of a run is in the Trajectory, under **Measurements** in its
details. **View execution** opens those details on **Overview**, where a
**Measurements** section opens the tab. In **Detailed** the row also has a
**Measurements** link, which opens the tab at once.

The tab lists every attempt of the run, one after another: CPU, peak memory
and network, the share of the run that was sampled when that is not all of it,
the time split between tools and other work, the table of calls and the table
of the programs they ran. The attempts and their calls come from the turn's
trajectory. An attempt that recorded nothing is listed too.

The host reports an attempt's figures when it ends. While it runs, the tab says
that they come then, and lists its calls from the trajectory. Only the attempt
that ran is read again when it ends, and what the tab shows stays while it is
read. If an attempt's figures can't be read, the tab says so with **Retry** and
still lists the calls with the times their records give. It says that no call
was recorded only once the turn's trajectory has been read. A run's token
counts are in the **Usage** tab beside it, and one call's own timing is in its
step.

A run's reported token counts are in the Context tab, on the **Run N usage**
line above its dashboard. A turn that ran on a model this deployment provides
says so in the conversation. That note sits below the row while the turn runs,
so a note that arrives mid-run adds nothing above its calls. Once the turn
settles, it moves under its newest reply.

The Git view and the download read the conversation's workspace as it is now,
and no earlier version of it is kept, so only the last turn offers them. While
a newer turn is queued or runs, no turn does: the header's workspace button
opens the workspace, whose Git tab has the download of a task in Scratch. A
turn's own recorded changes and pull request stay in its recorded results. Review and Watch PR and merge start
a new turn, so only the newest turn offers them. The row's `data-block-key` is the turn's
job id followed by `:footer`.

Sources: [`TurnActionRow.tsx`](../../apps/frontend/src/components/features/agents/conversation/TurnActionRow.tsx),
[`AttemptMeasurements.tsx`](../../apps/frontend/src/components/features/agents/measurements/AttemptMeasurements.tsx),
[`RunMeasurementsTab.tsx`](../../apps/frontend/src/components/features/agents/trajectory/RunMeasurementsTab.tsx),
[`LedgerUsage.tsx`](../../apps/frontend/src/components/features/agents/conversation/LedgerUsage.tsx)
and [`RunOutcome.tsx`](../../apps/frontend/src/components/features/agents/job-detail/RunOutcome.tsx).

## Turn screenshots and sandbox incidents

After a turn settles, the transcript shows up to six of the latest raster
images written under the workspace artifacts directory between `startedAt`
minus 2 seconds and `finishedAt` plus 5 seconds. The listing is cached per
conversation for 20 seconds, but one read less than 5 seconds after a turn's
`finishedAt` is read again for that turn. A cold or deleted sandbox shows
nothing. A `lifecycle` event with phase `sandbox_incident` (`out_of_memory`,
`container_exited`, `mcp_server_failed`, or a stop that left no copy of the
sandbox) shows as a one-line notice without limits or exit codes.

Sources: [`TurnScreenshots.tsx`](../../apps/frontend/src/components/features/agents/conversation/TurnScreenshots.tsx)
and [`sandboxIncidentNotice.ts`](../../apps/frontend/src/components/features/agents/adapt/sandboxIncidentNotice.ts).

## A turn that ends without a reply

A turn that completed with no answer, no tool call, no command output and no
pull request keeps its Done state, but says where its reply would be that
**The agent finished without a reply.** A turn that ran tools without closing
text did its work and says nothing; one that only reasoned still counts as
ending without a reply. A failed or stopped turn has its own card instead.

Sources: [`turnReply.ts`](../../apps/frontend/src/components/features/agents/conversation/turnReply.ts)
and [`NoReplyNotice.tsx`](../../apps/frontend/src/components/features/agents/conversation/NoReplyNotice.tsx).

## Checking it in a browser

Unit and DOM tests (`useConversationScroll.dom.test.tsx`) cover the
navigation data, focus and an injected box model. Reflow, the sticky composer,
resize timing and real pixel positions need a browser and a conversation with
several turns:

1. Click a middle mark: its question lands about 24px below the top and the
   mark becomes current.
2. Scroll well into a long turn: its mark stays current.
3. Scroll up while output streams: the text holds its position within a few
   pixels and **Back to bottom** appears.
4. Use **Back to bottom** or scroll to the end: following resumes.
5. Try columns on both sides of 720px, reading areas on both sides of 200px,
   and touch input.
6. Open a step, resize the composer, and toggle the workspace while
   reading history: the text stays in place.
7. With about 100 turns loaded, check mark spacing, rail scrolling and
   keyboard access.
8. Fork a conversation: the copied turns have marks and previews.
9. Switch to Trajectory and back: no rail there, and Chat keeps its position.
10. Repeat the keyboard checks in both languages and themes, and with reduced
    motion.

Sources: [`JobDetail.tsx`](../../apps/frontend/src/components/features/agents/job-detail/JobDetail.tsx),
[`TranscriptOverlays.tsx`](../../apps/frontend/src/components/features/agents/job-detail/TranscriptOverlays.tsx),
[`useJobConversation.ts`](../../apps/frontend/src/components/features/agents/job-detail/useJobConversation.ts),
[`TurnNavigator.tsx`](../../apps/frontend/src/components/features/agents/conversation/TurnNavigator.tsx),
[`conversationTurnNavigation.ts`](../../apps/frontend/src/components/features/agents/conversation/conversationTurnNavigation.ts)
and [`useConversationScroll.ts`](../../apps/frontend/src/components/features/agents/conversation/useConversationScroll.ts).

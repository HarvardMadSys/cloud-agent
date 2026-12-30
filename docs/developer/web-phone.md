# On a phone

The page reaches the edges of the screen, under the camera and the home bar, and
its controls keep clear of them. `design/tokens/edges.css` has what is covered at each
edge as `--ui-safe-*`. The app's frame, the page and the task list each keep
their own edge clear (`pt-safe-t`, `pb-safe-b`), so their ground is drawn to it.
A layer over the whole window takes `top-view-t bottom-view-b` when its ground
reaches the edge, as a side pane's does, and `top-clear-t bottom-clear-b` when it
stays inside, as a dialog does.

A touch keyboard makes the window smaller where the browser supports it
(`interactiveWidget` in `app/layout.tsx`). A Safari before 27.3 lays the keyboard
over the window instead, so
[`windowEdges.ts`](../../apps/frontend/src/lib/windowEdges.ts) moves the edges of
these layers to what the keyboard leaves.

Hover styles apply only to a pointer that can hover, since a tap would leave them
behind: `hover:` classes by a setting in `tailwind.config.ts`, and rules in
`design/styles/` by their media query, which `hoverStyles.test.ts` checks. Under a finger
a control is tinted while it is held instead (`touch.css`), and a menu that a tap
opened marks none of its rows.

Return on a touch screen breaks the line in a message box, and **Send** or
**Run** sends it: a message starts a run and cannot be taken back. Command or
Control with Return still sends from a keyboard attached to it (`enterSends` in
`composerKeys.ts`).

Back closes what is open over the page before it leaves the page, one thing for
one press: a dialog, a menu or another popup, a list inside a sheet, the task
list, the workspace, the to-dos and subagents, a step's details, a subagent's
conversation, and the Trajectory or Context tab, from which it goes to Chat.
Whatever opens over a page says so with `useBackCloses(open, close)`
([`backCloses.ts`](../../apps/frontend/src/lib/backCloses.ts)), as every modal
dialog and every popup with `useTopLayerEscape` does already. Each open thing
has an entry in the browser's history. One closed in another way leaves its
entry behind, since taking it out would drop a page that is on its way. The
next thing to open takes that entry over, and Back goes past it. In a new tab,
where no page is before this one, one press ends at the page's own entry
instead, and the next leaves. On a wider screen Back closes only what asks for
it with `backCloses`, such as the drawer with a setting's history.

A phone is a window up to 639px wide, or one as low as a phone held on its side
([`phoneQuery.ts`](../../apps/frontend/src/lib/phoneQuery.ts)). Styles take it
as the `phone:` variant, a stylesheet as `@media theme('phone')`, and a component
that draws something else there reads `usePhone()`.

The task list lies under the page, which slides to the right with its bar and
uncovers it
([`pageAside.ts`](../../apps/frontend/src/app/(agents)/pageAside.ts)). A strip of
56px of the page stays in view, and a tap on it, Escape or Back slides the page
over the list again, turning it back from where it is when it is still moving.
The page stays drawn beside the list with its draft and its place, and cannot be
reached until it is back.

The list has a head of its own there, with **View options** and the account menu
(`PhoneListHead.tsx`). **New project** and **Archived** are in the menu of **View
options**. Its foot has the search field and a round **New task** button
(`PhoneListFoot.tsx`); while a search is open, its filters stand over the field,
and a cross in the place of **New task** ends it.

**For you** comes first: the tasks that wait for their owner, then those that
failed, then those with a result not read yet, at most five rows (`forYou.tsx`).
The open task is not among them, and a pinned one stays under **Pinned**. The
button that opens the list has the number of all these tasks, in amber when one
of them waits, and its name says it too. To know this while the list is closed,
the app reads the questions of running tasks as often as the open list does. The
other tasks follow in one list, **Latest**, until the owner groups them by
project or adds one, which this browser keeps (`groupChosen`). A task under
**For you** is not repeated in **Latest**, unless forks of it are there, which
stay under it. Grouped by project, it is in its project as well.

A row is 60px high there. Its second line has the state in words when the task
waits, runs, is queued or failed, then the project's short name and the time
(`RowWords.tsx`), and its mark is at its end. Holding a row opens its menu. More
shows for a mouse and while it has the keyboard's focus, and a screen reader
finds it after the row.

A task tapped in the list from another page is drawn as its outline before the
page comes back, so the page left behind is not seen again (`useTaskAhead` in
[`taskOpening.ts`](../../apps/frontend/src/components/features/agents/taskOpening.ts)).

A phone's window has one bar, the shell's. Where the app's name stands on other
pages, a task's page puts its title over one line: the state of the shown turn's
run with its mark, the run's time, and as much of the project's name as fits.
Between them come **Archived** and a context that is **High** or **Nearly full**.
The bar keeps its height and the places of its controls whatever the task
records. `ShellHeader` in `shellChrome.tsx` draws it and hands out the place,
which `PhoneBar` in
[`phoneBar.tsx`](../../apps/frontend/src/components/ui/phoneBar.tsx)
fills, so the bar is there before the page knows the task.

**...** at its end opens a sheet (`TaskSheet.tsx`) with what a wider window's
header has: a tile for each part of the task, **Changes** with its number and
**Context** with its share, how much of the steps Chat shows, the to-dos and
subagents once there are any, and the task's actions, **Archive task** and
**Permanently delete…** among them. **Stop** is there only while no message box
shows. **Side chats** opens a list inside the sheet, with those that nothing was
sent in yet, which only this browser has.

Each part of a task, a tab of the workspace or a side chat as well as Trajectory
and Context, is a page over the conversation under the bar (`PART_PAGE` in
`narrowSheet.tsx`). It slides in from the right by its whole width while the
conversation goes a part of the way to the left, and out the same way; a part
opened from another fades in over it (`PaneMotion.tsx`). The conversation stays
laid out beneath, so it keeps its place and its draft, but cannot be reached. The
bar has the part's name over the task's title and the mark of its run, with an
arrow back in place of the task list's button. The name takes the focus as the
part opens, and **...** as the reader comes back.

The to-dos, the subagents and a step's details are glances at what the page is
about, so they are sheets that rise from the foot of the screen over it
(`FOOT_SHEET` in `narrowSheet.tsx`) and leave its bar to be seen. The two lists
are as tall as what they hold, and a step's details as tall as a sheet can be,
so that nothing jumps from one step to the next.

A task's message box is one row there: the **+** button, the text, and one round
button at its end (`PhoneMessageActions.tsx`). That button is **Stop** while the
agent runs, **Send** once there is text, and both when a draft waits for the run
to end; a box at rest has none. A waiting message's **Send now** steers. The
**+** button opens a sheet (`PlusSheet.tsx`) with the model, the reasoning level,
files, skills, MCP servers, SSH servers, the goal and **Prompt options**. The
sheet's lists open inside it, at the height of its first page. A row that opens
something else closes the sheet first, since nothing behind it can take the
focus. A model or level other than the last turn's stands as a chip over the
text, and its cross goes back.

A question of the agent's is a card over the box in place of a dialog, at most
half as high as the page, with its options scrolling and its two buttons in view.
It takes no focus, since that would open the keyboard, and its title folds it.
One message that waits is one line that starts with **Next**; more fold into a
line with their number.

The conversation is set for reading there. An answer is 16px on lines of 26px,
and a step 15px. An answer's code and tables, and the ground under a group of
steps, reach both edges of the screen, so long lines keep more of their width
(`reading.css`), and a table has lines only between its rows.

A task whose last run was done and whose owner has not read the answer opens
at the answer's first line, where the answer is longer than the screen. Opened
again, or after a run that failed, it is at its end as in a wider window
(`useFirstLook` in `useJobConversation.ts`, `startAtAnswer` in
`useConversationScroll.ts`).

In **Files**, **Changes** and **Trajectory** a row is 44px high under a finger.
The strip with the open file's name shows once a file is open.

The pages of **My settings**, **Usage** and **Archived** have their title in
the middle of the bar (`BarTitle`), and what a page adds, such as a connection
or an environment, is a plus at the bar's end
([`PageAction.tsx`](../../apps/frontend/src/components/ui/PageAction.tsx)). In
settings the task list's button is an arrow back to the list of sections. On
settings and Usage each group of rows is a white card on a grey ground, and in
the dark a card with a line around it (`settings.css`; `pageClasses` in
`shellChrome.tsx` names the pages). A row's title is 16px, its button is 34px
high with a target of 44px, and a field in it has no outline until it has the
focus or an error. Figures stand two to a row, and an odd last one takes the
whole row.

A dialog with `sheet` rises from the foot of a window narrower than 900px and
goes back there (`.ui-sheet-panel` in `motion.css`, `exitGhost.tsx`). Its lists
are the cards and rows of
[`SheetList.tsx`](../../apps/frontend/src/components/ui/SheetList.tsx), on the
`cards` ground of `DialogFrame`.

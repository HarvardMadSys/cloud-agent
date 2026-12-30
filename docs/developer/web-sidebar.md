# Sidebar and conversation list

The sidebar keeps its layout per signed-in user in the current browser:
grouping (by project or one list), ordering (last updated or manual), expanded
projects, manual positions and added projects. A project is the group of
conversations on one repository; conversations without a repository go in the
**Scratch** project. **New project**, beside the **Projects** heading, adds a
repository the GitHub App can reach as a project without starting a task. The
new-task page's **Project** picker offers Scratch and every repository the App
can reach. Pinned conversations share one manual order across both groupings
and appear once, outside the project folders.

At a laptop's width the app has no top bar. The open sidebar's first row holds
the app's mark and name, which link to the new-task page, and the sidebar's
toggle; its last row is the account menu. A deployment that names its
organisation shows that name on a second, muted line under the app's name,
linking to the organisation's site in a new tab when it has an address
(`SidebarBrand.tsx`); the About dialog names it too. A closed sidebar leaves a
48 px rail beside the page with the toggle, **New task** and the account menu,
so the page keeps the window's full height. A window with no room for the list
beside the page (`COMPACT_QUERY` in `phoneQuery.ts`) has a 52 px bar with the
toggle, the name and the account menu, and the list lies under the page
([On a phone](web-phone.md#on-a-phone)). An account that has no task list gets that bar at
every width.

Search (Command+K on a Mac, Ctrl+K elsewhere) matches titles and full
repository names across the whole history; a result opens the conversation's
latest turn. One button beside the **Projects** heading, **Search and filter
tasks**, opens the search field. **View options**, the list's grouping and
order, sits beside the field. While the view is not the default one the button
is drawn in the foreground ink, so a choice in effect shows while the field is
closed. A completed turn counts as unread until it is opened. Read
receipts are saved to the account, and open tabs sync them on focus, on
reconnection and every 30 seconds while visible.

Each row has at most one mark, between its title and its time: the first of
these that holds.

| Mark | Meaning |
|---|---|
| Amber, an exclamation mark | The run waits for its owner: an answer to a question, or a sign-in |
| Blue, turning | Running |
| Grey, a clock's hands | Queued |
| Red, a cross | The latest turn failed |
| Green, a check | An unread result |

All are one 14px circle with one line in it, in the 1.2px outline of the
sidebar's other icons (`StatusGlyph.tsx`). Each colour is that of the
state everywhere: blue at work, green done, amber waiting for the reader, red
failed. Each has its own line, so none depends on colour alone. A turn that is done
has no mark once it is read, and one that was stopped has none, since they ask
for nothing. The mark's
label says the rest: whether the result is unread, the state and when the
conversation last moved, such as "Unread result. Done · 3m ago". Screen
readers read it as the row link's description, with or without a mark, and it
is the second line of the row's tooltip (`ConversationStatusIcon.tsx`). The
row of the conversation the task page shows reads the page's turn while the
list has no later one, so the row's mark and the page show a run's end at the
same time (`shownRun.ts`). Once the list has read that turn's end, its reading
wins, so a page whose stream stalled does not keep the row marked as running.

A run starting leaves the sidebar as the reader left it. An owner who turns on
**Fold the task list when a run starts** (**My settings → Task list**, off by
default, kept per account in the browser) has it fold away as a run's sandbox
starts, so the run has the page's width. It folds once for each attempt,
between the attempt's `started` lifecycle phase and the agent's first output,
so opening a run that is already under way leaves it alone, and so does a
start while focus is inside the sidebar. Reopening it lasts until the next
start. The fold does not change the remembered collapse preference, which only
the toggle and its shortcut set (`sidebarFold.ts`, `sidebarFoldPreference.ts`).

Opening or closing the sidebar beside the page, with the toggle, its shortcut
or the fold, animates its width: opening takes 240 ms, the app's entrance
duration, and closing 170 ms, its exit duration. The rail, which shows only
while the sidebar is closed, takes or gives back its width at the same pace, so
the page moves with the sidebar. A
closing sidebar stays drawn, but inert, until it has shrunk away. With reduced motion
the change is immediate (`sidebarMotion.ts`).

Moving to another section of the shell, or to another task, fades the new page
in over 240 ms, from half opacity and 4px higher, so the workspace does not cut
from one page to the next. The page starts higher rather than lower so that a
page that fits the workspace never reaches past its end and makes it scrollable
during the motion. The new page is drawn at once, and nothing waits for the
motion. A task or a section opened from the sidebar fades in at the click, as
its outline replaces the page; if its page is ready before the fade ends, it
continues the fade from where the outline was. A task that shows at the click
(see [Opening a task](web-task.md#opening-a-task)) fades in itself. Moving between the
pages of Admin, or to another turn of the same conversation, does not fade. A
dialog or sheet that opens over the page ends the motion at once, and the
motion leaves no style behind on the page. With reduced motion the change is
immediate (`pageEntrance.ts`).

Opening Archived, Usage, a page of **My settings** or a page of Admin is a
navigation, and the page on screen would stay until the route's own request had
answered. Instead, the click draws the new page's heading and tab title at once,
where the page has them, over an outline, and the sidebar marks it, or the
account menu for Usage. The outline stays
until the router has moved there or somewhere else; a click on the page still
shown takes the reader back to it at once (`sectionOpening.ts`,
`SectionStage.tsx`). The sidebar's and the account menu's links to these pages
are `SectionLink`s. While one is in view it fetches the route's whole payload
once, so a click usually sends the web server no request. The payload holds no
account's data, as these pages read theirs from the API. A new settings page
needs its heading in `SectionOutline.tsx`, where Usage has its own; the heading
of an Admin page is its label in `adminSections.ts`.

The admin console has a search of its own over all its pages, which the same keys
open there as open the task search elsewhere (`admin/palette/`). It finds the
pages in `adminSections.ts` by their label and by the words that
`dictionaries/adminPages.ts` and its Chinese counterpart give each one, so a new
page needs an entry in both. Every result is a link, and Enter clicks it, so a
page with unsaved changes asks before it is left. Results that arrive later go
under those already shown.

Tasks, Admin and **My settings** share this shell. Whether the sidebar is open
is one remembered choice for all three, so its toggle and the account menu stay
in the same places as the reader moves between them; in **My settings** the
sidebar holds the settings navigation instead of the task list. The account
menu lists **My settings**, Usage for an account that may use agents, Admin for
administrators only, and Status where the deployment has a status page, and
marks the area the page is in. An item's `aria-current` is `page` on the page it
opens and `true` elsewhere in that area (`AccountMenuPanel.tsx`).

**Usage** (`/usage`) is the account's own figures: its containers, what they use
now, its token and container-time history, and Context insights
([The owner's Usage page](operations.md#the-owners-usage-page)). It holds
nothing to configure, so it is a page beside **My settings** and not one of its
pages, and the task list stays beside it. It is not the Usage page of Admin,
which covers every account. `/settings/usage`, where it was, redirects to it
(`next.config.js`), and the browser keeps the fragment. Each section also answers
to the id it had there, such as `settings-context-insights`, so a link saved then
still lands on it (`formerId` in
[`SettingsRows.tsx`](../../apps/frontend/src/components/ui/SettingsRows.tsx)).

Moving between the settings pages does not wait for the API either. Each page
shows the last answer the account got, and reads it again behind that. The
answers are kept in the browser's memory under the account they were read for
([`accountReads.ts`](../../apps/frontend/src/components/features/agents/accountReads.ts)),
and a session that ends or changes drops them all. Once Settings is open
and the browser is idle, it reads what the other pages open with, three
requests at a time, so that the first click on one shows its content too
([`settingsPreload.ts`](../../apps/frontend/src/components/features/settings/settingsPreload.ts)).
A read sent before a change never replaces what the change left, and one
that finishes while a profile is being edited leaves the edits alone. A kept
Integrations answer older than eight minutes hides its links until it is read
again, since the authorization they start is refused after ten. A new settings
page declares its read with
[`keptRead`](../../apps/frontend/src/lib/query/keptRead.ts), shows it with
`useRead` ([Shared components](web-parts.md#shared-components)) and adds it to the reads
ahead
([`settings-tabs.spec.ts`](../../apps/frontend/e2e/settings-tabs.spec.ts)).

Usage keeps its answers in the same way
([`usageReads.ts`](../../apps/frontend/src/components/features/usage/usageReads.ts)).
Opening the account menu reads what the page opens with, where nothing is kept
yet ([`usePreloadedUsage.ts`](../../apps/frontend/src/components/features/usage/usePreloadedUsage.ts),
[`usage.spec.ts`](../../apps/frontend/e2e/usage.spec.ts)).

Admin's pages work the same way. Their reads are in
[`admin/reads/`](../../apps/frontend/src/app/(agents)/admin/reads), a file for
each section so that a page does not download the code of the others, and
[`adminKept`](../../apps/frontend/src/app/(agents)/admin/adminKept.ts) keeps
them. One change can show on several pages, so each one sent from Admin makes
every kept answer outdated. A page opened while a change is being sent reads
once it has been answered, or after five seconds; in that case it reads again
when the change ends. A request refused with 401 or 403 empties the kept
answers, and so does losing administrator access. The other pages' first
reads are sent ahead too
([`adminPreload.ts`](../../apps/frontend/src/app/(agents)/admin/adminPreload.ts)),
except those that add up many records or ask another service: the week's usage
that the Overview shows, Usage, what a model connection cost in a week, the
figures of the startups on Measurements, pgAdmin's state and the agents'
updates. The second view of Measurements is not read ahead either. A list
keeps its rows while it is read again, and **Show more** waits for that read
([`admin-tabs.spec.ts`](../../apps/frontend/e2e/admin-tabs.spec.ts)).

## Forks in the list

A Fork or an Edit & rewind stands under the conversation it was copied from,
one step further in for each level, while both are in the same list: a
project's, or the one flat list. Pinned conversations, search results and the
**Archived** page stay flat. A copy whose source is not in the list (archived,
deleted, pinned or not loaded yet) is a row of its own with the Fork mark
before its title, and moves under its source when that loads. A nested row has
no mark; its accessible name says which conversation it is a fork of
(`sidebarTree.ts`).

Siblings keep the list's order. A family stands where its newest activity puts
it, so work in a fork lifts the whole family. In manual order it stands where
its parent was put, moves as one, and a fork moves only among its siblings. A
drop on any row of a family goes beside that family.

A row with forks has a chevron after its title that folds them. Families are
open until folded, and the choice is kept with the rest of the sidebar's
layout. Opening a conversation unfolds the families it is in, once: folded
again while it stays open, they stay so. While folded, the row's mark counts
its hidden forks too. One that waits for an answer or a sign-in comes first.
The row's own run or place in the queue is next, drawn as running when a fork
runs, then a new failure or an unread result, its own or a fork's, then a fork that runs or is
queued, and last the row's own failure once it is read. The label says all of
it and adds the row's own state. A project's first 15 rows, and each 15 that
**Show more** adds, are the rows drawn: a nested fork counts as one and a
folded one as none. The chevron keeps one place, clear of the buttons that
show on hover. In a list narrower than 240px a row with forks shows only More
on hover and leaves its time to the status's label (`ForkChevron.tsx`).

## Deleting a conversation

A row's actions are Pin (or Unpin), Archive and More, whose menu holds the
same two and permanent deletion. With a mouse, the three buttons appear on
hover or focus over the row's mark and time, which keep their places
hidden, so the title keeps its width and fades out where it runs under them.
Pin and Archive are for the pointer only and are not tab stops: the keyboard
reaches both through More, so a row stays two tab stops, or three with a
chevron for its forks. On a touch screen
there is room for one button: More always
shows, touch-sized, beside the title, and a long press on the row opens its
menu. A phone's rows show no button at all ([On a phone](web-phone.md#on-a-phone)).
Permanent deletion is never a
button of the row, and it opens a confirmation that names the conversation;
nothing is sent (`POST /v1/agent/sessions/delete`) until the owner confirms
there. The **Archived** page offers its bulk delete only while its last read
found archived conversations in scope. When a conversation without a
repository is among those to delete, the confirmation says that its files go
with it, and for a single conversation it offers **Download workspace**. The
new-task page does not warn about this.

## Creating a repository

**Create repository**, in the **Project** picker and the **New project**
panel, creates a repository with a README (so it has a default branch) in the
user's personal GitHub account, never an organization's. It needs the GitHub
App's **Repository creation: write** or **Administration: Read and write**
permission
([Credentials](operations.md#2-credentials)). The App does not gain access to
the new repository, and repository-access checks still apply.

## Getting started

An account's first steps are **Connect a model**, **Run your first task**,
**Connect GitHub** and **Choose repositories**, in that order: a first task
needs no repository, because it can run in Scratch. They are shown until the
account has two conversations, archived ones included, or nothing is left to do.
Only the next step is asked for, and in one place at a time:

- On the new-task page of an account with no conversation, three example tasks
  stand under the box, with **Connect GitHub to use your code** below them
  ([New task](web-new-task.md#new-task)). While no model can run, the model set-up notice
  stands over the box in their place.
- When the first task has ended, a card under its reply says what can be done
  with the result, and offers GitHub if it is not connected.
- On every other page the sidebar shows a row with the next step. It is hidden
  while the page itself shows one, and shows in a phone's task list opened over
  that page.

The model step is left out for an account that only uses a model the deployment
provides. Otherwise it is done once `model_connection_required` is false, or
once the owner's newest task ran on their own subscription
(`default_model_connection_id` starts with `sub_`). Until then, while a disabled
connection of the owner's could run (`disabled_model_connections` is above
zero), it reads **Enable your model connection** instead. The GitHub steps are
left out while the deployment has no usable GitHub App. While GitHub is
unavailable no task can start, and no step is offered.

The steps come from `/config`, which is read again on each page change and when
a model connection is saved, in this tab or another. The composer's own reads of
`/config`, after **Create repository**, the **Project** picker's **Refresh** or a
return to the tab, update them too.

**Connect GitHub** and **Choose repositories** do not leave for GitHub when
pressed. The step opens under itself with one sentence on what GitHub will be
asked, and its **Continue to GitHub** button makes the trip. Connecting
authorizes the deployment's GitHub App, with which agents push branches and open
pull requests as the owner, only in the repository each task works on (the
GitHub relay's policy); choosing repositories selects on GitHub which ones the
App may use. The sentences name the deployment by its configured name
(`AGENT_WEB_APP_NAME`). **Connect a model** and **Run your first task** are links
to the Models settings and the new-task box.

**Settings → Getting started**, at the top of the settings navigation, lists
the same steps for every account, new or not, each ticked once it is done, and
links to Environments for an optional repository environment. Repositories can be
chosen there once GitHub is connected. All of these share one first-run check,
`GET /v1/agent/conversations?include_archived=true&limit=2`, and one copy of
`/config`. **Skip**, beside the examples or on the row, hides both for that
account in that browser; **Undo** and the settings page bring them back.

## Conversations API

`GET /v1/agent/conversations` returns `conversations` and `next_cursor`. Each
row carries the latest `job`, the canonical `title`, `archived`,
`last_activity_at` and `forked_from_thread_id`, the conversation it was copied
from while the owner still has that one, archived or not. The `job`'s
`title_source` is `inherited` while the title is the one a Fork copied, with
`(fork of run N)` added, or `(rewind to run N)` for an **Edit & rewind**, which
sends `{"rewind": true}` as the body of `POST /v1/agent/jobs/{job_id}/fork`; N
is the run the copy ends with. A row with either is a copy, so a renamed one
stays marked until its source is deleted.

A side chat is not listed. It is the Fork a workspace's **Side chat** or
**Review** tab makes, with `{"side_chat": true}` as the body of
`POST /v1/agent/jobs/{job_id}/fork`, and it belongs to the conversation it was
opened beside. The project counts, `/jobs` and `/sessions` leave it out too,
and archiving, restoring or deleting that conversation does the same to its
side chats. Restoring it restores every one of them, including one archived on
its own, which no list showed. `GET /v1/agent/threads/{thread_id}/side-chats`
lists the side chats of one conversation, and the **Side chats** button in the
workspace's tab bar shows that list once there is one. It opens a side chat
again in any browser, stops a running one and deletes one. Closing a tab
deletes nothing, and each side chat takes a place in the sandbox until it is
deleted.

| Parameter | Meaning |
| --- | --- |
| `q` | Case-insensitive literal substring of the title or full repository name, at most 200 characters; `%` and `_` match themselves |
| `repo` | Exact repository |
| `temporary` | `true` lists only conversations without a repository; not with `repo` |
| `include_archived` | Include archived conversations; defaults to false |
| `pinned` | `true` or `false` for only pinned or only unpinned rows; omitted, both |
| `limit` | Page size, 1–200; defaults to 50 |
| `cursor` | Opaque cursor from the previous response, scoped to the owner and the filters |

Rows are ordered by pin time, then activity, then thread id. Conversation and
message updates and job transitions count as activity; lease heartbeats do
not. Because a conversation can move ahead of an older cursor, clients reload
from the first page when activity changes. `/jobs` keeps its own semantics.

Sources: [`AgentsSidebar.tsx`](../../apps/frontend/src/components/features/agents/sidebar/AgentsSidebar.tsx),
[`sidebarPreferences.ts`](../../apps/frontend/src/components/features/agents/sidebar/sidebarPreferences.ts),
[`catalog.py`](../../apps/backend/cloud_agent/api/catalog.py) and
[`conversation_queries.py`](../../apps/backend/cloud_agent/storage/repositories/conversation_queries.py).

## Conversation history API

`GET /v1/agent/jobs/{job_id}/thread` answers with a bounded page of the
conversation. The message and job arrays keep their chronological order:
at most 50 turn and message entries by default, `limit` up to 100, and at most
512 KiB serialized. Small histories stay complete. `current_job_id` names the
newest turn whatever the page, and `anchor=true` starts the page at the
selected job. On a conversation that a Fork, an Edit & rewind or a side chat
copied, `forked_from` names the source while its owner still has it: the
`job_id` the copy was made at, its `thread_id` and its current `title`. The
task header shows it as **Forked from**, a link to that conversation.

Pass `next_cursor` as `cursor` to load older history. To refresh, keep older
pages, pass `sync_cursor` as `after`, then pass each returned `next_cursor` as
`after` until it is null. This rereads the two mutable tail turns, so an
in-flight write cannot hide behind a newly allocated ID. Merge messages by ID
and jobs by ID and revision, keeping turn order with each opening prompt
before its replies and mid-turn messages. Every request checks the cursor
against the owner's undeleted conversation.

A message longer than 4,096 Unicode characters carries `content_truncated` and
`next_offset`. Read the rest through
`GET /v1/agent/jobs/{job_id}/thread/messages/{message_id}?offset=...`, at most
16,384 characters per request, with offsets in Unicode characters rather than
UTF-8 bytes or JavaScript UTF-16 units. `thread_preview` marks a job whose wide
fields need the single-job detail read. The page carries no waiting messages:
read the queue from `GET /v1/agent/threads/{thread_id}/messages`.

`GET /v1/agent/jobs/{job_id}/thread/trajectory` reads what was done in the
conversation, the newest attempts first. An attempt comes with its spans, the
oldest first, and their texts: one span for each answer, text, tool call and
event. The attempt's processes and its requests to the model's provider are
left out. A page holds at most `limit` spans, 1,000 by default and at most, and
also ends once its texts pass 4 MiB. While `next` is not null, pass it as
`before` to read on. An attempt too large for one page goes on at the top of
the next. With `after`, only attempts with a higher id are read.

`GET /v1/agent/jobs/{job_id}/trajectory/stream` sends what a running turn's log
gains, as server-sent events: `attempt` when an attempt begins or stands
differently, `record` for each record, and `turn` for the turn's state. A
record's event id is its attempt's id and its place in the log, such as
`12.40`. The stream goes on after the one named by `after` or `Last-Event-ID`,
and ends after the `turn` that says the turn is over.

`GET /v1/agent/jobs/{job_id}/attempts/{attempt_id}/records` reads an attempt's
log as it is stored, at most 1,000 records a page: with `span`, only the
records of those spans. While `has_more` is true, pass the last record's `seq`
as `after`. **Download log** in the task's menu and **Download** in a run's
details save these records, one JSON object a line (`taskLog.ts`). **Raw** and
the copied records of a step show its spans, which the page already holds.

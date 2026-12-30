# The owner web app

The rules each owner-facing feature follows, the endpoints behind it, and what
only a browser can check. User documentation belongs to each distribution; the
app's Help link opens it (**Admin → Settings → General**, `site.docs_url`, seeded from
`AGENT_WEB_DOCS_URL`).

## Sidebar and conversation list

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
([On a phone](#on-a-phone)). An account that has no task list gets that bar at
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
(see [Opening a task](#opening-a-task)) fades in itself. Moving between the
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
`useRead` ([Shared components](#shared-components)) and adds it to the reads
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

### Forks in the list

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

### Deleting a conversation

A row's actions are Pin (or Unpin), Archive and More, whose menu holds the
same two and permanent deletion. With a mouse, the three buttons appear on
hover or focus over the row's mark and time, which keep their places
hidden, so the title keeps its width and fades out where it runs under them.
Pin and Archive are for the pointer only and are not tab stops: the keyboard
reaches both through More, so a row stays two tab stops, or three with a
chevron for its forks. On a touch screen
there is room for one button: More always
shows, touch-sized, beside the title, and a long press on the row opens its
menu. A phone's rows show no button at all ([On a phone](#on-a-phone)).
Permanent deletion is never a
button of the row, and it opens a confirmation that names the conversation;
nothing is sent (`POST /v1/agent/sessions/delete`) until the owner confirms
there. The **Archived** page offers its bulk delete only while its last read
found archived conversations in scope. When a conversation without a
repository is among those to delete, the confirmation says that its files go
with it, and for a single conversation it offers **Download workspace**. The
new-task page does not warn about this.

### Creating a repository

**Create repository**, in the **Project** picker and the **New project**
panel, creates a repository with a README (so it has a default branch) in the
user's personal GitHub account, never an organization's. It needs the GitHub
App's **Repository creation: write** or **Administration: Read and write**
permission
([Credentials](operations.md#2-credentials)). The App does not gain access to
the new repository, and repository-access checks still apply.

### Getting started

An account's first steps are **Connect a model**, **Run your first task**,
**Connect GitHub** and **Choose repositories**, in that order: a first task
needs no repository, because it can run in Scratch. They are shown until the
account has two conversations, archived ones included, or nothing is left to do.
Only the next step is asked for, and in one place at a time:

- On the new-task page of an account with no conversation, three example tasks
  stand under the box, with **Connect GitHub to use your code** below them
  ([New task](#new-task)). While no model can run, the model set-up notice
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

### Conversations API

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

### Conversation history API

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

## New task

The new-task page (`/`) is for its task box. In a 1084 x 685 window the box
starts in the top third, with its controls and **Run** above the fold, and a
414px phone shows the whole box on its first screen. Above the box are only
the heading, with the avatar beside it, and what must be dealt with before a
task can run: the model set-up notice and GitHub's unavailable or
no-repository steps. The suggestions are below it.

On a first visit three example tasks take the place of the suggestions
([`StarterTasks.tsx`](../../apps/frontend/src/components/features/agents/composer/StarterTasks.tsx)).
Those for Scratch need only what the sandbox image has, and leave a file to look
at; those for a repository change nothing, or add one test. Pressing one writes
the whole task in the box, where it can be read and changed before **Run**, and
takes the place of another example but never of the reader's own words. With one
repository the examples name it and pressing one selects it; with several,
pressing one opens the **Project** picker. A task the reader types still has no
project until they choose one. A line under the heading says what an agent does.

A signed-in reader's page arrives with the app's frame in its HTML: the
sidebar with its links, the heading and the task box (`OpeningShell.tsx`). The
box takes typing before the app's JavaScript has loaded, and while the agents,
models and projects load. The app then takes the frame's place with every part
where it was, and keeps the text and the caret. Enter runs nothing until the
choices have loaded. What a first visit adds around the box comes with them,
at once, and leaves the box where it is (`NewTaskHeading.tsx`).

Nimbo, the mascot, sits on the top right edge of the box (`composer/nimbo/`). It
is out of the flow, so nothing makes way for it, and its seat is empty while a
notice stands right over the box. Its eyes follow the pointer, and the box while
the reader types. A poke makes it hop, several fast ones bring rain and then a
rainbow, a stroke makes it glad, and it can be picked up and drifts back when let
go. It cheers while a task starts and sleeps after 45 seconds alone. Its button
comes before the prompt, so Tab goes from the prompt to the task's controls. With
reduced motion only its face changes. The avatar over the heading stays the
account's own picture. Nimbo also stands in the rain on the page for an address
with nothing behind it, and sleeps in an empty archive.

On the box Nimbo can show the weather near the reader (`WeatherDrawing.tsx`):
sun, moon, clouds, fog, rain, snow and thunder, with sunglasses in the heat,
icicles in the frost and a lean into a strong wind. The rain and rainbow of its
own making hide it. It is on until the reader turns it off in **My settings →
Nimbo**, and a poke of Nimbo tells it in words. The browser is not asked for the
place, which is [estimated from the reader's address](operations.md#local-weather).
The weather is read every 15 minutes while the page is shown, and Nimbo is itself
again as soon as there is no current answer. The bubble and the setting carry the
link that Open-Meteo asks for.

What Nimbo does under the pointer is in `nimbo/play.ts`, which is no part of the
page's first load: it comes with Nimbo's reactions, or else at the first touch.
Let go while the pointer moves faster than 0.9 px/ms, Nimbo flies on for at most 1.6 seconds, bounces off
the edges of its pane at most four times and then drifts back.
Shaken, with six turns of the hand in 1.5 seconds, it is dizzy for 2.6 seconds
and answers no poke. The second of two pokes within 280 ms is a spin, and a
press held still for 550 ms tickles it for up to three seconds. It says a line
about a tickle, a flight and a dizzy spell (`sources/playLines.ts`). With the
highest reasoning level the model offers it reads a book
(`sources/deepThought.ts`), and it blinks twice when the theme changes
(`sources/themeChange.ts`). With reduced motion it does not fly.

Nimbo shares in good news, and never in trouble. When the notice of a finished
model setup leaves the box, Nimbo lands in its place without a word
(`sources/landing.ts`). A plan sign-in that was just kept makes it hop and tuck a
card under its scarf, with one line the first time for each plan; a GitHub
connection just made gets a hop (`sources/goodNews.ts`). Such news is told in
the memory of the page (`profile/nimboNews.ts`) and waits there until Nimbo is
back on the box: ten minutes for a plan, 30 seconds for GitHub. With reduced
motion only its face changes and the card is simply there.

While the Pokémon to choose from are open, Nimbo leaves its seat and looks over
their top edge from behind (`nimbo/peek.ts`), so it covers none of them. Its eyes
follow the pointer or the choice in focus. It drifts back when they close, hops
once the pick is saved, and names it in a line that a newcomer hears too
(`sources/companions.ts`). With reduced motion, or where that place is out of
view, it looks from its seat.

The keys that run the task describe the box to a screen reader and are not
drawn: **Run**'s mark and title show them. Each suggestion is a chip with its
title. Its reason and advice describe the chip, and show in a line under the
chips for the chip last pointed at, focused or pressed, so a touch screen shows
them too. Pressing a chip adds opening words for that part of the request to the
box, on a line of their own after the draft, such as *Expected behavior:*, and
puts the caret after them, with a long draft scrolled
to its end. A draft that already ends with those words is left as it is
([`UserHomeInsights.tsx`](../../apps/frontend/src/components/features/agents/composer/UserHomeInsights.tsx),
[`suggestionStarter.ts`](../../apps/frontend/src/components/features/agents/composer/suggestionStarter.ts)).

The box carries its own `aria-label`, in the heading's words, and a placeholder
with an example task. Where the main pointer is fine (`(pointer: fine)`), the
caret starts in the box, after any restored draft, unless focus has moved since
the page opened, such as to the repository menu a returning draft opens. On a
touch screen it does not, so no on-screen keyboard covers the page on arrival.
In Chromium the sidebar link that opened the page still has focus, and the
caret moves from it all the same. When GitHub is unavailable as the page loads,
the box is locked and gives up the caret, and does not take it back when GitHub
comes back.
Before GitHub is connected, **Connect GitHub to use a repository** is offered
in the repository menu and nowhere else on the page; on a first visit,
**Connect GitHub to use your code** under the examples is the other way in.

At the foot of the box, one row holds the **+** menu, **Prompt options**, one
chip for the run settings and **Run**. A row under the box holds the project and
its branch on the left. Where a subscription is offered, the account the task
uses is on the right of that row
([`TaskRow.tsx`](../../apps/frontend/src/components/features/agents/composer/TaskRow.tsx)).
The chip names the agent, the model and, where
the model offers it, the reasoning effort (*Claude Code · glm-5.4 · Auto*).
It opens one panel, 520px wide: the agents as a list on the left, a row each;
the models as one list to search on the right; and the reasoning effort as
segments in a row under both. Neither list has a heading, so the room goes to
the models. Each list scrolls on its own in a short window, and the reasoning
row stays in view. On a phone the panel takes the window's width and the
agents are one row over the models, scrolling sideways, so each model's line
of figures stays on one line. Nothing in the panel opens a layer of its own,
so a model takes two clicks, and a choice leaves the panel open. The panel opens with focus on the model
list, or on its search field once it lists eight models or more, and the arrow
keys move in the list. Among the agents, the arrow keys move without choosing
and Space or Enter chooses, since choosing an agent can move the composer onto
a plan or drop a reasoning level. Escape closes the panel and gives focus back
to the chip. **Run** with no model opens the panel on the model list. A dot on
the chip says that new models are on offer, which the panel lists under the
models (see [Models and the composer picker](#models-and-the-composer-picker)).
**Improve prompt** and its clarifying questions are behind **Prompt options**,
as in a conversation.

Every control in the box opens its popover the same way
(`useComposerPlacement`), and the project and branch do so from the row they
are in: under the composer, 8px from it, lined up with the
control's left edge, and moved left where it would pass the composer's right
edge or the window's. A popover taller than the room scrolls inside. It needs
160px, or its own height when that is less. On a phone, where the agents are a
row over the models, the run settings panel needs 302px: 180px for its models
and 122px for its other rows.

On New task a popover is always under the box. Where the room there is less
than it needs, as in a phone's window, the box and the popover rise together
until the popover fits or the box is at the top of the page. In a window too
short for that, as with a phone's keyboard up, the box goes on until the
popover has what it needs, with the row of controls still in view. The box
goes back once the popover has closed, and not while the pointer is still
down, so what is pressed does not move before its click. The command list may
be open with another popover: the box then rises for the one that needs more.
When the window changes size, the rise is worked out anew. The page's column
is offset for this and not scrolled, so no scrollbar appears and the page
keeps its place. With reduced motion the box moves at once
([`roomUnderBox.ts`](../../apps/frontend/src/components/features/agents/composer/roomUnderBox.ts)).

On a task page the composer is at the bottom of the window and stays there. A
popover opens above it when there is less room under it than the popover needs
and more above, and in a window too short on both sides against its control,
over part of the composer. An open popover keeps its side while its content
changes height, and stays against its control once it is there.

When the composer itself moves or changes size while a popover is open, as
when a notice arrives beside it, the popover follows it and is placed again by
the same rule. The **+** menu is 280px wide; its **MCP servers**
list has a search field from six servers on, and with none, **Add MCP server**
is its main action. **Prompt options** is 384px wide, the project list 560px,
and the run settings panel 520px. The list of commands that `/` opens follows
the same rule, at the composer's width, and stays beside the box in a short
window, since the caret is in the box. The **+** and **Prompt options**
tooltips show below the buttons, clear of the box's text
([`composerFrame.ts`](../../apps/frontend/src/components/features/agents/composer/composerFrame.ts),
[`anchoredPopover.ts`](../../apps/frontend/src/components/ui/anchoredPopover.ts)).
[`composer-popovers.spec.ts`](../../apps/frontend/e2e/composer-popovers.spec.ts)
checks where each popover opens at 1440 x 900, 1084 x 685, phone widths and
short windows, on New task and on a task page.

The box is four lines high at rest, grows with the task to eight lines
and then scrolls, and has no resize grip; its height eases over 160ms, and
changes at once with reduced motion
([`useAutoGrow.ts`](../../apps/frontend/src/components/features/agents/composer/useAutoGrow.ts)).

Opened from another page of the app, New task is drawn at once. The sidebar's
link prefetches the page, and the browser shows a payload it has for five
minutes without asking again (`staleTimes` in `next.config.js`). The composer
starts from the account's last answers to `/config`, `/skills` and
`/mcp/connections`, and reads all three again behind them. Until `/config`
answers, **Run** waits, and nothing the reader chose is dropped for being absent
from the last answer. The `/config` answer is dropped when a model connection
changes in any tab, when GitHub is disconnected in this one and when a read
fails; a session that ends or changes drops all three
([`keptComposerConfig.ts`](../../apps/frontend/src/components/features/agents/composer/keptComposerConfig.ts),
[`new-task-revisit.spec.ts`](../../apps/frontend/e2e/new-task-revisit.spec.ts)).

[`new-task-first-screen.spec.ts`](../../apps/frontend/e2e/new-task-first-screen.spec.ts)
measures the first screen in Chromium, with a first visit, no GitHub and new
models on offer, and
[`run-settings.spec.ts`](../../apps/frontend/e2e/run-settings.spec.ts) checks
the panel's layout and keyboard use at 1084 x 685 and 404 x 685. Sources: [`TaskComposer.tsx`](../../apps/frontend/src/components/features/agents/composer/TaskComposer.tsx),
[`useFocusOnArrival.ts`](../../apps/frontend/src/components/features/agents/composer/useFocusOnArrival.ts),
[`RunSettings.tsx`](../../apps/frontend/src/components/features/agents/composer/RunSettings.tsx),
[`RunSettingsChoices.tsx`](../../apps/frontend/src/components/features/agents/composer/RunSettingsChoices.tsx)
and [`PickerList.tsx`](../../apps/frontend/src/components/features/agents/composer/PickerList.tsx).

## Conversation view

### The turn the page shows

A task page shows its conversation up to the newest turn. Its address names
one turn's job (`/{job_id}`). When that is an earlier turn, as in a bookmark or
a link copied before a follow-up, the page puts the newest turn's job in the
address, keeping the query and the fragment, and loads that turn instead. When a follow-up, a
goal round or another tab starts a newer turn, the page moves to it the same
way. Each move replaces the browser history entry, so Back leaves the
conversation, and a reload opens the newest turn with the footer's counts and
**Changes** read for it.

### Opening a task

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

### Opening Trajectory and Context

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

### The header's controls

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
**Awaiting reply**, **Thinking**, **Running tool**, **Needs review**, **Finishing**, **Stopping**, **Done**, **Stopped**,
**Waiting for sign-in** or **Failed**, followed by the run's time: from the
message being sent while it is queued, from its start while it runs, and from
its start to its end once it has ended. A turn that ended because its agent
was not signed in to its owner's own plan reads **Waiting for sign-in** while
it is still the conversation's latest turn, as its sidebar row does: signing
in is the owner's next step, and the turn's card offers it. While the agent waits for an answer to a
question it reads **Needs review**. Its dot has the colour of the state
(blue while the run is under way, green when done, amber when waiting for a sign-in or an
answer, red when failed, grey when stopped, queued or stopping; `stateTones.ts`) and pulses while the run is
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
one bar ([On a phone](#on-a-phone)).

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

### The width of Chat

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

### A sent follow-up

A follow-up that starts the next turn appears at the end of the transcript as
soon as it is sent, dimmed and marked **Sending…** until the server has it, and
the message box empties at once. The browser keeps the text as the chat's
draft until the server answers, so a reload during the send still has it. A
failed send puts the text back in the box, ahead of anything typed since, with
the reason under the box. Sent again unchanged, it reuses the request's
idempotency key, so a send that did reach the server is not made twice. The
message stays at the end of the transcript until the page has read the new
turn, whose own copy then replaces it. A message sent while a turn runs stays
in the box until the server answers, and then shows in the queue above the
box.

What sent a message often goes with it: Send is disabled at once, and the card
with **Retry** goes when the page shows the next turn. If it had the focus, the
message box gets it, or on a touch screen, where the box would bring up a
keyboard, the conversation. A reader who has moved the focus meanwhile keeps it
there. One rule does this for a task and for a side chat
([`useMessageSend.ts`](../../apps/frontend/src/components/features/agents/composer/useMessageSend.ts)).

A message sent into the running turn with **Steer now** shows where the turn
took it, as the owner's bubble marked **Steer · Trajectory step N**, and the
Trajectory lists it as a **User** step marked **Steer · during step N**. N is
the number of the agent's last step in that turn before the message arrived, as
the Trajectory numbers the turn's steps (`numberSteps`). Chat's mark names the
Trajectory because Chat counts a turn's steps in its own way, by its calls. The
number is there with the message, and the steps are not numbered again for what
the turn does after it (`steerReader.ts`). It can still change while the answer
that the message came into is being written, which counts only if it says
something, and when an earlier attempt or the prompt of the turn is read after
the message. A message shown from its stored copy, as while the conversation's
history loads, reads **Steer** alone. On a screen narrower than 640 px, the mark
takes at most two fifths of its Trajectory row and ends in an ellipsis, and its
tooltip has the whole text
([`SteerBadge.tsx`](../../apps/frontend/src/components/features/agents/SteerBadge.tsx)).

The new turn's workspace status cannot be read until a host takes the turn:
the server answers `available: false`. Until the turn leaves the queue, or a
read of it finds the workspace, the header's **Changes** count keeps the
status the previous turn read.

Sources: [`useConversationQueue.ts`](../../apps/frontend/src/components/features/agents/job-detail/useConversationQueue.ts),
[`useComposerDraft.ts`](../../apps/frontend/src/components/features/agents/composer/useComposerDraft.ts)
and [`useTurnGitMetadata.ts`](../../apps/frontend/src/components/features/agents/reading/useTurnGitMetadata.ts).

### The composer's layout

Under the message box, one row holds the **+** menu, **Prompt options**, the
model and reasoning pickers, and **Steer now** or Send. The row is a size
container (`composer-controls` in `composer.css`). From 640px, in a composer
narrower than 36rem, as beside the workspace or the inspector, it hides the
words that repeat a control's name, such as **Reasoning** and **Auto only**,
and cuts the model's name short, so the row does not wrap. On a phone the box is
one row ([On a phone](#on-a-phone)).

The message box starts at one line, grows to eight and then scrolls. Its
popovers (the **+** menu, **Prompt options**, the model and the reasoning
level) follow the new-task composer's rule. This composer rests at the bottom
of the window with no room under it, so they open above it.

Between the message box and that row, one line of chips names what is selected
for the message besides its text (`ContextBar.tsx`). In a new task these are
the MCP servers, SSH servers and plugins turned on, a goal typed with `/goal`,
an environment other than the project's default, and the skills. In a
follow-up they are the MCP servers, the SSH servers and the skills. The page
reads a conversation's SSH servers when the **+** menu opens, so their chips
come after that. A follow-up's `/goal` sets the goal and sends nothing else,
so its line has the goal alone. The line shows only once something differs
from a default message: a follow-up with the last turn's skills and no server
has none. A server's chip turns it off, and the others open the dialog where
they are chosen, which gives focus back to the message box. Files keep their
own chips above the text. The line never wraps; it scrolls sideways. It gives
no token total, because nothing has measured the message before it is sent. A
follow-up's line ends with the size of the tool schemas in the latest
request's run, when the request meter measured them. Its tooltip says that the
size is estimated.

An agent outside the config's `goal_runtimes`, such as Grok Build, has no goal
in the slash commands or the **+** menu. A `/goal` typed anyway is not sent, and
a line under the box says why. The API refuses such a goal with
`goal_unsupported`, at the start of a task, in a set and in a resume. A goal that
such a chat already has can only be paused and cleared.

On the Trajectory and Context tabs the composer is one line high, with no
controls, until it is used. Focus, a draft, an attachment or open prompt options keep it
whole. It folds again once focus has left it and the press that moved focus
has ended, so a click on a step row selects the row under the pointer
(`composerRest.ts`). Skills and tool permissions, opened from the **+** menu,
give focus back to the message box when they close, on every tab: the menu
item that opened them is gone by then. The queue of messages waiting to be sent is one line
there too until the reader opens it, and lists at most 8rem when open. While
it is folded, that line says **Not sent** when the server refused a message,
whose reason is in the list. Chat keeps the whole composer, and its queue
stays open unless the reader folded it.

A status line 28px high sits on the message box's top edge. It says how many
of the shown turn's to-dos are done (**To-dos 6 of 6**), which opens the
**To-dos and subagents** pane, and gives the task's elapsed time and tool
calls (**Elapsed 2m 48s · 45 tool calls**), which open the Context tab
([Conversation numbers](#conversation-numbers)). When the agent adds to-dos
while the pane is closed, the to-dos are marked for 2.4 seconds, with a pulse
unless the reader asked for reduced motion. The to-dos the page finds while it
reads the conversation are its history and are not marked. While the run is
live, a dot before the time pulses. The line keeps its height while it has
nothing to say, so the box stays where it is when the first number arrives.
On a phone the line keeps the to-dos alone, and a task with none has no line
there, since each line of the box's block comes out of the transcript's
height; when to-dos first come mid-run, the line takes 28px from the
transcript's window, and a reader following the end stays at it. The note
that a sandbox stopped for inactivity shows under the box once the reader
starts writing ([Idle sandboxes](#idle-sandboxes-and-tasks-that-cant-continue)).

With the turn rail, **Back to bottom** sits under it, 16px above the composer,
in the 2.5rem the column leaves the rail at its right. Without the rail it has
the same place from 53rem of Chat (848px at the default root font size), where
the column's own margin holds it (`backToBottomBeside` in
`TranscriptOverlays.tsx`). In both it covers neither the text, a step's row nor
**View execution** at the right edge. In a narrower Chat it sits over the
transcript, at the right end of the composer's top edge, above the status line;
the text beside it shows down to the composer and can be pressed, and the
column keeps its full width. It is solid, with a shadow.

The row that holds the chat column and its side panels is a grid of one row.
The chat column is the first track, `minmax(0, 1fr)`, and each pane open
beside it adds a track of its own width, so opening a pane narrows the column
and its views lay out again in what is left; a pane shown as a sheet takes no
track. [`main-column.spec.ts`](../../apps/frontend/e2e/main-column.spec.ts)
opens the Changes panel beside the Context tab at 1084 and 1024px wide and
checks that nothing in the column runs under it. The row clips what overflows
it and cannot scroll (`overflow: clip` in `JobDetail.tsx`). The transcript's
visually hidden status text is positioned against the column, outside the
transcript's scroller, so the row had content below its end. When something
brought that text into view, the row scrolled: the chat column moved up and
a blank band stayed under the composer until a reload.

The composer's sticky block, its status line included, takes in the chat
column's 16px bottom padding (`JobComposer.tsx`). The block ends at the
transcript's lower edge both at the end and while the reader scrolls back, so
the box stays where it is between the two. Sitting above that padding, the
block dropped 16px as the reader began to scroll back and rose again at the
end.

[`steady-layout.spec.ts`](../../apps/frontend/e2e/steady-layout.spec.ts)
checks these in a browser at 1046x685, with a run streaming.

### Files sent with a prompt

A prompt that carried files shows them as chips over its bubble: a file's name
and size, and an uploaded folder as one chip with its file count. The chips
come from the job's `attachments`, which the conversation's history also
returns for its earlier turns. The agent reads the files under the sandbox's
`/uploads`, which the workspace browser does not list, so a chip gives that
path in its hover text and opens nothing. A follow-up that starts the next turn
shows its chips from the moment it is sent.

Sources: [`SentAttachments.tsx`](../../apps/frontend/src/components/features/agents/conversation/SentAttachments.tsx)
and [`attachedFiles.ts`](../../apps/frontend/src/components/features/agents/adapt/attachedFiles.ts).

### The turn rail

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

### Reading position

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

### Run status in the transcript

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
  words, and the [mark of reasoning](#the-mark-of-reasoning) while it reads
  **Thinking…**. Before the sandbox is ready it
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

### The three levels of Chat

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

### The mark of reasoning

An open book, from Harvard's arms, which carry three (`ReasoningMark.tsx`). It
stands before recorded reasoning, in the ink of its words, and before
**Thinking…** in Chat, Side chat and the line above the composer, in the accent
colour. The Trajectory keeps its dot there.

While the agent thinks, the mark plays one loop of 3 seconds. Three leaves turn
close behind one another over a faint book, and open as a fan. The book then
fills, which is the mark at rest, and holds before the next loop. Only opacity
and transforms change, so nothing around it moves. With reduced motion the mark
at rest is drawn instead.

### Reading a tool call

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

### To-dos and subagents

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
([Shared components](#shared-components)).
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

### The subagent pane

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

### The turn footer

Every turn ends with the same row, whether it is stored or the newest and
whatever its state. Once the turn settles, the row has its reply's **Copy** and
**Fork from here**, as icons with their names in a tooltip, then
**Restore files** ([Restoring files](#restoring-files)) and **View
execution**. The last turn's row starts with the actions on the workspace,
always in this order: **View changes**, **Download**, **Open PR**, **Review**
and **Watch PR and merge**. A card that says why
a turn stopped or failed, or that a first pull request is ready, sits above
the row. The card of a turn that stopped or failed has actions of its own,
**View changes** among them, which the row then leaves out
([Stopping a run](#stopping-a-run)).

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

### Turn screenshots and sandbox incidents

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

### A turn that ends without a reply

A turn that completed with no answer, no tool call, no command output and no
pull request keeps its Done state, but says where its reply would be that
**The agent finished without a reply.** A turn that ran tools without closing
text did its work and says nothing; one that only reasoned still counts as
ending without a reply. A failed or stopped turn has its own card instead.

Sources: [`turnReply.ts`](../../apps/frontend/src/components/features/agents/conversation/turnReply.ts)
and [`NoReplyNotice.tsx`](../../apps/frontend/src/components/features/agents/conversation/NoReplyNotice.tsx).

### Stopping a run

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

### Forking a task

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

### Restoring files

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

### Idle sandboxes and tasks that can't continue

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

### Conversation numbers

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
| Timing stats slices | The share bar and the strip of Timing stats in Context | Each attempt's first recorded span to the end of its last, divided by `GET …/thread/context/timing` into tool runs, thinking, answers, tool arguments and model + harness. **Start-up and wrap-up** is the rest of the elapsed time. It is drawn only when every turn is loaded, every attempt has ended and has its length, and the elapsed time is longer than the spans; only then does the bar add up to the total over it. Otherwise the bar is the spans alone, and on a partly loaded page the total's tooltip says that runs are left out. The strip draws the recorded spans in order; its axis marks no end, since its length is not the elapsed time. |
| Tool runs | Timing stats in Context | The times of the tool calls, overlapping calls once, from the same spans as **Using tools**. |
| Tool calls | The composer's status line | The tool calls of the trajectory, from every turn, loaded or not. A call is one span on every runtime, so the count means the same for each. |
| Steps | The step count in the Trajectory | One for each prompt, answer and tool call, and for each event that `eventStep.ts` counts. A runtime that does not tell its answers apart makes one step for each text and each thought, so the same work can give different counts on different runtimes. Each step is on one of the overview's lanes, **User**, **Assistant**, **Tools** or **Other**. The rows listed without a number, such as **Sandbox setup**, are not steps and are not in this count (see [The platform's records in the Trajectory](#the-platforms-records-in-the-trajectory)). They are not model requests. The tool-call count is lower than **Tools** when the Tools lane holds diffs or results whose call is not known. |
| Model requests | The figures under **What the agent sees now** | The main agent's requests, with the subagents' given apart. |
| Recent growth | The figures under **What the agent sees now** | `recentGrowth` in [`insights.ts`](../../apps/frontend/src/components/features/agents/context/dashboard/insights.ts): the mean change of the reported input over the last ten requests, or since the last compaction where that is nearer, and how many more requests like them fit the reported window. It needs four requests with a reported size, and says so when there are fewer. |
| Reported tokens, cache hit, output speed | Token stats in Context, **Reported** (the default) | `GET …/thread/stats`, which adds up what the latest run's **Run N usage** line in Context shows of one run (see [Usage](operations.md#usage)). Token stats splits the input into uncached input, cache reads and cache writes. |
| Input tokens | **Run N usage** in Context, the Usage tab of a run's details, and the **Usage** page | Cache reads and cache writes included: `prompt_tokens`, read by `reportedInput`. An agent whose counters do not say whether its input includes the cache has no input tokens; the Usage tab shows its own count as **Input, as the agent counted it**. |
| Estimated tokens | Token stats in Context, **Estimated**, and the Context browser | Stored text priced from its characters. A turn a Fork copied counts in neither the totals nor a request's composition: its text belongs to the conversation it was copied from. |
| A request's composition | The parts under **What the agent sees now** and the Context browser | One read of `GET …/thread/context/requests/{span_id}` and one ledger of it, `requestLedger`: the system prompt and tool schemas the request meter measured, the text the platform added around the runs' prompts (`platform`), and the recorded texts by category. Both cards show the same total, and each category has the size the trend's hover gives it for that request. A part nothing measured is named as not recorded. A request of the newest turn is read again with each read of the view, because its measured prefix can arrive after it is listed; one with nothing to read yet is read again when it is shown again. |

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

### The Trajectory overview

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

### Reading the Context tab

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

### Commands left in the background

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

### A run's plan in the Trajectory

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
by the projection behind the [To-dos and subagents](#to-dos-and-subagents)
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

### The platform's records in the Trajectory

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

### Finding steps in the Trajectory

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
filter goes.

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
page shows](#the-turn-the-page-shows)), and the fragment stays, so a copied
link still opens the step after later runs.

Sources: [`trajectoryNavigation.ts`](../../apps/frontend/src/components/features/agents/trajectory/trajectoryNavigation.ts),
[`TrajectoryFilters.tsx`](../../apps/frontend/src/components/features/agents/trajectory/TrajectoryFilters.tsx),
[`useTrajectoryKeys.ts`](../../apps/frontend/src/components/features/agents/trajectory/useTrajectoryKeys.ts),
[`keyboardShortcuts.ts`](../../apps/frontend/src/lib/keyboardShortcuts.ts)
and [`useStepLink.ts`](../../apps/frontend/src/components/features/agents/job-detail/useStepLink.ts).

### The workspace pane

The workspace opens on **Git** in a conversation with a repository and on
**Files** in one without. A tab the reader picks is kept for that
conversation in the browser tab. When the pane is narrower than 32rem (512px),
the Git, Terminal, Files and Environment tabs show icons instead of words, so
no tab is cut off at the edge of the bar. Screen readers still read each tab's
name, and with a mouse it shows in a tooltip. Touch screens show no tooltips,
so on a phone held upright, where the pane is that narrow, these tabs show only
their icons. The current tab is marked by its underline alone, and every tab
has one weight, so no tab changes width when it is picked. With forced colours
the current tab's underline is in the system's highlight colour, and the other
tabs show none. The tabs inside the views, such as Git's **preview** and
**diff** and Files' **All files** and **Changes**, mark the current one with a
fill, which forced colours drop, so there the current one is outlined in the
highlight colour, except while it has focus and its focus ring shows.

From 1024px wide the workspace is a column beside the conversation, and on a
phone each of its tabs is a page ([On a phone](#on-a-phone)). On a screen
between the two it opens as a sheet over the page, at the pane's default width
from the right edge. The page behind it is dimmed and cannot be reached, and its
**Chat**, **Trajectory** and **Context** tabs go on naming the view underneath.
Focus moves into the sheet when it opens and back to the control that opened it
when it closes. The sheet's close button, a click on the dimmed page and Escape
each close it, and an Escape while it is open never stops the run. Step and run
details open the same way
([`narrowSheet.tsx`](../../apps/frontend/src/components/features/agents/job-detail/narrowSheet.tsx)).

The Git tab shows every changed file one after another in its own scroll,
each under its name and line counts, which stay at the top while that file is
read. A file's diff, or its preview, is drawn only as it comes near the visible
part of the pane, so a change of hundreds of files draws a few at first
([`ChangedFilesStack.tsx`](../../apps/frontend/src/components/features/agents/job-detail/ChangedFilesStack.tsx)).

In a conversation without a repository, nothing is on GitHub, so the Git tab
leads with **Preview**: each changed file as the Files tab shows it, under a
line saying the files stay in the task's workspace and **Download workspace**.
When a file cannot be read, for example because the retained workspace is gone,
its preview says so and offers **Retry** and **Show the diff**, which opens
**Diff** at that file. **Diff** is the next view, and there is no **Review**
view, since no pull request can come from it. The workspace's Git ignores
Python bytecode, tool caches, `.venv` and `node_modules`, so they are not
listed or counted as changes, and the line about the workspace says so
([Temporary workspaces](operations.md#temporary-workspaces)).

The Git tab says there are no changes only after a read of the workspace found
none. While its first read is on the way it says it is loading. When the turn's
workspace cannot be read yet, as before a host takes the turn, it says
**Workspace not ready** and that the changes show once it is ready. The host
returns at most 2 MiB of a Git read (the **Largest command output** host
setting). A larger diff, such as thousands of generated files or one very large
file, is answered with 413, and the tab says the changes are too large to
preview there. It offers **Open Files**, whose **Changes** list names every
changed file unless the names alone pass that limit, and, without a repository,
points to **Download workspace**
([`GitReadState.tsx`](../../apps/frontend/src/components/features/agents/job-detail/GitReadState.tsx)).
When the status read below already found the diff too large, the tab says so at
once without asking for it; **Refresh** reads it. The header's **Changes**
count and the Git tab's count come from the lighter status read, which leaves
out the same ignored files as the diff. Once the Git tab has read the diff, both
count the files it lists. That can lower the count: a status names both ends of
a rename, which the diff shows as one file, and it names a file that was
committed and then changed back, which the diff leaves out. Of several reads,
the one that began last counts, in whatever order they answer. While there is no
count, the header's badge shows a dash, and its tooltip says that the files are
being counted, that they could not be counted, or, while a live turn's status
was read before the turn had a workspace, that they have not been counted yet. A
failed status read is made again up to six times, with pauses that grow to
about a minute, then whenever the window gets focus. The first read after a
reload of the task counts as one of the six, so during an outage a live turn,
which reloads whenever its stream fails, can use them up sooner. A read that is
answered starts the six again. A refusal, such as a 403 or a 404, is not made
again. The status is read again when the turn's state changes and when the
reader leaves the Terminal tab, where a command may have changed a file
([`useTurnGitMetadata.ts`](../../apps/frontend/src/components/features/agents/reading/useTurnGitMetadata.ts)).
The status read names up to 200 changed files; a longer
**Changes** list in Files is read when it is shown. From 1,000 files on the
counts are rounded down to two figures with a plus, such as 2.4K+ in English
and 2400+ in Chinese, and the **Changes** tooltip gives the exact count
([`changeCount.ts`](../../apps/frontend/src/components/features/agents/workspace/changeCount.ts)).

Git's diffs, and a turn's recorded diffs, show only the hunks. Git's header
lines (`---` and `+++`, file modes, similarity, renames, copies and binary
notes) are left out, and what they said shows as a label above the diff:
added, deleted, renamed or copied from a path, a mode change, a change of
type, or binary. A file with no hunks, such as a pure rename, says it has no
lines to show
([`diffDisplay.ts`](../../apps/frontend/src/components/features/agents/workspace/diffDisplay.ts)).

In **Diff**, a changed image or SVG shows **Before** and **After**, and an SVG
its lines under them. An added file has only **After**, a deleted one only
**Before**
([`DiffImages.tsx`](../../apps/frontend/src/components/features/agents/workspace/DiffImages.tsx)).
**Before** is the file in the commit the diff is measured from, read by
`GET /v1/agent/jobs/{job_id}/git/file` up to 10 MiB. An image stored in Git
LFS is not shown, nor an SVG whose references draw too much
([Workspace files](#workspace-files)). A recorded turn's diff shows no images,
since the workspace may have changed since.

### Workspace pane keyboard

In the workspace, Git, file and terminal tab strips, Left/Right, Home and End
select a view. A wide Git pane lists the changed files beside them, and a
narrow one has a **Jump to a file** selector that stays at the top, so the
diffs keep the full width. Choosing a file in either brings it to the top of
the pane and moves focus to its name. Opening a file in a narrow pane focuses
its preview, and **Back** or Escape returns to that file in the list.

### Checking it in a browser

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

## Models and the composer picker

**Settings → Models** (`/settings/models`) manages the models an owner's tasks
run on. Deployment-provided models come first, by name; the owner's personal
connections fold beneath them and open for a link with
`#settings-connections`. In the composer's model list, provided models and
then the owner's enabled connections are listed under a label per source:
**Included · *name*** for a provided connection and **Your connection ·
*name*** for the owner's own. An owner's own connection overrides a provided
model of the same name. A provided model shows the description its
administrator wrote under it and, where the administrator recommends it, a
**Recommended** tag
([operations](operations.md#provided-models)). Where the
deployment lets the agent run on its owner's own subscription, New task's
model list has that plan's models after them, under **Your *account*
plan**; choosing one runs the agent on the plan, and a badge beside the run
settings chip then names the plan with the way back
([Bring your own subscription](operations.md#bring-your-own-subscription)).
Beside the plan's label, a short state says whether the owner is signed in
before the task starts: **Signed in** where the deployment keeps the sign-in to
that agent (`GET /v1/agent/subscription-logins`, read once per config), an
interactive **Sign in** action where the deployment keeps sign-ins for that
agent (Codex, Grok Build or Muse Code) and the owner has not signed in yet, and
**Per-task sign-in** for agents whose vendor terms forbid keeping credentials
across tasks (Claude Code and Antigravity). Clicking **Sign in** (from the Model
menu, the composer hint line, or **Settings → Models → Your subscriptions**)
opens a guided sign-in dialog backed by a disposable host sandbox running the
unmodified CLI (`POST /v1/agent/subscription-logins/{runtime}/sign-in`),
extracting the vendor verification link and one-time code while keeping raw
terminal output available in a collapsible drawer. For per-task agents, the
sign-in still runs inside the task's own sandbox once the first turn creates it,
with guided copy/paste controls layered above the Terminal tab. A follow-up
keeps its parent's model and connection together, and marks the selection
unavailable rather than switch to another source with the same model name.

Under a provided model, one line gives the context size and the input and output
prices its provider lists (*200K context · $0.30 in / $1.20 out per 1M
tokens*). A part the provider does not list is left out, and a listed price of
zero reads *$0.00*; prices whose unit is in doubt are left out
([operations](operations.md#provided-models)). While a row shows either, hovering
over the group's heading or its models says that the deployment pays and that
the figures are the provider's listed values, and a screen reader reads it with
the group. A model with no description and nothing listed, and every model on
the owner's own connection, shows its ID alone. The follow-up and Side chat model menus show the
same. [`provided-model-facts.spec.ts`](../../apps/frontend/e2e/provided-model-facts.spec.ts)
checks both at 1084 x 685 and 404 x 685 in both languages.

A connection card shows **Edit** and **Disable** (or **Enable**) beside its
name. **Delete** is in the card's **More** menu, in the error colour, and
opens the card's confirmation; nothing is sent before its red button, which
names the action and the connection, such as **Delete House models**. Each model
names the agents it works with and, for the agents that cannot use it, the API
checks they needed that did not pass, each with what it found, worded by the
page from the check's category (`unavailable` and `protocols` in the model's
status), never from the provider's own answer. Such a model's row, and
one where a check could not tell whether an API works, also has
**Re-check**, which runs that model's checks again with the saved key and
draws the card from the answer; a check that still cannot finish keeps what
it found before. Under its
models, the card's **Details**, closed until opened, lists each model's
reasoning levels for each agent and holds **Refresh reasoning levels**. The
page keeps whether a card's Details is open while it draws the card anew for
each version of the connection, a refresh's answer included.

When the sign-in provider keeps models for this deployment
([operations](operations.md#models-the-provider-keeps-for-this-deployment)),
the owner's connection cards offer each one none of the owner's connections
lists, each on a row with an **Add** button and, above them, what adding one
costs. A model is new when it is offered and the browser has not yet shown it
in the new-task composer's run settings panel; the cards mark these **New**,
and the run settings chip shows a dot while there are any. The panel lists them
under its models, in the same scrolling list, each marked **New**, with an
**Add** that does what the card's does, what adding costs, and **Open Settings
→ Models**, which links to `/settings/models#settings-new-models`. While any is
unseen, the top of the models' column says how many are (*3 new models
available*); pressing that gives the first **Add** focus, which brings the new
models into view. A model is seen once its row has been in view, its **Add**
has had focus, or it was added. A seen model is remembered in this browser, so the
cards no longer mark it **New**, and the dot goes once every model is seen;
the panel keeps listing them until the page is left. Once a model is added,
the next **Add** takes focus, and once the last is added the list goes and
focus returns to the models. The Models page opens the connections section for that address, and once the
offers are read scrolls to the first card's offered models with a new one,
unless the owner has scrolled, pressed a key or clicked since. The
composer asks for the offers (`GET /v1/agent/model-connections/kept-models`)
only while `/v1/agent/config` says `kept_models`, and not while
the owner runs on their own subscription. **Add** sends `{model}` to
`POST /v1/agent/model-connections/{id}/models`, which verifies that model with
the saved key and adds it as an edit would.

The Models page asks for `/v1/agent/config`, the owner's connections and the
offers at the same time; none of the three waits for another. Once the
connections are read, it asks for the offers again only while one of the
enabled ones is `relayed`, which every answer about a connection carries, so a
save that makes one eligible counts at once. The next visit shows the last
connections and offers at once and reads them again behind. Both are kept for
the signed-in account, in this tab's memory, until a connection changes in any
tab ([`lastModelAnswers.ts`](../../apps/frontend/src/components/features/agents/models/lastModelAnswers.ts)).
The sign-ins kept for the owner's tasks are drawn once the connections above
them have their length, or after three seconds, so an answer does not push them
down.

Another device may have changed a connection since, and the server does not
refuse an edit made to an old version, so a change pressed on the last
connections waits until they are read again. It is sent only to the version it
was pressed on. Where the connection has changed, its card or form shows the
newer version and says that nothing was done; where it is gone, the page says so
and gives focus to what is next. When the reader leaves the page first, the
change is still sent, or a toast says why it was not. Only a press that would
begin a sign-in trip is dropped then, without a word: it would take the reader
from the page they went to. Once the session has ended or changed, nothing is
sent or said. An open form follows a newer version in the fields its owner left
alone, keeps models added or removed on either side, and closes when its
connection is gone. A key typed for a Base URL that has changed since is
cleared, and the form asks for it again. After a change whose end is not known,
the connections are not kept for the next visit
([`useConnectionList.ts`](../../apps/frontend/src/components/features/agents/models/useConnectionList.ts)).

The **Usage** page draws each section once the lists above it are read, in the
same way. A link to a section that is not drawn yet, such as the one `/context`
gives to Context insights, reaches it when it is, unless the reader has scrolled
or moved the focus since
([`BelowRead.tsx`](../../apps/frontend/src/components/ui/BelowRead.tsx)).

[`new-models.spec.ts`](../../apps/frontend/e2e/new-models.spec.ts) checks the
chip's dot, the new models' layout and keyboard use in the panel at 884 x 685
and 404 x 685, the landing in Settings, and a card's More menu and Details in
Chromium.

Sources: [`ModelsSettingsView.tsx`](../../apps/frontend/src/components/features/settings/ModelsSettingsView.tsx),
[`ProvidedModelsCard.tsx`](../../apps/frontend/src/components/features/settings/ProvidedModelsCard.tsx),
[`ModelConnectionCard.tsx`](../../apps/frontend/src/components/features/settings/ModelConnectionCard.tsx),
[`RowMenu.tsx`](../../apps/frontend/src/components/ui/RowMenu.tsx),
[`providedModels.ts`](../../apps/frontend/src/components/features/agents/models/providedModels.ts),
[`modelSource.ts`](../../apps/frontend/src/components/features/agents/composer/modelSource.ts),
[`modelMenu.ts`](../../apps/frontend/src/components/features/agents/composer/modelMenu.ts),
[`planSignIn.ts`](../../apps/frontend/src/components/features/agents/composer/planSignIn.ts),
[`SubscriptionMode.tsx`](../../apps/frontend/src/components/features/agents/composer/SubscriptionMode.tsx),
[`OfferedModels.tsx`](../../apps/frontend/src/components/features/agents/models/OfferedModels.tsx),
[`newModels.ts`](../../apps/frontend/src/components/features/agents/models/newModels.ts),
[`useNewModels.ts`](../../apps/frontend/src/components/features/agents/composer/useNewModels.ts)
and [`NewModelsSection.tsx`](../../apps/frontend/src/components/features/agents/composer/NewModelsSection.tsx).

### Improve prompt

**Improve prompt** in the composer sends the draft to the model the composer
has selected and shows the fuller prompt it returns in the **Prompt options**
popover, beside the draft, whole, in a box that scrolls. The draft does not
change until the owner chooses **Use this**; **Keep mine** sets the result
aside. After **Use this**, **Revert** puts the owner's draft back until the
prompt is edited or sent.
With **Ask clarification questions first**, the model returns two to four
questions, and the result uses the answers. Nothing is sent to an agent: no
job or message is created, and the draft is not stored or logged. On the
new-task page and in a conversation, the control is behind the composer's
**Prompt options** button.

While a request runs, another press does nothing, and the button keeps the
focus and shows a spinner with **Improving…**, or **Preparing questions…** when
questions come first.
**Cancel** beside it stops the request; once the questions are answered,
**Generate prompt** shows the spinner instead. No status line appears under
the controls, so the composer does not move; a screen reader hears the same
words from a polite live region. **Use this** and **Generate prompt** are
secondary buttons, so Run or Send is the only primary button on screen.

Run and Send stay enabled while a request runs and while its result waits,
and they send the draft in the box. Sending, editing the draft, or changing
the model or its connection drops the request in flight and any result not
yet used, so a late answer is never offered for a newer draft.

The control plane makes the call, on the selected model's connection and no
other, with the rules a connection verification follows: the model must be
listed and verified, the Base URL is guarded, no redirect is followed, and
only the category of a failure is answered. The owner's key, or a provided
connection's, is decrypted in the control plane for that one call.
The call on the owner's own connection is billed by the owner's provider.
One on a provided model is added to the owner's use of that model. Each owner
may start 30 prompt improvements an hour and run one at a time, counted per
control-plane process.

`POST /v1/agent/prompts/rewrite` takes
`{prompt, model, model_connection_id, clarify, answers}` and answers
`{kind: "questions", questions}` or `{kind: "prompt", prompt}`. The draft is
at most 32,000 characters, with at most four answers.

Refusals: `model_not_available` (409: the model is not listed, verified or
enabled on that connection), `rewrite_in_progress` (409), `rewrite_limit`
(429), `rewrite_rate_limited` (429, the provider's own limit),
`rewrite_provider_failed` (502, the owner's provider), `invalid_rewrite` (502,
the model's answer was not an improved prompt), `model_starting` and
`rewrite_unavailable` (503), and `invalid_rewrite_request` (422, naming the
fields). No response echoes the draft.

Sources: [`PromptRewrite.tsx`](../../apps/frontend/src/components/features/agents/composer/PromptRewrite.tsx),
[`usePromptRewrite.ts`](../../apps/frontend/src/components/features/agents/composer/usePromptRewrite.ts)
and [`prompt_rewrite.py`](../../apps/backend/cloud_agent/application/prompt_rewrite.py).

## Tool calls

Agents run in dangerous mode. Every agent CLI runs without its own permission
prompts, and an MCP call runs without asking the owner: there is no Approvals
inbox and nothing waits for a decision. **Tool permissions**, in the
composer's MCP servers menu, offers **Allow** or **Deny** for each capability
in that conversation; a rule saved as `confirm` before this change runs like
**Allow**. The relay side is in
[MCP servers](operations.md#authorization-and-routing).

## Memory, avatars and home suggestions

Memory holds the lasting rules agents follow for an owner. Avatars and
home suggestions are worked out from recent requests on each read; they are
not stored, not given to agents, and not affected by memory settings.

### Memory

A memory is one English sentence in one of two scopes: user memory applies to
every project, and project memory to one repository or one named project,
where it takes precedence. Agents call `memory_save`, `memory_update` and `memory_delete` on
the platform's MCP endpoint, saving to the task's repository or named project unless told the
rule applies everywhere. Updating or deleting archives the old memory. Each
write checks that the task's attempt is still the running one.

When a task starts, the control plane adds the repository's or named project's and the user's
active memories ahead of the request, up to 12,000 characters, project
memories and the most recently edited first. Each scope has its own switch.
A scope holds up to 30 active memories of at most 240 characters. When it is
full, an imported memory is archived first, the least recently used, and then
the least recently used one an agent saved; owner-written or edited ones never
are, so a scope full of them refuses a new one. Archived memories can be
restored for 90 days. A scope never takes the same rule twice, letter case
and final punctuation aside: adding it again returns the one saved, and an edit,
restore or approval that would repeat one is refused with `memory_exists` (409).

Claude Code also keeps notes of its own in a chat's sandbox, its auto memory.
A repository or named project takes them until its owner turns off its **Import Claude Code
notes** switch, which is on by default. Anything that runs in a chat's sandbox
can write a note, so each imported memory waits, `pending`, under **Waiting for
your approval** until the owner approves or discards it, and no task receives
it before then. At the end of each settled turn of a Claude Code chat with a
repository or project that takes them, the claim having told the host to, the host
reads those notes as the chat's member and sends them to
`POST /v1/agent/worker/jobs/{job_id}/native-memories`, which imports each one
into that repository's or project's memory as a pending imported memory (origin `native`): the
note's first paragraph, or else its first sentence or its description, when
that is a valid memory. A note with a credential in it is skipped whole. Each
text is imported once, so a memory the owner edited or removed does not come
back while the sandbox still holds its note. A note's new version replaces its
own earlier import while that still waits and no other note still holds the
earlier text; an approved earlier version is archived when the owner approves
the new one. At most 30 imported memories wait per repository or project, outside the 30
active ones; past that a note waits for a later turn. Approving one takes
free room, or that of the least recently used imported or agent-saved memory.
Nothing is imported into user memory, from
a chat with neither a repository nor a named project, or while the memory of that
repository or project, or its import, is off, and turning the import off keeps the memories already imported
([design](../agents/specs/2026-12-12-sandbox-memory-import.md)).

| Request | What it does |
| --- | --- |
| `GET /v1/agent/memories` | The user memories, as `{repo, enabled, native_import, memories, pending, archived}`; `?repo=owner/repository` for one repository's |
| `POST /v1/agent/memories` with `{content, repo}` | Adds an owner-written memory; `repo` is `null` for every project |
| `PATCH /v1/agent/memories/{id}` with `{content, repo, expected_version}` | Rewrites or moves a memory |
| `DELETE /v1/agent/memories/{id}` with `{expected_version}` | Deletes a memory |
| `POST /v1/agent/memories/{id}/restore` with `{expected_version}` | Restores an archived memory |
| `POST /v1/agent/memories/{id}/approve` with `{expected_version}` | Approves a pending imported memory, which tasks receive from then on |
| `DELETE /v1/agent/memories` | Clears one scope, archive included |
| `PUT /v1/agent/memories/settings` with `{repo, enabled}` | Turns a scope on or off |
| `PUT /v1/agent/memories/settings/native-import` with `{repo, enabled}` | Turns importing a repository's Claude Code notes on or off |
| `GET /v1/agent/memories/projects` | The repositories and named projects the owner worked in or keeps memories for |

Each request that takes `repo` also takes `project_id`, for a named project's
memory, and refuses both at once.

Refusals: `memory_changed` (409, stale version), `memory_scope_full` (409),
`memory_invalid` (422, whose `reason` is `credential`, `length`, `temporary` for
a rule limited to one task, or `empty`) and `memory_not_found` (404). No response
echoes memory text. An owner's text may name a credential in a rule, such as
"Never commit a token: use environment variables."; an agent's text or note may
not put `:`, `=` or "is" after a credential's name.

### Avatars and home suggestions

Without a profile photo, an account is shown as one of seven generated Pokémon
companions (`companion_data_url` from `GET /v1/agent/profile`): the one its id
gives it, until the owner chooses another. On the homepage, its habitat and
badges follow the work areas that English keywords reveal in the owner's latest
50 requests, and up to three suggestions point out change requests without success checks,
failure reports without reproduction steps, and reviews without a stated
scope. Only the owner's own text counts. `GET /v1/agent/insights` returns
`{suggestions, avatar}`. Everything is drawn locally as SVG; no
identifier or request text is embedded, and no image service or model is
used.

The avatar over New task's heading is a button that opens the seven companions
(`CompanionShelf.tsx`), and on a first visit a line under it says so. A press on
one saves it and closes the shelf. **Pokémon**, under **My settings → Profile**,
opens the same shelf. A photo hides the companion on New task, not on a team's
roster. `GET /v1/agent/profile/companions` draws each companion with the
account's pose and expression, and `PUT /v1/agent/profile/companion` saves the
choice: the last one wins, and the profile's revision does not change. The page
shows a choice before it is saved, and takes it back when saving fails.

**How your avatar is generated**, under **My settings → Profile**, explains the
companion, its habitat and the work-area badges (`AvatarGuide.tsx`).

An owner uploads or removes the photo, with their names, under **My settings →
Profile** (`PATCH /v1/agent/profile`). Refusals: `invalid_profile_image` (422:
a picture the server will not keep, such as one that is not a PNG, JPEG or
WebP image of up to 2 MB). Any other field it refuses, such as a name with a
control character, gets a 422 without a type. Nothing is saved either way.

The account menu and the header of **Settings → Account** show the same name
and picture: the name saved under **My settings → Profile**, else the name
given at sign-up, else how the account signs in (`accountDisplayName`). Until a
name is saved there, **Profile** says which sign-up name stands in for it, and
fills in First and Last name from it: the first word as First, the rest as Last
(`formNames`). Save is offered only for a change, a name that differs both from
what the form showed and from what is saved.

## Workspace files

The **Files** pane shows the retained sandbox's repository, read-only. Paths
stay inside the repository: absolute paths, parent traversal and `.git` are
refused, and symlinks are not followed. A long folder listing says what it
left out. Copy offers only complete files within the preview limit, 512 KiB at
most, and **Download file** any file of up to 10 MiB. Images get a preview,
scaled down to fit the pane, and HTML shows as escaped text. In a conversation without a repository, **Download
workspace** saves the workspace as one `.tar.gz` without `.git` and metadata
files, and refuses a workspace over the server's limit
([Temporary workspaces](operations.md#temporary-workspaces)).

Where an administrator turned it on, **Open in VS Code** opens the workspace in
an editor, in a tab of its own
([VS Code in the browser](operations.md#vs-code-in-the-browser)).

A Markdown file reads as a document, rendered the way GitHub renders it, and
**Source** shows its text. A link to a heading moves within the document, a
relative link opens that file in the pane, and any other link opens in a new
tab. A picture the repository holds is read like any other file; a picture
from anywhere else is never fetched and stays a link. HTML in the file stays
text, except that comments are dropped and `<br>` breaks the line. Markdown that
nests too deeply or holds too much to draw, such as a table of more than about
10,000 cells, is shown as written, in an answer too. **Full screen** in the
workspace's tab bar gives the workspace the whole window, and Esc, pressed
outside a text box or the terminal, gives the page back.

A **PDF** shows its pages one under another, with the page number and a zoom
([`WorkspacePdf.tsx`](../../apps/frontend/src/components/features/agents/workspace/WorkspacePdf.tsx)).
PDF.js, its worker and the fonts and character maps a file may need come from
this app, and only once a PDF is opened. The document's own scripts never run,
and a page is drawn only while it is near the view.

Three more kinds of file have a preview beside their **Source**, all drawn from
the bytes the pane already read
([`filePreview.ts`](../../apps/frontend/src/components/features/agents/workspace/filePreview.ts)):

- An **SVG** is drawn by an `<img>` from a `data:` address, so its scripts never
  run and nothing it names is loaded. A `blob:` address would belong to the
  app's origin, where opening the picture in a tab of its own could run them.
  Each reference in it, such as a `<use>`, draws what it names once more. Where
  that adds more than about 50,000 elements, the file shows as its source
  ([`svgReferences.ts`](../../apps/frontend/src/components/features/agents/workspace/svgReferences.ts)).
- A **CSV or TSV** file is a table whose header row stays in view. A press on a
  heading sorts by it, up, then down, then back to the file's order. The first
  5,000 rows and 100 columns load, 500 rows are drawn at a time, and a line
  above gives the full counts and what was left out.
- A **Jupyter notebook** (format 4) shows its cells in order: Markdown,
  highlighted code, printed text, errors and pictures. HTML and JavaScript
  outputs never run. The plain text saved beside one is shown in its place, and
  without any it says **HTML output, not shown**. All its Markdown together may
  hold three times what is drawn of one text; beyond that, the cells and outputs
  that hold the most are shown as written. A notebook that cannot be read shows
  as text.

The pane's file list has two tabs: **All files**, the workspace's tree, and
**Changes**, the files the diff names. A folder with nothing in it says so.
When the workspace has no files and no changes, as a new conversation without
a repository does, the pane says it has no files yet and offers **Refresh
files** in place of the tree and preview.

## On a phone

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
one press: a dialog, a list inside a sheet, the task list, the workspace, the
to-dos and subagents, a step's details, a subagent's conversation, and the
Trajectory or Context tab, from which it goes to Chat. Whatever opens over a
page says so with `useBackCloses(open, close)`
([`backCloses.ts`](../../apps/frontend/src/lib/backCloses.ts)), as every modal
dialog does already. Each open thing has an entry in the browser's history. One
closed in another way leaves its entry behind, since taking it out would drop a
page that is on its way. The next thing to open takes that entry over, and Back
goes past it. On a wider screen Back closes only what asks for it with
`backCloses`, such as the drawer with a setting's history.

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

In **Files** and **Changes** a row is 44px high under a finger. The strip with
the open file's name shows once a file is open.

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

## Colours and other shared values

Colours, shadows, durations and typefaces are in
[`src/design`](../../apps/frontend/src/design), and `oneHome.test.ts` refuses a
colour written elsewhere. Its
[`README.md`](../../apps/frontend/src/design/README.md) says which file holds
what, what each colour means and how to change one.

## Buttons

A button of words is a
[`Button`](../../apps/frontend/src/components/ui/Button.tsx), and a link that
looks like one takes `buttonClass(look, size)` from the same file. Each look is
a set of classes in
[`controls.css`](../../apps/frontend/src/design/styles/controls.css), never fills,
borders and corners written by hand:

| `look` | Classes | Use |
| --- | --- | --- |
| `primary` | `ui-button ui-button-primary` | The one action that sends, saves or confirms: Run, Send, Save, Connect, Approve, Sign in |
| `secondary`, unless told otherwise | `ui-button ui-button-secondary` | Any other action, and a link that opens another page, such as **Open PR** or **Continue in a new task** |
| `ghost` | `ui-button ui-button-ghost` | Cancel, and quiet actions in a row or a toolbar |
| `danger` | `ui-button ui-button-danger` | Confirming something that can't be undone |
| `quiet` | `ui-button ui-button-ghost ui-button-quiet` | In the row a turn ends with. An icon alone adds `ui-button-quiet-icon` |
| `link`, which has no `size` | `ui-link` | An action among words, which looks like a link |

A button that only starts something destructive, such as one that opens a
confirmation, is secondary or ghost with `text-status-error`. `size="compact"`
is for a list row or a panel's toolbar, and `size="sm"` for 13px text.

`busy` says that what the button sent is on its way: `primary` and `danger`
keep their colour, and the other looks grey. `held` says that something else
has to end first: every look greys. Either way the button keeps the focus and
a press does nothing. `disabled` is for a button that may not be pressed, such
as Save on an empty form.

Many older buttons still write these classes out. `buttonStyles.test.ts` fails
on a solid fill with light text written by hand.

## Shared components

A style rule for every page goes in the file of
[`src/design/styles`](../../apps/frontend/src/design/styles) for what it styles, and inside
that file's `@layer` where it has one, so that a utility class still overrides
it. A rule in a file without `@layer` beats a utility class.
[`globals.css`](../../apps/frontend/src/design/globals.css) lists the files and
what each holds.

A page is put together from the parts in
[`components/ui`](../../apps/frontend/src/components/ui), so that a control
looks, moves and answers the keyboard the same way everywhere. Look here before
drawing one by hand:

| For | Use | Note |
| --- | --- | --- |
| Two to five choices, or views of one panel | [`SegmentedControl`](../../apps/frontend/src/components/ui/SegmentedControl.tsx) | `kind` says what is chosen: `radio` for a setting, `tab` for panels, `pressed` for a view |
| The tabs of a page | [`TabStrip`](../../apps/frontend/src/components/ui/TabStrip.tsx) | The rule under the current tab slides to the next one |
| The sections of a long page | [`SectionList`](../../apps/frontend/src/components/ui/SectionList.tsx) |  |
| On or off | [`Switch`](../../apps/frontend/src/components/ui/Switch.tsx) |  |
| Details that open in place | [`Disclosure`](../../apps/frontend/src/components/ui/Disclosure.tsx) | `PopupChevron` marks a button that opens a menu or list |
| A section that a row or a button opens | [`Disclosing`, `DisclosingSlot`](../../apps/frontend/src/components/ui/Disclosing.tsx), [`TableDetailRow`](../../apps/frontend/src/components/ui/TableDetailRow.tsx) | What is below slides to its new place. `DisclosedChange` does the same for a section that reads its content once it is open |
| A list whose rows come and go | [`MovingRows`](../../apps/frontend/src/components/ui/MovingRows.tsx) | `SettingsGroup` takes the same `rows` |
| A labelled field | [`FormField`](../../apps/frontend/src/components/ui/FormField.tsx) | Ties the label, hint and error to the control |
| A number with its unit | [`AmountField`](../../apps/frontend/src/components/ui/AmountField.tsx) | Its value stays in the stored unit. The reader picks the unit it is shown in, and the arrow keys change it by one |
| A list of short entries | [`ListField`](../../apps/frontend/src/components/ui/ListField.tsx) | Enter or a comma adds an entry, and pasted text adds each of its parts. `ordered` lets an entry be moved |
| A search box | [`SearchField`](../../apps/frontend/src/components/ui/SearchField.tsx) | [`useSearchText`](../../apps/frontend/src/lib/useSearchText.ts) sends what is typed: after a pause, without the spaces around it, and at once when the box is emptied |
| A dialog | [`DialogFrame`](../../apps/frontend/src/components/ui/DialogFrame.tsx) | A press outside closes it until something is typed; `closeOnScrim={false}` never lets it |
| One entry of a list, over its page | [`Drawer`](../../apps/frontend/src/components/ui/Drawer.tsx) | A dialog at the window's right edge, which covers a phone |
| A question before an action | [`useConfirm`](../../apps/frontend/src/components/ui/useConfirm.tsx), [`ConfirmInline`](../../apps/frontend/src/components/ui/ConfirmInline.tsx) | The first asks in a dialog, the second in the row it is about. Focus starts on Cancel |
| What Escape closes | [`useEscape`](../../apps/frontend/src/components/ui/escapeLayers.ts) | One press closes one layer. Popups are asked first, then panes, then the page, which stops the run. `DialogFrame` and the menus are layers already |
| The top of a page | [`PageHeader`](../../apps/frontend/src/components/ui/PageHeader.tsx) | The title, what the page is for, `BackLink` and the actions |
| A group on a page, and its values | [`Section`](../../apps/frontend/src/components/ui/Section.tsx), [`Facts`](../../apps/frontend/src/components/ui/Facts.tsx) | `look` sets the values in rows, in columns, as tiles or in one line |
| A page that only says something | [`ScreenMessage`](../../apps/frontend/src/components/ui/ScreenMessage.tsx) | Not found, no access, an error |
| A read or a request that failed | [`RetryNotice`](../../apps/frontend/src/components/ui/RetryNotice.tsx), [`ErrorText`](../../apps/frontend/src/components/ui/ErrorText.tsx) | The button says **Retry** unless given a `label`. `layout="inline"` is for a narrow place: the button is a word at the end of the message. `tone` marks a warning or a quiet remark |
| What most readers do not need at once | [`About`](../../apps/frontend/src/components/ui/About.tsx) | An info icon after the heading or label, outside it, so that it is no part of its name |
| Something to notice | [`Callout`](../../apps/frontend/src/components/ui/Callout.tsx) | `tone` is warning or error |
| Waiting | [`Bone`](../../apps/frontend/src/components/ui/Bone.tsx), [`LoadingLine`](../../apps/frontend/src/components/ui/LoadingLine.tsx), [`Spinner`](../../apps/frontend/src/components/ui/Spinner.tsx) | An outline has the height of what replaces it |
| A list with nothing in it | [`EmptyState`](../../apps/frontend/src/components/ui/EmptyState.tsx) | `boxed` where the rows would be in a box |
| More of a list or a text | [`ShowMore`](../../apps/frontend/src/components/ui/ShowMore.tsx) | Once nothing more is left and the button goes, the focus moves to the first new row |
| A filter of a list | [`FilterChip`, `AppliedFilter`](../../apps/frontend/src/components/ui/FilterChip.tsx) | The first is pressed while it applies; the second names what the list is held to, with a button that removes it |
| A state, a tag, a row of figures | [`StatusText`](../../apps/frontend/src/components/ui/StatusText.tsx), [`Badge`](../../apps/frontend/src/components/ui/Badge.tsx), [`StatStrip`](../../apps/frontend/src/components/ui/StatStrip.tsx) | A dot carries the colour; the words say the same |
| A data table | [`TableScroll`](../../apps/frontend/src/components/ui/TableScroll.tsx), [`dataTable`](../../apps/frontend/src/components/ui/dataTable.ts), [`SortMark`](../../apps/frontend/src/components/ui/SortMark.tsx) | The box scrolls sideways and keeps the first column in view |
| The menu of a section, such as Settings and Admin | [`SectionSidebar`](../../apps/frontend/src/components/features/agents/sidebar/SectionSidebar.tsx) | The bar beside the current row slides to the next one |
| A button that is only an icon | [`IconButton`](../../apps/frontend/src/components/ui/IconButton.tsx), [`RefreshButton`](../../apps/frontend/src/components/ui/RefreshButton.tsx), [`RowMenu`](../../apps/frontend/src/components/ui/RowMenu.tsx) | 32px, or 44px under a finger. `RowMenu` holds a row's less frequent actions |
| A button with words that opens a menu | [`MenuButton`](../../apps/frontend/src/components/ui/MenuButton.tsx) | For the ways to do one thing, such as Export. `note` is a line that holds for all of them |
| Copying | [`CopyButton`](../../apps/frontend/src/components/ui/CopyButton.tsx) | `useCopy` in `CopyFeedback.tsx` for a button of its own |
| A script, an output or a record | [`CodeBox`](../../apps/frontend/src/components/ui/CodeBox.tsx) | Scrolls once it is too long, and Tab then stops at it |
| The head of a side pane | [`PaneHeader`](../../apps/frontend/src/components/ui/PaneHeader.tsx) |  |
| What scrolls on its own | [`ScrollArea`](../../apps/frontend/src/components/ui/ScrollArea.tsx) | Its ends stretch and spring back where the system does that. A box with a `max-h-*` inside a page does not use it |
| An icon | [`icons`](../../apps/frontend/src/components/ui/icons.tsx) |  |

Motion comes from [`motion.ts`](../../apps/frontend/src/lib/motion.ts), and
every part keeps still for a reader who asked for less of it. A part that lacks
something gets a new property; it is not copied.

An admin page is an [`AdminPage`](../../apps/frontend/src/app/(agents)/admin/AdminPage.tsx). A read of it that failed is
a `ReadNotice`, which says so when the page still shows the answer from before.
A list read page by page is a `CursorList`, or has an `OffsetPager` where the
page is an offset into it. Its filters are kept in the address by `useQueryFilters`.
Where a row opens in a drawer, its third argument names the open row, and Back
then closes the drawer.

A list that is a page of its own is put together from
[`components/features/admin/list`](../../apps/frontend/src/components/features/admin/list).
`ListHead` is the title with its actions and tabs. Under it a `ListArea` holds
the `ListToolbar` and the `ListTable`:

- The toolbar is one line: the search, the views, and at the far end Filter and
  Refresh. Whatever else narrows or orders the list is a `ListFilter`, made by
  `choiceFilter`, `textFilter` or `linkFilter`. It stands in the panel behind
  Filter, applies at once, and is named under the bar while it applies.
- The table has the outline, the failure and the empty list too. While other
  rows are read, the ones on screen stay, dimmed. A row opens where its
  `RowName` leads, wherever it is pressed: a page, or a `Drawer` whose entry is
  in the address.
- A column with `folds` goes in a narrower list. The Tailwind variants
  `list-narrow` and `list-phone` follow the width of the `ListArea`, not of the
  window, because the sidebar can be open, closed or dragged.
- `ListStale` stands over rows from an earlier read once a later one failed.
- `ListWordsProvider` gives the parts their words on a page in the
  administrator's language.

Values that an administrator changes use the parts in
[`features/admin/values`](../../apps/frontend/src/components/features/admin/values).
[`useValueEditor`](../../apps/frontend/src/components/features/admin/values/useValueEditor.ts)
holds the unsaved changes of one editor. It knows a setting by its document and
key, and saves through one function of the type `Save`
([`types.ts`](../../apps/frontend/src/components/features/admin/values/types.ts)),
so it does not know where a value is stored. `SettingRow` is one setting, whose
control can always be edited. `ValueEditing` adds the bar of unsaved changes,
the review before a save, Undo after it, and the question before the page is
left. What a setting needs beside its value, such as a unit, the names of its
choices or what follows from a change, is a field of `SettingField`.

The pages of Admin → Settings are drawn from what `GET /admin/agent/configuration`
publishes, so a new setting is declared on the server
([`settings_pages`](../../apps/backend/cloud_agent/settings_pages)) and needs
nothing here. One layout draws every subject, with one editor, so a change that is
not saved stays while the administrator goes from one subject to another.

What parts and pages do is shared too:

| For | Use | Note |
| --- | --- | --- |
| What a page reads from the server | [`keptRead`](../../apps/frontend/src/lib/query/keptRead.ts), [`useRead`](../../apps/frontend/src/components/providers/useRead.ts) | The first declares a read once. The second shows it: the last answer at once, a new one behind it, and both the old answer and the error where that fails. [`reads.json`](../../apps/frontend/src/config/reads.json) lists the modules that still read in their own way. Do not add to it |
| A button that sends a request | [`useAction`](../../apps/frontend/src/lib/useAction.ts) | One request at a time, whether it is out, and why it failed. In a list, `busy === row.id` marks the row. `leaving()` keeps the button busy while the browser goes to another page |
| A button whose request is out | [`Button`](../../apps/frontend/src/components/ui/Button.tsx) with `busy`, and with `held` while another is out | In a list, `busy={busy === row.id} held={busy !== false}`. `SegmentedControl` takes `held` for the same. A button that still writes its classes out has `ui-button-held` with `aria-disabled`, and its handler checks `busy` first |
| Focus after a row or a button has gone | [`useRefocus`](../../apps/frontend/src/lib/useRefocus.ts) | It takes the `data-focus` of the controls to try, in order |
| Reading again every few seconds | [`usePoll`](../../apps/frontend/src/lib/usePoll.ts) | Stops while the page is hidden, and has one read out at a time. `pollWhileVisible` is for a pace that each answer sets |
| A time that runs | [`useLiveClock`, `LiveText`](../../apps/frontend/src/lib/liveClock.ts), [`useNow`](../../apps/frontend/src/lib/useNow.ts) | One timer for the page, so times side by side change together. `useNow` is for a time to compare with a date |
| A value once it stands still | [`useSettledValue`](../../apps/frontend/src/lib/useSettledValue.ts) |  |
| A choice the browser keeps | [`accountSetting`, `browserSetting`](../../apps/frontend/src/lib/storedSetting.ts) | The first is each account's own; the second is for everyone in this browser. `accountFlag` and `browserFlag` are for on and off |
| The width of the window, or a finger | [`useMediaQuery`](../../apps/frontend/src/lib/useMediaQuery.ts) |  |
| Keeping the newest row in view | [`useFollowEnd`](../../apps/frontend/src/lib/useFollowEnd.ts) | A reader who scrolled up stays where they are. Chat and the Trajectory have hooks of their own on the same parts, in [`scroll.ts`](../../apps/frontend/src/lib/scroll.ts) |
| Something placed below a read | [`BelowRead`, `useDrawn`](../../apps/frontend/src/components/ui/BelowRead.tsx) | It waits up to three seconds, so an answer does not push it down |
| Closing a popup | [`useDismissOutside`](../../apps/frontend/src/components/ui/useDismissOutside.ts), [`usePopupMenu`](../../apps/frontend/src/components/ui/usePopupMenu.ts) | `usePopupMenu` is everything a menu needs: its keys, its place and how it closes |
| A press while the page moves | [`holdPresses`](../../apps/frontend/src/lib/heldPress.ts) | A click goes to what was pressed, though it moved before the release. The task list and Chat use it |
| Moving through a list with the keyboard | [`listKeys`](../../apps/frontend/src/components/ui/listKeys.ts) | `isComposingText` in `keyboardShortcuts.ts` tells a key that belongs to an input method |
| Files dropped on a box | [`useFileDrop`](../../apps/frontend/src/components/features/agents/attachments/useFileDrop.ts) |  |
| Drawing a change as a movement | [`AroundChange`](../../apps/frontend/src/lib/aroundChange.tsx) | With `glide.ts` for what moves, `fade.ts` for what comes and goes, and `exitGhost.tsx` for what has left the page |

Tests beside the parts and in `src/design/tests` read the source and fail on a copy
made by hand. Each lists the few places that differ on purpose, with the reason.
Add to such a list only for a control that is something else.

## Smaller features

- **Tooltips**: the icon-only buttons of the task header, the composers and the
  sidebar's header show their name in a tooltip, with the shortcut in a keycap
  when there is one ("⌘K" on a Mac, "Ctrl+K" elsewhere). **Steer now** and Send
  say what they do in theirs. A tooltip shows
  after half a second of hover and at once on keyboard focus, and Escape hides
  it without stopping the run. A touch shows none, except on a Fork control
  that is unavailable, where a tap says why. The button's own label stays
  its name; a tooltip that says more than the name is also its description for
  screen readers. The keycap is not part of it, since the button's
  `aria-keyshortcuts` gives the keys
  ([`Tooltip.tsx`](../../apps/frontend/src/components/ui/Tooltip.tsx)).
- **Notifications** (**My settings → Notifications**): browser notifications
  for agent questions and finished turns, per account, while the app is open.
- **Plugins** (**+ → Plugins**, before a chat's first task, up to eight):
  Claude Code and Codex take `name@marketplace` from a GitHub repository or
  public HTTPS marketplace; pi, OpenCode and Kilo take npm package names,
  optionally pinned (`@example/plugin@1.2.3`). A failed installation stops
  startup, and Fork inherits the selection.
- **Review**: an independent code-review subagent in a workspace tab, covering
  every change since the conversation's original base, told not to edit
  files. It needs a native Fork, so it cannot start from an archived chat or
  one whose context was lost.
- **Watch PR and merge**: a follow-up in which the agent watches checks and
  reviews, pushes fixes to the pull request's branch, and merges once the head
  meets the required checks and reviews. It ends with the turn's timeout.
- **A new version is available**: an open page keeps running the code it
  loaded. When the tab is shown, the window is focused, the browser comes back
  online or the change stream reconnects, the page reads `GET /deployment` from
  the web server, at most once a minute and never in its first minute. When
  the answer differs from the `AGENT_DEPLOYMENT_SHA` the page was rendered
  with, a bar under the header offers **Reload**. A composer's text is saved
  as it is typed, so a reload keeps it; files attached and not yet sent are
  not kept. A page rendered without a version never asks. While the page says
  it is reconnecting, the bar waits until the server answers.
- **This page is from an earlier version**: when a script or style of the page
  cannot be loaded, the page reads `GET /deployment` at once. If the server
  runs another release, the bar, the part that failed and the page error offer
  **Reload** instead of **Retry**, also after **Not now**. The page never
  reloads by itself. If the server runs the same release or does not answer,
  the part keeps its **Retry**. The web server keeps the files of earlier
  releases ([Deployment and rollback](operations.md#deployment-and-rollback)),
  so a part rarely fails after an update. One that fails because the connection
  was lost for a moment also offers **Reload** once the server answers with
  another release. The editor in its own tab
  and the pages without the task list do not show it.
- **Reconnecting**: a deploy or a restart can leave the API unanswered for a
  while: the browser gets no response, or the edge answers 502, 503 or 504
  with a page of its own. The task list, its projects, the open task, its
  question check, its waiting messages and a run's details then keep what
  they show and show no error of their own. While the page is visible, it
  asks the control plane's liveness check (`/healthz`) after waits that
  double from 1 second to 15 seconds. The first answer to that check or to
  any other request, an error included, ends the outage, and every read still
  waiting reads again at once. After 5 seconds without an answer, one
  **Reconnecting…** notice, or **Offline** when the browser has no network,
  appears over the top of the page, and the task list and the open task's view
  are dimmed in place. The header and the composer keep their contrast, and
  nothing on the page moves
  ([`serverReach.ts`](../../apps/frontend/src/lib/api/serverReach.ts)). An
  error the server answers with is still shown where it happened. A phone
  loses its connection often, so there nothing is dimmed, and a task's bar
  says it in place of the run's state.
- **A message without a connection**: a message whose request gets no answer
  waits, with **Waiting for connection** under it, and goes once the server
  answers again (`sendOnceReached` in `serverReach.ts`). All tries carry one
  key, so the server takes the message once. **Edit** puts the text back in
  the box; the conversation is then read again, since the message may have
  arrived with only its answer lost. Leaving the page ends the wait and keeps
  the text as the draft. A request that timed out is not sent again, since it
  may still be running, and fails as any other does; so do Watch PR, Resume
  and Retry.

Watch PR and merge works as the owner through the GitHub relay, with git and
`gh api` REST calls, so the owner needs a GitHub account that may push to the
repository. The relay refuses GraphQL, so the agent asks the owner to mark a
draft ready, and never merges a draft.

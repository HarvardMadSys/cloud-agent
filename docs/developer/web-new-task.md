# New task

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
to the chip. While models are on offer and none is chosen, **Run** waits, a line
under the box says so, and its **Choose model** opens the panel on the model
list. A new task starts on the model of the owner's newest turn, else on one the
deployment provides. The app never picks one of the owner's own models for them,
since the model decides what a task costs. A dot on the chip says that new
models are on offer, which the panel lists under the models
(see [Models and the composer picker](web-composer.md#models-and-the-composer-picker)).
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

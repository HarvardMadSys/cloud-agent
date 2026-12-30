# One owner for each thing: a plan for the web app

- **Date**: 2026-12-29. **Status**: accepted by the panel of six on 2026-12-29. Step 0 is in progress.
- **Follows**: the plan of 20 December, whose record was deleted once its other waves shipped (`git show e5646ed54:docs/agents/specs/2026-12-20-frontend-refactor.md`), and whose Wave D this replaces ([what became of it](#wave-d-of-the-earlier-plan)).
- **Evidence**: measured on `dev` at da634cb4a7 by a panel of six. Where a number is a guess, the text says so.

## Decision

The web app is 202,000 lines of product code and 261,000 of tests. Its files are mostly short and clear (median 88 lines), copied code is 0.09%, and 97% of the imports between folders already follow one order. So there is no rewrite, no new tree of folders and no new library.

What makes it expensive to change is that one job has many owners:

| Job | Owners today | Seen as |
|---|---|---|
| Reading from the server and keeping the answer | 121 hand-written effects in 83 files, beside one cache | Lost answers, missing Retry, races: 19 of the 167 web fixes since 1 December |
| A button that is busy | 408 places write its class, attributes and guard | 18 of 65 filled buttons turn grey while they work, 47 keep their colour |
| Escape | 34 files, 14 global listeners | One press closes two things in Context |
| Keeping a popup above what moves | Five workarounds | Every new movement has to know about popups |
| Sending a message | Two implementations, one with 25 options | 21 of 33 side-chat commits also touched the main chat |
| Scroll position | Two hooks of 609 and 380 lines | The second has no tests |

The plan gives each of these one owner and deletes the others. Everything else is housekeeping that makes this safe or keeps it so. It is about 50 pull requests (a guess).

**Did it work?** One measure is watched: how many fixes have to change product files in more than one folder. It was 37% of 99 fixes on 1 to 19 December, 74% of 159 on 20 to 23 December and 50% of 82 since. It is measured again over 80 fixes after step 3, and only below 35% counts as a gain. A file keeps the folder it had at da634cb4a7, so that the moves of step 1 do not change the count. The measure swings and 80 fixes are few, so it is read beside the number that each step has to lower.

## Rules

1. **Nothing a user sees changes**, except in a pull request that says so in its title. A bug found on the way is fixed apart, with a test that failed before.
2. **A move or a split takes its state with it.** No function takes a setter or a request ref from its caller (53 do today). The splits of December moved code and left the state: `SideChat` went from 606 to 1,015 lines with the same hooks.
3. **The old way goes in the same pull request as the new one**, for the files it covers.
4. **A pull request changes what the code does or what its tests claim, never both.** A script that renames a path or a class renames it in the tests too, and a new part brings its own test. A bug fix brings the test that failed before, and a test of deleted code goes with it. React 19 gives a reason for each changed assertion.
5. **One number per step has to fall.** If two pull requests in a row do not lower it, the step stops.
6. **At most 40 product files changed by hand in a pull request.** A script's change may be larger if equal HTML or equal built scripts prove it, and a move is proven by the type check and the full suite. The script is in the pull request, so that a conflict is solved by running it again. No stacked branches.
7. **One owner per folder at a time.** The order in a shared folder is Layers, Loading, Data, Elements, then step 3. A track that is ready may take a free folder early, and the sweep's script runs there again afterwards. Each lint rule keeps its exceptions in a file of its own, since one shared list was edited in 21% of web merges.
8. **Folders that others are working in stay closed**: `trajectory/`, `adapt/`, `conversation/steps/` and `context/` until records and spans land, and the admin console (`app/(agents)/admin`, `features/admin`) while its redesign is built. The `ui-button` classes keep working until that session has converted its pages, and it hears before a shared part it uses changes its props.

### Tests

The first rule that matches decides:

1. You cannot name in one line a fault that a reader or a caller would notice: delete.
2. A type, a lint rule or another test fails on the same fault (try it): delete, and keep the test nearest to the fault.
3. A change that keeps behaviour would break it, because it names a class, a helper, a call count or source text: rewrite it through what the reader or the caller uses.
4. Otherwise keep it.

A pull request that deletes a test shows, for each, the fault as a one-line patch and the remaining test that fails on it. On a sample of 45 files this keeps 33, rewrites 10 and deletes 2. The same rule holds for new tests.

## The parts

### Order of imports

```text
app        routes, and the admin console
screens    task page, sidebar, settings, usage, teams, sign-in, landing
parts      composer, conversation, trajectory, context, workspace, models …
task       task records and reads that several parts share
ui         controls, without feature code
platform   API client, query cache, text, session, locale, theme, browser storage
```

An import goes down, or sideways without a cycle. The layers name today's folders. `src/config/layers.json` lists them and the exceptions: 160 when the test came on 2026-12-29, 12 on 2026-12-30, each with why it stays. The test (0.4 s) fails on one that is not listed, on one without a reason and on one that is no longer needed. A feature has no index file: one per feature would double what New task reaches, from 465 to 923 modules.

### Button

```tsx
<Button look="primary | secondary | ghost | danger | link" size="md | sm | compact"
  busy      // its own request is out: keeps its colour and the focus
  held      // waits for something else: greys, keeps the focus
  disabled  // may not be pressed yet
/>
buttonClass(look, size)   // for a link
```

`quiet` is a sixth look, and `link` is today's `ui-link`. In a list, `busy={busy === row.id} held={busy !== false}`. While busy or held it does nothing when pressed, also as the submit button of a form. 353 of the 408 buttons fit, 225 of the 256 in open folders. The sweep turns `aria-disabled` into `held`, and `aria-disabled` with the same `aria-busy` into `busy`. It writes `type` out, the one difference that the comparison of the HTML allows; nine submit buttons do not name theirs and are checked by hand. It removes a guard only where the guard opens an inline handler and tests nothing else. Rows, menu items, chips and tabs stay as they are. Fields, tables and menus need no component: they have shared classes and hooks that work.

### Reads

```ts
const { data, error, failures, loading, refreshing, stale, refresh, replace } =
  useRead(resource, [range], { keepShown: true });
```

A resource is declared once with `keptRead`, which stays on react-query. The hook shows the last answer at once, reads again, keeps the answer when that fails, and clears at sign-out. A save calls `replace` or marks the resource outdated. It lives in `components/providers`, because it needs the signed-in account. That folder is in the platform layer, beside the query cache, so every part may use it. Tried on two real pages, all 128 of their tests pass unchanged and the pages lose 70 lines.

Of the 121 hand-written reads, 90 were in open folders at the start. This plan first said that 55 of them fit `useRead`. That was too high: it counted every read that is not of the session, a terminal, an image or the event log. All of them were read again once settings, teams and the chats had moved:

| Reads in open folders | Number | What happens to them |
|---|---|---|
| Of a list that the app already keeps | 4 | They use the kept list |
| Of a chat's MCP and SSH choices | 2 | One hook, `useChatChoices`, on `useRead` |
| Plain, with one reader | 11 | Stay: each would need a resource for one reader |
| Page by page | 12 | Stay for now |
| Polls | 8 | Stay |
| Before sign-in | 8 | Stay: nothing is kept without an account |
| Filling a form or a choice | 10 | Stay: a new answer must not overwrite what the reader has entered |
| Asked for by a press, such as a check or a download, or with ways of their own: session, terminals, images, events, the file tree | 32 | Stay |

That leaves 81. A paged form of `useRead` for the 12 is a possible later step; it waits because the paged hook there is serves only the admin console, which is closed to this work, and would have to change with it. Lint allows the read functions of `lib/api` only in resource files, with a list of the exceptions that only gets shorter.

These reads were tried and stay by hand:

| File | Why |
|---|---|
| `teams/JoinTeamView.tsx` | It reads only when the reader presses "Check again", and an answer counts only for the link that was opened |
| `teams/JoinRequestForm.tsx`, `settings/ProfileSettings.tsx` | They use the live profile that the account menu shares, the second with a draft in each field that a new answer must not overwrite |
| `settings/MemoryScopePanel.tsx` | One signal ends its changes and its reads, and its archive is read page by page |
| `agents/models/useConnectionList.ts` | It keeps its own list of operations on each connection |
| `agents/models/modelSetup.ts` | A loop that asks until a setup ends |

### Escape and the top layer

```ts
useEscape(active, 'tip' | 'popup' | 'pane' | 'page', (event) => false | void)
raise(element)   // shows a popup in the browser's top layer
```

One pair of listeners asks the layer opened last first, and tests once whether an input method is composing. The popup in the top layer is no longer caught by a moving parent, so the workarounds go. Toasts are raised as each one comes, because the top layer ignores z-index. Both were tried together: the whole Chromium suite passes, and the popup files give the same results in Firefox and WebKit with and without them. Older Safari and Firefox are untested.

### Sending and waiting messages

The queue of waiting messages becomes a function `stepQueue(state, event)` and one store per thread, tested without rendering. After it, `useMessageSend({ threadId, queue, draft, files, blocked, compose, onStart, onSent, onFailed })` returns `{ sending, error, clearError, send, sendOwn }` and serves both chats. It lives in `agents/composer`, and what it needs from the folders above is passed in. Stop stays apart. The side chat first keeps its draft in the composer's store.

### Loading and building

Loading is mostly fine: a page's scripts are our own code in small pieces. The build is not. The optional VS Code page is 3,900 of the 6,583 modules, and without it a cold build took 1:57 in place of 4:24.

- **VS Code** stays in place. The server's compile always leaves it out. A pull request's builds leave it out of the browser's too, unless its files, `package-lock.json`, `next.config.js` or the security policy changed (17 of the last 579 web commits). Builds of `dev` and releases have it. Its browser tests run where it is built.
- **What the first view does not need** loads when idle, with `onDemand`: 14 parts, 14 KB less on New task and 19 KB on a task. A question, waiting messages or a goal can be in the first view: their code is requested with the task's read, and a browser test checks that nothing moves.
- **Text**, after that, is split into root and app: 15 KB less on `/login`, 1.1 KB more on signed-in pages (measured for English only).
- **Limits** also cover sign-in, settings and one admin page. After each gain they drop to 2 KB above the new size.

`Button`, `useRead` and the two layers add 0.4 KB together and fit in any order (built and measured).

## Steps

### 0. Make change safe

| # | Pull request | Checked by |
|---|---|---|
| 0.1 | Unit tests run React 19.2, as the browser does (Next ships it; the tests run 18.3). About 20 tests in 13 files fail. The React 18 types stay for now, so no product file changes | The suite |
| 0.1b | The React 19 types, once the closed folders are open. They change about 55 product files by hand, mostly for refs that may be null, and the compiler accepts them only together: the one exception to rule 6 | The type check |
| 0.2 | `npm run look`: 29 screens and 114 opened menus and dialogs as HTML with sorted classes, and as pictures. The first version takes 22 seconds in the light look on a finished build, and some of the menus repeat. Errors, a running turn and signed-out pages follow. Today no test sees styling: of 24 removed classes none was caught | Two runs of one commit agree |
| 0.3 | The order of imports and its test | It lists exactly today's 160 |
| 0.4 | `globals.css` (2,744 lines) becomes imports of one file per subject, in the same order. Waits for the admin branch `admin-value-rows`, which adds rules to it | The same built CSS |
| 0.5 | `web-app.md` is split by page. It is in 28% of web commits | The same text |
| 0.6 | Bugs, each apart: an older answer overwrites a newer job row; busy buttons turn grey (after `Button`, where `held` becomes `busy`); fields that make iOS zoom; `UsageHistory` and `TeamDetails` drop the shown answer when a refresh fails; `EnvironmentManager` has no Retry | A test that failed before |

### 1. Put things where they belong

The files that cause most wrong-way imports move by script in three pull requests: the task page out of the shared root, the settings rows and stored choices, and one folder for models. A fourth moves the component `Providers`, which puts the providers together, to `app/`, and passes in what sign-out has to clear. The providers themselves stay in the platform layer. Each is made from the newest `dev` and merged within the hour, after the admin branch `admin-sidebar-on-demand`. In closed folders the script changes import lines only. These four take wrong-way imports from 160 to 76. The other 23 files on the list move when a step edits them anyway, which leaves 47, and 31 of those wait for records and spans. The import cycle through 30 of the 44 folders, which the layers record found, is no number to lower: after 115 wrong-way imports are gone it still has 26 folders.

### 2. Four tracks at once

46 of the 318 files they touch belong to more than one track, so rule 7 decides who is in a folder.

| Track | Pull requests | Number that falls |
|---|---|---|
| **Elements** | `Button` and its use in `ui`; its sweep, by script; colours that equal a token; lint for each | Hand-written `ui-button` in open folders (256 of 408), raw palette colours there |
| **Layers** | Escape; the top layer; the remaining listeners, of which `AccountAnchor` waits for admin; one `slide` for seven copies | Global key listeners (14), workarounds (5) |
| **Data** | `useRead` with usage and SSH; settings; teams and the rest; the queue store; lists that are already kept; a chat's MCP and SSH choices. The other reads stay by hand (see Reads) | Hand-written reads in open folders (90 to 81), kept reads that a page wraps by hand (16 to 7) |
| **Loading and build** | VS Code out of the server's compile, then out of unaffected pull-request builds; the 14 parts that can wait; then text in two groups | Compile time (2.3 min cold), first load (New task 332 KB, a task 531 KB, `/login` 184 KB) |

### 3. The hard hooks

| # | Pull request | Number that falls |
|---|---|---|
| 3.1 | `useMessageSend` for the main chat, then for the side chat | Setters and refs handed over (107) |
| 3.2 | One value for which popup or panel is open, in `TaskComposer` (nine states) and `useJobDetailPanels`. Each panel keeps its own `useEscape`, and closing names the panel it closes. New task's sending owns its busy flag and its error. Three other states stay in `TaskComposer`. `config` and `provisional`: the read of the choices, the repository, the model and the agent each need what the others found, and taking them apart would change the order of the first draw. `task`: it is the text of the box, which the starters, `/goal` and what was typed before the page was ready all write | `useState` in the two (`TaskComposer` 21 to 10, and one since for the task just created; `useJobDetailPanels` 14 to 11) |

### 4. After records and spans

Readers of the turn's events, one `ScrollKeeper` under Chat and the Trajectory, the event half of `useAgentJob`, `StepEvidence` loaded when idle, and the 211 raw colours in those folders.

## Changes a user would see

Not part of the refactor; each is its own small pull request, decided by the owner:

- Colours close to a token take its shade (182 places outside trajectory and context). Those in admin wait for its redesign.
- The phone's task list slides out as it slides in.
- The info popover enters as menus do, with their corners and shadow.
- With less motion asked for, popups and dialogs fade out as they fade in.
- The task list and the right panes open at one pace.

## Not done, and why

| Idea | Why not |
|---|---|
| A new tree of folders, or moving admin | No wrong import goes away and every open branch pays |
| One entry file per feature | Every page would load nearly every part |
| `Input`, `Table`, `Menu` components | They would only forward attributes |
| Radix, shadcn, a state library, CSS-in-JS | None addresses a job in the table above, and 1.1 KB is left on a task's first load |
| A package for the parts, Storybook | One consumer; `npm run look` shows the parts |
| Scales for spacing, radii, z-index | Seven radii cover 95% and no fault was found |
| CSS anchor positioning, `showModal`, view transitions | Browser support, inert toasts, and no turning round midway |
| The React Compiler now | 13 to 21% more script on signed-in pages and no clear gain in time |
| Server components, Tailwind 4 | The conversation showed only 14 to 60 ms sooner in a trial; our stylesheet does not compile on Tailwind 4 unchanged |
| Names for the type sizes | 151 files for a fault that came up once and is held by a test |
| VS Code as a bundle of its own | It needs caches in CI and the image, and moves the build rules rather than deleting them |
| Deleting tests broadly | More than half of the faults that tests catch are caught by one file |

## Wave D of the earlier plan

| Item | Now |
|---|---|
| D1 `IntegrationsView` to `settings/` | Step 1, first move |
| D2 `features/team/` renamed `people/` | Dropped: only a name |
| D3 `PaneResizer`, D4 `useResizablePane` to `ui` | Dropped: they are in the task layer, and all their users are above it |
| D5 `relativeTime` out of the usage page | Step 1, second move, with `usagePresent.ts` |
| D6 Keyboard preferences to a shared module | Step 1, second move |
| D7 `settings/icons.tsx` to a shared module | Dropped: two users outside settings |
| D8 One store for the account preferences | Done (`lib/storedSetting.ts`) |
| D9 Model connections in one folder, phase 4c of the November plan | Step 1, third move, for what several parts share. The settings page keeps its own files |

# Refactoring the frontend: a plan

- **Date**: 2026-12-20.
- **Status**: accepted. Waves A, B and C are merged, except C17.
  [One owner for each thing](2026-12-29-web-app-one-owner.md) replaces Wave D.
- **Builds on**: [Restructuring the code](2026-11-28-code-restructure-plan.md),
  whose phase 4 this plan includes (4a is A2, 4b is A3 and A8, 4c is D9) and
  whose move rules it follows;
  [AGENTS.md](../../../AGENTS.md) §3 and §4.

## Decision

`apps/frontend` works and is well tested, but parts of it are hard to read.
Logic is copied between files, a few components hold most of a page in one
function, and some shared code sits inside the feature or route that first
needed it. This plan cleans that up in about 50 small pull requests, in four
waves:

- Wave A is housekeeping.
- Wave B keeps one copy of each repeated helper.
- Wave C splits the largest files.
- Wave D moves shared code to where its users are.

Nothing a user sees or the backend receives changes.

## Rules every pull request follows

- No change to behavior, layout, styling, UI strings, URLs or API calls. A bug
  found on the way is reported and fixed in its own pull request.
- Tests are not weakened. When a module moves, a test's import or `vi.mock`
  path follows it in the same pull request, and the description says so.
- The move rules of the restructure plan apply:
  - one move per pull request, made with `git mv`, keeping the file name;
  - every caller is updated in the same pull request, and no re-export is left
    behind;
  - a move and a split are separate pull requests;
  - route folders under `src/app/` stay where they are.
- Ratchet entries only go down. Each pull request lowers or removes the entries
  for the files it shrinks. A new file stays within complexity 15 and 800
  lines, with one exception: a function over 15 that moves to a new file takes
  its complexity entry with it, at the same value, as phase 4b of the
  restructure plan allows ("the ratchet entries move with the code and none
  rises"). The pull request that splits it follows separately. Where a test
  mocks a module by path, the mocked export stays in that module.
- Each pull request passes `make check` and `make ci-frontend`, and gets an
  agent review before it merges.

## Where the code stands

Measured on `dev` at 93bd93a5 with ESLint's `complexity` and `max-lines` rules.

- **Size and complexity.** `eslint-ratchet.json` lists 91 files over complexity
  15 and 15 files over 800 lines.
  - The largest functions: `buildTrajectoryStepsWhole` (114, in a 959-line
    file), `buildActivityOverview` (81), `TaskComposerContent` (72), `JobDetail`
    (71), `SideChatContent` (70) and `SandboxManagement` (69).
  - The largest files: `admin/hosts/capacity.ts` (1,488 lines),
    `admin/hosts/page.tsx` (1,256), `admin/measurements/page.tsx` (1,116) and
    the English and Chinese dictionaries (about 1,100 each).
  - About 16 entries are looser than their files. Nothing checks that frontend
    entries are tight, while the backend's size test does.
- **Copies of the same code:**
  - The running/queued and done/needs_review state checks are written inline
    about 25 times, beside two identical named functions in
    `conversationJob.ts`.
  - The "is this a plain object" helper has 4 copies, and `asText` has two
    meanings in the same feature.
  - A mounted-ref effect has 9 copies, a ticking-clock hook 3, and an
    Escape-key guard 6.
  - `lib/api` repeats 3 `read<T>` helpers, 5 `json()` request builders, 17
    `if (!resp.ok)` checks and 3 wrappers that keep extra error fields.
  - The admin pages repeat their access-denied check (3 copies and 7 inline
    checks), the "admin access required" block (5 copies) and cursor
    pagination (3 copies).
  - `presentTurnResources.ts` exports and tests `formatSpan`, `rounded` and
    `trim`, which repeat `formatDuration`, `rounded` and `trim` in
    `lib/metricFormat.ts`.
- **Structure:**
  - One import cycle (`ChatMessages` and `ThreadTurn`).
  - Six re-exports that give one symbol two import paths.
  - The admin kit sits in the `runs` route.
  - `useAgentJobs.ts` still holds `useWorkspaceFiles`.
  - `agents/` and `settings/` import from each other.
  - Each dictionary holds about 900 keys (about 1,000 lines) inline instead of
    in area files.
- **Dead code.** Seven props that no caller passes, and exports that nothing
  imports.
- **Types.** There is no `any`. There are 67 non-null assertions. 18 of them
  exist because `EnvironmentConfig.id` is nullable even for a saved
  environment.

## The pull requests

Sizes are lines touched. Moved lines are reviewable with
`git diff --color-moved`.

### Wave A: housekeeping

| # | Pull request | Size |
|---|---|---|
| A0 | This record | doc |
| A1 | Lower the stale ratchet entries, and add a check that fails when an entry is looser than its file | ~40 |
| A2 | Move the admin kit `admin/runs/shared.tsx` to `admin/shared.tsx` (restructure plan, phase 4a) | 23 importers |
| A3 | Move `useWorkspaceFiles` out of `useAgentJobs.ts` into `workspace/` (part of phase 4b) | ~285 moved |
| A4 | One import path per symbol: delete the six forwarding re-exports | ~30 |
| A5 | Break the `ChatMessages`–`ThreadTurn` cycle: the message bubbles go to `conversation/MessageBubbles.tsx` | ~160 moved |
| A6 | Remove the props no caller passes, and the `export` on symbols nothing imports | ~150 |
| A7 | `GoalIcon` leaves the composer's plus menu for `goal/GoalIcon.tsx`, beside its other users | ~40 moved |
| A8 | Rename what remains of `useAgentJobs.ts`, which after A3 holds only `useAgentJob`, to `useAgentJob.ts` (the rest of phase 4b) | 18 importers |

### Wave B: one copy of each shared helper

| # | Pull request | Size |
|---|---|---|
| B1 | Named job-state checks in `conversationJob.ts`, replacing 17 inline comparisons | ~50 |
| B2 | One payload reader (`trajectory/payload.ts`), and `firstText` for the other `asText` | ~120 |
| B3 | `useMountedRef`, `useNow`, `isFreshEscape`, `withGoalCommand` and `mcpBlockedReason` | ~150 |
| B4 | `lib/api/request.ts` with `getJson`, `jsonRequest`, `expectOk` and an error reader that keeps extra fields | ~250 |
| B5 | The admin access kit: one `accessDenied`, `AdminRequired({ message })` and `RetryAlert`, with identical markup | ~150 |
| B6 | `presentTurnResources.ts` uses `formatDuration`, `rounded` and `trim` from `lib/metricFormat`, and `formatSpan`'s test cases move to `metricFormat.test.ts`, which has no `formatDuration` case | ~60 |
| B7 | `useCursorPages` for the three admin pagination blocks | ~200 |
| B8 | A `SavedEnvironment` type with a non-null id | ~80 |

### Wave C: split the largest files

One file per pull request. Pure helpers come out first, then hooks and
subcomponents, keeping the order of checks and effects.

| # | File | Change |
|---|---|---|
| C1 | `trajectory/trajectorySteps.ts` | Step builders, post-passes and one handler per event type |
| C2 | `conversation/activityOverview.ts` | One function per branch |
| C3 | `adapt/events.ts` | One row builder per event type |
| C4a | `trajectory/RunDetails.tsx` | A pure `runFacts` and one component per tab |
| C4b | `trajectory/ToolStepDetails.tsx` | A timing-rows component and one component per tab |
| C5 | `conversation/SideChat.tsx` | Draft and send hooks; composer and notices components |
| C6 | `JobDetail.tsx` | Follow-up, activity-window and subagent hooks; overlay and main-pane components |
| C7 | `composer/TaskComposer.tsx` | Repository and branch hooks, a request builder, subcomponents |
| C8 | `sidebar/AgentsSidebar.tsx` | Reorder, search, selection and action hooks; shared sort comparators |
| C9 | `environment/EnvironmentDialog.tsx` | One component per tab and a test-run hook |
| C10 | `workspace/WorkspaceFiles.tsx` | File icons and the tree in their own files |
| C11 | `trajectory/TrajectoryView.tsx` | `ExecutionOverview` in its own file |
| C12 | `admin/hosts/capacity.ts` | Retained-sandbox and chart sections in their own modules |
| C13 | `admin/hosts/sandboxCapacity.ts` (created by C12) | Break up `summarizeSandboxes`, whose complexity entry C12 moves there |
| C14 | `admin/measurements/present.ts` | Selection and URL state in `selection.ts` |
| C15 | `admin/measurements/page.tsx` | `useAdminRead` and each panel in its own file |
| C16 | `admin/hosts/page.tsx` | Cells, row, table head and placement control in their own files |
| C17 | `admin/hosts/page.tsx` | `useHostPool` and `useCapacityHistory` |
| C18 | `admin/hosts/CloudLabAutoscaling.tsx` | A pure policy module with unit tests |
| C19 | `admin/hosts/CloudLabAutoscaling.tsx` | One component per form section |
| C20 | `admin/sandboxes/sandboxActions.ts` | A table test of today's reasons, then named rule functions shared with the detail page |
| C21 | `admin/sandboxes/SandboxManagement.tsx` | Shared confirmation builders and section components |
| C22 | `admin/sandboxes/[sandboxId]/page.tsx` | Load, deletion-poll and request-deletion hooks |
| C23 | `admin/settings/SandboxArchiveSettings.tsx` | A validation module with a typed size parser, and one field row |
| C24 | `components/ui/Select.tsx` | The pure model and the parts `SuggestionInput` uses in their own modules |
| C25 | `lib/i18n/dictionaries` | Environment, settings and teams keys in area files |
| C26 | `lib/i18n/dictionaries` | The remaining inline keys in area files, flat spreads, one export suffix |

### Wave D: shared code where its users are

One move per pull request. Together, D3 to D7 remove the imports between
`agents/` and `settings/` that go through generic pieces. Imports for features
that belong to both stay.

| # | Pull request |
|---|---|
| D1 | `IntegrationsView.tsx` moves to `settings/` |
| D2 | `features/team/` is renamed `features/people/`, so it does not read like `teams/` |
| D3 | `PaneResizer` moves from `features/agents/` to `components/ui` |
| D4 | `useResizablePane` moves from `features/agents/` to `components/ui` |
| D5 | `relativeTime` leaves `settings/usagePresent.ts` for a shared module (a split) |
| D6 | The keyboard-shortcut preferences move from `settings/` to a shared module |
| D7 | `settings/icons.tsx` moves to a shared module |
| D8 | One store factory for the account preferences |
| D9 | The model-connection modules of `features/settings/` move into `settings/models/` (phase 4c), with the two links in `web-app.md` and its zh_CN catalog |

## Order

- A1 merges first, because most later pull requests edit
  `eslint-ratchet.json`. A4 follows A3. A5, A7 and A8 follow A4.
- In Wave B, B3 follows B1, and B7 follows A2 and B5.
- In Wave C:
  - C13, C16 and C17 follow C12; C19 follows C18.
  - C21 and C22 follow C20; C26 follows C25.
  - C1 and C3 need B2, and C5 to C7 need B1 and B3.
- Wave D comes last, because it moves files that Wave C edits.
- Each wave is reviewed before the next starts. Pull requests that share a file
  merge one at a time, each rebased on the one before.

## Not part of this plan

- **Merging look-alike formatters or icons**, such as the `formatBytes`
  functions and the duration and time helpers. Their output differs, as the
  restructure plan notes.
- **Moving hand-written pollers onto `pollWhileVisible`, the account menu onto
  `usePopupMenu`, or the hosts retry alert onto the shared one.** Each changes
  timing, accessibility or appearance.
- **Turning `JobDetail`'s reset effects into keyed state**, which changes
  render timing.
- **Splitting the streaming readers** (`streamAgentChanges` and the others).
  Each is one state machine.
- **Changes that are only taste:** a `clsx` helper, one way to import `t`.

Found while surveying, for their own pull requests:

- About 104 English text nodes in `mcp/` and `skills/`, and the lifecycle
  labels in `adapt/events.ts`, show in English to Chinese readers.
- `RunDetails` may label a stand-in "done" run as "needs review"
  (`FALLBACK_STATE`).

Delete this record when the last pull request in it merges.

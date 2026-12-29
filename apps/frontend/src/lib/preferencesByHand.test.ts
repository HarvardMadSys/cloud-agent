import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

import { expect, it } from 'vitest';

/** Choices kept in the browser go through `storedSetting`, and media queries `useMediaQuery`. */

const SOURCE = join(__dirname, '..');

const STORES = [
  // The server draws the layout, and a sandbox's start folds the task list without storing it.
  'app/(agents)/layout.tsx',
  // Receipts, drafts, a side chat and read marks: work in progress, with limits of their own.
  'components/features/agents/AgentNotifications.tsx',
  'components/features/agents/composer/useComposerDraft.ts',
  'components/features/agents/conversation/sideChatStorage.ts',
  'components/features/agents/conversation/useSideChatSession.ts',
  'components/features/agents/sidebar/useConversationReadState.ts',
  // A count of the requests just sent, shared by the tabs and never drawn from.
  'components/features/agents/sidebar/readsPace.ts',
  // What Nimbo has said, read as it is changed and never drawn from. A browser that keeps nothing
  // is told so, and hears no line that would then come at every visit.
  'components/features/agents/composer/nimbo/seen.ts',
  // A signal to the other tabs, never read back.
  'components/features/agents/composer/modelConnectionEvents.ts',
  // A task's own level over the account's, removed where the two agree.
  'components/features/agents/conversation/transcriptPresentation.tsx',
  // Clamped to the window it is drawn in, and placed before the first paint.
  'components/features/agents/useResizablePane.ts',
  // Falls back to the tab's session store.
  'components/features/settings/keyboardShortcutPreferences.ts',
  // A list that forgets its oldest entries.
  'components/features/settings/newModels.ts',
  // Read by a script that runs before the page is drawn, or kept beside a cookie for the server.
  'lib/i18n/locales.ts',
  'lib/sidebarPlace.ts',
  'lib/theme.ts',
  'lib/storedSetting.ts',
];

const FOLLOWED_QUERIES = [
  // Crossing the width also closes the open list and moves the focus out of it.
  'app/(agents)/layout.tsx',
  // Repaints the page as the system's theme changes.
  'components/providers/ThemeProvider.tsx',
  // Still by hand, though `useMediaQuery` fits it.
  'lib/useMediaQuery.ts',
];

/** A read or write of the store, or the store itself kept under another name. */
const STORE =
  /\blocalStorage\s*(?:\??\.\s*[gs]etItem\b|\?\.\[|\[)|(?<![=!])=>?\s*(?:window\.)?localStorage\b/;
const CHANGE_LISTENER =
  /\baddEventListener\s*\(\s*['"]change['"]|\baddListener\s*\(|\.onchange\s*=/;

const usesStore = (source: string) => STORE.test(source);

/** Whether a media query is kept to follow it; one read once for its answer is not. */
function followsQuery(source: string): boolean {
  if (!CHANGE_LISTENER.test(source)) return false;
  return [...source.matchAll(/\bmatchMedia\s*(?:\?\.)?\(/g)].some((call) => {
    let end = call.index + call[0].length;
    for (let open = 1; open > 0 && end < source.length; end += 1) {
      if (source[end] === '(') open += 1;
      if (source[end] === ')') open -= 1;
    }
    return !/^\s*\??\.\s*matches\b/.test(source.slice(end));
  });
}

const files = readdirSync(SOURCE, { recursive: true, encoding: 'utf8' }).filter(
  (path) => /\.tsx?$/.test(path) && !path.includes('.test.') && !path.startsWith('test/'),
);
const using = (found: (source: string) => boolean) =>
  files.filter((path) => found(readFileSync(join(SOURCE, path), 'utf8'))).sort();

it('keeps no choice in the browser by hand', () => {
  expect(files.length).toBeGreaterThan(100);
  expect(using(usesStore)).toEqual([...STORES].sort());
});

it('follows no media query by hand', () => {
  expect(using(followsQuery)).toEqual([...FOLLOWED_QUERIES].sort());
});

it.each([
  ["localStorage.getItem('a')", true],
  ["window.localStorage?.setItem('a', '1')", true],
  ["localStorage['a']", true],
  ["window.localStorage?.['a']", true],
  ['const store = window.localStorage;', true],
  ['const store = () => localStorage;', true],
  ['if (event.storageArea !== window.localStorage) return;', false],
  ['if (event.storageArea === localStorage) return;', false],
  ["sessionStorage.getItem('a')", false],
])('reads %s as a store: %s', (source, found) => {
  expect(usesStore(source)).toBe(found);
});

const FOLLOW = "query.addEventListener('change', sync);";
it.each([
  [`const query = window.matchMedia('(pointer: fine)');\n${FOLLOW}`, true],
  ["const query = matchMedia?.(media);\nquery?.addEventListener(\n  'change',\n  sync,\n);", true],
  ["const query = matchMedia('(pointer: fine)');\nquery.addListener(sync);", true],
  ["matchMedia('(pointer: fine)').addEventListener('change', sync);", true],
  [`const fine = matchMedia('(pointer: fine)').matches;\n${FOLLOW}`, false],
  [`const dark = window.matchMedia?.(DARK)?.matches ?? false;\n${FOLLOW}`, false],
  [FOLLOW, false],
])('reads %s as a followed query: %s', (source, found) => {
  expect(followsQuery(source)).toBe(found);
});

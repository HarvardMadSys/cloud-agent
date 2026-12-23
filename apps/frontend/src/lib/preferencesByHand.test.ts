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
  'components/features/agents/conversation/useSideChatSession.ts',
  'components/features/agents/sidebar/useConversationReadState.ts',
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
  // Read by the script that runs before the page is drawn, or by the server.
  'lib/i18n/locales.ts',
  'lib/theme.ts',
  'lib/storedSetting.ts',
];

const FOLLOWED_QUERIES = [
  // Crossing the width also closes the open list and moves the focus out of it.
  'app/(agents)/layout.tsx',
  // Repaints the page as the system's theme changes.
  'components/providers/ThemeProvider.tsx',
  // Still by hand, though `useMediaQuery` fits it.
  'components/features/agents/conversation/useConversationScroll.ts',
  'lib/useMediaQuery.ts',
];

const files = readdirSync(SOURCE, { recursive: true, encoding: 'utf8' }).filter(
  (path) => /\.tsx?$/.test(path) && !path.includes('.test.') && !path.startsWith('test/'),
);
const using = (pattern: RegExp) =>
  files.filter((path) => pattern.test(readFileSync(join(SOURCE, path), 'utf8'))).sort();

it('keeps no choice in the browser by hand', () => {
  expect(files.length).toBeGreaterThan(100);
  expect(using(/\blocalStorage\.(get|set)Item\(/)).toEqual([...STORES].sort());
});

it('follows no media query by hand', () => {
  expect(using(/\bmatchMedia\b[\s\S]*addEventListener\??\.?\('change'/)).toEqual(
    [...FOLLOWED_QUERIES].sort(),
  );
});

import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { expect, it } from 'vitest';

/**
 * Reads on a timer go through `usePoll` or `pollWhileVisible`, and times that run through
 * `useNow` or `useLiveClock`: they stop while the page is hidden and are right when it is shown.
 */

const SOURCE = join(__dirname, '..');

const ALLOWED = [
  // Browser notifications are for an owner who is not looking.
  'components/features/agents/AgentNotifications.tsx',
  // Pushed changes ask for the same read, so only its clock waits for a slow answer.
  'components/features/agents/composer/usePendingMessages.ts',
  // Several views share its read, and a prepared one goes on while none is open.
  'components/features/agents/context/threadContextData.tsx',
  // It also reads on focus, and a return to the tab is one read.
  'components/features/agents/sidebar/useConversationReadState.ts',
  // A refresh owed by a hidden sidebar is one, whether the clock or a push asked for it.
  'components/features/agents/sidebar/useSidebarRefresh.ts',
  // One clock per conversation, at the pace of its most frequent reader, some of them hidden.
  'lib/api/questionReadScope.ts',
  // The shared clock itself.
  'lib/liveClock.ts',
];

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    return /\.tsx?$/.test(entry.name) && !entry.name.includes('.test.') ? [path] : [];
  });
}

it('has no interval of its own outside the shared poll and clock', () => {
  const files = sources(SOURCE);
  expect(files.length).toBeGreaterThan(100);
  const found = files
    .filter((path) => /\bsetInterval\(/.test(readFileSync(path, 'utf8')))
    .map((path) => relative(SOURCE, path))
    .sort();
  expect(found).toEqual(ALLOWED);
});

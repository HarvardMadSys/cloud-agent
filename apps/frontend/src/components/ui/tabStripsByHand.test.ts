import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/**
 * Tabs and choices are drawn by `TabStrip`, `SegmentedControl` and `SectionList`, so they look,
 * move and answer the keyboard alike.
 */

const SOURCE = join(__dirname, '../..');
const BY_HAND = /role="tablist"|\buseSlidingIndicator[<(]|\buseTravellingPill\(/;

const ALLOWED = [
  // The task's views: they give up width with the header, and the rule is thinner.
  'components/features/agents/job-detail/HeaderControls.tsx',
  // Tabs that hold a second button, which closes them.
  'components/features/agents/workspace/TerminalPane.tsx',
  'components/features/agents/workspace/WorkspaceTabBar.tsx',
  // A picture of the app, with its own styles.
  'components/features/landing/ProductWindowWorkspace.tsx',
  // The parts themselves.
  'components/ui/SectionList.tsx',
  'components/ui/SegmentedControl.tsx',
  'components/ui/TabStrip.tsx',
  'components/ui/travellingPill.tsx',
  'components/ui/useSlidingIndicator.ts',
];

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    return /\.tsx?$/.test(entry.name) && !entry.name.includes('.test.') ? [path] : [];
  });
}

describe('tabs and choices', () => {
  it('use the shared components', () => {
    const files = sources(SOURCE);
    expect(files.length).toBeGreaterThan(100);
    const found = files
      .filter((path) => BY_HAND.test(readFileSync(path, 'utf8')))
      .map((path) => relative(SOURCE, path))
      .sort();
    expect(found).toEqual(ALLOWED);
  });
});

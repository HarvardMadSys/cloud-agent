import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

import { SRC } from './colorTestSupport';

/**
 * A page's loading lines, outlines and tinted notes are drawn by `LoadingLine`, `Bone` and
 * `Callout`. Each rule reads one line of class names, which is how a copy is written.
 */

const RULES = {
  Bone: {
    copy: /^(?=.*\banimate-pulse\b)(?=.*\bbg-surface-(?:hover|muted)\b)/,
    own: [
      'components/ui/Bone.tsx',
      // Control outlines, whose padding is clear so they look smaller than they are.
      'components/features/agents/composer/taskBox.tsx',
      // Bars within a line of text.
      'components/features/agents/conversation/FooterFigures.tsx',
    ],
  },
  LoadingLine: {
    copy: /<p role="status" className="(?=[^"]*\btext-sm\b)(?=[^"]*\btext-muted\b)/,
    own: [] as string[],
  },
  Callout: {
    copy: /\bborder-(?:amber-\d+|status-warning\/\d+)(?=.*\bbg-(?:amber-\d+|status-warning\/\d+))|\bborder-l-2 border-status-/,
    own: [
      'components/ui/Callout.tsx',
      // Admin's notices of a finished action, in three tones, over the page.
      'app/(agents)/admin/AdminNoticePlace.tsx',
      // A band across the step inspector, not a box.
      'components/features/agents/trajectory/HiddenStepNotes.tsx',
      // One attached file that needs attention.
      'components/features/agents/attachments/AttachmentStrip.tsx',
    ],
  },
};

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    return entry.name.endsWith('.tsx') && !entry.name.includes('.test.') ? [path] : [];
  });
}

const files = sources(SRC).map((path) => ({
  name: relative(SRC, path),
  lines: readFileSync(path, 'utf8').split('\n'),
}));

describe('page states', () => {
  it.each(Object.entries(RULES))('%s has no copy made by hand', (_, { copy, own }) => {
    expect(files.length).toBeGreaterThan(100);
    const found = files
      .filter(({ lines }) => lines.some((line) => copy.test(line)))
      .map(({ name }) => name);
    // Each exception must still be one, so the list cannot go stale.
    expect(found.sort()).toEqual([...own].sort());
  });

  it('finds the copies there were', () => {
    expect('<div className="h-7 animate-pulse rounded-lg bg-surface-muted" />').toMatch(
      RULES.Bone.copy,
    );
    expect('<p role="status" className="text-sm text-muted">').toMatch(RULES.LoadingLine.copy);
    expect('className="border border-amber-200 bg-amber-50 px-3"').toMatch(RULES.Callout.copy);
    expect('className="mt-4 border-l-2 border-status-warning pl-4"').toMatch(RULES.Callout.copy);
  });
});

import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

import { SRC } from './colorTestSupport';

/**
 * An error a page announces is drawn by `ErrorText`, `StatusLine` or `RetryNotice`, so it has the
 * same ink and the same mark everywhere.
 */

const OPENING_TAG = /<[a-z]+\s(?:[^<>{}]|=>|\{(?:[^{}]|\{[^{}]*\})*\})*>/g;
const ERROR_INK = /(?<![\w:-])text-(?:status-error|red-\d+)(?![\w/-])/;

/** Places with a reason for a look of their own. */
const OWN_LOOK = [
  // The sign-in pages' message is a box: it stands alone on the card.
  'components/features/auth/AccountFrame.tsx',
  // `StatusLine` itself.
  'components/ui/ErrorText.tsx',
];

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    return entry.name.endsWith('.tsx') && !entry.name.includes('.test.') ? [path] : [];
  });
}

/** The alerts that set the error ink on an element of their own. */
function handMade(source: string): string[] {
  return (source.match(OPENING_TAG) ?? []).filter(
    (tag) => /role=("alert"|\{[^{}]*'alert')/.test(tag) && ERROR_INK.test(tag),
  );
}

describe('error messages', () => {
  it('are drawn by the shared components', () => {
    const files = sources(SRC);
    expect(files.length).toBeGreaterThan(100);
    const found = files
      .map((path) => ({ name: relative(SRC, path), source: readFileSync(path, 'utf8') }))
      .filter(({ name, source }) => !OWN_LOOK.includes(name) && handMade(source).length)
      .map(({ name }) => name);
    expect(found).toEqual([]);
  });

  it('finds one made by hand', () => {
    expect(handMade('<p role="alert" className="mt-2 text-sm text-status-error">')).toHaveLength(1);
    expect(
      handMade(
        '<div\n  id={`${id}-error`}\n  role="alert"\n  className="bg-red-50 text-red-700"\n>',
      ),
    ).toHaveLength(1);
    expect(
      handMade(
        "<p role={bad ? 'alert' : 'status'} className={bad ? 'text-status-error' : 'text-muted'}>",
      ),
    ).toHaveLength(1);
    expect(handMade('<ErrorText role="alert" className="text-sm">')).toEqual([]);
    expect(handMade('<p role="alert" className="text-sm text-secondary">')).toEqual([]);
  });
});

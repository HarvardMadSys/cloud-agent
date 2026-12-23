import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/** Sizes, counts and ages are each written by one function, so a value reads the same anywhere. */

const SOURCE = join(__dirname, '..');

const FORMATS = {
  /** A size scaled to a unit. A limit in the unit it is set in is no size to scale. */
  size: { pattern: /'KB', 'MB'|'KiB', 'MiB', 'GiB'|\} (?:KB|MB|KiB)`/, use: 'lib/metricFormat' },
  count: { pattern: /notation: 'compact'/, use: 'compactCount of lib/metricFormat' },
  age: { pattern: /\}\s?(?:s|m|min|h|d) ago/, use: 'ago or formatAge of admin/shared' },
} as const;

/** Files that write one themselves, and why. */
const ALLOWED: Record<keyof typeof FORMATS, Record<string, string>> = {
  size: {
    'lib/metricFormat.ts': 'the functions',
    'app/(agents)/admin/hosts/settings.ts': 'a setting, in the unit it is typed in',
  },
  count: {
    'lib/metricFormat.ts': 'the function',
    'components/features/agents/workspace/changeCount.ts': "in the reader's language",
  },
  age: {
    'app/(agents)/admin/shared.tsx': 'the functions',
    'lib/i18n/dictionaries/sidebarTime.ts': "the task list's, in the reader's language",
  },
};

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    return /\.tsx?$/.test(entry.name) && !entry.name.includes('.test.') ? [path] : [];
  });
}

describe('numbers written for a reader', () => {
  const files = sources(SOURCE).map((path) => ({
    name: relative(SOURCE, path),
    source: readFileSync(path, 'utf8'),
  }));

  it.each(Object.entries(FORMATS))('%s', (key, { pattern, use }) => {
    const allowed = ALLOWED[key as keyof typeof FORMATS];
    const written = files.filter(({ source }) => pattern.test(source)).map(({ name }) => name);
    expect(
      written.filter((name) => !(name in allowed)),
      `use ${use}`,
    ).toEqual([]);
    // An exception that is no longer one goes.
    expect(written).toEqual(expect.arrayContaining(Object.keys(allowed)));
  });

  it("keeps a list's filters in the address bar with useQueryFilters", () => {
    const writers = files
      .filter(({ name, source }) => name.includes('admin/') && source.includes('.replaceState('))
      .map(({ name }) => name);
    expect(writers).toEqual([
      // The tab that is open, not a filter.
      'app/(agents)/admin/settings/page.tsx',
      'app/(agents)/admin/useQueryFilters.ts',
    ]);
  });

  it('finds one written by hand', () => {
    expect(FORMATS.size.pattern.test("const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];")).toBe(
      true,
    );
    expect(FORMATS.size.pattern.test('return `${kilobytes} KB`;')).toBe(true);
    expect(FORMATS.age.pattern.test('return `${minutes} min ago`;')).toBe(true);
    expect(FORMATS.count.pattern.test("{ notation: 'compact' }")).toBe(true);
  });
});

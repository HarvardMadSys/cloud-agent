import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/** Sizes, counts and ages are each written by one function, so a value reads the same anywhere. */

const SOURCE = join(__dirname, '..');

const FORMATS = {
  /** A size scaled to a unit. A limit in the unit it is set in is no size to scale. */
  size: {
    pattern: /'KB', 'MB'|'KiB', 'MiB', 'GiB'|\}\s?(?:KB|MB|KiB)\b|\/\s*1024[^;\n]*\.toFixed\(/,
    use: 'lib/metricFormat',
  },
  count: { pattern: /notation: 'compact'|\}\s?[KMB]\b/, use: 'compactCount of lib/metricFormat' },
  age: {
    pattern: /\}\s?(?:s|m|min|h|d|(?:second|minute|hour|day)s?) ago/,
    use: 'ago or formatAge of admin/shared',
  },
} as const;

/** An address written by a page. Going to another page is no filter. */
const ADDRESS = /\.(?:push|replace)State\(|\brouter\.replace\(|\brouter\.push\([^)\n]*\?/;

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
    'lib/i18n/dictionaries/skillLibrary.ts': 'when a skill was added, in calendar days',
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
      .filter(({ name, source }) => name.includes('admin/') && ADDRESS.test(source))
      .map(({ name }) => name);
    expect(writers).toEqual([
      // Drops the word that opened the drawer of auto-scaling, once it is closed.
      'app/(agents)/admin/hosts/ServersFigures.tsx',
      // The old address of Servers, which only leads to the new one.
      'app/(agents)/admin/hosts/page.tsx',
      // Leaves the page of a server that is off the list.
      'app/(agents)/admin/servers/[id]/ServerPage.tsx',
      // Drops the word that opened Operations, once they are closed.
      'app/(agents)/admin/servers/page.tsx',
      // The subject that is open, not a filter.
      'app/(agents)/admin/settings/SettingsPages.tsx',
      // Takes away what a link opened, so that a reload does not open it again.
      'app/(agents)/admin/settings/servers/cloud-accounts/page.tsx',
      // The field of its form that the console's search led to from the page itself.
      'app/(agents)/admin/settings/servers/setup/page.tsx',
      'app/(agents)/admin/useQueryFilters.ts',
      // The row to return to, in the state of the entry. The address stays as it is.
      'components/features/admin/list/openedRow.ts',
    ]);
  });

  it.each<[string, RegExp, string[]]>([
    [
      'size',
      FORMATS.size.pattern,
      [
        "const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];",
        'return `${kilobytes} KB`;',
        '`${(bytes / 1024).toFixed(1)}KB of ${name}`',
        '{(bytes / 1024 ** 3).toFixed(1)}',
      ],
    ],
    [
      'count',
      FORMATS.count.pattern,
      ["{ notation: 'compact' }", '`${(count / 1000).toFixed(1)}K`', '{millions}M tokens'],
    ],
    [
      'age',
      FORMATS.age.pattern,
      ['return `${minutes} min ago`;', '`${minutes} minutes ago`', '{hours}h ago'],
    ],
    [
      'address',
      ADDRESS,
      [
        "window.history.pushState(null, '', next);",
        "window.history.replaceState(null, '', next);",
        'router.replace(next, { scroll: false });',
        'router.push(`${pathname}?${params}`);',
      ],
    ],
  ])('finds a %s written by hand', (_kind, pattern, byHand) => {
    expect(byHand.filter((line) => !pattern.test(line))).toEqual([]);
  });

  it('leaves other text alone', () => {
    expect(FORMATS.size.pattern.test('`${free} GiB available`')).toBe(false);
    expect(FORMATS.count.pattern.test('`${name}Backup`')).toBe(false);
    expect(FORMATS.age.pattern.test('`started ${elapsed} ago`')).toBe(false);
    expect(ADDRESS.test('router.push(back)')).toBe(false);
  });
});

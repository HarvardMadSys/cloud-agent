import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/** One module says how a date looks in the admin pages, so it looks the same on all of them. */

const SOURCE = join(__dirname, '..');
const DATES = 'components/features/admin/dates.ts';

/** A date taken apart or formatted, which is how one is written. */
const BY_HAND =
  /DateTimeFormat\b|\.toLocale(?:Date|Time)String\(|\.get(?:UTC)?Month\(|\.toISOString\(\)\.slice\(/;

/** Measurements keeps the seconds, by what `shared` has for it. */
const FOR_MEASUREMENTS =
  /import \{[^}]*\b(?:dateTime|timeTitle|TimeWithUtc)\b[^}]*\} from '[./]+shared'|\bform: '(?:short|time)'/;

/** Files that write one themselves, and why. */
const ALLOWED: Record<string, string> = {
  [DATES]: 'the functions',
  // What a date field of the browser holds, which the browser writes in its own form.
  'app/(agents)/admin/audit/filters.ts': 'the days of the filter',
  'app/(agents)/admin/models/connectionForm.ts': 'the days asked for',
  'app/(agents)/admin/servers/[id]/extension.ts': 'the end of a lease',
  'app/(agents)/admin/usage/present.ts': 'the days asked for',
  'app/(agents)/admin/users/announcements/message.ts': 'when a mail goes out',
  // In the name of a file.
  'app/(agents)/admin/audit/exportRows.ts': 'the export',
  'app/(agents)/admin/usage/rows.ts': 'the export',
  // Not for a reader.
  'app/(agents)/admin/overview/security.ts': 'a day in a link',
  'app/(agents)/admin/security/SignInRecords.tsx': 'the start of a day, to compare with',
  'app/(agents)/admin/usage/chartDays.ts': 'the day of the read, to compare with',
};

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    const test = /\.test\.|TestFixtures\.|TestHelpers\./.test(entry.name);
    return /\.tsx?$/.test(entry.name) && !test ? [path] : [];
  });
}

describe('dates in the admin pages', () => {
  const files = ['app/(agents)/admin', 'components/features/admin']
    .flatMap((folder) => sources(join(SOURCE, folder)))
    .map((path) => ({ name: relative(SOURCE, path), source: readFileSync(path, 'utf8') }));
  const having = (pattern: RegExp) =>
    files.filter(({ source }) => pattern.test(source)).map(({ name }) => name);

  it('are written by one module', () => {
    const written = having(BY_HAND);
    expect(
      written.filter((name) => !(name in ALLOWED)),
      `use ${DATES}`,
    ).toEqual([]);
    // An exception that is no longer one goes.
    expect(written).toEqual(expect.arrayContaining(Object.keys(ALLOWED)));
  });

  it('have seconds by default only in Measurements', () => {
    expect(
      having(FOR_MEASUREMENTS).filter((name) => !name.includes('admin/measurements/')),
      `use ${DATES} and admin/Time`,
    ).toEqual([]);
  });

  it.each<[string, RegExp, string[]]>([
    [
      'a date written by hand',
      BY_HAND,
      [
        "new Intl.DateTimeFormat('en-US', { dateStyle: 'medium' })",
        "cachedDateTimeFormat(locale, 'day', { month: 'short' })",
        "at.toLocaleDateString('en-US')",
        '`${at.getDate()} ${MONTHS[at.getMonth()]}`',
        'new Date(value).toISOString().slice(0, 10)',
      ],
    ],
    [
      'what is for Measurements',
      FOR_MEASUREMENTS,
      [
        "import { ago, dateTime } from '../shared';",
        "import {\n  number,\n  TimeWithUtc,\n} from '../../shared';",
        "dateTime(value, { form: 'short' })",
      ],
    ],
  ])('finds %s', (_kind, pattern, lines) => {
    expect(lines.filter((line) => !pattern.test(line))).toEqual([]);
  });

  it('leaves other text alone', () => {
    expect(BY_HAND.test("count.toLocaleString('en-US')")).toBe(false);
    expect(BY_HAND.test('since: new Date(now).toISOString(),')).toBe(false);
    expect(FOR_MEASUREMENTS.test("import { Time } from '../shared';")).toBe(false);
  });
});

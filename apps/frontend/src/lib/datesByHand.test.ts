import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/** One module says how a date looks in the admin pages, so it looks the same on all of them. */

const SOURCE = join(__dirname, '..');
const DATES = 'components/features/admin/dates.ts';

/** A date taken apart or formatted, which is how one is written. */
const BY_HAND = new RegExp(
  [
    /DateTimeFormat\b/,
    /\.get(?:UTC)?(?:Month|Day)\(/,
    /\.to(?:Locale)?(?:Date|Time)String\(/,
    /\.to(?:UTC|GMT)String\(/,
    // A number has it too.
    /\bDate\([^;\n]*\)\s*\.toLocaleString\(/,
    /\.toLocaleString\([^)]*\b(?:dateStyle|timeStyle|weekday|year|month|day|hour|minute|timeZone)\s*:/,
    // A part of a moment, by the names that moments have. Other text and lists are cut too.
    /(?:\.toISOString\(\)|\b(?:date|day|time|\w+(?:_(?:at|date|day|time)|At|Date|Day|Time))\b)!?\s*\??\.\s*(?:slice|substr(?:ing)?|split|replace(?:All)?)\(/,
  ]
    .map(({ source }) => source)
    .join('|'),
  'g',
);

/** Measurements keeps the seconds, by what `shared` has for it. */
const FOR_MEASUREMENTS =
  /import \{[^}]*\b(?:dateTime|timeTitle|TimeWithUtc)\b[^}]*\} from '[./]+shared'|\bform: '(?:short|time)'/;

/** How often another file writes one, and why. */
const ALLOWED: Record<string, [times: number, why: string]> = {
  // What a date field of the browser holds, which the browser writes in its own form.
  'app/(agents)/admin/audit/filters.ts': [1, 'the days of the filter'],
  'app/(agents)/admin/models/connectionForm.ts': [1, 'the days asked for'],
  'app/(agents)/admin/servers/[id]/extension.ts': [1, 'the end of a lease'],
  'app/(agents)/admin/usage/present.ts': [1, 'the days asked for'],
  'app/(agents)/admin/users/announcements/message.ts': [1, 'when a mail goes out'],
  // In the name of a file.
  'app/(agents)/admin/audit/exportRows.ts': [1, 'the export'],
  'app/(agents)/admin/usage/rows.ts': [1, 'the export'],
  // Not for a reader.
  'app/(agents)/admin/overview/security.ts': [1, 'a day in a link'],
  'app/(agents)/admin/security/SignInRecords.tsx': [1, 'the start of a day, to compare with'],
  'app/(agents)/admin/usage/chartDays.ts': [1, 'the day of the read, to compare with'],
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
  const written = (source: string) => source.match(BY_HAND) ?? [];

  it('are written by one module', () => {
    const others = files
      .filter(({ name }) => name !== DATES)
      .map(({ name, source }) => [name, written(source).length] as const)
      .filter(([, times]) => times > 0);
    const allowed = Object.entries(ALLOWED).map(([name, [times]]) => [name, times]);
    expect(
      Object.fromEntries(others),
      `use ${DATES}. A file that writes fewer than ALLOWED says has its count lowered there, or is taken out`,
    ).toEqual(Object.fromEntries(allowed));
  });

  it('have seconds by default only in Measurements', () => {
    const having = files
      .filter(({ source }) => FOR_MEASUREMENTS.test(source))
      .map(({ name }) => name);
    expect(
      having.filter((name) => !name.includes('admin/measurements/')),
      `use ${DATES} and admin/Time`,
    ).toEqual([]);
  });

  it.each([
    "new Intl.DateTimeFormat('en-US', { dateStyle: 'medium' })",
    "cachedDateTimeFormat(locale, 'day', { month: 'short' })",
    "at.toLocaleDateString('en-US')",
    "new Date(value).toLocaleString('en-US')",
    "at.toLocaleString('en-US', { dateStyle: 'medium' })",
    "at.toLocaleString(locale, {\n  day: 'numeric',\n})",
    'at.toDateString()',
    'at.toTimeString()',
    'new Date(value).toUTCString()',
    '`${at.getDate()} ${MONTHS[at.getMonth()]}`',
    'WEEKDAYS[at.getDay()]',
    'new Date(value).toISOString().slice(0, 10)',
    'at.toISOString().substring(0, 10)',
    "at.toISOString().replace('T', ' ')",
    "at.toISOString().split('T')[0]",
    'run.created_at.slice(0, 10)',
    'run.stopped_at?.slice(0, 7)',
    'expiresAt.slice(0, 10)',
    'row.day.slice(5)',
    "startTime.split('T')",
  ])('finds %s', (line) => {
    expect(written(line)).toHaveLength(1);
  });

  it.each([
    "import { ago, dateTime } from '../shared';",
    "import {\n  number,\n  TimeWithUtc,\n} from '../../shared';",
    "dateTime(value, { form: 'short' })",
  ])('finds what is for Measurements in %s', (line) => {
    expect(FOR_MEASUREMENTS.test(line)).toBe(true);
  });

  it.each([
    "count.toLocaleString('en-US')",
    "result.elapsed_ms.toLocaleString('en-US', { maximumFractionDigits: 1 })",
    'since: new Date(now).toISOString(),',
    'const short = (sha: string) => sha.slice(0, 7);',
    'names.slice(0, 10)',
    'rows.slice(0, 16)',
    "since.split(',')",
    'count.toLocaleString()',
    "update.replace('a', 'b')",
    "runtime.split('/')",
  ])('leaves %s alone', (line) => {
    expect(written(line)).toEqual([]);
  });

  it('leaves other imports from shared alone', () => {
    expect(FOR_MEASUREMENTS.test("import { Time } from '../shared';")).toBe(false);
  });
});

import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/**
 * Every table of data takes its look from `dataTable.ts`, and one that can be wider than its page
 * sits in `TableScroll`, which shows that there is more to the side.
 */

const SOURCE = join(__dirname, '../..');
const OTHER_LOOK = /<table(?![^>]*\b(?:DATA_)?TABLE\b)/;
const OWN_BOX =
  /<(?!TableScroll\b)\w+[^>]*overflow-(?:x-)?auto[^>]*>\s*<table[^>]*\b(?:DATA_)?TABLE\b/;

/** Tables that are something else. */
const OTHER_TABLES = [
  // What a change was before and after, inside a row of the log.
  'app/(agents)/admin/audit/AuditRowDetails.tsx',
  // A host's facts, each on a row of its own: `host-controls.module.css`.
  'app/(agents)/admin/hosts/page.tsx',
  // A chart: a bar for each stage, on one time line.
  'app/(agents)/admin/measurements/Timeline.tsx',
  // The small print under a turn, and in the trajectory's panel.
  'components/features/agents/conversation/TurnFooter.tsx',
  'components/features/agents/trajectory/TrajectoryTimeBreakdown.tsx',
  // What a chat or a file wrote.
  'components/features/agents/workspace/WorkspaceMarkdown.tsx',
  // A chart in words, for a screen reader.
  'components/features/settings/UsageChart.tsx',
  'components/ui/Markdown.tsx',
];

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    return /\.tsx$/.test(entry.name) && !entry.name.includes('.test.') ? [path] : [];
  });
}

const drawn = (pattern: RegExp) =>
  sources(SOURCE)
    .filter((path) => pattern.test(readFileSync(path, 'utf8')))
    .map((path) => relative(SOURCE, path))
    .sort();

describe('data tables', () => {
  it('have one look', () => {
    expect(sources(SOURCE).length).toBeGreaterThan(100);
    expect(drawn(OTHER_LOOK)).toEqual(OTHER_TABLES);
  });

  it('scroll sideways in the shared box', () => {
    expect(drawn(OWN_BOX)).toEqual([]);
  });

  it('are found when drawn by hand', () => {
    expect(OTHER_LOOK.test('<table className="w-full text-sm">')).toBe(true);
    expect(OTHER_LOOK.test('<table aria-label="Users" className={DATA_TABLE}>')).toBe(false);
    expect(
      OWN_BOX.test('<div className="mt-2 overflow-x-auto">\n<table className={DATA_TABLE}>'),
    ).toBe(true);
    expect(OWN_BOX.test('<TableScroll label="Users">\n<table className={DATA_TABLE}>')).toBe(false);
  });
});

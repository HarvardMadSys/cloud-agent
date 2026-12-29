import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import ts from 'typescript';
import { describe, expect, it } from 'vitest';

/**
 * Every table of data takes its look from `dataTable.ts`, and one that can be wider than its page
 * sits in `TableScroll`, which shows that there is more to the side.
 */

const SOURCE = join(__dirname, '../..');
/** Tables that are something else. */
const OTHER_TABLES = [
  // What a change was before and after, inside a row of the log.
  'app/(agents)/admin/audit/AuditRowDetails.tsx',
  // A chart: a bar for each stage, on one time line.
  'app/(agents)/admin/measurements/Timeline.tsx',
  // A host's facts, each on a row of its own: `host-controls.module.css`.
  'app/(agents)/admin/servers/page.tsx',
  // The small print under a turn, and in the trajectory's panel.
  'components/features/agents/measurements/ProcessObservationTable.tsx',
  'components/features/agents/measurements/ToolTimingTable.tsx',
  'components/features/agents/trajectory/SetupStepDetails.tsx',
  'components/features/agents/trajectory/TrajectoryTimeBreakdown.tsx',
  // What a chat or a file wrote.
  'components/features/agents/workspace/WorkspaceMarkdown.tsx',
  'components/features/agents/workspace/WorkspaceTable.tsx',
  // A chart in words, for a screen reader.
  'components/features/usage/UsageChart.tsx',
  'components/ui/Markdown.tsx',
];

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    return /\.tsx$/.test(entry.name) && !entry.name.includes('.test.') ? [path] : [];
  });
}

interface Table {
  shared: boolean;
  /** It sits right in an element of the page that scrolls it. */
  boxed: boolean;
}

/** The text of an element's `className`, or nothing. */
function classOf(element: ts.JsxOpeningLikeElement): string {
  for (const attribute of element.attributes.properties)
    if (ts.isJsxAttribute(attribute) && attribute.name.getText() === 'className')
      return attribute.initializer?.getText() ?? '';
  return '';
}

function tablesIn(source: string): Table[] {
  const tables: Table[] = [];
  const visit = (node: ts.Node, parent?: ts.JsxOpeningElement) => {
    const opening = ts.isJsxElement(node) ? node.openingElement : node;
    if (
      (ts.isJsxOpeningElement(opening) || ts.isJsxSelfClosingElement(opening)) &&
      opening !== parent &&
      opening.tagName.getText() === 'table'
    )
      tables.push({
        shared: /\bDATA_TABLE\b/.test(classOf(opening)),
        boxed: !!parent && /\boverflow-(?:x-)?(?:auto|scroll)\b/.test(classOf(parent)),
      });
    const within = ts.isJsxElement(node) ? node.openingElement : parent;
    ts.forEachChild(node, (child) => visit(child, within));
  };
  visit(ts.createSourceFile('page.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX));
  return tables;
}

const drawn = (wrong: (table: Table) => boolean) =>
  sources(SOURCE)
    .map((path) => [relative(SOURCE, path), readFileSync(path, 'utf8')])
    .filter(([, source]) => source.includes('<table') && tablesIn(source).some(wrong))
    .map(([path]) => path)
    .sort();

describe('data tables', () => {
  it('have one look', () => {
    expect(sources(SOURCE).length).toBeGreaterThan(100);
    expect(drawn(({ shared }) => !shared)).toEqual(OTHER_TABLES);
  });

  it('scroll sideways in the shared box', () => {
    expect(drawn(({ shared, boxed }) => shared && boxed)).toEqual([]);
  });

  it('are found when drawn by hand, and only then', () => {
    const own = { shared: false, boxed: false };
    const fine = { shared: true, boxed: false };
    expect(tablesIn('<table className="w-full text-sm"><tbody /></table>')).toEqual([own]);
    expect(tablesIn('<table />')).toEqual([own]);
    expect(tablesIn('<table onClick={() => x} className={DATA_TABLE}></table>')).toEqual([fine]);
    expect(
      tablesIn('<TableScroll label="A"><table className={DATA_TABLE} /></TableScroll>'),
    ).toEqual([fine]);
    expect(
      tablesIn(
        '<div className="mt-2 overflow-x-auto">{a > b && <table className={DATA_TABLE} />}</div>',
      ),
    ).toEqual([{ shared: true, boxed: true }]);
    expect(tablesIn('// A <table> of facts.\nconst name = "<table>";')).toEqual([]);
  });
});

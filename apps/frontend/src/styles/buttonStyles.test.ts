import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/**
 * A filled button takes its look from `ui-button-primary` or `ui-button-danger` (globals.css), so
 * every page's main action looks the same.
 */

const SOURCE = join(__dirname, '..');
const FILL =
  /(?<![\w:/-])bg-(?:crimson|gray-900|red-[56]00|accent|status-error|foreground)(?![\w/-])/;
const INK = /(?<![\w:-])text-(?:white|accent-foreground|surface)(?![\w/-])/;

/** Filled boxes that are not action buttons, by a part of their classes. */
const NOT_BUTTONS: Record<string, string[]> = {
  // Selected states: a ticked box, the shown attempt, a tool's permission.
  'components/features/agents/conversation/transcriptPresentation.tsx': [
    "'border-accent bg-accent text-accent-foreground'",
  ],
  'components/features/agents/job-detail/JobTranscript.tsx': [
    "'bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-900'",
  ],
  'components/features/agents/mcp/McpSessionPanel.tsx': [
    "'bg-gray-900 dark:bg-gray-100 font-medium text-white dark:text-gray-900'",
  ],
  // Tooltips.
  'components/features/settings/ContextActivityHeatmap.tsx': ['pointer-events-none fixed'],
  'components/ui/Tooltip.tsx': ['fixed left-0 top-0'],
};

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    return /\.tsx?$/.test(entry.name) && !entry.name.includes('.test.') ? [path] : [];
  });
}

/** The lines that set a solid fill and the light ink on it by hand. */
function handFilled(source: string, allowed: string[] = []): number[] {
  return source
    .split('\n')
    .flatMap((line, index) =>
      FILL.test(line) && INK.test(line) && !allowed.some((part) => line.includes(part))
        ? [index + 1]
        : [],
    );
}

describe('filled buttons', () => {
  it('use the shared classes', () => {
    const files = sources(SOURCE);
    expect(files.length).toBeGreaterThan(100);
    const found = files.flatMap((path) => {
      const name = relative(SOURCE, path);
      const source = readFileSync(path, 'utf8');
      return handFilled(source, NOT_BUTTONS[name]).map((line) => `${name}:${line}`);
    });
    expect(found).toEqual([]);
  });

  it('finds a fill set by hand', () => {
    expect(handFilled('"rounded-lg bg-gray-900 px-4 text-white dark:bg-gray-100"')).toEqual([1]);
    expect(handFilled('"rounded-lg bg-crimson px-3 text-white"')).toEqual([1]);
    expect(handFilled('`${BUTTON} bg-status-error text-white`')).toEqual([1]);
    expect(handFilled('"ui-button ui-button-primary px-3"')).toEqual([]);
    expect(handFilled('"bg-white px-3 text-gray-900 dark:bg-gray-900"')).toEqual([]);
  });
});

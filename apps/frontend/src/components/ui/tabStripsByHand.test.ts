import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/**
 * Tabs and choices are drawn by `TabStrip`, `SegmentedControl` and `SectionList`, and the filters
 * of a list by `FilterChip`, so they look, move and answer the keyboard alike.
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

/** Buttons of which one is pressed, and radio buttons drawn as anything else. */
const CHOICE_BY_HAND =
  /aria-pressed=\{([^}]*===|(active|selected|current|chosen|pressed)\})|role="radio"/;

const OTHER_CHOICES = [
  // Kinds of machine as cards, none of them chosen at first.
  'app/(agents)/admin/hosts/CloudLabExperimentSettings.tsx',
  // The names over the blocks of a drawing, one for each server, of which one can narrow the list.
  'app/(agents)/admin/sandboxes/SandboxMap.tsx',
  // The users or the models by size, of which one can narrow the page.
  'app/(agents)/admin/usage/Ranking.tsx',
  // Buttons that each start a review.
  // The programs a run called, of which one can narrow the list.
  'components/features/agents/context/commands/CommandExecutionsRail.tsx',
  // Requests ranked by size, any of which can be the one shown.
  'components/features/agents/context/dashboard/LargestJumps.tsx',
  // A run's executions, as many as there are, each with its status.
  'components/features/agents/job-detail/JobTranscript.tsx',
  // Servers as cards, none of them chosen at first.
  'components/features/agents/mcp/McpAddDialog.tsx',
  // The lanes of the overview, whose names press the step list's filter for them.
  'components/features/agents/trajectory/TrajectoryFilters.tsx',
  // The home page's picture of the app, with its own styles.
  'components/features/landing/ProductWindow.tsx',
  // Days of a calendar, of which one can be picked.
  'components/features/usage/ContextActivityHeatmap.tsx',
  // The filter of a list.
  'components/ui/FilterChip.tsx',
];

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    return /\.tsx?$/.test(entry.name) && !entry.name.includes('.test.') ? [path] : [];
  });
}

function filesWith(pattern: RegExp): string[] {
  const files = sources(SOURCE);
  expect(files.length).toBeGreaterThan(100);
  return files
    .filter((path) => pattern.test(readFileSync(path, 'utf8')))
    .map((path) => relative(SOURCE, path))
    .sort();
}

describe('tabs and choices', () => {
  it('use the shared components', () => {
    expect(filesWith(BY_HAND)).toEqual(ALLOWED);
  });

  it('are not buttons that mark the one chosen by hand', () => {
    expect(filesWith(CHOICE_BY_HAND)).toEqual(OTHER_CHOICES);
  });
});

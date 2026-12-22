// Calls of one tool in a row, made by one message, as one group of the step
// list. A run that adds six to-dos or reads six files is six rows that say the
// same thing, so the list folds them under one line that says how many there
// were, and opens them when asked or when one of them is reached.

import type { TodoSection } from './planSections';
import type { TrajectoryRow } from './trajectoryRows';
import type { TrajectoryStep } from './trajectorySteps';

/** The fewest calls that fold: two read as fast as the line that would hold them. */
export const CALL_GROUP_SIZE = 3;

export interface CallGroup {
  /** Stable while calls are added after it: from the key of its first call. */
  key: string;
  steps: TrajectoryStep[];
}

const GROUP = 'calls:';

/** Whether `row` goes on the group that `first` and `last` are the ends of. */
function continues(
  first: TrajectoryRow,
  last: TrajectoryRow,
  row: TrajectoryRow,
  sectionOf: ReadonlyMap<string, TodoSection>,
): boolean {
  return (
    row.step.toolName === first.step.toolName &&
    row.step.parentKey === first.step.parentKey &&
    row.step.jobId === first.step.jobId &&
    row.step.turnNo === first.step.turnNo &&
    row.tone === first.tone &&
    !row.startsTurn &&
    !row.dividerBefore &&
    sectionOf.get(row.step.key) === sectionOf.get(last.step.key)
  );
}

/** A call that can be one of a group: a tool's, with a name and the message that made it. */
function groups(row: TrajectoryRow): boolean {
  const { kind, toolName, parentKey } = row.step;
  return kind === 'tool' && Boolean(toolName) && parentKey !== undefined && !row.context;
}

/**
 * The groups among the rows on screen, and the group of each step in one.
 * Rows of different to-do sections, turns or messages never share a group.
 */
export function callGroups(
  rows: readonly TrajectoryRow[],
  sectionOf: ReadonlyMap<string, TodoSection>,
): ReadonlyMap<string, CallGroup> {
  const groupOf = new Map<string, CallGroup>();
  let run: TrajectoryRow[] = [];
  const close = () => {
    if (run.length >= CALL_GROUP_SIZE) {
      const group = { key: `${GROUP}${run[0].step.key}`, steps: run.map((row) => row.step) };
      for (const step of group.steps) groupOf.set(step.key, group);
    }
    run = [];
  };
  for (const row of rows) {
    if (
      run.length > 0 &&
      !(groups(row) && continues(run[0], run[run.length - 1], row, sectionOf))
    ) {
      close();
    }
    if (groups(row)) run.push(row);
  }
  close();
  return groupOf;
}

/** A group whose calls did not all end well starts open: a failure is not folded away. */
export function startsOpen({ steps }: CallGroup): boolean {
  return steps.some(({ status }) => status !== 'completed' && status !== 'recorded');
}

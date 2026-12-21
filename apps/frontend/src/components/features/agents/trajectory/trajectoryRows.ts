// How the trajectory list draws each step it shows: where a turn starts, and
// in a fork, which steps it inherited and where its divider goes.

import type { TodoSection } from './planSections';
import type { TrajectoryStep } from './trajectorySteps';

/** A step of the list, with what its row draws around it. */
export interface TrajectoryRow {
  step: TrajectoryStep;
  /** The first step of its turn on screen: the turn's header goes above it. */
  startsTurn: boolean;
  /** The turn's header offers Run details: not for a turn another task ran. */
  runDetails: boolean;
  /** Classes that fade a step the fork inherited or a match's context; else empty. */
  tone: string;
  /** The step matches no search or filter: it is here for the match beside it. */
  context: boolean;
  /** The fork's divider goes above this row. */
  dividerBefore: boolean;
}

/** Faded, as a step another task ran or no filter keeps, but still read in full on hover. */
const FADED_TONE = 'opacity-60 hover:opacity-100 focus-within:opacity-100';

/**
 * The rows for the steps on screen. `inherited` holds a fork's inherited
 * steps, which come first in `visible`; the divider goes above the first of
 * the fork's own steps, or after the list when none is on screen
 * (`dividerAfter`). A task that is not a fork passes none. `context` holds the
 * keys of the steps shown only for a match beside them (`withContext`).
 */
export function trajectoryRows(
  visible: readonly TrajectoryStep[],
  inherited?: readonly TrajectoryStep[],
  context?: ReadonlySet<string>,
): { rows: TrajectoryRow[]; dividerAfter: boolean } {
  const keys = new Set(inherited?.map((step) => step.key));
  let dividerPlaced = inherited === undefined;
  const rows = visible.map((step, index) => {
    const fromParent = keys.has(step.key);
    const isContext = context?.has(step.key) ?? false;
    const dividerBefore = !dividerPlaced && !fromParent;
    if (dividerBefore) dividerPlaced = true;
    return {
      step,
      startsTurn: index === 0 || dividerBefore || visible[index - 1].turnNo !== step.turnNo,
      runDetails: Boolean(step.jobId) && !fromParent,
      tone: fromParent || isContext ? FADED_TONE : '',
      context: isContext,
      dividerBefore,
    };
  });
  return { rows, dividerAfter: !dividerPlaced };
}

/** What the list draws in order: a row of its own, or a to-do's section with its rows. */
export interface ListItem {
  section: TodoSection | null;
  /** One row without a section; every row on screen of a section, folded or not. */
  rows: TrajectoryRow[];
  /** The run ends here on screen: its outcome goes below. */
  endsTurn: boolean;
}

/** The rows as the list's items: neighbours of one section together, any other row alone. */
export function listItems(
  rows: readonly TrajectoryRow[],
  sectionOf: ReadonlyMap<string, TodoSection>,
): ListItem[] {
  const items: ListItem[] = [];
  for (const [index, row] of rows.entries()) {
    const section = sectionOf.get(row.step.key) ?? null;
    const endsTurn = rows[index + 1]?.step.turnNo !== row.step.turnNo;
    const last = items.at(-1);
    if (section && last?.section === section) {
      last.rows.push(row);
      last.endsTurn = endsTurn;
    } else {
      items.push({ section, rows: [row], endsTurn });
    }
  }
  return items;
}

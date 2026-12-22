// How the trajectory list draws each step it shows: where a turn starts, and
// in a fork, which steps it inherited and where its divider goes.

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

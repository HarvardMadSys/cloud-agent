// Claude Code answers a stopped call with an error result whose text is written for the model,
// recorded as cancelled, so Chat leaves it to the Trajectory. Codex records what an interrupted
// call had put out, which is not an error.

import type { CallResult } from '../types';

export function isStopNotice(resultState: CallResult, isError: boolean | undefined): boolean {
  return resultState === 'cancelled' && isError === true;
}

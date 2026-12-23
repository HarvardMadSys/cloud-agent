// How a row's calls ended: what its mark shows, and what a stretch counts.

import type { ToolUseEvent } from '../../types';
import { subagentStatus } from '../activityOverview';
import { callFailed } from '../callOutcome';
import type { ChatRow, SubagentChatRow } from './types';

/** The call failed, or it started a background command that failed later. */
export function stepFailed(event: ToolUseEvent): boolean {
  return callFailed(event) || event.backgroundEnd === 'failed';
}

/** Calls whose own ending says more than a state read from their result. */
export function endedByItself(event: ToolUseEvent): boolean {
  return (
    event.stoppedByOwner === true ||
    event.resultState === 'skipped' ||
    event.resultState === 'unknown'
  );
}

/** The subagent's recorded state; one sent to the background records its end on its call. */
export function recordedStatus({ call: { event }, agent }: SubagentChatRow): string | undefined {
  if (endedByItself(event)) return undefined;
  return (agent && subagentStatus(agent)) ?? event.backgroundEnd;
}

/** The calls a row stands for. A subagent's row is one step, whatever its own calls came to. */
export function rowSteps(row: ChatRow): number {
  if (row.kind === 'step') return row.calls.length;
  return row.kind === 'subagent' ? 1 : 0;
}

/** How many of a row's steps failed. The row is drawn as failed when any did. */
export function failedSteps(row: ChatRow): number {
  if (row.kind === 'step') return row.calls.filter(({ event }) => stepFailed(event)).length;
  if (row.kind !== 'subagent') return 0;
  const status = recordedStatus(row);
  return callFailed(row.call.event) || status === 'failed' || status === 'errored' ? 1 : 0;
}

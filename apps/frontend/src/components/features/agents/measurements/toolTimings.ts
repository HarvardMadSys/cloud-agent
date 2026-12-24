// How long each tool call of an attempt took, as its stored records bracket it.

import { callFailed } from '../conversation/callOutcome';
import { pairedResult, pairToolCalls } from '../pairToolCalls';
import type { AgentEvent } from '../types';

export interface ToolTiming {
  tool: string;
  detail: string;
  ms: number | null;
  isError: boolean;
  /** Joins this row to the host's measurement of the same call, when there is one. */
  toolUseId: string | null;
}

type ToolUse = Extract<AgentEvent, { kind: 'tool_use' }>;
type ToolResult = Extract<AgentEvent, { kind: 'tool_result' }>;

/** The window the adapter resolved, else the time between the two records. */
function callMs(call: ToolUse, result: ToolResult | undefined): number | null {
  if (call.durationMs != null) return call.durationMs;
  const ms = Date.parse(result?.at ?? '') - Date.parse(call.at ?? '');
  return ms >= 0 ? ms : null;
}

/** A call that was stopped or cancelled did not fail, whatever its result says. */
function reportedFailure(call: ToolUse, result: ToolResult | undefined): boolean {
  if (callFailed(call)) return true;
  return result?.isError === true && !result.cancelled && call.resultState !== 'cancelled';
}

/** Keyed within their own attempt: a retried turn repeats its tool ids. */
function callKey(event: AgentEvent, id: string): string {
  return `${event.attemptNo ?? ''}:${id}`;
}

/**
 * Time each tool call in one attempt. The adapter usually resolved the window on the `tool_use`
 * row; pairing here covers rows that were never folded. Unpaired calls keep their row with a null
 * duration: a call that never returned is what a reader is looking for.
 */
export function toolTimings(events: AgentEvent[], attemptNo?: number): ToolTiming[] {
  const scoped =
    attemptNo === undefined
      ? events
      : events.filter((event) => event.attemptNo === undefined || event.attemptNo === attemptNo);
  // Chat and the Trajectory read a repeated call id the same way.
  const results = pairToolCalls(
    scoped,
    (event) => (event.kind === 'tool_use' && event.id ? callKey(event, event.id) : ''),
    (event) =>
      event.kind === 'tool_result' && event.toolUseId ? callKey(event, event.toolUseId) : '',
  );
  return scoped.flatMap((event) => {
    if (event.kind !== 'tool_use') return [];
    // The adapter's own verdict holds when the other record is not in view.
    const paired =
      event.id && event.resultState !== 'unknown'
        ? pairedResult(results, callKey(event, event.id))
        : undefined;
    const result = paired?.kind === 'tool_result' ? paired : undefined;
    return [
      {
        tool: event.tool,
        detail: event.detail,
        ms: callMs(event, result),
        toolUseId: event.id ?? null,
        isError: reportedFailure(event, result),
      },
    ];
  });
}

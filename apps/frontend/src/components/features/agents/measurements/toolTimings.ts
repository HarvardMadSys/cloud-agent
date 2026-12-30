// How long each tool call of an attempt took, as its rows say.

import { callFailed } from '../conversation/callOutcome';
import type { AgentEvent, ToolUseEvent } from '../types';

export interface ToolTiming {
  tool: string;
  detail: string;
  /** Null for a call that never returned, which is what a reader is looking for. */
  ms: number | null;
  isError: boolean;
  /** The call's span, which the host's measurement of it names too. */
  spanId?: string;
}

export function toolTimings(events: readonly AgentEvent[]): ToolTiming[] {
  return events
    .filter((event): event is ToolUseEvent => event.kind === 'tool_use')
    .map((call) => ({
      tool: call.tool,
      detail: call.detail,
      ms: call.durationMs ?? null,
      isError: callFailed(call),
      spanId: call.spanId,
    }));
}

// What a running OpenCode or Kilo command has printed. Both send the call again for each piece the
// command prints, with everything printed so far, and the host stores that line as a `raw` record.

import type { AgentJobEventApi } from '@/lib/api/agents';
import { asParsedRecord, asRecord } from './payload';

export interface BridgeToolOutput {
  callId: string;
  /** All of the output so far; undefined when the host cut the record, and with it the newest. */
  printed?: string;
}

/** The first `callID` of a cut line. Quotes in a command or its output are escaped there. */
const CALL_ID = /"callID":"([^"\\]+)"/;

/** The output a stored `raw` record reports for a call still running, or null for any other. */
export function bridgeToolOutput(event: AgentJobEventApi): BridgeToolOutput | null {
  const { protocol, text } = asRecord(event.payload);
  if (event.event_type !== 'raw' || protocol != null || typeof text !== 'string') return null;
  // Parsed only when it can match: most raw lines are pieces of an answer.
  if (!text.includes('"message.part.updated"') || !text.includes('"callID"')) return null;
  const line = asParsedRecord(text);
  if (Object.keys(line).length === 0) {
    const callId = CALL_ID.exec(text)?.[1];
    return callId ? { callId } : null;
  }
  const part = asRecord(asRecord(asRecord(line.event).properties).part);
  const state = asRecord(part.state);
  const { output } = asRecord(state.metadata);
  return typeof part.callID === 'string' && state.status === 'running' && typeof output === 'string'
    ? { callId: part.callID, printed: output }
    : null;
}

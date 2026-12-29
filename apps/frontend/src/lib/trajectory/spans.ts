// What the task page and the admin pages read from an attempt's spans, so that both read the same.

import type { Span } from '@/lib/api/agents/spans';

export function spansOfKind(spans: Span[], kind: Span['kind']): Span[] {
  return spans.filter((span) => span.kind === kind);
}

/** How long a call took to return. A background command goes on after that. */
export function callDuration(call: Span): number | null {
  return call.facts.returned_ms ?? call.duration_ms;
}

/** Whether the sandbox measured {@link callDuration}, and the host did not only read it. */
export function isMeasured(call: Span): boolean {
  const { returned_ms: returned, returned_exact: exact } = call.facts;
  return returned == null ? call.clock === 'exact' : exact === true;
}

/** Whether a process started while the call ran. It has a list of calls when there were several. */
function startedDuring(process: Span, call: Span): boolean {
  return process.parent === call.no || process.facts.calls?.includes(call.no) === true;
}

/** The places among `calls`, from 1, of those that ran as the process started. */
export function callPlaces(process: Span, calls: Span[]): number[] {
  return calls.flatMap((call, index) => (startedDuring(process, call) ? [index + 1] : []));
}

export function processCount(call: Span, processes: Span[]): number {
  return processes.filter((process) => startedDuring(process, call)).length;
}

/** `open`, `left` and `lost` say that nobody saw the process end. */
export function sawExit(process: Span): boolean {
  return !['open', 'left', 'lost'].includes(process.state);
}

/** How the attempt's processes were observed, or null if they were not. */
export function processObservation({ spans, spans_cut }: { spans: Span[]; spans_cut: boolean }) {
  const facts = spans.find(({ kind }) => kind === 'attempt')?.facts;
  if (!facts?.process_observer) return null;
  const eventsLost = facts.process_events_lost ?? 0;
  const truncated = facts.processes_truncated === true || spans_cut;
  return {
    observer: facts.process_observer,
    eventsLost,
    truncated,
    /** Whether the spans hold every process of the attempt. */
    complete: facts.process_observation_complete === true && eventsLost === 0 && !truncated,
  };
}

export type ProcessObservation = NonNullable<ReturnType<typeof processObservation>>;

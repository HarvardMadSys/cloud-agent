// What a turn's trajectory is made of, and what the task page and the admin pages read from an
// attempt's spans, so that both read the same.

import type { ApiSchemas } from '@/lib/api/generated';
import type { Sent } from '@/lib/api/sent';

type SpanView = ApiSchemas['SpanView'];
type ToldSpanView = ApiSchemas['ToldSpanView'];

/** The server leaves out a fact that is not known, so `facts` is not `Sent`. */
export type Span = Readonly<Omit<Sent<SpanView>, 'facts'> & Pick<SpanView, 'facts'>>;

/** A span with what went into it, what came out of it, and what else was said of it. */
export type ToldSpan = Span & Readonly<Required<Pick<ToldSpanView, 'input' | 'output' | 'data'>>>;

/** One line of an attempt's log. A field that says nothing is absent. */
export type TrajectoryRecord = ApiSchemas['AgentAttemptRecords']['records'][number];

/** An attempt, and its spans as its log up to `seq` adds up to them, in the order they opened. */
export type AttemptLog = Readonly<
  Omit<Sent<ApiSchemas['AgentAttemptLog']>, 'spans'> & { spans: readonly ToldSpan[] }
>;

/** When an attempt ran, how it stands, and how long its tool calls took together. */
export type AttemptHead = Omit<AttemptLog, 'job_id' | 'turn_no' | 'seq' | 'spans'>;

export function spansOfKind(spans: Span[], kind: Span['kind']): Span[] {
  return spans.filter((span) => span.kind === kind);
}

/** When a span ended, or null where that is not known. */
export function endOf({ started_at: start, duration_ms: length }: Span): string | null {
  if (start === null || length === null) return null;
  return length === 0 ? start : new Date(Date.parse(start) + length).toISOString();
}

/** How long a call took to return. A background command goes on after that. */
export function callDuration(call: Span): number | null {
  return call.facts.returned_ms ?? call.duration_ms;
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

/** Whether anybody saw the process end. One that outlived its attempt stays open. */
export function sawExit(process: Span): boolean {
  return process.state !== 'open';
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

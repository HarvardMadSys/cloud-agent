// What each record of an attempt's log does to a span. The server adds up its spans by the same
// rules (`cloud_agent_shared/trajectory/spans.py`), and `tests/fixtures/trajectory` holds both to
// them.

import type { ToldSpan, TrajectoryRecord } from '@/lib/api/agents/spans';

type Recorded<Name extends TrajectoryRecord['record']> = Extract<
  TrajectoryRecord,
  { record: Name }
>;

/**
 * `span` after `record`, or `span` itself where the record changes nothing: the first opening and
 * the first end count, and a text only grows while its span is open.
 */
export function apply(span: ToldSpan | undefined, record: TrajectoryRecord): ToldSpan | undefined {
  if (record.record === 'open') return span ?? opened(record);
  if (record.record === 'grow') return span?.state === 'open' ? grown(span, record) : span;
  const known = span ?? unopened(record.no);
  if (record.record === 'note') return noted(known, record);
  return known.state === 'open' ? ended(known, record) : known;
}

/** A span known only from later records: the attempt, or one whose opening was lost. */
function unopened(no: number): ToldSpan {
  return {
    no,
    kind: no === 0 ? 'attempt' : 'event',
    name: no === 0 ? null : 'unopened',
    parent: 0,
    agent: null,
    state: 'open',
    started_at: null,
    duration_ms: null,
    clock: 'read',
    facts: {},
    input: null,
    output: null,
    data: {},
  };
}

function opened(record: Recorded<'open'>): ToldSpan {
  return {
    no: record.no,
    kind: record.kind,
    name: record.name ?? null,
    parent: record.parent ?? 0,
    agent: record.agent ?? null,
    state: record.state ?? 'open',
    started_at: record.at ?? null,
    duration_ms: record.duration_ms ?? null,
    clock: record.clock ?? 'read',
    facts: record.facts ?? {},
    input: record.input ?? null,
    output: record.output ?? null,
    data: record.data ?? {},
  };
}

function grown(span: ToldSpan, { text, reset }: Recorded<'grow'>): ToldSpan {
  return { ...span, output: reset ? text : `${span.output ?? ''}${text}` };
}

function noted(span: ToldSpan, { window, facts, data }: Recorded<'note'>): ToldSpan {
  const learned = {
    ...span,
    facts: { ...span.facts, ...facts },
    data: { ...span.data, ...data },
  };
  if (!window || span.state === 'open') return learned;
  const { clock = 'exact', ...times } = window;
  if (span.clock === 'exact' && clock !== 'exact') return learned;
  if (span.clock !== 'exact' && clock === 'exact' && span.duration_ms !== null) {
    learned.facts.read_ms = span.duration_ms;
  }
  return { ...learned, ...times, clock };
}

function ended(span: ToldSpan, record: Recorded<'end'>): ToldSpan {
  const length = Date.parse(record.at ?? '') - Date.parse(span.started_at ?? '');
  return {
    ...span,
    state: record.state ?? 'done',
    duration_ms: length >= 0 ? length : null,
    // An exact start and an end that was only read do not make an exact length.
    clock: span.clock === 'exact' ? 'read' : span.clock,
    facts: { ...span.facts, ...record.facts },
    output: record.output ?? span.output,
    data: { ...span.data, ...record.data },
  };
}

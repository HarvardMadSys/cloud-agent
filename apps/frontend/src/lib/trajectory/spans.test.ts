import { describe, expect, it } from 'vitest';

import type { Span } from '@/lib/api/agents/spans';
import { observed, span } from '@/test/trajectories';
import {
  callClock,
  callDuration,
  callPlaces,
  isMeasured,
  processCount,
  processObservation,
  sawExit,
  spansOfKind,
} from './spans';

const CALLS = [span(3, 'tool'), span(5, 'tool'), span(8, 'tool')];

describe('the calls and processes of an attempt', () => {
  const during = span(9, 'process', { parent: 5 });
  const duringTwo = span(10, 'process', { facts: { calls: [3, 5] } });
  const duringNone = span(11, 'process');
  const processes = [during, duringTwo, duringNone];

  it('are told apart by their kind, in the order of the answer', () => {
    const spans = [observed(), ...CALLS, ...processes];
    expect(spansOfKind(spans, 'tool')).toEqual(CALLS);
    expect(spansOfKind(spans, 'process')).toEqual(processes);
  });

  it('name each other: a process by the places of the calls it started during', () => {
    expect(processes.map((process) => callPlaces(process, CALLS))).toEqual([[2], [1, 2], []]);
  });

  it('count a process for every call it started during', () => {
    expect(CALLS.map((call) => processCount(call, processes))).toEqual([1, 2, 0]);
  });
});

describe('how long a call took', () => {
  it('is up to its return when its work went on after that', () => {
    expect(callDuration(span(1, 'tool', { duration_ms: 900 }))).toBe(900);
    expect(callDuration(span(1, 'tool', { duration_ms: 900, facts: { returned_ms: 0 } }))).toBe(0);
    expect(callDuration(span(1, 'tool', { state: 'open' }))).toBeNull();
  });
});

describe('the clock of the time a call took', () => {
  it.each<[string, Partial<Span>, Span['clock']]>([
    ['its own', { clock: 'exact' }, 'exact'],
    ['its own, where the host read it', { clock: 'read' }, 'read'],
    ['the sandbox’s', { facts: { returned_ms: 9, returned_exact: true } }, 'exact'],
    ['the host’s', { clock: 'exact', facts: { returned_ms: 9 } }, 'read'],
    ['the database’s', { clock: 'stored', facts: { returned_ms: 9 } }, 'stored'],
  ])('is %s', (_, fields, clock) => {
    const call = span(1, 'tool', fields);
    expect([callClock(call), isMeasured(call)]).toEqual([clock, clock === 'exact']);
  });
});

describe('whether a process was seen to exit', () => {
  it.each<[Span['state'], boolean]>([
    ['done', true],
    ['failed', true],
    ['stopped', true],
    ['open', false],
  ])('%s: %s', (state, seen) => {
    expect(sawExit(span(1, 'process', { state }))).toBe(seen);
  });
});

describe('how the processes were observed', () => {
  const read = (facts: Span['facts'], spans_cut = false) =>
    processObservation({ spans: [observed(facts)], spans_cut });

  it('is null without an observer', () => {
    expect(processObservation({ spans: CALLS, spans_cut: false })).toBeNull();
    expect(processObservation({ spans: [span(0, 'attempt')], spans_cut: false })).toBeNull();
  });

  it('is complete only when no event was lost and no process left out', () => {
    expect(read({})).toEqual({
      observer: 'kata-guest-ebpf-v1',
      eventsLost: 0,
      truncated: false,
      complete: true,
    });
    expect(read({ process_observation_complete: undefined })?.complete).toBe(false);
    expect(read({ process_events_lost: 2 })).toMatchObject({ eventsLost: 2, complete: false });
    expect(read({ processes_truncated: true })).toMatchObject({ truncated: true, complete: false });
    expect(read({}, true)).toMatchObject({ truncated: true, complete: false });
  });
});

// @vitest-environment node
import { describe, expect, it } from 'vitest';

import type {
  MeasurementRecord,
  MeasurementSummaryGroup,
  MeasurementSummaryResponse,
} from '@/lib/api/adminMeasurements';
import { inTimeZone } from '@/test/timeZone';

import {
  ATTACHED_STAGE_NOTE,
  GAP_NAME,
  TRUNCATED_STAGE_NOTE,
  coverageLine,
  coverageScope,
  duration,
  isCompleteOutcome,
  measuredBetween,
  milliseconds,
  operationLabel,
  operationName,
  outcomeLabel,
  partialReasons,
  sampleResult,
  shareOf,
  stageName,
  timelineRows,
  timingRows,
} from './present';
import { group } from './measurementTestFixtures';
import { runLabel } from './runLabel';

// A run's label says its time in the viewer's zone; these tests view it from New York.
inTimeZone('America/New_York');

function record(overrides: Partial<MeasurementRecord> = {}): MeasurementRecord {
  return {
    coverage_scope: 'server_request',
    outcome: 'completed',
    duration_us: 2500,
    collection_complete: true,
    ...overrides,
  };
}

function startupGroup(
  dims: Record<string, string | number | null>,
  overrides: Partial<MeasurementSummaryGroup> = {},
): MeasurementSummaryGroup {
  return group({
    group: {
      operation: 'attempt.startup',
      request_kind: 'attempt.startup',
      boundary_version: 1,
      coverage_scope: 'host_startup',
      runtime_id: 'claude-code',
      runtime_version: '2.1.220',
      execution_profile: 'untrusted-kata-v1',
      startup_path: 'new_group',
      ...dims,
    },
    ...overrides,
  });
}

describe('durations', () => {
  it('reads in the unit a reader compares in and keeps the microseconds exact', () => {
    expect(duration(12_401_792)).toEqual({ display: '12.40 s', exact: '12,401,792 µs' });
    expect(duration(7_034_534).display).toBe('7.03 s');
    expect(duration(325_559).display).toBe('326 ms');
    expect(duration(42_998).display).toBe('43 ms');
    expect(duration(5_515).display).toBe('5.5 ms');
    expect(duration(95_000_000).display).toBe('1 min 35 s');
  });

  it('moves to the next unit once the rounded number reaches it', () => {
    expect(duration(999_600).display).toBe('1.00 s');
    expect(duration(59_996_000).display).toBe('1 min 0 s');
    expect(duration(119_600_000).display).toBe('2 min 0 s');
  });

  it('shows a sub-millisecond duration in microseconds rather than as 0 ms', () => {
    expect(duration(420).display).toBe('420 µs');
    expect(duration(0).display).toBe('0 µs');
  });

  it('reports an unreported duration as unknown, never as zero', () => {
    expect(duration(null)).toEqual({ display: '—', exact: null });
    expect(duration(undefined)).toEqual({ display: '—', exact: null });
    expect(duration(Number.NaN)).toEqual({ display: '—', exact: null });
  });

  it('computes a share, and refuses one whose whole is zero or unknown', () => {
    expect(shareOf(250, 1000)).toBe('25%');
    expect(shareOf(1, 3)).toBe('33.3%');
    expect(shareOf(0, 0)).toBeNull();
    expect(shareOf(10, null)).toBeNull();
    expect(shareOf(null, 10)).toBeNull();
  });
});

describe('names', () => {
  it('names an operation in an operator’s words, and an unknown one as it came', () => {
    expect(operationName('attempt.startup')).toBe('Sandbox startup');
    expect(operationName('terminal.open')).toBe('Terminal opening');
    expect(operationName('something.new')).toBe('something.new');
  });

  it('says which request and which startup path a sample is', () => {
    expect(
      operationLabel({
        operation: 'attempt.startup',
        request_kind: 'attempt.startup',
        startup_path: 'reuse_live',
        coverage_scope: 'host_startup',
      }),
    ).toBe('Sandbox startup · live sandbox reused');
    expect(
      operationLabel({
        operation: 'terminal.open',
        request_kind: 'terminal.stream_attach',
        coverage_scope: 'server_request',
      }),
    ).toBe('Terminal opening · attach stream');
    expect(operationLabel({ operation: 'attempt.startup', startup_path: 'unknown' })).toBe(
      'Sandbox startup · path unclassified',
    );
    expect(operationLabel({ operation: 'files.list', request_kind: 'files.brand_new' })).toBe(
      'File listing · files.brand_new',
    );
  });

  it('adds a coverage scope only when it is one the page does not know', () => {
    // An unknown scope may cover more than the server.
    expect(operationLabel({ operation: 'files.list', coverage_scope: 'browser_interaction' })).toBe(
      'File listing · browser_interaction (unknown scope)',
    );
    expect(operationLabel({ operation: 'files.list', coverage_scope: 'server_request' })).toBe(
      'File listing',
    );
  });

  it('turns a recorded stage name into words', () => {
    expect(stageName('supervisor_acquire')).toBe('Supervisor acquire');
    expect(stageName('sandbox_manager.fetch')).toBe('Sandbox Manager fetch');
    expect(stageName('claim')).toBe('Claim');
  });

  it('names a run by when it began producing and where', () => {
    expect(
      runLabel({ created_at: '2026-09-22T08:00:35Z', target: { host: 'rtx6000b-kata' } }),
    ).toMatch(/^22 Sep( 2026)?, 04:00 · rtx6000b-kata$/);
    expect(runLabel({ created_at: '2026-09-22T08:00:35Z', target: {} })).toMatch(
      /^22 Sep( 2026)?, 04:00 · all servers$/,
    );
  });
});

describe('outcome and completeness', () => {
  it('agrees with the server about which outcomes the percentiles include', () => {
    expect(isCompleteOutcome('completed')).toBe(true);
    expect(isCompleteOutcome('dispatched')).toBe(true);
    expect(isCompleteOutcome('failed')).toBe(false);
    expect(isCompleteOutcome('superseded')).toBe(false);
  });

  it('names a known outcome and refuses to invent one for an unknown word', () => {
    expect(outcomeLabel('lease_lost')).toBe('Lease lost');
    expect(outcomeLabel('something-new')).toBe('something-new (unrecognised outcome)');
    expect(outcomeLabel(null)).toBe('Outcome not reported');
  });

  it('says Done quietly and tells a failure from a partly measured success', () => {
    expect(sampleResult({ outcome: 'dispatched', collection_complete: true })).toMatchObject({
      label: 'Done',
      tone: 'ok',
    });
    expect(sampleResult({ outcome: 'failed', collection_complete: true })).toMatchObject({
      label: 'Failed',
      tone: 'bad',
    });
    // The operation worked, but its duration may be too short.
    const partial = sampleResult({ outcome: 'completed', collection_complete: false });
    expect(partial).toMatchObject({ label: 'Partly measured', tone: 'warn' });
    expect(partial.title).toMatch(/may be too short/);
    // A failed sample that was also partly measured is reported by its failure.
    expect(sampleResult({ outcome: 'cancelled', collection_complete: false }).label).toBe(
      'Cancelled',
    );
  });

  it('lists each reason a record is not whole, and nothing when it is', () => {
    expect(partialReasons(record())).toEqual([]);
    expect(
      partialReasons(
        record({
          collection_complete: false,
          outcome: 'failed',
          failure_stage: 'sandbox.start',
          truncated: true,
          truncated_fragments: ['sandbox_manager:call-1'],
          missing_fragments: [
            'sandbox_manager:call-2:sandbox.start',
            'sandbox_manager:call-3:read',
          ],
          missing_producers: ['sandbox_manager'],
          dropped_spans: 2,
        }),
      ),
    ).toEqual([
      'The operation did not complete: Failed at the stage “Sandbox start”.',
      'Not all of it was measured, so a time can be missing here or be too short.',
      'Sandbox Manager sent no times for Sandbox start (call-2), Read (call-3).',
      'Sandbox Manager reached its time limit in call-1: what it timed took at least as long as is shown.',
      '2 steps are missing here: a sample keeps only so many.',
    ]);
  });

  it('names whoever sent nothing, once, and a limit that nobody is named for', () => {
    expect(
      partialReasons(
        record({
          missing_fragments: ['sandbox_manager:c1:read'],
          missing_producers: ['runner', 'sandbox_manager'],
          truncated: true,
          dropped_spans: 1,
        }),
      ),
    ).toEqual([
      'Sandbox Manager sent no times for Read (c1).',
      'Runner sent no times.',
      'A time limit was reached: what was timed until then took at least as long as is shown.',
      '1 step is missing here: a sample keeps only so many.',
    ]);
    // A name in another form is said as it came.
    expect(partialReasons(record({ missing_fragments: ['whole'] }))).toEqual([
      'whole sent no times.',
    ]);
  });
});

describe('coverage', () => {
  it('states what each known scope covers and what it leaves out', () => {
    expect(coverageScope('server_request').label).toBe('Server request');
    expect(coverageScope('host_startup').basis).toMatch(/^Timed by the runner, from claiming/);
    expect(coverageLine('server_request')).toMatch(/^Server request\. /);
  });

  it('keeps an unknown or absent scope visibly unknown', () => {
    expect(coverageScope('browser_interaction').label).toBe('browser_interaction (unknown scope)');
    expect(coverageScope(null).label).toBe('Scope not reported');
  });

  it('says in words what a record was measured between', () => {
    expect(measuredBetween(record({ coverage_scope: 'host_startup' }))).toMatch(
      /runner claiming the turn to the prompt reaching the agent/,
    );
    expect(measuredBetween(record())).toMatch(/request being authorized/);
    expect(
      measuredBetween(
        record({ coverage_scope: 'new_scope', start_boundary: 'a.b', end_boundary: 'c.d' }),
      ),
    ).toBe('From a.b to c.d');
    expect(measuredBetween(record({ coverage_scope: 'new_scope' }))).toBeNull();
  });
});

describe('timeline', () => {
  // The shape staging records have: the claim is a span, and the stages start five seconds later.
  const startup = record({
    coverage_scope: 'host_startup',
    duration_us: 7_000_000,
    spans: [
      {
        span_id: 's1',
        name: 'claim',
        start_offset_us: 30,
        duration_us: 300_000,
        outcome: 'ok',
      },
    ],
    stages: [
      { stage: 'validate', start_offset_us: 5_600_000, duration_us: 400_000 },
      {
        stage: 'supervisor_acquire',
        start_offset_us: 6_000_000,
        duration_us: 1_000_000,
        children: [
          {
            stage: 'container_start',
            duration_us: 900_000,
            source: 'sandbox_manager',
            outcome: 'ok',
          },
          {
            stage: 'phase_network',
            duration_us: 80_000,
            source: 'sandbox_manager',
            outcome: 'failed',
            truncated: true,
          },
        ],
      },
    ],
  });

  it('puts spans and stages in time order, with uncovered time as its own row, and attached durations off it', () => {
    const rows = timelineRows(startup);
    expect(rows.map((row) => [row.kind, row.name])).toEqual([
      ['span', 'Claim'],
      ['gap', GAP_NAME],
      ['stage', 'Validate'],
      ['stage', 'Supervisor acquire'],
      ['attached', 'Container start'],
      ['attached', 'Phase network'],
    ]);
    const gap = rows[1];
    expect(gap.startUs).toBe(300_030);
    expect(gap.durationUs).toBe(5_299_970);
    expect(gap.share).toBe('75.7%');
    expect(rows[2].share).toBe('5.7%');

    const attached = rows.filter((row) => row.kind === 'attached');
    expect(attached.every((row) => row.startUs === null && row.share === null)).toBe(true);
    expect(attached[0]).toMatchObject({ depth: 1, source: 'sandbox_manager', problem: null });
    expect(attached[1]).toMatchObject({ problem: 'Failed', truncated: true });
    expect(ATTACHED_STAGE_NOTE).toMatch(/not added to the total/);
    expect(TRUNCATED_STAGE_NOTE).toMatch(/at least this long/);
  });

  it('adds a trailing gap, and none for boundary noise', () => {
    const rows = timelineRows(
      record({
        duration_us: 1_000_000,
        stages: [
          { stage: 'a', start_offset_us: 0, duration_us: 400_000 },
          // 2 µs between two stages is where one mark ends and the next begins.
          { stage: 'b', start_offset_us: 400_002, duration_us: 300_000 },
        ],
      }),
    );
    expect(rows.map((row) => row.kind)).toEqual(['stage', 'stage', 'gap']);
    expect(rows[2]).toMatchObject({ startUs: 700_002, durationUs: 299_998 });
  });

  it('lists a stage with no offset after the placed ones, without a position', () => {
    const rows = timelineRows(
      record({
        duration_us: 1_000,
        stages: [
          { stage: 'unplaced', duration_us: 100 },
          { stage: 'placed', start_offset_us: 0, duration_us: 1_000 },
        ],
      }),
    );
    expect(rows.map((row) => row.name)).toEqual(['Placed', 'Unplaced']);
    expect(rows[1]).toMatchObject({ startUs: null, share: null, durationUs: 100 });
  });

  it('nests a child span under its parent, and keeps an orphan as a root', () => {
    const rows = timelineRows(
      record({
        duration_us: 1_000,
        stages: [],
        spans: [
          {
            span_id: 'p',
            name: 'parent',
            start_offset_us: 0,
            duration_us: 1_000,
            outcome: 'ok',
          },
          {
            span_id: 'c',
            name: 'child',
            start_offset_us: 100,
            duration_us: 200,
            outcome: 'error',
            parent_span_id: 'p',
          },
          {
            span_id: 'o',
            name: 'orphan',
            start_offset_us: 500,
            duration_us: 100,
            outcome: 'ok',
            parent_span_id: 'gone',
          },
        ],
      }),
    );
    expect(rows.map((row) => [row.depth, row.name])).toEqual([
      [0, 'Parent'],
      [1, 'Child'],
      [0, 'Orphan'],
    ]);
    expect(rows[1].problem).toBe('Error');
  });

  it('shows a step recorded as both a stage and a span once', () => {
    // The runner records preflight both ways, over the same interval.
    const rows = timelineRows(
      record({
        duration_us: 2_000_000,
        spans: [
          {
            span_id: 's1',
            name: 'claim',
            start_offset_us: 0,
            duration_us: 100_000,
            outcome: 'ok',
          },
          {
            span_id: 's2',
            name: 'preflight',
            start_offset_us: 200_010,
            duration_us: 799_980,
            outcome: 'failed',
          },
        ],
        stages: [
          { stage: 'preflight', start_offset_us: 200_000, duration_us: 800_000 },
          { stage: 'validate', start_offset_us: 1_000_000, duration_us: 1_000_000 },
        ],
      }),
    );
    expect(rows.map((row) => [row.kind, row.rawName])).toEqual([
      ['span', 'claim'],
      ['gap', null],
      ['stage', 'preflight'],
      ['stage', 'validate'],
    ]);
    expect(rows[2].problem).not.toBeNull();
  });

  it('has no rows for a record with nothing on its timeline', () => {
    expect(timelineRows(record({ stages: undefined, spans: undefined }))).toEqual([]);
  });
});

describe('timings', () => {
  function response(groups: MeasurementSummaryGroup[]): MeasurementSummaryResponse {
    return { run_id: 'run-1', groups };
  }

  it('names the one reason a sample was left out', () => {
    const [failed] = timingRows(
      response([
        group({ sample_count: 1, eligible_count: 0, failed_count: 1, incomplete_count: 0 }),
      ]),
    );
    expect(failed.excluded).toMatchObject({ label: '1 failed', failed: true });
    const [incomplete] = timingRows(
      response([
        group({ sample_count: 4, eligible_count: 3, failed_count: 0, incomplete_count: 1 }),
      ]),
    );
    expect(incomplete.excluded?.label).toBe('1 incomplete');
  });

  it('counts what was kept out of the percentiles instead of hiding it', () => {
    const [row] = timingRows(response([group()]));
    expect(row).toMatchObject({ label: 'File listing', detail: null, samples: 30 });
    expect(row.excluded).toMatchObject({ label: '5 not counted', failed: false });
    expect(row.excluded?.title).toMatch(/3 partly measured, 2 not successful/);
    expect(row.excluded?.title).toMatch(/one sample can be both/);
    expect([row.min.display, row.p50.display, row.p95.display, row.max.display]).toEqual([
      '500 µs',
      '2.5 ms',
      '9 ms',
      '20 ms',
    ]);
  });

  it('renders a percentile with no eligible sample as unknown, never zero', () => {
    const [row] = timingRows(
      response([
        group({
          eligible_count: 0,
          p50_us: null,
          p95_us: null,
          min_us: null,
          max_us: null,
        }),
      ]),
    );
    expect(row.p50).toEqual({ display: '—', exact: null });
    expect(row.max.display).toBe('—');
  });

  it('orders rows the way things happen rather than alphabetically', () => {
    const rows = timingRows(
      response([
        group({ group: { ...group().group, operation: 'files.list' } }),
        group({
          group: { ...group().group, operation: 'terminal.open', request_kind: 'terminal.create' },
        }),
        group({
          group: { ...group().group, operation: 'terminal.open', request_kind: 'terminal.list' },
        }),
        startupGroup({ startup_path: 'reuse_live' }),
        startupGroup({ startup_path: 'new_group' }),
      ]),
    );
    expect(rows.map((row) => row.label)).toEqual([
      'Sandbox startup · new sandbox',
      'Sandbox startup · live sandbox reused',
      'Terminal opening · list terminals',
      'Terminal opening · create terminal',
      'File listing',
    ]);
  });

  it('says which samples a row is of, as far as they can be asked for', () => {
    const narrows = (dims: Record<string, string | null>) =>
      timingRows({
        run_id: 'run-1',
        groups: [group({ ...dims, group: { ...group().group, ...dims } })],
      })[0].narrows;
    expect(
      narrows({ operation: 'files.list', request_kind: 'files.list', coverage_scope: null }),
    ).toEqual({ operation: ['files.list'], request_kind: [], coverage_scope: [] });
    expect(
      narrows({
        operation: 'terminal.open',
        request_kind: 'terminal.create',
        coverage_scope: 'browser_wait',
      }),
    ).toEqual({
      operation: ['terminal.open'],
      request_kind: ['terminal.create'],
      coverage_scope: ['browser_wait'],
    });
    expect(narrows({ operation: null })).toBeNull();
  });

  it('adds only the dimensions that actually tell an operation’s rows apart', () => {
    const rows = timingRows(
      response([
        startupGroup({ runtime_version: '2.1.220' }),
        startupGroup({ runtime_version: '2.1.221' }),
        group(),
      ]),
    );
    expect(rows.map((row) => row.detail)).toEqual([
      'claude-code 2.1.220',
      'claude-code 2.1.221',
      null,
    ]);
    expect(rows[0].title).toMatch(/execution_profile=untrusted-kata-v1/);
    expect(rows[2].title).toMatch(/startup_path=not reported/);
  });

  it('shows a dimension this page has never heard of rather than dropping it', () => {
    const rows = timingRows(
      response([
        group({ group: { ...group().group, region: 'eu' } }),
        group({ group: { ...group().group, region: 'us' } }),
      ]),
    );
    expect(rows.map((row) => row.detail)).toEqual(['region eu', 'region us']);
  });
});

describe('milliseconds', () => {
  it.each([
    [0, '0 ms', '0 ms'],
    [0.4, '0.4 ms', '0.4 ms'],
    [31, '31 ms', '31 ms'],
    [438.5, '439 ms', '438.5 ms'],
    [6_930, '6.93 s', '6,930 ms'],
    [125_000, '2 min 5 s', '125,000 ms'],
  ])('writes %s as %s, with its exact length', (ms, display, exact) => {
    expect(milliseconds(ms)).toEqual({ display, exact });
  });

  it('shows a length that is not known as missing, never as 0', () => {
    for (const none of [null, undefined, Number.NaN])
      expect(milliseconds(none)).toEqual({ display: '—', exact: null });
  });
});

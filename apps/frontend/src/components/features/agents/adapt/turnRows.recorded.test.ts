// The turns that the server's reader is held to, read as Chat reads them.

import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import type { AttemptLog, ToldSpan, TrajectoryRecord } from '@/lib/trajectory/spans';
import {
  attemptsOf,
  NO_TRAJECTORY,
  withHead,
  withRecords,
  type Trajectory,
} from '@/lib/trajectory/trajectory';
import { RUNNING_JOB } from '@/test/agentJobs';
import { attemptLog } from '@/test/trajectories';
import { liveStatusOf } from '../trajectory/liveStatus';
import { spanIdOf, subagentRows, turnRows, type TurnState } from './turnRows';

const FIXTURES = resolve(__dirname, '../../../../../../../tests/fixtures');

interface Recorded {
  why: string;
  runtime?: string;
  records?: Omit<TrajectoryRecord, 'attempt_id' | 'seq'>[];
  spans: (Partial<ToldSpan> & Pick<ToldSpan, 'no' | 'kind'>)[];
}

const recorded = (folder: string) =>
  readdirSync(resolve(FIXTURES, folder)).map((name) => ({
    name,
    ...(JSON.parse(readFileSync(resolve(FIXTURES, folder, name), 'utf8')) as Recorded),
  }));

const turns = recorded('trajectory_events');
const logs = recorded('trajectory');

const STATES: [string, TurnState][] = [
  ['running', RUNNING_JOB],
  ['finished', { ...RUNNING_JOB, state: 'succeeded' }],
  ['finished', { ...RUNNING_JOB, state: 'cancelled', cancel_requested: true }],
];

/** What holds of the rows of any turn. */
function expectSoundRows(attempt: AttemptLog, turn: TurnState) {
  const rows = turnRows([attempt], turn);
  const ids = rows.map(({ spanId }) => spanId);
  const spans = new Map(attempt.spans.map((span) => [spanIdOf(attempt, span.no), span]));
  expect(new Set(ids).size).toBe(ids.length);
  // The rows come in the order of their spans.
  expect(ids).toEqual([...spans.keys()].filter((id) => ids.includes(id)));
  for (const row of rows) {
    expect(row.attemptNo).toBe(1);
    if (row.kind === 'tool_use') {
      expect(row.tool).not.toBe('');
      expect(row.detail).not.toBe('');
      expect(row.output?.join('')).not.toBe('');
      expect(row.resultState).toBeDefined();
      // Only a thread that no call is known of was started by something without a row.
      if (row.starter && !ids.includes(row.starter)) {
        expect(spans.get(row.starter)).toMatchObject({ kind: 'event', name: 'agent' });
      }
    } else if (row.kind === 'message' || row.kind === 'thinking' || row.kind === 'lifecycle') {
      expect(row.text.trim()).not.toBe('');
    }
  }
  // Everything the model wrote is in the turn or in one of its subagents.
  const starters = new Set(attempt.spans.flatMap(({ agent }) => agent ?? []));
  const within = [...starters].flatMap((call) =>
    subagentRows(attempt, { call, threads: [] }, turn),
  );
  const shown = new Set([...rows, ...within].map(({ spanId }) => spanId));
  for (const span of attempt.spans) {
    if (span.kind !== 'text' || !String(span.output ?? '').trim()) continue;
    expect(shown).toContain(spanIdOf(attempt, span.no));
  }
}

describe('the rows of the recorded turns', () => {
  it('finds them', () => {
    expect(turns.length).toBeGreaterThan(20);
    expect(logs.length).toBeGreaterThan(5);
  });

  it.each([...turns, ...logs])('are sound: $name', ({ spans }) => {
    for (const [status, turn] of STATES) {
      expectSoundRows(attemptLog(spans, { status }), turn);
    }
  });
});

describe('a log that is read as it grows', () => {
  const head = attemptLog([], { status: 'running' });

  it.each(logs)('reads at each record as it reads whole: $name', ({ records = [] }) => {
    let held: Trajectory = withHead(NO_TRAJECTORY, { job_id: 'ajob_1', turn_no: 1 }, head);
    records.forEach((record, at) => {
      const place = { attempt_id: 1, seq: at + 1 };
      held = withRecords(held, 'ajob_1', [{ ...record, ...place } as TrajectoryRecord]);
      const attempts = attemptsOf(held, 'ajob_1');
      const rows = turnRows(attempts, RUNNING_JOB);
      const status = liveStatusOf(attempts[0], RUNNING_JOB, rows);

      const afresh = structuredClone(attempts) as AttemptLog[];
      const rowsAfresh = turnRows(afresh, RUNNING_JOB);
      expect(rows).toEqual(rowsAfresh);
      expect(status).toEqual(liveStatusOf(afresh[0], RUNNING_JOB, rowsAfresh));
    });
  });
});

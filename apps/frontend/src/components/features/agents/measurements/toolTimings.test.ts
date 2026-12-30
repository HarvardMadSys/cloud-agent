import { describe, expect, it } from 'vitest';

import { attemptLog, call, text } from '@/test/trajectories';
import { turnRows } from '../adapt/turnRows';
import { toolTimings } from './toolTimings';

describe('toolTimings', () => {
  it('has each call with its time and its span, and one that never returned', () => {
    const spans = [
      call('Bash', { command: 'cargo build' }, 'ok', { duration_ms: 15_000 }),
      text('It builds.'),
      call('Bash', { command: 'cargo build' }, null, { state: 'open' }),
    ];
    expect(toolTimings(turnRows([attemptLog(spans, { attempt_id: 7 })]))).toEqual([
      { tool: 'Bash', detail: 'cargo build', ms: 15_000, isError: false, spanId: '7:1' },
      { tool: 'Bash', detail: 'cargo build', ms: null, isError: false, spanId: '7:3' },
    ]);
  });

  it('marks a failed call, and none that was stopped', () => {
    const spans = [
      call('Bash', { command: 'exit 1' }, 'boom', { state: 'failed' }),
      call('Bash', { command: 'sleep 600' }, '[Request interrupted by user for tool use]', {
        state: 'stopped',
        facts: { status: 'cancelled' },
        data: { is_error: true },
      }),
    ];
    const rows = turnRows([attemptLog(spans)]);
    expect(toolTimings(rows).map(({ isError }) => isError)).toEqual([true, false]);
  });
});

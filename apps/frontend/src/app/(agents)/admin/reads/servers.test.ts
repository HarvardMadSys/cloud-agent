// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentRunnerHostCapacityHistory,
  type AgentHostCapacityHistory,
  type AgentHostCapacityPoint,
} from '@/lib/api/admin';

import { highestObserved, capacitySeries } from '../hosts/chartGeometry';
import { capacityHistory } from './servers';

vi.mock('@/lib/api/admin', { spy: true });

const ask = vi.mocked(getAgentRunnerHostCapacityHistory);
const DAY = 1_440;
const START = Date.UTC(2026, 8, 11);
const at = (minute: number) => new Date(START + minute * 60_000).toISOString();

/** The minute it is on the server, its enrollment, and the CPU of a minute where it is not 10. */
let now: number;
let epoch: string;
let cpu: Map<number, number | null>;

const pointOf = (minute: number): AgentHostCapacityPoint => {
  const value = cpu.has(minute) ? cpu.get(minute)! : 10;
  return {
    bucket_at: at(minute),
    sampled_at: value === null ? null : at(minute),
    linux_boot_id: '00000000-0000-4000-8000-000000000002',
    cpu_percent: value,
    cpu_logical_count: 32,
    cpu_window_seconds: 30,
    cpu_missing_reason: null,
    memory_total_bytes: 137_438_953_472,
    memory_available_bytes: 92_341_796_864,
    memory_used_bytes: 45_097_156_608,
    memory_used_percent: 32.8125,
    memory_missing_reason: null,
  };
};

/** Every minute of the day up to now, as the server answers from `pointsSince` on. */
function answer(pointsSince?: string): AgentHostCapacityHistory {
  const since = now - DAY;
  const first = pointsSince ? Math.max(since, (Date.parse(pointsSince) - START) / 60_000) : since;
  return {
    host: 'runner-a',
    capacity_epoch: epoch,
    since: at(since),
    until: at(now),
    observed_at: at(now),
    resolution_seconds: 60,
    semantics: 'sampled_observation',
    points: Array.from({ length: now - first + 1 }, (_, index) => pointOf(first + index)),
  };
}

const read = () => capacityHistory.reread('admin', 'runner-a', '24h', 'epoch-1');
const answered = async (call: number) =>
  (await ask.mock.results[call]!.value) as AgentHostCapacityHistory;

describe('the curves of a server', () => {
  beforeEach(() => {
    capacityHistory.empty();
    now = 2_000;
    epoch = 'epoch-1';
    cpu = new Map();
    ask.mockReset();
    ask.mockImplementation(async (_host, _range, _signal, pointsSince) => answer(pointsSince));
  });

  it('reads a day once, then only its last minutes, and shows every point of it', async () => {
    cpu.set(1_000, 97);
    expect(await read()).toEqual(answer());
    now += 1;
    expect(await read()).toEqual(answer());

    expect(ask.mock.calls.map(([, , , pointsSince]) => pointsSince)).toEqual([
      undefined,
      at(1_995),
    ]);
    const [whole, later] = [await answered(0), await answered(1)];
    expect([whole.points.length, later.points.length]).toEqual([1_441, 7]);
    // A peak of one minute, hours ago, is still in the curve.
    const shown = capacityHistory.last('admin', 'runner-a', '24h', 'epoch-1')!;
    expect(highestObserved(capacitySeries(shown.points, 'cpu'))).toBe(97);
    expect(JSON.stringify(later).length).toBeLessThan(JSON.stringify(whole).length / 100);
  });

  it('takes a reading that reached the server late', async () => {
    cpu.set(now, null);
    await read();
    cpu.set(now, 60);
    now += 1;
    expect(await read()).toEqual(answer());
  });

  it('draws a pause of a day or more from the new window alone', async () => {
    await read();
    now += DAY + 30;
    expect(await read()).toEqual(answer());
  });

  it('takes every point from a server that does not leave any out', async () => {
    ask.mockImplementation(async () => answer());
    await read();
    now += 3;
    expect(await read()).toEqual(answer());
  });

  it('reads the whole curve of a host that enrolled again', async () => {
    await read();
    epoch = 'epoch-2';
    cpu.set(1_000, null);
    expect(await read()).toEqual(answer());
  });

  it('reads it whole after a change, whatever the change was', async () => {
    await read();
    capacityHistory.forgetAll();
    await read();
    expect(ask.mock.calls.map(([, , , pointsSince]) => pointsSince)).toEqual([
      undefined,
      undefined,
    ]);
  });
});

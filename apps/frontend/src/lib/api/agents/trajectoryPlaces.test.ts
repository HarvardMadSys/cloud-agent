import { describe, expect, it } from 'vitest';

import { attemptLog } from '@/test/trajectories';
import { readThrough, streamPlace } from './trajectoryPlaces';

describe('where the next read begins', () => {
  const attempts = (...told: [status: string, seq?: number][]) =>
    new Map(
      told.map(([status, seq = 1], index) => {
        const placed = { attempt_id: index + 1, job_id: `ajob_${index + 1}`, status };
        return [placed.job_id, [{ ...attemptLog([], placed), seq }]];
      }),
    );

  it('reads the newest attempt again, which can be measured after its end', () => {
    expect(readThrough(attempts(['finished'], ['finished'], ['finished']))).toBe(2);
  });

  it('reads again from the first attempt that was running', () => {
    expect(readThrough(attempts(['finished'], ['running'], ['finished']))).toBe(1);
  });

  it('reads an attempt whose records have not come, though it is told to be over', () => {
    expect(
      readThrough(attempts(['finished'], ['finished'], ['superseded', 0], ['running', 0])),
    ).toBe(1);
  });

  it('does not wait for the records of an attempt that has none', () => {
    expect(readThrough(attempts(['finished', 0], ['finished'], ['finished']))).toBe(2);
  });

  it('reads again from the first attempt whose log is not whole', () => {
    const all = attempts(['finished'], ['finished'], ['finished'], ['finished']);
    const lost = attemptLog([], { attempt_id: 3, whole: false });
    expect(readThrough(new Map(all).set('ajob_3', [lost]))).toBe(1);
  });

  it('reads everything where nothing before is over', () => {
    expect(readThrough(attempts())).toBe(0);
    expect(readThrough(attempts(['finished']))).toBe(0);
  });
});

it('goes on with a stream after the newest record, whatever attempts have none yet', () => {
  const first = { ...attemptLog(), seq: 7 };
  const begun = { ...first, attempt_id: 2, seq: 0 };
  expect(streamPlace([first])).toBe('1.7');
  expect(streamPlace([first, begun])).toBe('1.7');
  expect(streamPlace([first, { ...begun, seq: 3 }])).toBe('2.3');
  expect(streamPlace([begun])).toBe('0.0');
  expect(streamPlace([])).toBe('0.0');
});

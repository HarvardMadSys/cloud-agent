import { describe, expect, it } from 'vitest';

import { capacity, host } from './capacityTestFixtures';
import { serverLoad } from './serverLoad';

describe("a server's load in the inventory", () => {
  it('reads turns against the limit, and CPU and memory as shares', () => {
    const load = serverLoad([[host({ slots_used: 2, slots_total: 8 })]]);
    expect(load?.slots.text).toBe('2 / 8');
    expect(load?.cpu.text).toBe('37%');
    expect(load?.cpu.share).toBeCloseTo(0.3724);
    expect(load?.memory.text).toBe('33%');
    expect(load?.memory.share).toBeCloseTo(0.328);
    // The full reading stays one hover away.
    expect(load?.memory.title).toContain('42 / 128 GiB');
    expect(load?.stale).toBe(false);
  });

  it('never shows a share nobody measured', () => {
    const load = serverLoad([[host({ capacity: null, slots_total: null, slots_desired: null })]]);
    expect(load?.cpu).toMatchObject({ text: 'Not measured', share: null });
    expect(load?.memory).toMatchObject({ text: 'Not measured', share: null });
    // No limit reported and none saved: the running count alone.
    expect(load?.slots.text).toBe('2 in use');
  });

  it('adds up the turns of several machines and shows the busiest one', () => {
    const load = serverLoad([
      [host({ host: 'a', slots_used: 1, slots_total: 4 })],
      [
        host({
          host: 'b',
          slots_used: 3,
          slots_total: 4,
          capacity: capacity({ cpu_percent: 80, memory_used_percent: 10 }),
        }),
      ],
    ]);
    expect(load?.slots.text).toBe('4 / 8');
    expect(load?.cpu.text).toBe('80%');
    expect(load?.memory.text).toBe('33%');
    expect(load?.cpu.title).toContain('busiest of 2 machines');
  });

  it('has nothing to say for a server none of whose hosts report', () => {
    expect(serverLoad([])).toBeNull();
    expect(serverLoad([[host({ status: 'disabled' })]])).toBeNull();
  });

  it('marks a reading that has expired', () => {
    const old = capacity({ freshness: 'stale', sample_age_seconds: 600 });
    expect(serverLoad([[host({ capacity: old })]])?.stale).toBe(true);
  });
});

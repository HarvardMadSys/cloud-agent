// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  createReadsPace,
  LIMITED_FOR_MS,
  LIMITED_REQUESTS,
  PACE_REQUESTS,
  PACE_SPAN_MS,
  READS_PER_TASK,
  REFUSED_REST_MS,
  type ReadsPace,
} from './readsPace';

/** The browser's record of requests, which jsdom does not keep. */
class Observer {
  static open: Observer[] = [];
  constructor(private readonly heard: (list: { getEntries: () => object[] }) => void) {}
  observe() {
    Observer.open.push(this);
  }
  disconnect() {
    Observer.open = Observer.open.filter((one) => one !== this);
  }
  static hear(entries: object[]) {
    for (const one of Observer.open) one.heard({ getEntries: () => entries });
  }
}

/** `count` requests that the page sent and has the answers to. */
function answered(count: number, fields: object = {}) {
  const startTime = Date.now() - performance.timeOrigin;
  Observer.hear(
    Array.from({ length: count }, () => ({
      initiatorType: 'fetch',
      name: `${location.origin}/v1/agent/jobs`,
      responseEnd: startTime,
      responseStatus: 200,
      startTime,
      ...fields,
    })),
  );
}

let pace: ReadsPace;
beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal('PerformanceObserver', Observer);
  localStorage.clear();
  pace = createReadsPace();
});
afterEach(() => {
  pace.stop();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it('leaves room for what the page asks for, and goes on once that is past', () => {
  expect(pace.rest()).toBe(0);
  answered(PACE_REQUESTS - READS_PER_TASK);
  expect(pace.rest()).toBe(0);
  vi.advanceTimersByTime(1_000);
  answered(1);
  expect(pace.rest()).toBe(PACE_SPAN_MS - 1_000);
  vi.advanceTimersByTime(PACE_SPAN_MS - 1_000);
  expect(pace.rest()).toBe(0);
});

it('counts the reads under way, whose answers are not on record yet', () => {
  answered(PACE_REQUESTS - READS_PER_TASK);
  const done = pace.begin();
  expect(pace.rest()).toBeGreaterThan(0);
  done();
  expect(pace.rest()).toBe(0);
});

it('counts no pictures, scripts or other sites', () => {
  answered(PACE_REQUESTS, { initiatorType: 'script' });
  answered(PACE_REQUESTS, { name: 'https://elsewhere.example/v1' });
  expect(pace.rest()).toBe(0);
});

it('stops after a refusal and then asks for less, after a reload and in other tabs too', () => {
  answered(1, { responseStatus: 429 });
  pace.stop();
  pace = createReadsPace();
  expect(pace.rest()).toBe(REFUSED_REST_MS);
  vi.advanceTimersByTime(REFUSED_REST_MS);
  expect(pace.rest()).toBe(0);
  answered(LIMITED_REQUESTS);
  expect(pace.rest()).toBe(PACE_SPAN_MS);
  vi.advanceTimersByTime(LIMITED_FOR_MS);
  answered(LIMITED_REQUESTS);
  expect(pace.rest()).toBe(0);
});

it('counts for the page alone in a browser that keeps nothing', () => {
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('full');
  });
  answered(PACE_REQUESTS);
  expect(pace.rest()).toBeGreaterThan(0);
  answered(1, { responseStatus: 429 });
  expect(pace.rest()).toBe(REFUSED_REST_MS);
  vi.restoreAllMocks();
});

// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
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

let sentSoFar = 0;
/** `count` requests that the page sent and has the answers to. */
function answered(count: number, fields: object = {}) {
  const startTime = Date.now() - performance.timeOrigin;
  Observer.hear(
    Array.from({ length: count }, () => ({
      initiatorType: 'fetch',
      name: `${location.origin}/v1/agent/jobs/${(sentSoFar += 1)}`,
      responseEnd: startTime,
      responseStatus: 200,
      startTime,
      ...fields,
    })),
  );
}

let pace: ReadsPace;
let createReadsPace: () => ReadsPace;
beforeEach(async () => {
  // What a page has counted outlives its paces, so each test is a page of its own.
  vi.resetModules();
  ({ createReadsPace } = await import('./readsPace'));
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
  expect(pace.rest(READS_PER_TASK)).toBe(0);
  answered(PACE_REQUESTS - READS_PER_TASK);
  expect(pace.rest(READS_PER_TASK)).toBe(0);
  vi.advanceTimersByTime(1_000);
  answered(1);
  expect(pace.rest(READS_PER_TASK)).toBe(PACE_SPAN_MS - 1_000);
  vi.advanceTimersByTime(PACE_SPAN_MS - 1_000);
  expect(pace.rest(READS_PER_TASK)).toBe(0);
});

it('counts the reads under way, whose answers are not on record yet', () => {
  answered(PACE_REQUESTS - READS_PER_TASK);
  const done = pace.begin();
  expect(pace.rest(READS_PER_TASK)).toBeGreaterThan(0);
  done();
  expect(pace.rest(READS_PER_TASK)).toBe(0);
});

it('counts no pictures, scripts or other sites', () => {
  answered(PACE_REQUESTS, { initiatorType: 'script' });
  answered(PACE_REQUESTS, { name: 'https://elsewhere.example/v1' });
  expect(pace.rest(READS_PER_TASK)).toBe(0);
});

it('stops after a refusal and then asks for less, after a reload and in other tabs too', () => {
  answered(1, { responseStatus: 429 });
  pace.stop();
  pace = createReadsPace();
  expect(pace.rest(READS_PER_TASK)).toBe(REFUSED_REST_MS);
  vi.advanceTimersByTime(REFUSED_REST_MS);
  expect(pace.rest(READS_PER_TASK)).toBe(0);
  answered(LIMITED_REQUESTS);
  expect(pace.rest(READS_PER_TASK)).toBe(PACE_SPAN_MS);
  vi.advanceTimersByTime(LIMITED_FOR_MS);
  answered(LIMITED_REQUESTS);
  expect(pace.rest(READS_PER_TASK)).toBe(0);
});

it('counts a request once, also for a pace that hears of it again', () => {
  const startTime = Date.now() - performance.timeOrigin;
  const sent = Array.from({ length: PACE_REQUESTS / 2 }, (_, at) => ({
    initiatorType: 'fetch',
    name: `${location.origin}/v1/agent/jobs/${at}`,
    responseEnd: startTime,
    responseStatus: 200,
    startTime,
  }));
  Observer.hear(sent);
  pace.stop();
  pace = createReadsPace();
  Observer.hear(sent);
  expect(pace.rest(READS_PER_TASK)).toBe(0);
});

it('takes a refusal from the read itself, where the browser has none on record', () => {
  pace.refused();
  expect(pace.rest(1)).toBe(REFUSED_REST_MS);
});

it('counts for the page alone in a browser that keeps nothing', () => {
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('full');
  });
  answered(PACE_REQUESTS);
  expect(pace.rest(READS_PER_TASK)).toBeGreaterThan(0);
  answered(1, { responseStatus: 429 });
  expect(pace.rest(READS_PER_TASK)).toBe(REFUSED_REST_MS);
  vi.restoreAllMocks();
});

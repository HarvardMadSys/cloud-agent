// A finished task loaded by its address: its steps, texts and reply are drawn together, and the
// read that confirms them moves nothing.
import { type Page } from '@playwright/test';
import { ago, box, configure, event, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

const PLAN = 'I will look at how the settings page is built first.';
const FOUND = 'The page has no switch yet. I will add one and keep the choice in the browser.';
const REPLY = 'The settings page has a switch for the theme now, and the browser keeps the choice.';

/** The run's figures: a turn without any gives the room kept for them back. */
const MEASURED = {
  attempt_id: 1,
  attempt_no: 1,
  continuity_mode: 'hot',
  context_status: 'live',
  duration_ms: 60_000,
  resources: {
    cpu_usec: 18_200_000,
    mem_peak_bytes: 1_288_490_188,
    net_rx_bytes: 35_651_584,
    net_tx_bytes: 2_097_152,
    coverage: 1,
    tool_time_ms: 4000,
    tool_calls: [],
    processes: [],
  },
};

const ran = (id: number, secondsAgo: number) => [
  event(id, 'tool_use', { id: `t${id}`, name: 'commandExecution', input: 'ls' }, secondsAgo),
  event(id + 1, 'tool_result', { tool_use_id: `t${id}`, content: 'done' }, secondsAgo - 1),
];

test.afterEach(noUnknownCalls);

/** The sum of the page's layout shifts so far. */
async function watchShifts(page: Page) {
  await page.addInitScript(() => {
    const store = window as unknown as { shifted: number };
    store.shifted = 0;
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        store.shifted += (entry as unknown as { value: number }).value;
      }
    }).observe({ type: 'layout-shift', buffered: true });
  });
  return () => page.evaluate(() => (window as unknown as { shifted: number }).shifted);
}

for (const size of [
  { width: 400, height: 800 },
  { width: 1084, height: 685 },
]) {
  test.describe(`${size.width}px`, () => {
    test.use({ viewport: size });

    test('a finished task is drawn whole, and stays put when its events are read again', async ({
      page,
      request,
    }) => {
      await configure(request, {
        jobs: { source: { current_attempt_id: 1, started_at: ago(120), finished_at: ago(19) } },
        threadEvents: {
          source: [
            event(1, 'lifecycle', { phase: 'turn_started' }, 110),
            event(2, 'message', { text: PLAN }, 105),
            ...ran(3, 100),
            event(5, 'message', { text: FOUND }, 90),
            ...ran(6, 80),
            event(10, 'message', { text: REPLY }, 20),
          ],
        },
      });
      await page.route('**/jobs/source/thread?*', async (route) => {
        const response = await route.fetch();
        const thread = await response.json();
        const said = { role: 'assistant', job_id: 'source', created_at: ago(20) };
        thread.messages.push({ ...said, id: 2, content: REPLY });
        await route.fulfill({ response, json: thread });
      });
      await page.route('**/jobs/source/artifacts/images**', (route) =>
        route.fulfill({ json: { images: [] } }),
      );
      await page.route('**/attempts/1/telemetry', (route) => route.fulfill({ json: MEASURED }));
      let release = () => {};
      const confirmed = new Promise<void>((resolve) => (release = resolve));
      let reads = 0;
      await page.route('**/jobs/source/thread/events?*', async (route) => {
        reads += 1;
        if (reads === 1) return route.fallback();
        await confirmed;
        // One more step in the second fold: its count says that this read has been drawn.
        const response = await route.fetch();
        const page = await response.json();
        page.events.splice(-1, 0, ...ran(8, 79));
        await route.fulfill({ response, json: page });
      });
      const shifted = await watchShifts(page);
      await page.goto('/source');

      const parts = [
        page.getByText(PLAN),
        page.getByRole('button', { name: 'Show process' }).first(),
        page.getByText(FOUND),
        page.getByRole('button', { name: 'Show process' }).last(),
        page.getByText(REPLY),
        page.locator('[data-block-key="source:footer"]'),
      ];
      const places = async () => {
        const tops: number[] = [];
        for (const part of parts) tops.push(Math.round((await box(part)).y));
        return tops;
      };
      await expect(page.getByText(REPLY)).toBeVisible();
      const before = await places();
      expect(before).toEqual([...before].sort((a, b) => a - b));
      await expect.poll(() => reads).toBe(2);

      await expect(page.getByText('18.2s')).toBeVisible();
      await expect(page.getByRole('button', { name: 'Show process (1)' })).toHaveCount(2);
      release();
      await expect(page.getByRole('button', { name: 'Show process (2)' })).toBeVisible();
      expect(await places()).toEqual(before);
      expect(await shifted()).toBeLessThan(0.01);
    });
  });
}

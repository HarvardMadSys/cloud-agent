// A finished task loaded by its address: its steps, texts and reply are drawn together, and the
// read that confirms them moves nothing.
import { type Page } from '@playwright/test';
import { chooseLevel, stepRow, workLines, type Level } from './chatLevels';
import { ago, box, configure, event, noUnknownCalls, view } from './fixture';
import { expect, test } from './network-change';

const PLAN = 'I will look at how the settings page is built first.';
const FOUND = 'The page has no switch yet. I will add one and keep the choice in the browser.';
const REPLY = 'The settings page has a switch for the theme now, and the browser keeps the choice.';

const ran = (id: number, command: string, secondsAgo: number, content = 'done') => [
  event(id, 'tool_use', { id: `t${id}`, name: 'commandExecution', input: command }, secondsAgo),
  event(id + 1, 'tool_result', { tool_use_id: `t${id}`, content }, secondsAgo - 1),
];

type StoredEvent = ReturnType<typeof event>;

/** What the read that confirms the task changes, and where that shows, without taking room. */
const LEVELS: {
  level: Level;
  change: (events: StoredEvent[]) => void;
  before: string;
  after: string;
}[] = [
  {
    // One more step in the fold: its count says that this read has been drawn.
    level: 'Compact',
    change: (events) => events.splice(-1, 0, ...ran(8, 'date', 79)),
    before: '2 steps',
    after: '3 steps',
  },
  {
    // Another result on the second row.
    level: 'Standard',
    change: (events) => events.splice(-2, 1, ran(6, 'pwd', 80, 'moved')[1]),
    before: 'done',
    after: 'moved',
  },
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

    for (const { level, change, before: first, after: confirmedAs } of LEVELS) {
      test(`${level}: a finished task is drawn whole, and stays put when its events are read again`, async ({
        page,
        request,
      }) => {
        await configure(request, {
          jobs: { source: { current_attempt_id: 1, started_at: ago(120), finished_at: ago(19) } },
          threadEvents: {
            source: [
              event(1, 'lifecycle', { phase: 'turn_started' }, 110),
              event(2, 'message', { text: PLAN }, 105),
              ...ran(3, 'ls', 100),
              event(5, 'message', { text: FOUND }, 90),
              ...ran(6, 'pwd', 80),
              event(10, 'message', { text: REPLY }, 20),
            ],
          },
        });
        // The level is the account's, so the task opens at it.
        await page.goto('/other');
        await chooseLevel(page, level);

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
        let release = () => {};
        const confirmed = new Promise<void>((resolve) => (release = resolve));
        let reads = 0;
        await page.route('**/jobs/source/thread/events?*', async (route) => {
          reads += 1;
          if (reads === 1) return route.fallback();
          await confirmed;
          const response = await route.fetch();
          const events = await response.json();
          change(events.events);
          await route.fulfill({ response, json: events });
        });
        const shifted = await watchShifts(page);
        await page.goto('/source');

        const transcript = view(page);
        const changing = level === 'Compact' ? workLines(page) : stepRow(page, 'Run pwd');
        const folded = [
          transcript.getByText(PLAN),
          stepRow(page, 'Run ls'),
          transcript.getByText(FOUND),
        ];
        const parts = [
          // Compact folds these into the line that changes.
          ...(level === 'Compact' ? [] : folded),
          changing,
          transcript.getByText(REPLY),
          page.locator('[data-block-key="source:footer"]'),
        ];
        const places = async () => {
          const tops: number[] = [];
          for (const part of parts) tops.push(Math.round((await box(part)).y));
          return tops;
        };
        await expect(transcript.getByText(REPLY)).toBeVisible();
        const before = await places();
        expect(before).toEqual([...before].sort((a, b) => a - b));
        await expect.poll(() => reads).toBe(2);

        await expect(changing).toContainText(first);
        release();
        await expect(changing).toContainText(confirmedAs);
        expect(await places()).toEqual(before);
        expect(await shifted()).toBeLessThan(0.01);
      });
    }
  });
}

// A finished task loaded by its address: its steps, texts and reply are drawn together, and the
// read that confirms them when the reader comes back moves nothing.
import { type Page } from '@playwright/test';
import { chooseLevel, stepRow, workLines, type Level } from './chatLevels';
import { ago, box, configure, listButton, noUnknownCalls, readNothingAhead, view } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';
import { at, attempt, call, happened, text } from './turns';

const PLAN = 'I will look at how the settings page is built first.';
const FOUND = 'The page has no switch yet. I will add one and keep the choice in the browser.';
const REPLY = 'The settings page has a switch for the theme now, and the browser keeps the choice.';

const ran = (command: string, secondsAgo: number) =>
  call('commandExecution', command, 'done', at(secondsAgo, 1));
const TURN = [
  happened('turn_started', {}, at(110)),
  text(PLAN, at(105)),
  ran('ls', 100),
  text(FOUND, at(90)),
  ran('pwd', 80),
];

/** What the read that confirms the task changes, and where that shows, without taking room. */
const LEVELS: {
  level: Level;
  confirmed: ReturnType<typeof attempt>;
  before: string;
  after: string;
}[] = [
  {
    // One more step in the fold: its count says that this read has been drawn.
    level: 'Compact',
    confirmed: attempt([...TURN, ran('date', 78), text(REPLY, at(20))]),
    before: '2 steps',
    after: '3 steps',
  },
  {
    // Another result on the second row.
    level: 'Standard',
    confirmed: attempt(
      [...TURN.slice(0, -1), { ...ran('pwd', 80), output: 'moved' }, text(REPLY, at(20))],
      { seq: 7 },
    ),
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

    for (const { level, confirmed, before: first, after } of LEVELS) {
      test(`${level}: a finished task is drawn whole, and stays put when its steps are read again`, async ({
        page,
        request,
      }) => {
        await configure(request, {
          jobs: { source: { current_attempt_id: 1, started_at: ago(120), finished_at: ago(19) } },
          attempts: [attempt([...TURN, text(REPLY, at(20))])],
        });
        // The list would read the task ahead from the page before, and take the first read below.
        await readNothingAhead(page);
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
        const gate = new Promise<void>((resolve) => (release = resolve));
        let reads = 0;
        await page.route('**/jobs/source/thread/trajectory*', async (route) => {
          reads += 1;
          if (reads === 1) return route.fallback();
          await gate;
          await route.fulfill({ json: { attempts: [confirmed], next: null } });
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
        await expect(changing).toContainText(first);
        expect(await shifted()).toBeLessThan(0.01);

        // Coming back to it reads it again.
        if (await listButton(page).isVisible()) await listButton(page).click();
        await page
          .locator('#agents-sidebar')
          .getByRole('link', { name: /^Other conversation/ })
          .click();
        await expect(transcript.getByText(REPLY)).toHaveCount(0);
        await page.goBack();
        await expect.poll(() => reads).toBe(2);
        await settled(page.locator('body'));
        await expect(changing).toContainText(first);
        expect(await places()).toEqual(before);
        const shiftedBefore = await shifted();
        release();
        await expect(changing).toContainText(after);
        expect(await places()).toEqual(before);
        expect((await shifted()) - shiftedBefore).toBeLessThan(0.01);
      });
    }
  });
}

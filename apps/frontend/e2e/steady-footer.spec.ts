import { type Locator, type Page, type Route } from '@playwright/test';
import { ago, box, configure, emitEvents, event, messageBox, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

const REPLY = 'The settings page has a switch for the theme now, and the browser keeps the choice.';
const TELEMETRY = {
  attempt_id: 1,
  attempt_no: 1,
  continuity_mode: 'hot',
  context_status: 'live',
  duration_ms: 60_000,
};
const RESOURCES = {
  cpu_usec: 18_200_000,
  mem_peak_bytes: 1_288_490_188,
  net_rx_bytes: 35_651_584,
  net_tx_bytes: 2_097_152,
  coverage: 1,
  tool_time_ms: 4000,
  tool_calls: [],
  processes: [],
};
const COPY = {
  en: {
    measurements: 'Tool call measurements',
    run: 'View execution',
    asleep:
      'Sandbox stopped after inactivity. Your next message restarts it with its files and conversation.',
    asleepShort: 'Sending restarts the sandbox with its files.',
  },
  'zh-CN': {
    measurements: '工具调用测量',
    run: '查看执行过程',
    asleep: '沙箱因无活动已停止。下一条消息会重新启动它，文件和对话都还在。',
    asleepShort: '发送后会重启沙箱，文件和对话都还在。',
  },
} as const;

test.afterEach(noUnknownCalls);

/** Holds the matching requests until it is released. */
async function hold(page: Page, matches: (url: URL) => boolean, answer: (route: Route) => unknown) {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(matches, async (route) => {
    await gate;
    await answer(route);
  });
  return release;
}

const holdEvents = (page: Page) =>
  hold(
    page,
    (url) => url.pathname.endsWith('/thread/events'),
    (route) => route.fallback(),
  );

const holdTelemetry = (page: Page, resources: typeof RESOURCES | null) =>
  hold(
    page,
    (url) => url.pathname.endsWith('/attempts/1/telemetry'),
    (route) => route.fulfill({ json: { ...TELEMETRY, resources } }),
  );

const footerOf = (page: Page) => page.locator('[data-block-key="source:footer"]');

/** How far the footer stands under the reply: what the lines between them take. */
const underReply = (page: Page) =>
  page.getByText(REPLY).evaluate((reply) => {
    const footer = document.querySelector('[data-block-key="source:footer"]')!;
    return footer.getBoundingClientRect().top - reply.getBoundingClientRect().bottom;
  });

/** The place of each named part, for a comparison before and after. */
async function places(parts: Record<string, Locator>) {
  const seen: Record<string, number> = {};
  for (const [name, part] of Object.entries(parts)) seen[name] = Math.round((await box(part)).y);
  return seen;
}

for (const locale of ['en', 'zh-CN'] as const) {
  for (const width of [400, 1084]) {
    test.describe(`${locale} at ${width}px`, () => {
      test.use({ viewport: { width, height: 685 } });
      const copy = COPY[locale];

      test.beforeEach(async ({ page }) => {
        await page.route('**/jobs/source/artifacts/images**', (route) =>
          route.fulfill({ json: { images: [] } }),
        );
        await page.addInitScript((value) => localStorage.setItem('agents.locale', value), locale);
      });

      async function openSettled(page: Page) {
        await page.route('**/jobs/source/thread?*', async (route) => {
          const response = await route.fetch();
          const thread = await response.json();
          thread.messages.push({
            id: 2,
            role: 'assistant',
            content: REPLY,
            job_id: 'source',
            created_at: ago(20),
          });
          await route.fulfill({ response, json: thread });
        });
        await page.goto('/source');
        await expect(page.getByText(REPLY)).toBeVisible();
        await expect(footerOf(page)).toBeVisible();
      }

      const settled = {
        jobs: {
          source: { current_attempt_id: 1, started_at: ago(120), finished_at: ago(19) },
        },
        threadEvents: {
          source: [
            event(1, 'lifecycle', { phase: 'turn_started' }, 110),
            event(2, 'tool_use', { id: 'a', name: 'commandExecution', input: 'ls' }, 100),
            event(3, 'tool_result', { tool_use_id: 'a', content: 'done' }, 99),
            event(4, 'message', { text: REPLY }, 20),
          ],
        },
      };

      for (const first of ['events', 'figures'] as const) {
        test(`a settled turn’s footer keeps its place when its ${first} come first`, async ({
          page,
          request,
        }) => {
          await configure(request, settled);
          const release = {
            events: await holdEvents(page),
            figures: await holdTelemetry(page, RESOURCES),
          };
          const shown = {
            events: page.getByRole('button', { name: copy.measurements }),
            figures: page.getByText('18.2s'),
          };
          await openSettled(page);
          const before = await underReply(page);
          for (const answer of [first, first === 'events' ? 'figures' : 'events'] as const) {
            release[answer]();
            await expect(shown[answer]).toBeVisible();
            expect(Math.abs((await underReply(page)) - before), answer).toBeLessThan(1);
          }
        });
      }

      test('a running turn’s View execution stays put while its figures are read and at its first call', async ({
        page,
        request,
      }) => {
        await configure(request, {
          jobs: {
            source: { state: 'running', conversation_state: 'running', current_attempt_id: 1 },
          },
          threadEvents: { source: [] },
        });
        const release = await holdTelemetry(page, null);
        await page.goto('/source');
        const footer = footerOf(page);
        const run = footer.getByRole('button', { name: copy.run });
        await expect(run).toBeVisible();
        // Read at once: the footer glides down as the rows above it arrive.
        const place = () =>
          run.evaluate((button) => {
            const row = button.closest('[data-block-key]')!.getBoundingClientRect();
            const { x, y } = button.getBoundingClientRect();
            return { height: Math.round(row.height), x: Math.round(x), y: Math.round(y - row.y) };
          });
        const before = await place();
        await emitEvents(request, [event(1, 'message', { text: 'Looking around.' })]);
        await expect(page.getByText('Looking around.')).toBeVisible();
        expect(await place()).toEqual(before);
        const answered = page.waitForResponse('**/attempts/1/telemetry');
        release();
        await answered;
        await emitEvents(request, [
          event(2, 'tool_use', { id: 'a', name: 'commandExecution', input: 'ls' }),
        ]);
        await expect(footer.getByRole('button', { name: copy.measurements })).toBeVisible();
        expect(await place()).toEqual(before);
      });

      test('the first character for a stopped sandbox moves neither the box nor the reply', async ({
        page,
        request,
      }) => {
        await configure(request, {
          ...settled,
          jobs: { source: { ...settled.jobs.source, resident_state: 'stopped' } },
        });
        (await holdTelemetry(page, RESOURCES))();
        await openSettled(page);
        await expect(page.getByText('18.2s')).toBeVisible();
        const frame = messageBox(page);
        const input = frame.locator('textarea');
        await expect(input).toHaveAccessibleDescription(new RegExp(copy.asleep));
        const words = page.locator('.ui-sandbox-note');
        await expect(words).toHaveCount(0);
        await input.click();
        const parts = {
          reply: page.getByText(REPLY),
          footer: footerOf(page),
          dock: page.locator('[data-composer-dock]'),
          frame,
          input,
        };
        const before = await places(parts);

        await page.keyboard.type('H');
        const line = words.getByText(width === 400 ? copy.asleepShort : copy.asleep);
        await expect(line).toBeVisible();
        expect(await places(parts)).toEqual(before);
        // All of it shows, on one line between the box and the page's end.
        expect(await line.evaluate((text) => text.scrollWidth - text.clientWidth)).toBeLessThan(1);
        const [note, edge] = [await box(words), await box(frame)];
        expect(note.y).toBeGreaterThanOrEqual(edge.y + edge.height);
        expect(note.y + note.height).toBeLessThanOrEqual(685);
        // The visible copy is not a second description of the box.
        await expect(input).toHaveAccessibleDescription(new RegExp(copy.asleep));
        await expect(words).toHaveAttribute('aria-hidden', 'true');

        await page.keyboard.press('Backspace');
        await expect(input).toHaveValue('');
        await expect(line).toBeVisible();
        expect(await places(parts)).toEqual(before);

        // Nor is it cut on the narrowest phone.
        await page.setViewportSize({ width: 320, height: 685 });
        const short = words.getByText(copy.asleepShort);
        await expect(short).toBeVisible();
        expect(await short.evaluate((text) => text.scrollWidth - text.clientWidth)).toBeLessThan(1);
      });
    });
  }
}

import { type Locator, type Page } from '@playwright/test';
import { box, configure, noUnknownCalls, openView } from './fixture';
import { expect, test } from './network-change';
import { answer, attempt, call, happened, text, thinking, type Part } from './turns';

const T0 = Date.parse('2026-10-17T00:00:05.000Z');
const TOOLS = ['Bash', 'Read', 'Grep', 'Edit'];

/** What each of the attempts of the turn is, beside its spans. */
type Head = Parameters<typeof attempt>[1];
const HEAD: Head = { started_at: new Date(T0).toISOString(), tool_time_ms: 15_500 };

/**
 * An answer and its call for each part. With two heads, the second half is a second attempt `idle`
 * later, five minutes. `last` comes at its end.
 */
function run({ count = 12, heads = [HEAD], last = [] as Part[], idle = 5 * 60_000 } = {}) {
  let now = T0 + 4000;
  const later = (ms: number) => {
    now += ms;
    return new Date(now).toISOString();
  };
  const parts = (first: number) =>
    Array.from({ length: count / heads.length }, (_, index) => {
      const part = first + index;
      const name = TOOLS[part % TOOLS.length];
      // The answer was told of with its first output.
      const thought = later(5000 + (part % 4) * 1500);
      const said = later(900);
      const called = later(300);
      const took = 400 + (part % 3) * 900;
      later(took);
      return [
        answer({}, { started_at: thought, duration_ms: 1200 }),
        thinking(`Considering part ${part + 1}`, { started_at: thought, duration_ms: 900 }),
        text(`Next I will run ${name} for part ${part + 1}.`, { started_at: said }),
        call(name, { command: `part ${part + 1}` }, `output of part ${part + 1}`, {
          started_at: called,
          duration_ms: took,
        }),
      ];
    }).flat();
  const attempts = heads.map((head, index) => {
    if (index > 0) now += idle;
    const spans = parts((index * count) / heads.length);
    const isLast = index === heads.length - 1;
    const ending = isLast ? last.map((part) => ({ ...part, started_at: later(0) })) : [];
    return attempt([...spans, ...ending], {
      attempt_id: index + 1,
      attempt_no: index + 1,
      duration_ms: now - T0,
      ...head,
    });
  });
  return { attempts };
}

async function openTrajectory(page: Page) {
  await page.goto('/source');
  await openView(page, 'trajectory');
  await expect(page.locator('[data-step-key]').first()).toBeVisible();
}

async function rowsInSight(page: Page) {
  const toolbar = await box(page.getByTestId('trajectory-overview-toolbar'));
  const composer = await box(
    page.getByLabel('Add a follow-up', { exact: true }).locator('xpath=ancestor::form[1]'),
  );
  return page.locator('[data-step-key]').evaluateAll(
    (rows, [top, bottom]) =>
      rows.filter((row) => {
        const { top: rowTop, bottom: rowBottom, width } = row.getBoundingClientRect();
        return width > 0 && rowTop >= top - 1 && rowBottom <= bottom + 1;
      }).length,
    [toolbar.y + toolbar.height, composer.y],
  );
}

async function totalWidth(marks: Locator) {
  const widths = await marks.evaluateAll((nodes) =>
    nodes.map((node) => node.getBoundingClientRect().width),
  );
  return { total: widths.reduce((sum, width) => sum + width, 0), narrowest: Math.min(...widths) };
}

type StripWatch = Window & { overviewStripDrawn?: boolean };

function recordStripDrawn() {
  const watch = window as StripWatch;
  watch.overviewStripDrawn = false;
  const selector = '[data-testid="trajectory-overview-strip"]';
  new MutationObserver((records) => {
    for (const record of records) {
      for (const node of record.addedNodes) {
        if (node instanceof Element && (node.matches(selector) || node.querySelector(selector))) {
          watch.overviewStripDrawn = true;
        }
      }
    }
  }).observe(document, { childList: true, subtree: true });
}

async function hitAt(page: Page, x: number, y: number) {
  return page.evaluate(
    ([px, py]) => {
      const node = document.elementFromPoint(px, py);
      return {
        span: node?.closest('[data-span-key]')?.getAttribute('aria-label') ?? null,
        gap: node?.closest('[data-timeline-break]')?.getAttribute('title') ?? null,
      };
    },
    [x, y],
  );
}

async function stripOverflow(page: Page) {
  return page.getByTestId('trajectory-overview-strip').evaluate((strip) => {
    const style = getComputedStyle(strip);
    const inner =
      strip.getBoundingClientRect().right -
      Number.parseFloat(style.borderRightWidth) -
      Number.parseFloat(style.paddingRight);
    return Math.max(
      0,
      ...[...strip.children].map((item) => item.getBoundingClientRect().right - inner),
    );
  });
}

test.afterEach(noUnknownCalls);

test.describe('in a 1046x685 window', () => {
  test.use({ viewport: { width: 1046, height: 685 } });

  test('the folded strip leaves several step rows in sight, with a side panel open too', async ({
    page,
    request,
  }) => {
    await configure(request, run());
    await openTrajectory(page);

    const strip = page.getByTestId('trajectory-overview-strip');
    expect((await box(strip)).height).toBeLessThanOrEqual(34);
    expect(await rowsInSight(page)).toBeGreaterThanOrEqual(5);

    await page.locator('[data-step-key]').nth(3).click();
    const close = page.getByRole('button', { name: 'Close details' });
    await expect(close).toBeVisible();
    expect(await rowsInSight(page)).toBeGreaterThanOrEqual(5);
    await close.click();

    await page.getByRole('button', { name: 'Open workspace' }).click();
    await expect(page.locator('#job-workspace-pane')).toBeVisible();
    expect(await rowsInSight(page)).toBeGreaterThanOrEqual(5);
  });

  test('opening the strip moves focus to the card, and the choice outlasts a reload', async ({
    page,
    request,
  }) => {
    await page.addInitScript(recordStripDrawn);
    await configure(request, run());
    await openTrajectory(page);

    const folded = page.getByRole('button', { name: 'Execution overview', expanded: false });
    const open = page.getByRole('button', { name: 'Execution overview', expanded: true });
    await expect(folded).toBeVisible();
    expect(await page.evaluate(() => (window as StripWatch).overviewStripDrawn)).toBe(true);
    await folded.click();
    await expect(open).toBeFocused();
    await expect(page.getByRole('button', { name: 'Time', exact: true })).toBeVisible();

    await openTrajectory(page);
    await expect(open).toBeVisible();
    expect(await page.evaluate(() => (window as StripWatch).overviewStripDrawn)).toBe(false);
    await open.click();
    await expect(folded).toBeFocused();
    expect(
      await page.evaluate(() => localStorage.getItem('agents.trajectory.overview.expanded')),
    ).toBe('0');
  });

  test('a running attempt’s elapsed time counts up each second', async ({ page, request }) => {
    await configure(request, {
      ...run(),
      jobs: {
        source: {
          state: 'running',
          conversation_state: 'running',
          current_attempt_id: 1,
          telemetry_attempt_id: 1,
          started_at: new Date(T0).toISOString(),
          finished_at: null,
        },
      },
    });
    await page.clock.install({ time: T0 + 100_000 });
    await openTrajectory(page);

    await page.clock.pauseAt(T0 + 200_000);
    await page.clock.runFor(1000);
    const execution = page.getByTestId('trajectory-overview-strip').getByRole('definition').first();
    await expect(execution).toHaveText('3m 21s');
    await page.clock.runFor(2000);
    await expect(execution).toHaveText('3m 23s');
    await expect(execution.locator('[data-live-dot]')).toBeVisible();
  });
});

test.describe('in a phone-width window', () => {
  test.use({ viewport: { width: 360, height: 685 } });

  test('the folded strip keeps to its row with a long run that is still going', async ({
    page,
    request,
  }) => {
    await configure(request, {
      ...run({ count: 120 }),
      jobs: {
        source: {
          state: 'running',
          conversation_state: 'running',
          current_attempt_id: 1,
          telemetry_attempt_id: 1,
          started_at: new Date(T0).toISOString(),
          finished_at: null,
        },
      },
    });
    await page.clock.install({ time: T0 + 3_725_000 });
    await openTrajectory(page);
    await expect(page.locator('[data-live-dot]')).toBeVisible();

    for (const width of [360, 372, 380, 400, 420, 520, 560]) {
      await page.setViewportSize({ width, height: 685 });
      expect(await stripOverflow(page), `at ${width}px`).toBeLessThanOrEqual(0.5);
    }
  });
});

test('the open card shows its four lanes and their axis whole, and where the rest begins', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.addInitScript(() => localStorage.setItem('agents.trajectory.overview.expanded', '1'));
  // A platform record fills the last lane, which is drawn only when it has a step.
  const note = happened('error', {}, { state: 'failed', output: 'Note' });
  await configure(request, run({ last: [note] }));
  await openTrajectory(page);

  const card = page.getByRole('heading', { name: 'Execution overview' }).locator('xpath=../..');
  const { y: top, height: cardHeight } = await box(card);
  for (const part of [
    card.getByRole('button', { name: /^Other/ }),
    card.locator('[data-timeline-axis]'),
    card.getByRole('heading', { name: 'Time breakdown' }),
  ]) {
    const { y, height } = await box(part);
    expect(y + height).toBeLessThan(top + cardHeight);
  }
});

test('the axis of a task that went on the next day reads clearly on a phone', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.addInitScript(() => localStorage.setItem('agents.trajectory.overview.expanded', '1'));
  const heads = [{ duration_ms: 70_000 }, { duration_ms: 75_000 }];
  await configure(request, run({ heads, idle: 26 * 3_600_000 }));
  await openTrajectory(page);
  await page.getByRole('button', { name: 'Time', exact: true }).click();
  await page.getByRole('button', { name: 'Compress gaps' }).click();
  await expect(page.locator('[data-timeline-break]').first()).toBeVisible();

  const axis = page.locator('[data-timeline-axis]');
  for (const width of [390, 360, 320]) {
    await page.setViewportSize({ width, height: 844 });
    await expect(async () => {
      const edge = await box(axis);
      const labels = await page.locator('[data-axis-tick]').evaluateAll((nodes) =>
        nodes.map((node) => {
          const { left, right } = node.getBoundingClientRect();
          return { text: `${node.textContent} at ${innerWidth}px`, left, right };
        }),
      );
      expect(labels.map(({ text }) => text).join()).toMatch(/\b1d 2h/);
      let free = edge.x - 0.5;
      for (const { text, left, right } of labels) {
        expect(left, text).toBeGreaterThan(free);
        expect(right, text).toBeLessThan(edge.x + edge.width + 0.5);
        free = right;
      }
    }).toPass({ timeout: 5_000 });
  }
});

test.describe('in a 1880x1140 window, with the overview open', () => {
  test.use({ viewport: { width: 1880, height: 1140 } });

  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() =>
      localStorage.setItem('agents.trajectory.overview.expanded', '1'),
    );
  });

  test('Time mode draws each model request as a bar on a clock axis', async ({ page, request }) => {
    await configure(request, run());
    await openTrajectory(page);
    await page.getByRole('button', { name: 'Time', exact: true }).click();

    const model = await totalWidth(page.getByRole('button', { name: /\(assistant, step \d+\)$/ }));
    const tools = await totalWidth(page.getByRole('button', { name: /\(tool, step \d+\)$/ }));
    // The narrowest is the first: nothing was recorded before it, so it is drawn from its first
    // output, 0.9s of a two-minute run.
    expect(model.narrowest).toBeGreaterThan(10);
    expect(model.total).toBeGreaterThan(3 * tools.total);
    await expect(page.locator('[data-axis-tick]')).toHaveText(['0', '30s', '1m', '1m 30s', '2m']);
  });

  test('Compress gaps leaves out the idle time between attempts and marks where', async ({
    page,
    request,
  }) => {
    const heads = [
      { duration_ms: 70_000, tool_time_ms: 7_000 },
      { duration_ms: 75_000, tool_time_ms: 8_000 },
    ];
    await configure(request, run({ heads }));
    await openTrajectory(page);
    await page.getByRole('button', { name: 'Time', exact: true }).click();

    const compress = page.getByRole('button', { name: 'Compress gaps' });
    await expect(compress).toHaveAttribute('aria-pressed', 'false');
    await expect(page.locator('[data-timeline-break]')).toHaveCount(0);
    const track = await box(page.getByRole('group', { name: /Execution overview; scroll/ }));
    const before = await box(page.getByRole('button', { name: /\(assistant, step 2\)$/ }));

    await compress.click();
    await expect(compress).toHaveAttribute('aria-pressed', 'true');
    const breaks = page.locator('[data-timeline-break]');
    expect(await breaks.count()).toBeGreaterThan(0);
    const after = await box(page.getByRole('button', { name: /\(assistant, step 2\)$/ }));
    expect(after.width).toBeGreaterThan(before.width * 2);
    expect(after.x + after.width).toBeLessThan(track.x + track.width);

    // The break between the attempts is drawn over the request that starts at it, but that request
    // keeps the pointer up to the break.
    const between = await breaks.evaluateAll((nodes) => {
      const [widest] = [...nodes].sort(
        (left, right) =>
          Number(right.getAttribute('data-timeline-break')) -
          Number(left.getAttribute('data-timeline-break')),
      );
      const { x, y, width } = widest.getBoundingClientRect();
      return { x: x + width / 2, y };
    });
    const onMark = await hitAt(page, between.x + 1.5, after.y + after.height / 2);
    expect(onMark.span).toMatch(/\(assistant, step \d+\)$/);
    const offMark = await hitAt(page, between.x, between.y + 1);
    expect(offMark.gap).toMatch(/of idle time left out here$/);
  });
});

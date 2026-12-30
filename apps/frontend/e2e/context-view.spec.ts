// The Context tab of a long conversation: that its sections line up, and that the bar, the trend
// and the browser answer one another.
import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { ATTEMPT, REQUESTS, routeContext } from './contextFixture';
import { configure, noUnknownCalls, outlineGone } from './fixture';
import { expectSlides, settled } from './motion';
import { expect, test } from './network-change';

const LATEST = REQUESTS.length;

function card(page: Page, title: string): Locator {
  return page.getByRole('heading', { name: title }).locator('xpath=ancestor::section[1]');
}

async function box(locator: Locator) {
  return (await locator.boundingBox())!;
}

/** The tab, read and at rest. */
async function open(page: Page) {
  await routeContext(page);
  await page.goto('/source?view=context');
  await expect(card(page, 'Context browser').getByText('Largest items')).toBeVisible();
  await expect(card(page, 'Timing stats').getByText('elapsed')).toBeVisible();
  await outlineGone(page);
  await settled(page.locator('main').first());
}

/** Serves the task as one whose run is going, and collects the requests to stop it. */
async function keepRunning(page: Page, request: APIRequestContext) {
  const job = await (await request.get('/api/v1/agent/jobs/source')).json();
  const thread = await (await request.get('/api/v1/agent/jobs/source/thread')).json();
  const running = { ...job, state: 'running', conversation_state: 'running' };
  const stops: string[] = [];
  await page.route(/\/api\/v1\/agent\/jobs\/source(\?|$)/, (route) =>
    route.fulfill({ json: running }),
  );
  await page.route(/\/api\/v1\/agent\/jobs\/source\/thread(\?|$)/, (route) =>
    route.fulfill({ json: { ...thread, jobs: [running] } }),
  );
  await page.route('**/api/v1/agent/jobs/source/cancel', (route) => {
    stops.push(route.request().method());
    return route.fulfill({ json: { id: 'source', state: 'running', cancel_requested: true } });
  });
  return stops;
}

test.beforeEach(async ({ request }) => {
  await configure(request, { attempts: [ATTEMPT] });
});
test.afterEach(noUnknownCalls);

test.describe('on a wide window', () => {
  test.use({ viewport: { width: 1440, height: 1200 } });

  test('stands on two equal columns, and the pairs line up row by row', async ({ page }) => {
    await open(page);
    const now = await box(card(page, 'What the agent sees now'));
    for (const [left, right] of [
      ['Context trend', 'Context browser'],
      ['Token stats', 'Timing stats'],
    ]) {
      const one = await box(card(page, left));
      const other = await box(card(page, right));
      expect(one.x).toBeCloseTo(now.x, 0);
      expect(other.x + other.width).toBeCloseTo(now.x + now.width, 0);
      expect(one.width).toBeCloseTo(other.width, 0);
      expect(one.y).toBeCloseTo(other.y, 0);
      const title = await box(page.getByRole('heading', { name: left }));
      const beside = await box(page.getByRole('heading', { name: right }));
      expect(title.y).toBeCloseTo(beside.y, 0);
    }
    // The line under both titles, and the two bars under both totals.
    const shown = await box(card(page, 'Context trend').getByText(/^Showing/));
    const parts = await box(card(page, 'Context browser').getByText(/^Parts, estimated/));
    expect(shown.y + shown.height / 2).toBeCloseTo(parts.y + parts.height / 2, 0);
  });

  test('a part pressed in the bar opens in the browser', async ({ page }) => {
    await open(page);
    const row = card(page, 'Context browser').getByRole('button', { name: /^Reasoning/ });
    await expect(row).toHaveAttribute('aria-expanded', 'false');
    await card(page, 'What the agent sees now')
      .getByRole('button', { name: /^Reasoning/ })
      .click();
    await expect(row).toHaveAttribute('aria-expanded', 'true');
    await expect(row).toBeInViewport();
  });

  test('the text of an item moves everything under it as it comes', async ({ page }) => {
    await open(page);
    let answer = () => {};
    const asked = new Promise<void>((resolve) => (answer = resolve));
    await page.route('**/thread/context/content/**', async (route) => {
      await asked;
      const text = 'a line\n'.repeat(40);
      const whole = { offset: 0, text, total_chars: text.length, truncated: false };
      await route.fulfill({ json: { ...whole, next_offset: null } });
    });
    const browser = card(page, 'Context browser');
    await browser.getByRole('button', { name: /smaller parts/ }).click();
    // What stood under the list slides across its new rows, and would take the end of a press.
    await settled(page.locator('body'));
    await browser.getByRole('button', { name: /^User messages/ }).click();
    const items = browser.getByRole('listitem').getByRole('listitem');
    await items.first().getByRole('button', { name: 'Show content' }).click();
    await expect(browser.getByText('Loading')).toBeVisible();
    const under = card(page, 'Timing stats');
    // Only what is in view slides.
    await under.evaluate((element) => element.scrollIntoView({ block: 'end' }));
    await settled(page.locator('body'));
    const place = await box(items.first());
    await expectSlides(
      page,
      [items.last(), browser.getByText('Largest items'), under],
      async () => {
        answer();
        await expect(browser.locator('pre')).toContainText('a line');
      },
    );
    // The page has not scrolled for it.
    expect((await box(items.first())).y).toBe(place.y);
  });

  test('a part pointed at stands out everywhere, and nothing does afterwards', async ({ page }) => {
    await open(page);
    const opacity = (part: string) =>
      card(page, 'Context trend')
        .locator(`polygon[data-part="${part}"]`)
        .first()
        .evaluate((area) => Number(getComputedStyle(area).opacity));
    await card(page, 'Context browser')
      .getByRole('button', { name: /^Reasoning/ })
      .hover();
    await expect.poll(() => opacity('tool_results')).toBeLessThan(0.5);
    expect(await opacity('reasoning')).toBe(1);
    await page.getByRole('heading', { name: 'Token stats' }).hover();
    await expect.poll(() => opacity('tool_results')).toBe(1);
  });

  test('the trend names the request under the pointer, and a press selects it', async ({
    page,
  }) => {
    await open(page);
    const trend = card(page, 'Context trend');
    const chart = await box(trend.getByRole('group', { name: /Context chart/ }));
    const tip = page.locator('[data-trend-tip]');
    await expect(tip).toHaveCount(0);
    await page.mouse.move(chart.x + chart.width * 0.4, chart.y + 60);
    await expect(tip).toBeInViewport({ ratio: 1 });
    await expect(tip).toContainText('Parts, estimated');
    const named = /Request (\d+)/.exec((await tip.textContent())!)![1];
    await page.mouse.down();
    await page.mouse.up();
    await expect(page.getByRole('heading', { name: 'Selected request' })).toBeVisible();
    await expect(card(page, 'Context browser')).toContainText(`Request ${named} · run`);
    await page.mouse.move(chart.x, chart.y - 200);
    await expect(tip).toHaveCount(0);
  });

  test('the arrow keys bring up the numbers of the request they choose', async ({ page }) => {
    await open(page);
    const chart = card(page, 'Context trend').getByRole('group', { name: /Context chart/ });
    const tip = page.locator('[data-trend-tip]');
    await chart.focus();
    await page.keyboard.press('ArrowLeft');
    await expect(tip).toContainText(`Request ${LATEST - 1} · run`);
    await page.keyboard.press('ArrowLeft');
    await expect(tip).toContainText(`Request ${LATEST - 2} · run`);
    await page.keyboard.press('Escape');
    await expect(tip).toHaveCount(0);
    await expect(card(page, 'Context browser')).toContainText(`Request ${LATEST - 2} · run`);
    await page.keyboard.press('ArrowRight');
    await expect(tip).toContainText(`Request ${LATEST - 1} · run`);
    await page.keyboard.press('Tab');
    await expect(tip).toHaveCount(0);
  });

  test('Escape puts the numbers away and keeps the run; the next Escape stops it', async ({
    page,
    request,
  }) => {
    const stops = await keepRunning(page, request);
    await open(page);
    const tip = page.locator('[data-trend-tip]');
    await card(page, 'Context trend')
      .getByRole('group', { name: /Context chart/ })
      .focus();
    await page.keyboard.press('ArrowLeft');
    await expect(tip).toContainText(`Request ${LATEST - 1} · run`);
    await page.keyboard.press('Escape');
    await expect(tip).toHaveCount(0);
    expect(stops).toEqual([]);
    await page.keyboard.press('Escape');
    await expect.poll(() => stops).toEqual(['POST']);
  });

  test('nothing moves under the pointer while requests are stepped through', async ({ page }) => {
    await open(page);
    const browser = card(page, 'Context browser');
    const previous = browser.getByRole('button', { name: 'Previous request' });
    const { y } = await box(previous);
    // Their parts have longer and shorter names, and more or fewer of them are large.
    for (let step = 1; step <= 20; step += 1) {
      await previous.click();
      await expect(browser).toContainText(`Request ${LATEST - step} · run`);
      await settled(page.locator('main').first());
      expect((await box(previous)).y, `request ${LATEST - step}`).toBeCloseTo(y, 0);
    }
  });

  test('a largest jump leads to its request', async ({ page }) => {
    await open(page);
    const jumps = card(page, 'Context trend').getByRole('button', { name: /^Request \d+ · run/ });
    await expect(jumps).toHaveCount(5);
    const first = jumps.first();
    const named = /Request \d+ · run \d+/.exec((await first.textContent())!)![0];
    await first.click();
    await expect(first).toHaveAttribute('aria-pressed', 'true');
    await expect(card(page, 'Context browser')).toContainText(named);
  });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('nothing is cut off or scrolls sideways, and every control is large enough', async ({
    page,
  }) => {
    await open(page);
    const sideways = () =>
      page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
    expect(await sideways()).toBeLessThanOrEqual(0);
    const section = card(page, 'Context browser');
    for (const button of await section.getByRole('button').all()) {
      const { x, width, height } = await box(button);
      expect(x + width).toBeLessThanOrEqual(390);
      expect(height, (await button.textContent()) ?? '').toBeGreaterThanOrEqual(43.5);
    }
    await section.getByRole('button', { name: 'Previous request' }).tap();
    await expect(section).toContainText(`Request ${LATEST - 1} · run`);
    await section.getByRole('button', { name: /smaller parts/ }).tap();
    await expect(section.getByRole('button', { name: /^Compaction summary\s*\d/ })).toBeVisible();
    expect(await sideways()).toBeLessThanOrEqual(0);
  });

  test('a tap on the trend leaves the numbers of its request there', async ({ page }) => {
    await open(page);
    const trend = card(page, 'Context trend');
    const chart = trend.getByRole('group', { name: /Context chart/ });
    const tip = page.locator('[data-trend-tip]');
    await chart.tap({ position: { x: 200, y: 90 } });
    await expect(tip).toBeInViewport({ ratio: 1 });
    const named = (await tip.locator('p').first().textContent())!;
    expect(named).toMatch(/^Request \d+ · run \d+$/);
    await expect(card(page, 'Context browser')).toContainText(named);
    await trend.getByRole('heading', { name: 'Context trend' }).tap();
    await expect(tip).toHaveCount(0);
  });
});

test.describe('with reduced motion', () => {
  test.use({ viewport: { width: 1440, height: 1200 }, reducedMotion: 'reduce' });

  test('another request is simply there', async ({ page }) => {
    await open(page);
    await card(page, 'Context trend').getByRole('button', { name: 'Overview' }).click();
    await card(page, 'Context browser').getByRole('button', { name: 'Previous request' }).click();
    const moving = await page.evaluate(
      () =>
        document.getAnimations().filter((animation) => {
          const frames = (animation.effect as KeyframeEffect | null)?.getKeyframes() ?? [];
          return frames.some(({ transform }) => transform && transform !== 'none');
        }).length,
    );
    expect(moving).toBe(0);
    await expect(card(page, 'Context browser')).toContainText(`Request ${LATEST - 1} · run`);
  });
});

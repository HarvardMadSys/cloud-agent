import { EVENTS, routeContext } from './contextFixture';
import { box, configure, noUnknownCalls, openTrajectory, taskHeader } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

test.use({ viewport: { width: 1600, height: 1200 } });
test.afterEach(noUnknownCalls);

test('one Escape puts away the numbers of the trend, and the next closes the step beside it', async ({
  page,
  request,
}) => {
  const call = {
    id: 501,
    attempt_id: 1,
    seq: 501,
    event_type: 'tool_use',
    job_id: 'source',
    turn_no: 1,
    created_at: '2026-10-17T00:01:00Z',
    payload: { id: 'one', name: 'Bash', input: { command: 'ls' } },
  };
  await configure(request, { threadEvents: { source: [...EVENTS, call] } });
  await routeContext(page);
  await openTrajectory(page);
  await page.locator('[data-step-key]').last().click();
  const step = page.locator('#job-inspector-pane [data-inspector-close]');
  await expect(step).toBeVisible();
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: /context/i })
    .click();
  const chart = page.getByRole('group', { name: /Context chart/ });
  await expect(chart).toBeVisible();
  await settled(page.locator('body'));
  await chart.focus();
  await page.keyboard.press('ArrowLeft');
  const numbers = page.locator('[data-trend-tip]');
  await expect(numbers).toHaveCount(1);
  await page.keyboard.press('Escape');
  await expect(numbers).toHaveCount(0);
  await settled(page.locator('body'));
  await expect(step).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(step).toHaveCount(0);
});

test('a toast that comes while a menu is open under it stands over the menu', async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: () => Promise.reject(new Error('blocked')) },
    });
  });
  await page.goto('/source');
  const copy = page.getByRole('button', { name: 'Copy message' }).first();
  await expect(copy).toBeAttached();
  await settled(page.locator('body'));
  await taskHeader(page).locator('[aria-haspopup="menu"]').last().click();
  const menu = page.getByRole('menu').first();
  await expect(menu).toBeVisible();
  // Not a press, which would put the menu away.
  await copy.evaluate((button) => (button as HTMLElement).click());
  const toast = page.locator('[data-toasts] .ui-toast');
  await expect(toast).toHaveCount(1);
  await settled(page.locator('body'));
  await expect(menu).toBeVisible();
  const [under, over] = [await box(menu), await box(toast)];
  const left = Math.max(under.x, over.x);
  const right = Math.min(under.x + under.width, over.x + over.width);
  const top = Math.max(under.y, over.y);
  const bottom = Math.min(under.y + under.height, over.y + over.height);
  expect(right - left).toBeGreaterThan(20);
  expect(bottom - top).toBeGreaterThan(8);
  const front = await page.evaluate(
    ([x, y]) => document.elementFromPoint(x, y)?.closest('[data-toasts], [role="menu"]')?.role,
    [(left + right) / 2, (top + bottom) / 2],
  );
  expect(front).not.toBe('menu');
});

import { EVENTS, routeContext } from './contextFixture';
import { configure, noUnknownCalls, openTrajectory } from './fixture';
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

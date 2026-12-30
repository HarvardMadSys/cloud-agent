import type { Locator, Page } from '@playwright/test';
import { routeAdmin } from './adminTabFixtures';
import { routeContext } from './contextFixture';
import { configure, noUnknownCalls, openTrajectory } from './fixture';
import { STEPS } from './lookSteps';
import { expect, test } from './network-change';
import { routeOwnerUsage } from './usageFixtures';

// With forced colours, such as the high contrast of Windows, a page's grounds are dropped. What a
// chart says with a colour alone has to be there still, on a dark system and on a light one.

test.afterEach(noUnknownCalls);

/** The mark's ground differs from the page's, and is what it is without forced colours. */
async function keeps(page: Page, mark: Locator) {
  const ground = () =>
    mark.evaluate((element) => {
      const { backgroundColor, backgroundImage } = getComputedStyle(element);
      return `${backgroundColor} ${backgroundImage}`;
    });
  await expect(mark).toBeVisible();
  const forced = await ground();
  await page.emulateMedia({ forcedColors: 'none' });
  await expect.poll(ground).toBe(forced);
  await page.emulateMedia({ forcedColors: 'active' });
}

for (const colorScheme of ['light', 'dark'] as const) {
  test.describe(`with forced colours on a ${colorScheme} ground`, () => {
    test.use({ forcedColors: 'active', colorScheme });

    test('the days of Usage are drawn, and their legend', async ({ page }) => {
      await routeOwnerUsage(page);
      await page.goto('/usage');
      const tokens = page.getByRole('region', { name: 'Tokens by day' });
      await keeps(page, tokens.locator('[class*="bg-data-turns"]').first());
      const activity = page.locator('[class*="bg-ramp-"]');
      await expect(activity).not.toHaveCount(0);
      for (const mark of await activity.all()) await keeps(page, mark);
    });

    test('the legends of Context say what a colour means', async ({ page, request }) => {
      await configure(request, { attempts: [STEPS] });
      await routeContext(page);
      await page.goto('/source?view=context');
      for (const part of ['tool_results', 'reasoning'])
        await keeps(page, page.locator(`[data-part-row="${part}"] [class*="bg-context-"]`).first());
      await keeps(
        page,
        page.getByLabel('Execution time in order').locator('[class*="bg-context-"]').first(),
      );
    });

    test('a server’s rings have the colours of the figures beside them', async ({ page }) => {
      await routeAdmin(page);
      await page.goto('/admin/servers');
      const servers = page.getByRole('list', { name: 'Server inventory' });
      const card = servers.getByRole('listitem').first();
      for (const part of ['turns', 'cpu', 'memory']) {
        const dot = card.locator(`dl [data-part="${part}"] [aria-hidden]`);
        await keeps(page, dot);
        const colour = await dot.evaluate((it) => getComputedStyle(it).backgroundColor);
        const ring = card.locator(`svg g:has(> [data-part="${part}"]) > [class*="mark"]`).first();
        await expect(ring).toHaveCSS('stroke', colour);
      }
    });

    test('Trajectory says which step is open', async ({ page, request }) => {
      await configure(request, { attempts: [STEPS] });
      await openTrajectory(page);
      await keeps(page, page.locator('.bg-status-error-mark').first());
      const row = page.locator('[data-list-row]').filter({ hasText: 'None left' }).first();
      const bar = () => row.evaluate((element) => getComputedStyle(element, '::before').content);
      expect(await bar()).toBe('none');
      await row.click();
      await expect(row).toHaveAttribute('aria-current', 'true');
      expect(await bar()).toBe('""');
    });
  });
}

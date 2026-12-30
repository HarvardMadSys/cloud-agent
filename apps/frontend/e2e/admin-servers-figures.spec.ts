import type { Page } from '@playwright/test';
import { routeAdmin } from './adminTabFixtures';
import { expect, test } from './network-change';

const strip = (page: Page) => page.getByLabel('All servers', { exact: true });

test('each figure leads to what it counts, and auto-scaling opens what it does', async ({
  page,
}) => {
  await routeAdmin(page);
  await page.goto('/admin/servers');
  await expect(strip(page).getByRole('link')).toHaveCount(2);
  await expect(strip(page)).toContainText('6 of 82 offline');
  await expect(strip(page).getByRole('link', { name: 'Turns running 14 of 24' })).toHaveAttribute(
    'href',
    '/admin/activity?level=turns&days=90&state=running',
  );
  await expect(strip(page).getByRole('link', { name: 'Sandboxes 40' })).toHaveAttribute(
    'href',
    '/admin/sandboxes',
  );
  const figure = strip(page).getByRole('button', { name: 'Auto-scaling Cannot grow' });
  const drawer = page.getByRole('dialog', { name: 'Auto-scaling' });
  await figure.click();
  await expect(drawer).toContainText('Cannot grow');
  await page.keyboard.press('Escape');
  await expect(drawer).toBeHidden();
  await expect(figure).toBeFocused();
  await figure.click();
  await drawer.getByRole('link', { name: 'Settings' }).click();
  await expect(page).toHaveURL(/\/admin\/settings\?tab=compute#compute-setting-autoscaling$/);
  await expect(page.locator('#compute-setting-autoscaling')).toBeInViewport();
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 760 }, isMobile: true, hasTouch: true });

  test('the figures fill two rows, each note on one line', async ({ page }) => {
    await routeAdmin(page);
    await page.goto('/admin/servers');
    await expect(strip(page).getByRole('button')).toHaveCount(1);
    const figures = await strip(page).evaluate((list) =>
      [...list.children].map((figure) => {
        const { x, y, width } = figure.getBoundingClientRect();
        return {
          at: `${Math.round(x)},${Math.round(y)}`,
          width: Math.round(width),
          lines: [...figure.children].map((line) =>
            Math.round(line.getBoundingClientRect().height),
          ),
        };
      }),
    );
    expect(figures.map(({ lines }) => lines)).toEqual(Array(4).fill([20, 28, 20]));
    expect(new Set(figures.map(({ width }) => width)).size).toBe(1);
    expect(new Set(figures.map(({ at }) => at)).size).toBe(4);
    expect(new Set(figures.map(({ at }) => at.split(',')[1])).size).toBe(2);
  });
});

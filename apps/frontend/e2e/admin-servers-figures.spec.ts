import type { Page } from '@playwright/test';
import { autoscalingPool } from '../src/test/autoscaling';
import { routeAdmin } from './adminTabFixtures';
import { expectSlides, settled } from './motion';
import { expect, test } from './network-change';

const strip = (page: Page) => page.getByLabel('All servers', { exact: true });

test('each figure leads to what it counts, and auto-scaling opens what it does', async ({
  page,
}) => {
  await routeAdmin(page);
  await page.goto('/admin/servers');
  await expect(strip(page).getByRole('link')).toHaveCount(2);
  await expect(strip(page)).toContainText('6 of 82 offline');
  // The two offline servers have turns still, so their places count with the others'.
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
  await expect(page).toHaveURL(/\/admin\/settings\/auto-scaling$/);
  await expect(page.getByRole('switch', { name: 'Auto-scaling' })).toBeInViewport();
});

test('the settings of auto-scaling lead to what it does now', async ({ page }) => {
  await routeAdmin(page);
  await page.goto('/admin/settings/auto-scaling');
  await page.getByRole('link', { name: 'What it does now' }).click();
  const drawer = page.getByRole('dialog', { name: 'Auto-scaling' });
  await expect(drawer).toContainText('Cannot grow');
  await page.keyboard.press('Escape');
  await expect(drawer).toBeHidden();
  // A reload does not open it again, and Back leads to the settings.
  await expect(page).toHaveURL(/\/admin\/servers$/);
  await page.goBack();
  await expect(page).toHaveURL(/\/admin\/settings\/auto-scaling$/);
});

/** Three servers in a row failed, until the button is chosen. */
async function routeStoppedPool(page: Page) {
  let pool = autoscalingPool(
    {},
    {
      blocker_code: 'failed_servers',
      blocker_message:
        '3 servers in a row failed before they were ready, and the pool adds no more. Why the last one failed: No SSH host keys. Check its account, node types and profile at the provider. Then choose Try again.',
      last_decision: {
        action: 'blocked',
        failed_servers: { count: 3, reason: 'No SSH host keys.' },
      },
    },
  );
  await page.route('**/compute-autoscaling/cloudlab', (route) => route.fulfill({ json: pool }));
  await page.route('**/compute-autoscaling/retry', (route) => {
    expect(route.request().method()).toBe('POST');
    pool = autoscalingPool();
    return route.fulfill({ json: pool });
  });
}

test('a pool that failed servers have stopped is started again', async ({ page }) => {
  await routeAdmin(page);
  await routeStoppedPool(page);
  await page.goto('/admin/servers');
  await strip(page).getByRole('button', { name: 'Auto-scaling Stopped' }).click();
  const drawer = page.getByRole('dialog', { name: 'Auto-scaling' });
  await expect(drawer).toContainText('3 servers in a row failed');
  await drawer.getByRole('button', { name: 'Try again' }).press('Enter');
  await expect(page.getByText('Auto-scaling can add servers again')).toBeVisible();
  await expect(drawer).not.toContainText('Stopped');
  await expect(drawer.getByRole('button', { name: 'Try again' })).toBeHidden();
  // The keyboard goes on in the drawer, and the figure under it has the same answer.
  await page.keyboard.press('Escape');
  await expect(drawer).toBeHidden();
  await expect(strip(page).getByRole('button', { name: 'Auto-scaling On' })).toBeFocused();
});

for (const [path, width] of [
  ['/admin/servers', 1440],
  ['/admin/servers', 390],
  ['/admin/settings/auto-scaling', 1440],
  ['/admin/settings/auto-scaling', 390],
] as const)
  test(`Try again on ${path} leaves what is said and no gap at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await routeAdmin(page);
    await routeStoppedPool(page);
    await page.goto(path);
    const inDrawer = path === '/admin/servers';
    if (inDrawer) await strip(page).getByRole('button', { name: 'Auto-scaling Stopped' }).click();
    const place = inDrawer
      ? page.getByRole('dialog', { name: 'Auto-scaling' })
      : page.locator('#agents-workspace');
    // What stands under the notice.
    const under = inDrawer
      ? place.getByText('Servers', { exact: true })
      : place.locator('[data-setting="autoscaling//enabled"]');
    const button = place.getByRole('button', { name: 'Try again' });
    await expect(button).toBeVisible();
    await settled(place);
    const before = (await under.boundingBox())!;
    const { x, y, width: wide, height } = (await button.boundingBox())!;
    const at = [x + wide / 2, y + height / 2] as const;
    await page.mouse.click(...at);
    await expect(button).toBeHidden();
    // The second click of a double click reaches nothing that has come up in the place.
    await page.mouse.down({ clickCount: 2 });
    await page.mouse.up({ clickCount: 2 });

    const now = place.locator(':focus');
    await expect(now).toHaveText('On');
    await settled(place);
    const line = (await now.boundingBox())!;
    const after = (await under.boundingBox())!;
    expect(after.y).toBeLessThan(before.y - 60);
    expect(after.y - line.y - line.height).toBeLessThanOrEqual(inDrawer ? 34 : 24);
    if (inDrawer) return;
    await expect(page.getByRole('switch', { name: 'Auto-scaling' })).not.toBeChecked();
    await expect(page.getByRole('region', { name: 'Unsaved changes' })).toBeHidden();
  });

test('the room of the notice closes with a slide, and at once with reduced motion', async ({
  page,
}) => {
  await routeAdmin(page);
  const row = page.locator('[data-setting="autoscaling//enabled"]');
  const again = async () => {
    await page.getByRole('button', { name: 'Try again' }).press('Enter');
    await expect(page.locator('#agents-workspace :focus')).toHaveText('On');
  };
  await routeStoppedPool(page);
  await page.goto('/admin/settings/auto-scaling');
  await expect(row).toBeVisible();
  await expectSlides(page, [row], again);

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await routeStoppedPool(page);
  await page.reload();
  await expect(row).toBeVisible();
  await again();
  const slides = await page.evaluate(() =>
    document
      .getAnimations()
      .filter(({ effect }) => effect instanceof KeyframeEffect && !effect.pseudoElement)
      .filter(({ effect }) =>
        (effect as KeyframeEffect).getKeyframes().some((frame) => 'transform' in frame),
      )
      .map(({ effect }) => (effect as KeyframeEffect).target?.outerHTML.slice(0, 80)),
  );
  expect(slides).toEqual([]);
});

test('the ring of what is said first in the drawer is drawn in full', async ({ page }) => {
  await routeAdmin(page);
  await routeStoppedPool(page);
  await page.goto('/admin/servers');
  await strip(page).getByRole('button', { name: 'Auto-scaling Stopped' }).click();
  const drawer = page.getByRole('dialog', { name: 'Auto-scaling' });
  await drawer.getByRole('button', { name: 'Try again' }).press('Enter');
  const now = drawer.locator(':focus');
  await expect(now).toHaveText('On');
  await settled(drawer);
  const room = await now.evaluate((element) => {
    const { outlineWidth, outlineOffset } = getComputedStyle(element);
    let area = element.parentElement!;
    while (getComputedStyle(area).overflowY !== 'auto') area = area.parentElement!;
    const above = element.getBoundingClientRect().top - area.getBoundingClientRect().top;
    return above - parseFloat(outlineWidth) - parseFloat(outlineOffset);
  });
  expect(room).toBeGreaterThanOrEqual(0);
});

test('the Overview says that the pool is stopped, and leads to what starts it again', async ({
  page,
}) => {
  await routeAdmin(page);
  await routeStoppedPool(page);
  await page.goto('/admin');
  const line = 'Auto-scaling is stopped: 3 servers failed';
  const waits = page.getByRole('region', { name: 'Needs attention' });
  await expect(waits.getByRole('listitem').filter({ hasText: line })).toContainText(
    'No SSH host keys.',
  );
  await waits.getByRole('link', { name: `Open: ${line}` }).click();
  const drawer = page.getByRole('dialog', { name: 'Auto-scaling' });
  await expect(drawer.getByRole('button', { name: 'Try again' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(drawer).toBeHidden();
  await expect(page).toHaveURL(/\/admin\/servers$/);
  await expect(strip(page).getByRole('button', { name: 'Auto-scaling Stopped' })).toBeFocused();
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 760 }, isMobile: true, hasTouch: true });

  test('Try again has room for a finger', async ({ page }) => {
    await routeAdmin(page);
    await routeStoppedPool(page);
    await page.goto('/admin/servers');
    await strip(page).getByRole('button', { name: 'Auto-scaling Stopped' }).tap();
    const button = page.getByRole('dialog').getByRole('button', { name: 'Try again' });
    await expect(button).toBeInViewport({ ratio: 1 });
    expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  });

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

import type { Locator, Page } from '@playwright/test';
import { routeContext } from './contextFixture';
import { configure, noUnknownCalls, openTrajectory } from './fixture';
import { routeCalls, STEPS } from './lookSteps';
import { settled } from './motion';
import { expect, test } from './network-change';

// A button may reach over the space around its words, and not over the button beside it: there the
// later one in the page would take the press.

test.afterEach(noUnknownCalls);

/** Each pair of controls in `place` that lie over each other, and by how much. */
const overlaps = (place: Locator) =>
  place.evaluate((element) => {
    const controls = [...element.querySelectorAll('button, a[href], summary, input')]
      .filter((control) => control.checkVisibility({ visibilityProperty: true }))
      .map((control) => ({
        control,
        name: control.getAttribute('aria-label') ?? control.textContent?.trim(),
        box: control.getBoundingClientRect(),
      }));
    return controls.flatMap((one, index) =>
      controls.slice(index + 1).flatMap((other) => {
        const across =
          Math.min(one.box.right, other.box.right) - Math.max(one.box.left, other.box.left);
        const down =
          Math.min(one.box.bottom, other.box.bottom) - Math.max(one.box.top, other.box.top);
        if (across <= 0.5 || down <= 0.5) return [];
        if (one.control.contains(other.control) || other.control.contains(one.control)) return [];
        return [`${one.name} and ${other.name}: ${Math.round(across)} by ${Math.round(down)}`];
      }),
    );
  });

async function openOperations(page: Page) {
  await routeContext(page);
  await routeCalls(page);
  await page.goto('/source?view=context');
  await page.getByText('Diagnostics', { exact: true }).first().click();
  await page.getByRole('button', { name: /operations on.*checkout/i }).click();
  const list = page.getByRole('list', { name: /checkout/ });
  await expect(list.getByRole('button', { name: 'Step', exact: true })).toHaveCount(2);
  await settled(page.locator('body'));
  return list;
}

test('the operations on a file, with a mouse', async ({ page, request }) => {
  await configure(request, { attempts: [STEPS] });
  const list = await openOperations(page);
  expect(await overlaps(list)).toEqual([]);
});

test.describe('under a finger', () => {
  test.use({ viewport: { width: 393, height: 800 }, hasTouch: true, isMobile: true });

  test('the head of a run, the steps of it, and the headings of a step', async ({
    page,
    request,
  }) => {
    await configure(request, { attempts: [STEPS] });
    await openTrajectory(page);
    const steps = page.getByRole('region', { name: 'Trajectory', exact: true });
    const details = steps.getByRole('button', { name: /^Run details/ });
    await expect(details).toBeVisible();
    expect(await overlaps(steps)).toEqual([]);
    expect((await details.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await steps.locator('[data-list-row]').filter({ hasText: 'None left' }).first().tap();
    const step = page.getByRole('tabpanel', { name: 'Summary' });
    await expect(step.getByRole('button', { name: 'Open tab' }).first()).toBeVisible();
    await settled(page.locator('body'));
    expect(await overlaps(step)).toEqual([]);
  });
});

import type { Locator, Page } from '@playwright/test';
import { routeContext } from './contextFixture';
import { configure, noUnknownCalls, openTrajectory } from './fixture';
import { routeCalls, STEPS } from './lookSteps';
import { settled } from './motion';
import { expect, test } from './network-change';
import { NO_SESSION } from './session';
import { routeSignedOut } from './signedOutFixtures';

// A button may reach over the space around its words, and not over the button beside it: there the
// later one in the page would take the press.

test.afterEach(noUnknownCalls);

/** Each pair of controls in `place` that lie over each other, and by how much. */
const overlaps = (place: Locator) =>
  place.evaluate((element) => {
    /** Its box, less what a list that scrolls cuts off. */
    const shown = (control: Element) => {
      let { left, right, top, bottom } = control.getBoundingClientRect();
      for (let at = control.parentElement; at && at !== element; at = at.parentElement) {
        if (getComputedStyle(at).overflowY === 'visible') continue;
        const box = at.getBoundingClientRect();
        [left, right] = [Math.max(left, box.left), Math.min(right, box.right)];
        [top, bottom] = [Math.max(top, box.top), Math.min(bottom, box.bottom)];
      }
      return { left, right, top, bottom };
    };
    const controls = [...element.querySelectorAll('button, a[href], summary, input')]
      .filter((control) => control.checkVisibility({ visibilityProperty: true }))
      .map((control) => ({
        control,
        name: control.getAttribute('aria-label') ?? control.textContent?.trim(),
        box: shown(control),
      }));
    return controls.flatMap(({ control, name, box }, index) =>
      controls.slice(index + 1).flatMap((other) => {
        const across = Math.min(box.right, other.box.right) - Math.max(box.left, other.box.left);
        const down = Math.min(box.bottom, other.box.bottom) - Math.max(box.top, other.box.top);
        if (across <= 0.5 || down <= 0.5) return [];
        if (control.contains(other.control) || other.control.contains(control)) return [];
        return [`${name} and ${other.name}: ${Math.round(across)} by ${Math.round(down)}`];
      }),
    );
  });

/** The buttons and links in `place` that a finger could miss, each with its size. */
const small = (place: Locator) =>
  place.locator('button:visible, a[href]:visible').evaluateAll((controls) =>
    controls.flatMap((control) => {
      const { width, height } = control.getBoundingClientRect();
      if (Math.min(width, height) > 43.9) return [];
      const name = control.getAttribute('aria-label') ?? control.textContent?.trim();
      return [`${name}: ${Math.round(width)} by ${Math.round(height)}`];
    }),
  );

/** Opens Diagnostics, a file with two operations and a command. */
async function openContext(page: Page) {
  await routeContext(page);
  await routeCalls(page);
  await page.goto('/source?view=context');
  // The cards, and Diagnostics under them.
  const view = page.locator('[data-layout]').locator('xpath=..');
  await expect(view.getByRole('button', { name: 'Tool permissions' })).toBeVisible();
  const parts = view.getByRole('list', { name: /^Parts/ });
  await parts.getByRole('button', { name: /^Tool results/ }).click();
  await view.getByText('Diagnostics', { exact: true }).first().click();
  await view.getByRole('button', { name: /operations on.*checkout/i }).click();
  await view
    .getByRole('button', { name: /npm test -- checkout/ })
    .last()
    .click();
  await expect(view.getByRole('button', { name: 'Step', exact: true })).not.toHaveCount(0);
  await settled(page.locator('body'));
  return view;
}

for (const [hand, use] of Object.entries({
  'a mouse': {},
  'a finger': { viewport: { width: 393, height: 800 }, hasTouch: true, isMobile: true },
}))
  test.describe(`with ${hand}`, () => {
    test.use(use);

    test('nothing in Context lies over its neighbour', async ({ page, request }) => {
      await configure(request, { attempts: [STEPS] });
      expect(await overlaps(await openContext(page))).toEqual([]);
    });

    test('nothing in Trajectory does, nor in the details of a step and a run', async ({
      page,
      request,
    }) => {
      await configure(request, { attempts: [STEPS] });
      await openTrajectory(page);
      const steps = page.getByRole('region', { name: 'Trajectory', exact: true });
      const run = steps.getByRole('button', { name: /^Run details/ });
      await expect(run).toBeVisible();
      expect(await overlaps(steps)).toEqual([]);
      if (hand === 'a finger') {
        expect(await small(steps)).toEqual([]);
        await steps.getByRole('button', { name: 'Execution overview' }).click();
        const fold = steps.getByRole('button', { name: 'Execution overview', expanded: true });
        expect((await fold.boundingBox())!.height).toBeGreaterThanOrEqual(44);
        await fold.click();
        await settled(page.locator('body'));
      }
      await steps.locator('[data-list-row]').filter({ hasText: 'None left' }).first().click();
      const step = page.getByRole('tabpanel', { name: 'Summary' });
      await expect(step.getByRole('button', { name: 'Open tab' }).first()).toBeVisible();
      await settled(page.locator('body'));
      expect(await overlaps(step)).toEqual([]);
      await page.getByRole('button', { name: 'Close details' }).click();
      await run.click();
      const overview = page.getByRole('tabpanel', { name: 'Overview' });
      await expect(overview.getByRole('button', { name: /current Git diff/ })).toBeVisible();
      await settled(page.locator('body'));
      expect(await overlaps(overview)).toEqual([]);
    });
  });

test.describe('signed out, with a finger', () => {
  test.use({
    viewport: { width: 393, height: 800 },
    hasTouch: true,
    isMobile: true,
    storageState: NO_SESSION,
  });

  for (const locale of ['en', 'zh-CN'])
    for (const [path, extra] of [
      ['/login', 'provider'],
      ['/login', 'phone'],
      ['/signup', 'provider'],
      ['/forgot-password', null],
      ['/verify-email', null],
    ] as const)
      test(`each way on from ${path}${extra ? ` with a ${extra}` : ''} is 44px and covers nothing (${locale})`, async ({
        page,
      }) => {
        await page.addInitScript((to) => localStorage.setItem('agents.locale', to), locale);
        const offered = { sign_in_provider: { name: 'Example Identity' } };
        await routeSignedOut(page, {
          ...offered,
          provider_signup_enabled: true,
          phone: { enabled: extra === 'phone', default_country_code: '1' },
        });
        await page.route('**/api/v1/auth/config', (route) =>
          route.fulfill({ json: { signup_enabled: true, ...offered } }),
        );
        await page.route('**/api/v1/auth/accounts', (route) =>
          route.fulfill({ json: { accounts: [], max_accounts: 5 } }),
        );
        await page.goto(path);
        const form = page.locator('.account-form');
        await expect(form.getByRole('link').last()).toBeVisible();
        if (extra === 'provider')
          await expect(form.getByRole('button', { name: /Example Identity/ })).toBeVisible();
        if (extra === 'phone') {
          await form.getByRole('tab').last().tap();
          await expect(form.locator('#phone-login')).toBeVisible();
        }
        await settled(page.locator('body'));
        expect(await small(form)).toEqual([]);
        // The eye stands in its field.
        const eye = / and (Show password|显示密码)/;
        expect((await overlaps(form)).filter((pair) => !eye.test(pair))).toEqual([]);
      });
});

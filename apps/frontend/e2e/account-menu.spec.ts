import type { Page } from '@playwright/test';
import { holdParts } from './buildParts';
import { box, listButton, noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// What the account menu opens is downloaded once the page is idle, and a reader can be faster.

const account = (page: Page) =>
  page.locator('#agents-sidebar').getByRole('button', { name: /^Account menu/ });
const menu = (page: Page) => page.getByRole('menu', { name: 'Account menu', exact: true });

test.beforeEach(({ page }) =>
  page.addInitScript(() => localStorage.setItem('agents.locale', 'en')),
);
test.afterEach(noUnknownCalls);

for (const place of ['the sidebar', 'the task list of a phone'] as const) {
  const phone = place !== 'the sidebar';
  test.describe(`in ${place}`, () => {
    test.use({
      viewport: phone ? { width: 390, height: 720 } : { width: 1440, height: 900 },
      isMobile: phone,
      hasTouch: phone,
    });

    async function open(page: Page) {
      await page.goto('/source');
      await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
      if (phone) await listButton(page).tap();
      await expect(account(page)).toBeVisible();
      await settled(page.locator('body'));
    }
    const press = (page: Page) => (phone ? account(page).tap() : account(page).click());

    test('a press before its code is there opens it whole as the code comes', async ({ page }) => {
      const parts = await holdParts(page, ['AccountMenuPanel']);
      await open(page);
      const button = await box(account(page));
      await press(page);
      await expect.poll(parts.caught).toBeGreaterThan(0);
      await expect(page.getByRole('menu')).toHaveCount(0);
      await expect(account(page)).toHaveAttribute('aria-expanded', 'false');
      parts.release();
      await expect(menu(page)).toBeFocused();
      await expect(menu(page).getByRole('menuitem', { name: 'Log out' })).toBeVisible();
      expect(await box(account(page))).toEqual(button);
      await press(page);
      await expect(menu(page)).toBeHidden();
    });

    test('a press after a failed download asks for it again', async ({ page }) => {
      const parts = await holdParts(page, ['AccountMenuPanel']);
      parts.refuse(true);
      await open(page);
      // The page's own download: one that came later would open the menu without a second press.
      await parts.refusal;
      const failure = page.getByText('This part could not be loaded.');
      await press(page);
      await expect(failure).toBeVisible();
      // Said once, however often it fails.
      const refused = page.waitForEvent('requestfailed');
      await press(page);
      await refused;
      await page.waitForTimeout(300);
      expect(await failure.count()).toBe(1);
      await expect(page.getByRole('menu')).toHaveCount(0);
      parts.refuse(false);
      parts.release();
      await press(page);
      await expect(menu(page)).toBeFocused();
    });
  });
}

test('opened with a key before its code is there, it takes focus on the row that the key asks for', async ({
  page,
}) => {
  const parts = await holdParts(page, ['AccountMenuPanel']);
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await account(page).press('ArrowUp');
  await expect.poll(parts.caught).toBeGreaterThan(0);
  await expect(account(page)).toBeFocused();
  parts.release();
  await expect(menu(page).getByRole('menuitem', { name: 'Log out' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(account(page)).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(menu(page).getByRole('menuitem', { name: 'My settings' })).toBeFocused();
});

for (const [how, leave] of [
  ['presses something else', (page: Page) => page.getByLabel('Add a follow-up').click()],
  ['tabs on', (page: Page) => page.keyboard.press('Shift+Tab')],
  ['presses Escape', (page: Page) => page.keyboard.press('Escape')],
] as const) {
  test(`stays closed for a reader who ${how} before its code is there`, async ({ page }) => {
    const parts = await holdParts(page, ['AccountMenuPanel']);
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
    await account(page).press('Enter');
    await expect.poll(parts.caught).toBeGreaterThan(0);
    await leave(page);
    const focused = await page.evaluateHandle(() => document.activeElement);
    const arrived = page.waitForResponse((response) =>
      /\/_next\/static\/chunks\//.test(response.url()),
    );
    parts.release();
    await arrived;
    await page.waitForTimeout(300);
    await expect(page.getByRole('menu')).toHaveCount(0);
    expect(await focused.evaluate((element) => element === document.activeElement)).toBe(true);
    // The code is there now.
    await account(page).click();
    await expect(menu(page)).toBeFocused();
  });
}

import type { Page } from '@playwright/test';
import { heldAdministrator } from './adminPages';
import { settled } from './motion';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

// What one setting was before, in a drawer over the settings.

let server: SettingsServer;

test.beforeEach(async ({ page }) => {
  const { answer } = await heldAdministrator(page, 'few');
  for (const read of ['queue', 'hosts', 'servers', 'audit'] as const) await answer(read);
  server = new SettingsServer();
  server.changeElsewhere(
    { 'site.app_name': 'Course Agent' },
    'application',
    'For the autumn course',
  );
  server.changeElsewhere({ 'site.app_name': 'Lab Agent', 'site.org_name': 'Example Lab' });
  await server.route(page);
});

const nameField = (page: Page) => page.getByRole('textbox', { name: 'Service name' });
const organization = (page: Page) => page.getByRole('textbox', { name: 'Organization name' });
const bar = (page: Page) => page.getByRole('region', { name: 'Unsaved changes' });
const drawer = (page: Page) => page.getByRole('dialog', { name: 'Service name', exact: true });
const about = (page: Page) => page.getByRole('button', { name: 'About Service name' });

async function openHistory(page: Page) {
  await about(page).click();
  const notes = page.getByRole('dialog', { name: 'About Service name' });
  await expect(notes).toContainText('by Ada Marsh');
  await notes.getByRole('button', { name: 'History' }).click();
  await expect(drawer(page).getByRole('listitem')).toHaveCount(3);
  await settled(drawer(page));
}

for (const width of [1440, 390])
  test(`an earlier value comes back as an unsaved change at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/admin/settings/general');
    await organization(page).fill('Another Lab');
    await openHistory(page);
    await expect(drawer(page).getByRole('listitem').first()).toContainText('Lab AgentIn use');
    await page.screenshot({ path: testInfo.outputPath('history.png') });

    // Back closes the drawer and nothing else.
    await page.goBack();
    await expect(drawer(page)).toBeHidden();
    await expect(about(page)).toBeFocused();
    await expect(page).toHaveURL(/\/admin\/settings\/general$/);
    await expect(organization(page)).toHaveValue('Another Lab');
    await expect(page.getByRole('dialog')).toHaveCount(0);

    await openHistory(page);
    await drawer(page).getByRole('button', { name: 'Use again' }).first().click();
    await expect(drawer(page)).toBeHidden();
    await expect(nameField(page)).toHaveValue('Course Agent');
    await expect(nameField(page)).toBeFocused();
    await expect(bar(page)).toContainText('2 unsaved changes');
    expect(server.saved).toEqual([]);
  });

test('its rows in the Audit log ask about unsaved changes first', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin/settings/general');
  await organization(page).fill('Another Lab');
  await openHistory(page);
  const link = drawer(page).getByRole('link', { name: 'Open in Audit log' });
  await link.click();
  const question = page.getByRole('dialog', { name: 'Leave without saving?' });
  await question.getByRole('button', { name: 'Stay' }).click();
  await expect(question).toBeHidden();
  await expect(organization(page)).toHaveValue('Another Lab');
  await link.click();
  await question.getByRole('button', { name: 'Leave' }).click();
  await expect(page).toHaveURL(
    '/admin/audit?document=application&setting=site.app_name&actors=all',
  );
  await expect(page.getByRole('button', { name: 'Remove the filter Setting' })).toBeVisible();
  // One press leads back to the settings, not to the drawer that was open over them.
  await page.goBack();
  await expect(page).toHaveURL(/\/admin\/settings\/general$/);
  await expect(nameField(page)).toHaveValue('Lab Agent');
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('the notice of a save stands beside the drawer, not over its Close', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin/settings/general');
  await organization(page).fill('Another Lab');
  await bar(page).getByRole('button', { name: 'Review' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click();
  const toast = page.locator('[data-toasts] .ui-toast');
  await expect(toast).toContainText('1 setting saved');
  await openHistory(page);
  await settled(page.locator('[data-toasts]'));
  const [over, beside] = [await drawer(page).boundingBox(), await toast.boundingBox()];
  expect(beside!.x + beside!.width).toBeLessThanOrEqual(over!.x);
  await drawer(page).getByRole('button', { name: 'Close' }).click();
  await expect(drawer(page)).toBeHidden();
  await expect(toast).toBeVisible();
});

test('nothing in the drawer moves when the values arrive', async ({ page }) => {
  // A date of another year is longer.
  await page.clock.setFixedTime(new Date('2026-12-30T12:00:00Z'));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin/settings/general');
  await expect(nameField(page)).toHaveValue('Lab Agent');
  const answers: (() => Promise<void>)[] = [];
  await page.route('**/configuration/history?*key=*', (route) => {
    answers.push(() => route.fallback());
  });
  await about(page).click();
  const notes = page.getByRole('dialog', { name: 'About Service name' });
  await settled(notes);
  const [box, wait] = [await notes.boundingBox(), notes.getByText('Loading…')];
  await expect(wait).toBeAttached();
  // The words can stand there before the request has reached the route.
  await expect.poll(() => answers.length).toBe(1);
  await answers.shift()!();
  await expect(notes).toContainText('by Ada Marsh');
  expect(await notes.boundingBox()).toEqual(box);

  await notes.getByRole('button', { name: 'History' }).click();
  const title = drawer(page).getByRole('heading', { name: 'Service name' });
  await expect.poll(() => answers.length).toBe(1);
  await settled(drawer(page));
  const before = await title.boundingBox();
  const bones = await drawer(page).locator('[class*="animate-pulse"]').first().boundingBox();
  await answers.shift()!();
  const first = drawer(page).getByRole('listitem').first();
  await expect(first).toContainText('Lab Agent');
  expect(await title.boundingBox()).toEqual(before);
  const row = (await first.boundingBox())!;
  expect(bones!.y).toBeGreaterThan(row.y);
  expect(bones!.y).toBeLessThan(row.y + row.height);
});

test('it and the page follow what somebody else saves meanwhile', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin/settings/general');
  await expect(nameField(page)).toHaveValue('Lab Agent');
  server.changeElsewhere({ 'site.app_name': 'Their Agent' });
  await about(page).click();
  await page
    .getByRole('dialog', { name: 'About Service name' })
    .getByRole('button', { name: 'History' })
    .click();
  const values = drawer(page).getByRole('listitem');
  await expect(values.first()).toContainText('Their AgentIn use');
  // What the page had is an earlier value now, and comes back as a change of the new one.
  await expect(nameField(page)).toHaveValue('Their Agent');
  await values.nth(1).getByRole('button', { name: 'Use again' }).click();
  await expect(drawer(page)).toBeHidden();
  await expect(nameField(page)).toHaveValue('Lab Agent');
  await expect(bar(page)).toContainText('1 unsaved change');
});

test.describe('under a finger', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('every control of the drawer has 44px, and none lies over another', async ({ page }) => {
    const terms = 'Be kind to the people you share the service with. '.repeat(12);
    for (const text of [terms, `${terms}Ask first.`, 'Be kind.'])
      server.changeElsewhere({ 'accounts.terms_text': text });
    await page.goto('/admin/settings/sign-in');
    await page.getByRole('button', { name: 'About Terms text' }).click();
    await page
      .getByRole('dialog', { name: 'About Terms text' })
      .getByRole('button', { name: 'History' })
      .click();
    const history = page.getByRole('dialog', { name: 'Terms text', exact: true });
    await expect(history.getByRole('listitem')).toHaveCount(4);
    await expect(history.getByRole('button', { name: 'Show all' })).toHaveCount(2);
    await settled(history);
    const controls = history.locator('li :is(a, button), li ~ a, ul ~ a');
    const boxes = await controls.evaluateAll((all) =>
      all.map((one) => {
        const { left, right, top, bottom } = one.getBoundingClientRect();
        const name = one.getAttribute('aria-label') ?? one.textContent;
        return { name, left, right, top, bottom };
      }),
    );
    expect(boxes.filter(({ name }) => name === 'Ada Marsh')).toHaveLength(3);
    for (const [at, box] of boxes.entries()) {
      expect(box.bottom - box.top, box.name!).toBeGreaterThanOrEqual(43.9);
      const over = boxes
        .slice(at + 1)
        .filter(
          (other) =>
            Math.min(box.right, other.right) - Math.max(box.left, other.left) > 0.5 &&
            Math.min(box.bottom, other.bottom) - Math.max(box.top, other.top) > 0.5,
        );
      expect(over, box.name!).toEqual([]);
    }
  });
});

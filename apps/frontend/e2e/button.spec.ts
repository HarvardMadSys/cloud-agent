import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { configure, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { routeSettings } from './settingsFixtures';

test.afterEach(noUnknownCalls);

test('while a task is deleted, the pressed button keeps its colour and Cancel greys', async ({
  page,
}) => {
  await page.route('**/api/v1/agent/sessions/delete', () => {}); // Never answered.
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const sidebar = page.locator('#agents-sidebar');
  await sidebar.getByRole('link', { name: 'Other conversation', exact: true }).hover();
  await sidebar
    .getByRole('button', { name: 'More actions for Other conversation', exact: true })
    .click();
  await page.getByRole('menuitem', { name: 'Permanently delete…', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Permanently delete this task?' });
  const cancel = dialog.getByRole('button', { name: 'Cancel', exact: true });
  const remove = dialog.getByRole('button', { name: 'Permanently delete 1 task', exact: true });
  await expect(cancel).toHaveCSS('opacity', '1');
  const red = await remove.evaluate((button) => getComputedStyle(button).backgroundColor);

  await remove.click();
  const deleting = dialog.getByRole('button', { name: 'Deleting…', exact: true });
  await expect(deleting).toBeFocused();
  await expect(deleting).toHaveCSS('background-color', red);
  await expect(cancel).toHaveCSS('opacity', '0.5');
});

test('Enter in a field sends nothing more while its form’s button waits', async ({ page }) => {
  await routeSettings(page);
  let sent = 0;
  await page.route('**/api/v1/agent/memories**', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    sent += 1; // Never answered.
  });
  await page.goto('/settings/memory');
  const field = page.getByRole('textbox', { name: 'New memory', exact: true });
  await field.fill('Tests run with pnpm.');
  await field.press('Enter');
  const add = page
    .locator('form', { has: field })
    .getByRole('button', { name: 'Add', exact: true });
  await expect(add).toHaveAttribute('aria-disabled', 'true');
  await expect(field).toBeFocused();
  await field.press('Enter');
  await field.press('Enter');
  await expect(field).toHaveValue('Tests run with pnpm.');
  await expect(page).toHaveURL(/\/settings\/memory$/);
  expect(sent).toBe(1);
});

/** Once its colours and its size have stopped changing. */
async function settled(button: Locator, ...properties: string[]) {
  return button.evaluate(async (element, names) => {
    await Promise.allSettled(element.getAnimations().map((animation) => animation.finished));
    const style = getComputedStyle(element);
    return names.map((name) => style.getPropertyValue(name));
  }, properties);
}

/** A stopped run, with Retry to press and Watch PR held, and an icon button. */
async function stoppedRun(page: Page, request: APIRequestContext) {
  const pullRequest = { published_pr_url: 'https://github.com/fixture/repository/pull/1' };
  await configure(request, { jobs: { source: { state: 'cancelled', ...pullRequest } } });
  await page.goto('/source');
  const transcript = page.getByRole('region', { name: 'Task progress' });
  const retry = transcript.getByRole('button', { name: 'Retry', exact: true });
  const watch = transcript.getByRole('button', { name: 'Watch PR and merge' });
  await expect(retry).toBeEnabled();
  await expect(watch).toBeDisabled();
  return { retry, watch, icon: page.locator('button.ui-icon-button.ui-button-held').first() };
}

/** As `Button` and `IconButton` mark it while something else has to end first. */
const hold = (button: Locator) =>
  button.evaluate((element) => {
    element.classList.add('ui-button-held');
    element.setAttribute('aria-disabled', 'true');
  });

test('a held button does not give way under a press', async ({ page, request }) => {
  const { retry, watch, icon } = await stoppedRun(page, request);
  const pressed = async (button: Locator, ...properties: string[]) => {
    await button.hover({ force: true });
    await page.mouse.down();
    await expect(button.and(page.locator(':active'))).toHaveCount(1);
    const style = await settled(button, ...properties);
    // Let go beside it, so that nothing is pressed.
    await page.mouse.move(0, 0);
    await page.mouse.up();
    return style;
  };
  for (const button of [retry, icon])
    expect(await pressed(button, 'transform')).not.toEqual(['none']);
  await hold(icon);
  for (const button of [watch, icon]) expect(await pressed(button, 'transform')).toEqual(['none']);

  // Without motion a press is a tint.
  await page.emulateMedia({ reducedMotion: 'reduce' });
  expect(await pressed(icon, 'background-image')).toEqual(['none']);
});

test.describe('with forced colours', () => {
  test.use({ forcedColors: 'active' });

  test('a held button has the grey of a disabled one', async ({ page, request }) => {
    const { retry, watch, icon } = await stoppedRun(page, request);
    for (const button of [retry, watch, icon]) {
      const inks = () => settled(button, 'color', 'border-top-color');
      await button.evaluate((element) => element.setAttribute('aria-disabled', 'false'));
      const ready = await inks();
      await hold(button);
      const held = await inks();
      expect(held).not.toEqual(ready);
      await button.evaluate((element) => {
        element.setAttribute('aria-disabled', 'false');
        element.toggleAttribute('disabled', true);
      });
      expect(await inks()).toEqual(held);
    }
  });
});

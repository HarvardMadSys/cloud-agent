import { type Page } from '@playwright/test';
import { account, computeDefaults, heldAdministrator, readsOf, type Read } from './adminPages';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

// Ctrl K in the console: what it opens, how it is left, and that later answers move no row.

const READS = [
  ...new Set<Read>([
    ...readsOf('/admin'),
    ...readsOf('/admin/settings'),
    ...readsOf('/admin/users'),
    'found',
  ]),
];

/** An administrator whose reads all answer, but for `held`. Returns what lets one of those go. */
async function administrator(page: Page, held: Read[] = []) {
  const { answer } = await heldAdministrator(page, 'few');
  for (const read of READS) if (!held.includes(read)) await answer(read);
  if (!held.includes('configuration')) await new SettingsServer().route(page);
  return answer;
}

test.afterEach(noUnknownCalls);

const dialog = (page: Page) => page.getByRole('dialog', { name: 'Search', exact: true });
const field = (page: Page) => dialog(page).getByRole('combobox');
const option = (page: Page, name: string | RegExp) => page.getByRole('option', { name });
const setting = (page: Page, key: string) => page.locator(`[data-setting$="/${key}"]`);

/** Opens the search with the keys, once the page listens to them. */
async function search(page: Page, words: string) {
  await expect(async () => {
    await page.keyboard.press('ControlOrMeta+k');
    await expect(field(page)).toBeFocused({ timeout: 500 });
  }).toPass();
  await page.keyboard.type(words);
}

test('the keys lead to a page, and Escape back to where the reader was', async ({ page }) => {
  await administrator(page);
  await page.goto('/admin');
  const pages = page.getByRole('navigation', { name: 'Admin sections' }).getByRole('link');
  // The list is drawn once the page knows who reads it. This is its last link.
  await expect(pages.filter({ hasText: 'Database' })).toBeVisible();
  const names = await pages.allTextContents();
  await search(page, '');
  await expect(page.getByRole('option')).toHaveText(names.map((name) => new RegExp(`^${name}`)));
  await page.keyboard.press('Escape');
  await expect(dialog(page)).toBeHidden();

  const button = page.getByRole('button', { name: 'Search', exact: true });
  await button.click();
  await expect(field(page)).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(button).toBeFocused();

  await search(page, 'people');
  await expect(option(page, 'Users')).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/admin\/users$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Users' })).toBeVisible();
  await expect(dialog(page)).toBeHidden();
});

test('a setting opens at its row, from another page and from the settings themselves', async ({
  page,
}) => {
  await administrator(page);
  await page.goto('/admin');
  await search(page, 'application name');
  await expect(option(page, /^Service name was Application name/)).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/admin\/settings\/general#site\.app_name$/);
  await expect(setting(page, 'site.app_name').getByRole('textbox')).toBeFocused();

  // The settings draw all their subjects from one answer, and move between them by themselves.
  await search(page, 'mcp request');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/admin\/settings\/integrations#mcp_request_timeout_s$/);
  const row = setting(page, 'mcp_request_timeout_s');
  await expect(row.getByRole('textbox')).toBeFocused();
  await expect(row).toBeInViewport();

  // To the same one again, which the address already names.
  await page.locator('h1').click();
  await search(page, 'mcp request');
  await page.keyboard.press('Enter');
  await expect(row.getByRole('textbox')).toBeFocused();
});

test('a change that is not saved stays on the way to another setting, and is asked for on the way out', async ({
  page,
}) => {
  await administrator(page);
  await page.goto('/admin/settings/general');
  await setting(page, 'site.app_name').getByRole('textbox').fill('Lab agent');
  await expect(page.getByRole('region', { name: 'Unsaved changes' })).toBeVisible();

  await search(page, 'mcp request');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/#mcp_request_timeout_s$/);
  await expect(page.getByRole('region', { name: 'Unsaved changes' })).toBeVisible();

  await search(page, 'servers');
  await page.keyboard.press('Enter');
  const question = page.getByRole('dialog', { name: 'Leave without saving?' });
  await expect(question).toContainText('Service name');
  await question.getByRole('button', { name: 'Stay' }).click();
  await expect(question).toBeHidden();
  // The search is still there with what was typed.
  await expect(field(page)).toBeFocused();
  await expect(field(page)).toHaveValue('servers');
  await expect(page).toHaveURL(/\/admin\/settings\/integrations/);

  await page.keyboard.press('Enter');
  await question.getByRole('button', { name: 'Leave' }).click();
  await expect(page).toHaveURL(/\/admin\/servers$/);
  await expect(dialog(page)).toBeHidden();
});

test('a section of the settings comes on screen from the page it is on, and takes the focus', async ({
  page,
}) => {
  const answer = await administrator(page);
  await answer('providers');
  await answer('connections');
  await page.setViewportSize({ width: 1440, height: 600 });
  await page.goto('/admin/settings/servers');
  const heading = (name: string) => page.getByRole('heading', { name, exact: true });
  const chameleon = heading('Chameleon defaults');
  await expect(heading('SSH key')).toBeInViewport();
  await expect(chameleon).not.toBeInViewport();

  await search(page, 'chameleon defaults');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/#compute-setting-chameleon$/);
  await expect(chameleon).toBeInViewport();
  await expect(chameleon).toBeFocused();

  // Find a setting leads there in the same way.
  const cloudLab = heading('CloudLab defaults');
  await page.getByRole('searchbox', { name: 'Find a setting' }).fill('cloudlab defaults');
  await page.getByRole('link', { name: 'CloudLab defaults', exact: true }).click();
  await expect(cloudLab).toBeInViewport();
  await expect(cloudLab).toBeFocused();
});

test('a setting that has a form is found by its name, and opens there', async ({ page }) => {
  const answer = await administrator(page);
  await answer('providers');
  await answer('connections');
  await computeDefaults(page);
  await page.goto('/admin');
  await search(page, 'template name');
  await expect(option(page, /^Template name.*Servers settings › CloudLab/)).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/admin\/settings\/servers#cloudlab\.profile_name$/);
  const control = page.getByRole('textbox', { name: 'Template name' });
  await expect(control).toBeFocused();
  await expect(control).toBeInViewport();

  // Find a setting shows it as a link beside the settings that have rows. Auto-scaling has one too.
  await page.getByRole('searchbox', { name: 'Find a setting' }).fill('template project');
  const found = page.getByRole('link', { name: 'Template project' });
  await expect(found).toHaveCount(2);
  await found.and(page.locator('[href*="/settings/servers#"]')).click();
  await expect(page.getByRole('textbox', { name: 'Template project' })).toBeFocused();
});

test('a move in the settings puts the focus on the heading of the page it leads to', async ({
  page,
}) => {
  await administrator(page);
  await page.goto('/admin/settings/general');
  const find = page.getByRole('searchbox', { name: 'Find a setting' });
  const heading = (level: number, name: string) => page.getByRole('heading', { level, name });
  await expect(setting(page, 'site.app_name')).toBeVisible();
  await search(page, 'tasks settings');
  await page.keyboard.press('Enter');
  await expect(heading(2, 'Tasks')).toBeFocused();

  // From the field too, which has the focus again after an Escape.
  await find.focus();
  await search(page, 'general settings');
  await page.keyboard.press('Escape');
  await expect(find).toBeFocused();
  await search(page, 'general settings');
  await page.keyboard.press('Enter');
  await expect(heading(2, 'General')).toBeFocused();

  // To the page that is on screen, and to the one of all settings.
  await find.focus();
  await search(page, 'general settings');
  await page.keyboard.press('Enter');
  await expect(heading(2, 'General')).toBeFocused();
  await search(page, 'settings');
  await page.keyboard.press('Home');
  await expect(option(page, /^Settings/).first()).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/admin\/settings$/);
  await expect(heading(1, 'Settings')).toBeFocused();
});

test('Ctrl Enter opens a result in another tab', async ({ page, context }) => {
  await administrator(page);
  await page.goto('/admin');
  await search(page, 'audit log');
  const opened = context.waitForEvent('page');
  await page.keyboard.press('ControlOrMeta+Enter');
  const tab = await opened;
  await expect.poll(() => new URL(tab.url()).pathname).toBe('/admin/audit');
  await tab.close();
  await expect(page).toHaveURL(/\/admin$/);
  await expect(field(page)).toHaveValue('audit log');
});

test('what answers later stands under what is there, and moves none of it', async ({ page }) => {
  const answer = await administrator(page, ['servers', 'found', 'configuration']);
  await page.goto('/admin/audit');
  await search(page, 'se');
  const groups = page.getByRole('listbox').getByRole('group');
  await expect(groups).toHaveCount(1);
  const places = () =>
    page
      .getByRole('option')
      .evaluateAll((all) =>
        all.map((one) => [one.textContent, Math.round(one.getBoundingClientRect().y)] as const),
      );
  // The dialog has come to rest.
  await expect.poll(() => dialog(page).evaluate((one) => one.getAnimations().length)).toBe(0);
  let before = await places();
  for (const [index, read] of (['found', 'configuration', 'servers'] as Read[]).entries()) {
    await answer(read);
    if (read !== 'servers') await expect(groups).toHaveCount(index + 2);
    const now = await places();
    expect(now.slice(0, before.length)).toEqual(before);
    before = now;
  }
  await expect(groups.first()).toContainText('Pages');
  await expect(groups.nth(1)).toContainText('Users');
  await expect(groups.nth(2)).toContainText('Settings');
});

test('a user found by name opens on their page', async ({ page }) => {
  await administrator(page);
  await page.goto('/admin');
  await search(page, 'researcher');
  const row = option(page, /^Researcher 0/);
  await expect(row).toContainText('researcher-0@example.test');
  await row.click();
  await expect(page).toHaveURL(new RegExp(`/admin/users/${account(0).id}$`));
});

test('an Enter before the users are there opens the first of them', async ({ page }) => {
  const answer = await administrator(page, ['found']);
  await page.goto('/admin');
  await search(page, 'researcher');
  await page.keyboard.press('Enter');
  await expect(dialog(page)).toContainText('Searching…');
  await expect(page).toHaveURL(/\/admin$/);
  await answer('found');
  await expect(page).toHaveURL(new RegExp(`/admin/users/${account(0).id}$`));
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('the state of a user is whole, and more than six lead to Users', async ({ page }) => {
    await administrator(page, ['found']);
    const long = `${'long.'.repeat(12)}@example.test`;
    const suspended = {
      ...account(0),
      status: 'suspended',
      identity: { ...account(0).identity, label: long },
    };
    const accounts = [suspended, ...Array.from({ length: 6 }, (_, at) => account(at + 1))];
    await page.route('**/api/v1/admin/accounts/lookup?q=*', (route) =>
      route.fulfill({ json: { accounts } }),
    );
    await page.goto('/admin');
    await search(page, 'research');
    const row = option(page, /Suspended$/);
    const state = (await row.getByText('Suspended').boundingBox())!;
    const box = (await row.boundingBox())!;
    expect(state.x + state.width).toBeLessThanOrEqual(box.x + box.width);
    expect(await row.evaluate((one) => one.scrollWidth <= one.clientWidth)).toBe(true);
    // With larger text it goes to a line of its own, and the email keeps more than a letter.
    await page.addStyleTag({ content: 'html { font-size: 200% }' });
    const email = (await row.getByText(long).boundingBox())!;
    const under = (await row.getByText('Suspended').boundingBox())!;
    expect(email.width).toBeGreaterThan(100);
    expect(under.y).toBeGreaterThanOrEqual(email.y + email.height);
    expect(await row.evaluate((one) => one.scrollWidth <= one.clientWidth)).toBe(true);
    await page.addStyleTag({ content: 'html { font-size: 100% !important }' });

    await option(page, 'More in Users').tap();
    await expect(page).toHaveURL(/\/admin\/users\?q=research$/);
    await expect(page.getByRole('searchbox').first()).toHaveValue('research');
  });

  test('the button in the drawer opens it over the page, under a finger', async ({ page }) => {
    await administrator(page);
    await page.goto('/admin/settings/general');
    const menu = page.locator('#agents-sidebar-toggle');
    const open = async () => {
      await menu.tap();
      const button = page.getByRole('button', { name: 'Search', exact: true });
      expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      await expect(button.locator('kbd')).toBeHidden();
      await button.tap();
      await expect(field(page)).toBeFocused();
      await expect(page.locator('#agents-sidebar')).toHaveCount(0);
    };
    await expect(setting(page, 'site.app_name')).toBeVisible();
    await open();
    await expect.poll(() => dialog(page).evaluate((one) => one.getAnimations().length)).toBe(0);
    const box = (await dialog(page).boundingBox())!;
    expect([box.x, box.y, box.width]).toEqual([8, 8, 374]);
    for (const { height } of await page
      .getByRole('option')
      .evaluateAll((all) => all.map((one) => ({ height: one.getBoundingClientRect().height }))))
      expect(height).toBeGreaterThanOrEqual(44);
    // Outside it, back to the page with its menu.
    await page.touchscreen.tap(195, 830);
    await expect(dialog(page)).toBeHidden();
    await expect(menu).toBeFocused();

    // A setting of the page on screen: the drawer does not stay over it.
    await open();
    await field(page).fill('application name');
    await option(page, /^Service name/).tap();
    await expect(setting(page, 'site.app_name').getByRole('textbox')).toBeFocused();
    await expect(page.locator('#agents-sidebar')).toHaveCount(0);
  });
});

import { type Locator, type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { heldAdministrator } from './adminPages';
import { settled } from './motion';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

// Settings are edited where they stand, reviewed together and saved once.

let server: SettingsServer;

test.beforeEach(async ({ page }) => {
  const { answer } = await heldAdministrator(page, 'few');
  for (const read of ['queue', 'configuration', 'hosts', 'servers'] as const) await answer(read);
  server = new SettingsServer();
  await server.route(page);
});

test.afterEach(noUnknownCalls);

const nameField = (page: Page) => page.getByRole('textbox', { name: 'Service name' });
const row = (page: Page, key: string) => page.locator(`[data-setting$="/${key}"]`);
const bar = (page: Page) => page.getByRole('region', { name: 'Unsaved changes' });
const review = (page: Page) => bar(page).getByRole('button', { name: 'Review' });

/** Follows the link to a subject, beside the settings or, on a phone, on the page before them. */
async function openSubject(page: Page, title: string) {
  const main = page.locator('#agents-workspace');
  const link = main.getByRole('link', { name: title }).filter({ visible: true }).first();
  const back = main.getByRole('link', { name: 'Settings' });
  await expect(link.or(back).first()).toBeVisible();
  if (!(await link.isVisible())) await back.click();
  await link.click();
  await expect(main.getByRole('heading', { level: 2, name: title })).toBeVisible();
}

for (const width of [1440, 1024, 390])
  test(`settings of two subjects are reviewed, saved and undone together at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/admin/settings/general');
    await expect(bar(page)).toBeHidden();
    await nameField(page).fill('Lab Agent');
    await expect(row(page, 'site.app_name')).toContainText('Was Cloud Agent');
    await openSubject(page, 'Integrations');
    await expect(page).toHaveURL(/\/admin\/settings\/integrations$/);
    const client = row(page, 'github_app_id').getByRole('textbox');
    await client.fill('104233');
    await expect(bar(page)).toContainText('2 unsaved changes');
    await settled(bar(page));
    await expect(review(page)).toBeInViewport({ ratio: 1 });

    await review(page).click();
    const dialog = page.getByRole('dialog', { name: 'Review 2 changes' });
    await expect(dialog.getByRole('listitem')).toHaveCount(2);
    expect(server.saved).toEqual([]);
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText('2 settings saved')).toBeVisible();
    await expect(bar(page)).toBeHidden();

    await page.getByRole('button', { name: 'Undo', exact: true }).click();
    await expect(page.getByText('Changed back')).toBeVisible();
    await expect(client).toHaveValue('');
    expect(server.saved[0]).toEqual({ 'site.app_name': 'Lab Agent', github_app_id: '104233' });
    expect(server.valueOf('site.app_name')).toBe('Cloud Agent');
  });

test('the row keeps its height while a value is entered, refused and taken back', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin/settings/general');
  const height = async () => (await row(page, 'site.app_name').boundingBox())!.height;
  const name = async () => (await row(page, 'site.app_name').locator('label').boundingBox())!.y;
  const next = async () => (await row(page, 'site.org_name').boundingBox())!.y;
  await expect(nameField(page)).toHaveValue('Cloud Agent');
  expect(await height()).toBe(57);
  const below = await next();
  await nameField(page).fill('Lab Agent');
  expect(await height()).toBe(57);
  const beside = await name();

  server.refusal = { key: 'site.app_name', message: 'This name is taken.' };
  await review(page).click();
  const dialog = page.getByRole('dialog', { name: 'Review 1 change' });
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog.getByRole('alert')).toHaveText('This name is taken.');
  await expect(dialog.getByRole('button', { name: 'Save' })).toHaveAttribute(
    'aria-disabled',
    'true',
  );
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(nameField(page)).toBeFocused();
  await expect(row(page, 'site.app_name').getByRole('alert')).toHaveText('This name is taken.');
  expect(await height()).toBe(57);
  expect(await name()).toBe(beside);

  await page.getByRole('button', { name: 'Undo Service name' }).click();
  await expect(nameField(page)).toHaveValue('Cloud Agent');
  expect(await height()).toBe(57);
  expect(await next()).toBe(below);
});

for (const width of [1440, 390])
  test(`a refused switch has the reason under the whole row at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/admin/settings/sign-in');
    const key = 'sign_in_provider.approve_new_accounts';
    const name = row(page, key).locator('label');
    await row(page, key).getByRole('switch').click();
    const before = (await name.boundingBox())!;
    const message =
      'Sign-ups of this provider wait for an administrator until its domains are set.';
    server.refusal = { key, message };
    await review(page).click();
    const dialog = page.getByRole('dialog', { name: 'Review 1 change' });
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog.getByRole('alert')).toHaveText(message);
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(row(page, key).getByRole('alert')).toHaveText(message);
    expect((await name.boundingBox())!.width).toBe(before.width);
    expect((await row(page, key).boundingBox())!.height).toBeLessThan(110);
  });

test('only a value that somebody else changed too is asked about', async ({ page }) => {
  await page.goto('/admin/settings/general');
  await nameField(page).fill('Lab Agent');
  server.changeElsewhere({ 'site.org_name': 'Example Lab' });
  await review(page).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText('1 setting saved')).toBeVisible();
  await expect(dialog).toBeHidden();

  await nameField(page).fill('Mine');
  server.changeElsewhere({ 'site.app_name': 'Theirs' });
  await review(page).click();
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog.getByText(/^Ada Marsh changed this to Theirs, /)).toBeVisible();
  expect(server.saved).toEqual([{ 'site.app_name': 'Lab Agent' }]);
  await dialog.getByRole('button', { name: 'Keep mine' }).click();
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  expect(server.valueOf('site.app_name')).toBe('Mine');
});

test('leaving with unsaved changes asks first, by a link and by Back', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin/users');
  const sections = page.getByRole('navigation', { name: 'Admin sections' });
  await sections.getByRole('link', { name: 'Settings', exact: true }).click();
  await openSubject(page, 'General');
  await nameField(page).fill('Lab Agent');
  const question = page.getByRole('dialog', { name: 'Leave without saving?' });
  const stay = async () => {
    await expect(question).toContainText('1 change is not saved: Service name.');
    await question.getByRole('button', { name: 'Stay' }).click();
    await expect(question).toBeHidden();
    await expect(page).toHaveURL(/\/admin\/settings/);
  };
  await sections.getByRole('link', { name: 'Servers', exact: true }).click();
  await stay();
  await expect(nameField(page)).toHaveValue('Lab Agent');
  // The settings' own page keeps what is not saved, so this asks nothing.
  await page.evaluate(() => window.history.back());
  await expect(page).toHaveURL(/\/admin\/settings$/);
  await expect(bar(page)).toBeVisible();
  await page.evaluate(() => window.history.back());
  await stay();
  await page.evaluate(() => window.history.back());
  await question.getByRole('button', { name: 'Leave' }).click();
  await expect(page).toHaveURL(/\/admin\/users/);
  await expect(page.getByRole('heading', { name: 'Users', level: 1 })).toBeVisible();
  expect(server.saved).toEqual([]);
});

for (const width of [1440, 390])
  test(`tuning starts folded, and a link to a setting opens it at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/admin/settings/alerts');
    const setting = (key: string) => page.locator(`[id="setting-${key}"]`);
    await expect(setting('log_level')).toBeVisible();
    await expect(page.locator('#agents-workspace summary')).toHaveText([
      /All at default/,
      /All at default/,
    ]);
    await expect(setting('queue_alert_after_s')).toBeHidden();

    // An address from before the subjects, as a bookmark has it.
    await page.goto('/admin/settings?tab=operations#application-setting-queue_alert_after_s');
    await expect(page).toHaveURL(/\/admin\/settings\/alerts#/);
    await expect(setting('queue_alert_after_s')).toBeFocused();
    await expect(setting('queue_alert_after_s')).toBeInViewport();
    await expect(setting('capacity_history_retention_s')).toBeHidden();
  });

test('every former tab leads to the subject that holds its settings', async ({ page }) => {
  for (const [tab, subject] of [
    ['general', 'general'],
    ['accounts', 'sign-in'],
    ['content', 'tasks'],
    ['operations', 'tasks'],
    ['models-category', 'models'],
    ['integrations', 'integrations'],
    ['compute', 'servers'],
    ['sandbox', 'sandboxes'],
  ]) {
    await page.goto(`/admin/settings?tab=${tab}`);
    await expect(page).toHaveURL(new RegExp(`/admin/settings/${subject}$`));
  }
  // The provided models and the agent versions have pages of their own, as
  // have the admin tokens and the cloud accounts.
  await page.goto('/admin/settings?tab=versions');
  await expect(page).toHaveURL(/\/admin\/agents\?tab=versions$/);
  await page.goto('/admin/settings?tab=models');
  await expect(page).toHaveURL(/\/admin\/models\?tab=models$/);
  await page.goto('/admin/settings?tab=admin-tokens');
  await expect(page).toHaveURL(/\/admin\/security\?tab=admin-tokens#admin-tokens$/);
  // The page takes the provider out of its address once it has opened the form.
  const adding = await page.request.get('/admin/settings?tab=compute&add=cloudlab', {
    maxRedirects: 0,
  });
  expect(adding.headers().location).toBe(
    '/admin/settings/servers/cloud-accounts?tab=compute&add=cloudlab',
  );
  // Sections of its forms, each at the setting that stands in its place.
  for (const [section, address, control] of [
    ['compute-setting-ssh-key', /\/servers#/, page.getByRole('combobox', { name: 'SSH key' })],
    ['cloudlab-setting-project', /\/servers#/, page.locator('[id="setting-cloudlab.project"]')],
    ['compute-setting-autoscaling', /\/auto-scaling#/, page.getByRole('switch')],
  ] as const) {
    await page.goto(`/admin/settings?tab=compute#${section}`);
    await expect(page).toHaveURL(address);
    await expect(control.first()).toBeFocused();
    await expect(control.first()).toBeInViewport();
  }
});

/** How much of the page's height, over the middle of `control`, a finger presses it at. */
const fingerHeight = (control: Locator) =>
  control.evaluate((element) => {
    element.scrollIntoView({ block: 'center' });
    const { left, width, top, height } = element.getBoundingClientRect();
    const at = (y: number) => element.contains(document.elementFromPoint(left + width / 2, y));
    const middle = Math.round(top + height / 2);
    let [from, to] = [middle, middle];
    while (at(from - 1)) from -= 1;
    while (at(to)) to += 1;
    return to - from;
  });

for (const width of [1440, 390])
  test(`long terms that cannot be changed here take a few lines at ${width}px`, async ({
    page,
  }) => {
    const value = Array.from({ length: 200 }, (_, at) => `${at + 1}. A term of service.`).join(
      '\n',
    );
    server = new SettingsServer({
      'application/accounts.terms_text': { value, read_only: 'Set by the files of the site' },
    });
    await server.route(page);
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/admin/settings/sign-in');
    const terms = row(page, 'accounts.terms_text');
    const height = () => terms.evaluate((element) => element.getBoundingClientRect().height);
    await expect(terms).toContainText('1. A term of service.');
    expect(await height()).toBeLessThan(200);
    await terms.getByRole('button', { name: 'Show all' }).click();
    expect(await height()).toBeGreaterThan(2000);
    await terms.getByRole('button', { name: 'Show less' }).click();
    expect(await height()).toBeLessThan(200);
  });

test.describe('with a finger', () => {
  test.use({ hasTouch: true, isMobile: true });

  test('what is pressed on a phone is 44px high and covered by nothing', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/admin/settings/general');
    const about = (name: string) => page.getByRole('button', { name: `About ${name}` });
    await expect(about('Web address')).toBeVisible();
    expect(await fingerHeight(about('Web address'))).toBeGreaterThanOrEqual(44);
    await nameField(page).fill('Lab');
    const undo = row(page, 'site.app_name').getByRole('button', { name: 'Undo Service name' });
    expect(await fingerHeight(undo)).toBeGreaterThanOrEqual(44);
    expect(await fingerHeight(about('Service name'))).toBeGreaterThanOrEqual(44);
    expect(await fingerHeight(nameField(page))).toBeGreaterThanOrEqual(44);
    await undo.click();

    await openSubject(page, 'Sign-in');
    const users = page.getByRole('link', { name: 'See all users' });
    expect(await fingerHeight(users)).toBeGreaterThanOrEqual(44);
    await page.getByRole('link', { name: 'Settings' }).filter({ visible: true }).last().click();
    const log = page.getByRole('link', { name: 'Audit log' });
    expect(await fingerHeight(log)).toBeGreaterThanOrEqual(44);

    await page.getByRole('searchbox', { name: 'Find a setting' }).fill('Service name');
    const place = row(page, 'site.app_name').getByRole('link', { name: 'General › Name' });
    expect(await fingerHeight(place)).toBeGreaterThanOrEqual(44);
    // The rest of it is the link's under it, and the whole of the icon is left.
    expect(await fingerHeight(about('Service name'))).toBeGreaterThanOrEqual(32);
  });
});

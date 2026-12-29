import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { heldAdministrator } from './adminPages';
import { settled } from './motion';
import { expect, test } from './network-change';

// Application settings are edited where they stand, reviewed together and saved once.

const DEFINITIONS = [
  { key: 'site.app_name', category: 'Appearance', label: 'Application name', kind: 'string' },
  { key: 'weather_enabled', category: 'Appearance', label: 'Weather', kind: 'boolean' },
  { key: 'log_level', category: 'Operations', label: 'Log level', kind: 'string' },
].map((definition) => ({
  ...definition,
  default: definition.kind === 'boolean' ? false : '',
  secret: false,
  description: `${definition.label}.`,
}));

type Values = Record<string, unknown>;

/** Today's settings endpoint: it saves only at the revision it is at. */
class SettingsServer {
  revision = 4;
  values: Values = { 'site.app_name': 'Cloud Agent', weather_enabled: false, log_level: 'INFO' };
  /** What was saved, in order. */
  saved: Values[] = [];
  /** Why the next save is refused, and at which setting. */
  refusal: { setting: string; message: string } | null = null;

  /** Another administrator saves `values`. */
  changeElsewhere(values: Values) {
    Object.assign(this.values, values);
    this.revision += 1;
  }

  answer() {
    return {
      revision: this.revision,
      definitions: DEFINITIONS,
      values: this.values,
      secret_configured: {},
      setup: { required: false, groups: [], bootstrap_missing: [] },
    };
  }

  async route(page: Page) {
    await page.route('**/api/admin/agent/settings', async (route) => {
      if (route.request().method() !== 'PUT') return route.fulfill({ json: this.answer() });
      const { settings, expected_revision } = route.request().postDataJSON() as {
        settings: Values;
        expected_revision: number;
      };
      const refuse = (status: number, message: string, setting?: string) =>
        route.fulfill({
          status,
          json: { detail: { error: { code: 'refused', message, setting } } },
        });
      if (expected_revision !== this.revision) return refuse(409, 'Settings changed. Reload.');
      if (this.refusal) {
        const { setting, message } = this.refusal;
        this.refusal = null;
        return refuse(422, message, setting);
      }
      this.saved.push(settings);
      this.changeElsewhere(settings);
      return route.fulfill({ json: this.answer() });
    });
  }
}

let server: SettingsServer;

test.beforeEach(async ({ page }) => {
  const { answer } = await heldAdministrator(page, 'few');
  for (const read of ['queue', 'hosts', 'archive'] as const) await answer(read);
  server = new SettingsServer();
  await server.route(page);
});

test.afterEach(noUnknownCalls);

const nameField = (page: Page) => page.getByRole('textbox', { name: 'Application name' });
const row = (page: Page, key: string) => page.locator(`[data-setting$="/${key}"]`);
const bar = (page: Page) => page.getByRole('region', { name: 'Unsaved changes' });
const review = (page: Page) => bar(page).getByRole('button', { name: 'Review' });

for (const width of [1440, 1024, 390])
  test(`settings of two tabs are reviewed, saved and undone together at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/admin/settings?tab=general');
    await expect(bar(page)).toBeHidden();
    await nameField(page).fill('Lab Agent');
    await expect(row(page, 'site.app_name')).toContainText('Was Cloud Agent');
    await page.getByRole('tab', { name: 'Operations' }).click();
    await page.getByRole('textbox', { name: 'Log level' }).fill('DEBUG');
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
    await expect(page.getByRole('textbox', { name: 'Log level' })).toHaveValue('INFO');
    expect(server.saved).toEqual([
      { 'site.app_name': 'Lab Agent', log_level: 'DEBUG' },
      { 'site.app_name': 'Cloud Agent', log_level: 'INFO' },
    ]);
  });

test('the row keeps its height while a value is entered, refused and taken back', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/admin/settings?tab=general');
  const height = async () => (await row(page, 'site.app_name').boundingBox())!.height;
  const name = async () => (await row(page, 'site.app_name').locator('label').boundingBox())!.y;
  const next = async () => (await row(page, 'weather_enabled').boundingBox())!.y;
  await expect(nameField(page)).toHaveValue('Cloud Agent');
  expect(await height()).toBe(57);
  const below = await next();
  await nameField(page).fill('Lab Agent');
  expect(await height()).toBe(57);
  const beside = await name();

  server.refusal = { setting: 'site.app_name', message: 'This name is taken.' };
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

  await page.getByRole('button', { name: 'Undo Application name' }).click();
  await expect(nameField(page)).toHaveValue('Cloud Agent');
  expect(await height()).toBe(57);
  expect(await next()).toBe(below);
});

test('only a value that somebody else changed too is asked about', async ({ page }) => {
  await page.goto('/admin/settings?tab=general');
  await nameField(page).fill('Lab Agent');
  server.changeElsewhere({ log_level: 'DEBUG' });
  await review(page).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText('1 setting saved')).toBeVisible();
  await expect(dialog).toBeHidden();

  await nameField(page).fill('Mine');
  server.changeElsewhere({ 'site.app_name': 'Theirs' });
  await review(page).click();
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog.getByText('This was changed to Theirs meanwhile.')).toBeVisible();
  expect(server.saved).toEqual([{ 'site.app_name': 'Lab Agent' }]);
  await dialog.getByRole('button', { name: 'Keep mine' }).click();
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  expect(server.values['site.app_name']).toBe('Mine');
});

test('leaving with unsaved changes asks first, by a link and by Back', async ({ page }) => {
  await page.goto('/admin/users');
  const sections = page.getByRole('navigation', { name: 'Admin sections' });
  await sections.getByRole('link', { name: 'Settings', exact: true }).click();
  await nameField(page).fill('Lab Agent');
  const question = page.getByRole('dialog', { name: 'Leave without saving?' });
  const stay = async () => {
    await expect(question).toContainText('1 change is not saved: Application name.');
    await question.getByRole('button', { name: 'Stay' }).click();
    await expect(question).toBeHidden();
    await expect(page).toHaveURL(/\/admin\/settings/);
    await expect(nameField(page)).toHaveValue('Lab Agent');
  };
  await sections.getByRole('link', { name: 'Servers', exact: true }).click();
  await stay();
  await page.evaluate(() => window.history.back());
  await stay();
  await page.evaluate(() => window.history.back());
  await question.getByRole('button', { name: 'Leave' }).click();
  await expect(page).toHaveURL(/\/admin\/users/);
  await expect(page.getByRole('heading', { name: 'Users', level: 1 })).toBeVisible();
  expect(server.saved).toEqual([]);
});

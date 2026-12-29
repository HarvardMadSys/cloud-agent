import { type Page, type Route } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

const settings = (revision: number, name: string, missing: string[]) => ({
  revision,
  definitions: [
    {
      key: 'site.app_name',
      category: 'Appearance',
      label: 'Application name',
      kind: 'string',
      default: '',
      secret: false,
      description: 'Name shown in the app.',
    },
  ],
  values: { 'site.app_name': name },
  secret_configured: {},
  setup: {
    required: missing.length > 0,
    groups: missing.map((label) => ({
      key: label,
      label,
      required: true,
      needs_setup: true,
      missing: [],
    })),
    bootstrap_missing: [],
  },
});

/** Every settings and queue read, in order, and what a settings read is answered with. */
let reads: string[] = [];
let answerSettings: (route: Route) => Promise<void>;
/** When a save is answered. */
let saving: Promise<void>;

test.beforeEach(async ({ page }) => {
  reads = [];
  saving = Promise.resolve();
  answerSettings = (route) => route.fulfill({ json: settings(1, 'Cloud Agent', ['Sign-in']) });
  await page.route('**/api/admin/**', (route) =>
    route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
  );
  await page.route('**/api/v1/admin/**', (route) =>
    route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
  );
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
  await page.route('**/api/admin/agent/queue-status', (route) => {
    reads.push('queue');
    return route.fulfill({ json: { alarm: 'queue_not_starting', queue: { queued: 1 } } });
  });
  await page.route('**/api/admin/agent/settings', async (route) => {
    if (route.request().method() !== 'PUT') {
      reads.push('settings');
      return answerSettings(route);
    }
    const { settings: changes } = route.request().postDataJSON() as {
      settings: Record<string, string>;
    };
    await saving;
    return route.fulfill({ json: settings(2, changes['site.app_name'], []) });
  });
});

test.afterEach(noUnknownCalls);

async function open(page: Page, section: string) {
  await page
    .getByRole('navigation', { name: 'Admin sections' })
    .getByRole('link', { name: section, exact: true })
    .click();
  await expect(page.getByRole('heading', { name: section, level: 1 })).toBeVisible();
}

const setupNotice = (page: Page) => page.getByText('Administrator setup required: Sign-in.');
const queueNotice = (page: Page) => page.getByText('Turns are not starting.');
/** The Overview has a line for each in the place of a notice. */
const setupLine = (page: Page) => page.getByText('Not set up: Sign-in');
const queueLine = (page: Page) => page.getByRole('link', { name: 'Open: Turns are not starting' });

test('five admin pages share one settings read and one queue read', async ({ page }) => {
  await page.goto('/admin');
  await expect(setupLine(page)).toBeVisible();
  await expect(queueLine(page)).toBeVisible();
  for (const section of ['Users', 'Usage', 'Servers', 'Activity']) {
    await open(page, section);
    // No read is sent, so what shows came with the page.
    await expect(setupNotice(page)).toBeVisible();
    await expect(queueNotice(page)).toBeVisible();
  }
  expect(reads.sort()).toEqual(['queue', 'settings']);
});

test('Settings opens on the shared answer, and a read that lands keeps the edit', async ({
  page,
}) => {
  await page.goto('/admin');
  await expect(setupLine(page)).toBeVisible();

  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  answerSettings = async (route) => {
    await held;
    await route.fulfill({ json: settings(1, 'Cloud Agent', ['Sign-in']) });
  };
  await open(page, 'Settings');
  await page.getByRole('button', { name: 'Edit Branding settings' }).click();
  const name = page.getByRole('textbox', { name: 'Application name' });
  await name.fill('Team Agent');
  await page.getByRole('button', { name: 'Review Branding changes' }).click();
  const apply = page.getByRole('dialog').getByRole('button', { name: 'Apply changes' });
  // The values under review are not yet known to be the current ones.
  await expect(apply).toBeDisabled();
  release();
  await expect(apply).toBeEnabled();
  await page.getByRole('button', { name: 'Back to editing' }).click();
  await expect(name).toHaveValue('Team Agent');

  await page.getByRole('button', { name: 'Review Branding changes' }).click();
  await apply.click();
  await expect(page.getByText('Branding settings saved.')).toBeVisible();
  const before = reads.filter((read) => read === 'settings').length;
  await open(page, 'Users');
  await expect(queueNotice(page)).toBeVisible();
  await expect(setupNotice(page)).toHaveCount(0);
  expect(reads.filter((read) => read === 'settings')).toHaveLength(before);
});

test('a save the page was left during shows once the server has made it', async ({ page }) => {
  await page.goto('/admin');
  await expect(setupLine(page)).toBeVisible();
  await open(page, 'Settings');
  await page.getByRole('button', { name: 'Edit Branding settings' }).click();
  await page.getByRole('textbox', { name: 'Application name' }).fill('Team Agent');
  await page.getByRole('button', { name: 'Review Branding changes' }).click();
  saving = new Promise(() => {});
  await page.getByRole('dialog').getByRole('button', { name: 'Apply changes' }).click();
  await expect(page.getByRole('button', { name: 'Applying…' })).toBeVisible();

  // The review covers the page, so it is left as the browser's Back button leaves it.
  const before = reads.filter((read) => read === 'settings').length;
  const dropped = page.waitForEvent('requestfailed', (request) => request.method() === 'PUT');
  await page.evaluate(() => window.history.back());
  await dropped;
  await expect(page).toHaveURL(/\/admin$/);
  // This read still returns the settings from before the save.
  await expect.poll(() => reads.filter((read) => read === 'settings').length).toBe(before + 1);
  await expect(setupLine(page)).toBeVisible();
  answerSettings = (route) => route.fulfill({ json: settings(2, 'Team Agent', []) });
  await expect(setupLine(page)).toHaveCount(0, { timeout: 15_000 });
});

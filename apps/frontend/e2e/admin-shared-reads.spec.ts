import { type Page, type Route } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

const settings = (revision: number, name: string, missing: string[]) => ({
  revision,
  definitions: [
    {
      key: 'site.app_name',
      category: 'Appearance',
      label: 'Service name',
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
  await page.route('**/api/admin/agent/settings', (route) => {
    reads.push('settings');
    return answerSettings(route);
  });
  await new SettingsServer().route(page);
  await page.route('**/api/admin/agent/configuration', async (route) => {
    if (route.request().method() !== 'PUT') return route.fallback();
    await saving;
    // The name was all that setup waited for.
    answerSettings = (read) => read.fulfill({ json: settings(2, 'Team Agent', []) });
    return route.fallback();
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

async function openGeneral(page: Page) {
  await open(page, 'Settings');
  await page
    .getByRole('navigation', { name: 'Settings', exact: true })
    .getByRole('link', { name: 'General' })
    .click();
}

const setupNotice = (page: Page) => page.getByText('Administrator setup required: Sign-in.');
const review = (page: Page) => page.getByRole('button', { name: 'Review', exact: true });
const save = (page: Page) => page.getByRole('dialog').getByRole('button', { name: 'Save' });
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

test('a save in the settings is read again once for the notices of every page', async ({
  page,
}) => {
  await page.goto('/admin');
  await expect(setupLine(page)).toBeVisible();
  await openGeneral(page);
  await expect(setupNotice(page)).toBeVisible();
  await page.getByRole('textbox', { name: 'Service name' }).fill('Team Agent');
  await review(page).click();
  await save(page).click();
  await expect(page.getByText('1 setting saved')).toBeVisible();
  await expect(setupNotice(page)).toHaveCount(0);
  expect(reads.filter((read) => read === 'settings')).toHaveLength(2);
  await open(page, 'Users');
  await expect(queueNotice(page)).toBeVisible();
  await expect(setupNotice(page)).toHaveCount(0);
  expect(reads.filter((read) => read === 'settings')).toHaveLength(2);
});

test('a save the page was left during shows once the server has made it', async ({ page }) => {
  await page.goto('/admin');
  await expect(setupLine(page)).toBeVisible();
  await openGeneral(page);
  await expect(setupNotice(page)).toBeVisible();
  await page.getByRole('textbox', { name: 'Service name' }).fill('Team Agent');
  await review(page).click();
  let answer = () => {};
  saving = new Promise((resolve) => (answer = resolve));
  await save(page).click();
  await expect(page.getByRole('dialog').getByRole('button', { name: 'Saving' })).toBeVisible();

  // The review covers the page, so it is left as the browser's Back button leaves it.
  await page.evaluate(() => window.history.go(-2));
  await page.getByRole('button', { name: 'Leave', exact: true }).click();
  await expect(page).toHaveURL(/\/admin$/);
  await expect(setupLine(page)).toBeVisible();
  answer();
  await expect(setupLine(page)).toHaveCount(0);
});

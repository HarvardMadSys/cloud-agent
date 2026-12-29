import { type Page } from '@playwright/test';
import { configure, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { NO_SESSION } from './session';
import { routeSettings } from './settingsFixtures';

// Mobile Safari zooms the page when a field with text under 16px takes focus, and leaves it zoomed.

test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
test.afterEach(noUnknownCalls);

/** The fields on screen that can be typed in, by name, each with the size of its text. */
const fields = (page: Page) =>
  page
    .locator('input:not([type=checkbox], [type=radio], [type=file], [readonly]), textarea')
    .filter({ visible: true })
    .evaluateAll((all) =>
      (all as HTMLInputElement[]).map((field) => {
        const name = field.getAttribute('aria-label') ?? field.labels?.[0]?.textContent ?? '';
        return `${name.trim()}: ${getComputedStyle(field).fontSize}`;
      }),
    );

test.describe('signed out', () => {
  test.use({ storageState: NO_SESSION });

  test('the sign-in fields do not zoom the page', async ({ page }) => {
    await page.route('**/api/v1/session/me', (route) =>
      route.fulfill({ status: 401, json: { detail: 'Not signed in' } }),
    );
    await page.route('**/api/v1/auth/config', (route) =>
      route.fulfill({ json: { signup_enabled: true } }),
    );
    await page.route('**/api/v1/auth/accounts', (route) =>
      route.fulfill({ json: { accounts: [], max_accounts: 5 } }),
    );
    await page.goto('/login');
    await expect(page.getByLabel('Password', { exact: true })).toBeVisible();
    expect(await fields(page)).toEqual(['Email or username: 16px', 'Password: 16px']);
  });
});

test('the field for a new memory does not zoom the page', async ({ page }) => {
  await routeSettings(page);
  await page.goto('/settings/memory');
  await expect(page.getByRole('textbox', { name: 'New memory' })).toBeVisible();
  expect(await fields(page)).toEqual(['New memory: 16px']);
});

test('the scripts and commands of an environment do not zoom the page', async ({ page }) => {
  await routeSettings(page);
  await page.goto('/settings/environments');
  await page.getByRole('button', { name: 'Edit Fixture environment' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: 'Import .env' }).click();
  await expect(dialog.getByRole('textbox', { name: '.env contents' })).toBeVisible();
  expect(await fields(page)).toContain('.env contents: 16px');

  await dialog.getByRole('tab', { name: 'Scripts' }).click();
  await expect(dialog.getByRole('textbox', { name: 'Install script' })).toBeVisible();
  const scripts = await fields(page);
  expect(scripts.length).toBeGreaterThan(1);
  expect(scripts.filter((field) => !field.endsWith(': 16px'))).toEqual([]);

  await dialog.getByRole('tab', { name: 'Actions' }).click();
  await dialog.getByRole('button', { name: 'Add action' }).click();
  await expect(dialog.getByRole('textbox', { name: 'Command' })).toBeVisible();
  const action = await fields(page);
  expect(action.length).toBeGreaterThan(2);
  expect(action.filter((field) => !field.endsWith(': 16px'))).toEqual([]);
});

test('an MCP configuration in JSON does not zoom the page', async ({ page }) => {
  await routeSettings(page);
  await page.goto('/settings/plugins');
  await page.getByRole('button', { name: 'Add server' }).click();
  await page.getByRole('button', { name: 'JSON configuration' }).click();
  await expect(page.getByRole('textbox', { name: 'MCP configuration' })).toBeVisible();
  expect(await fields(page)).toContain('MCP configuration: 16px');
});

test('a waiting message does not zoom the page when it is edited', async ({ page, request }) => {
  await configure(request, { jobs: { source: { state: 'running' } } });
  const waiting = {
    id: 'apmsg_1',
    thread_id: 'thread-source',
    position: 1,
    state: 'queued',
    revision: 1,
    prompt: 'Then run the tests',
    attachments: [],
    skill_ids: null,
    last_error: null,
  };
  await page.route('**/api/v1/agent/threads/thread-source/messages', (route) =>
    route.fulfill({
      json: {
        thread_id: 'thread-source',
        pending_messages: [waiting],
        queue_paused_reason: null,
        latest_job_id: 'source',
        latest_turn_no: 1,
        latest_job_state: 'running',
        mid_turn_input_supported: true,
      },
    }),
  );
  // Held while it is edited, so that it is not sent meanwhile.
  await page.route('**/api/v1/agent/threads/thread-source/messages/apmsg_1', (route) =>
    route.fulfill({ json: { pending: { ...waiting, state: 'held', revision: 2 }, job: null } }),
  );
  await page.goto('/source');
  await page.getByRole('button', { name: 'Edit queued message' }).click();
  await expect(page.getByRole('textbox', { name: 'Edit queued message' })).toBeVisible();
  expect(await fields(page)).toContain('Edit queued message: 16px');
});

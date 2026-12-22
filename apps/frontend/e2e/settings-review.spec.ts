import { type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Every card on the Settings page saves through the same review: Edit, change
// values, Review changes, then Apply changes. These tests follow one sandbox
// default and the Web app URL through it in a real browser, where focus and
// the modal's inert background are real.

const ALIAS = 'https://agent.example.org';

const TURN_LIMIT = {
  key: 'agent_timeout_s',
  label: 'Turn time limit',
  env: 'AGENT_TIMEOUT_S',
  description: 'How long one turn may run.',
  unit: 'seconds',
  default: 3600,
  minimum: 60,
  maximum: 86400,
  scope: 'runner',
};

function pool(hostSettings: Record<string, number>) {
  return {
    hosts: [],
    active_host: null,
    execution_profile: 'untrusted-kata-v1',
    host_settings: hostSettings,
    host_setting_definitions: [TURN_LIMIT],
    runtime_versions: {},
    observed_at: null,
  };
}

let saved: unknown[] = [];

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  saved = [];
  let hostSettings: Record<string, number> = {};
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
  let webAppUrl = ALIAS;
  await page.route('**/api/admin/agent/settings', async (route) => {
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON() as { settings: { web_base_url: string } };
      saved.push(body);
      webAppUrl = body.settings.web_base_url;
    }
    await route.fulfill({
      json: {
        revision: saved.length + 1,
        definitions: [
          {
            key: 'web_base_url',
            category: 'Sign-in',
            label: 'Web app URL',
            kind: 'string',
            default: '',
            secret: false,
            description: 'The address people open the app at.',
          },
        ],
        values: { web_base_url: webAppUrl },
        secret_configured: {},
        setup: { required: false, groups: [], bootstrap_missing: [] },
      },
    });
  });
  await page.route('**/api/admin/agent/runner-hosts', (route) =>
    route.fulfill({ json: pool(hostSettings) }),
  );
  await page.route('**/api/admin/agent/host-settings', async (route) => {
    const body = route.request().postDataJSON() as { settings: Record<string, number> };
    saved.push(body);
    hostSettings = { ...hostSettings, ...body.settings };
    await route.fulfill({ json: pool(hostSettings) });
  });
  await page.route('**/api/admin/agent/sandbox-archive-settings', (route) =>
    route.fulfill({ json: null }),
  );
});

test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
});

function sessionResources(page: Page) {
  return page.getByRole('form', { name: 'Session resources' });
}

for (const width of [1100, 404]) {
  test(`a sandbox default is saved through a review at ${width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 760 });
    await page.goto('/admin/settings?tab=sandbox');
    const form = sessionResources(page);
    // Until Edit, the card shows values, not fields.
    await expect(form.getByText('Deployment default (1 h)')).toBeVisible();
    const limit = page.getByRole('spinbutton', { name: 'Turn time limit for all servers' });
    await expect(limit).toHaveCount(0);

    const edit = page.getByRole('button', { name: 'Edit Session resources' });
    await edit.click();
    await expect(limit).toBeFocused();
    await limit.fill('2');
    await expect(form.getByText('1 unsaved change')).toBeVisible();
    const review = page.getByRole('button', { name: 'Review Session resources changes' });
    await review.click();

    const dialog = page.getByRole('dialog', { name: 'Review changes' });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText('Turn time limit', { exact: true })).toBeVisible();
    await expect(dialog.getByText('Deployment default (1 h)')).toBeVisible();
    await expect(dialog.getByText('2 h', { exact: true })).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Back to editing' })).toBeFocused();
    expect(await dialog.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(
      true,
    );
    await page.screenshot({ path: testInfo.outputPath('review.png') });

    // Back to editing keeps the draft and returns to the button that opened the review.
    await dialog.getByRole('button', { name: 'Back to editing' }).click();
    await expect(dialog).toBeHidden();
    await expect(review).toBeFocused();
    await expect(limit).toHaveValue('2');
    expect(saved).toEqual([]);

    await review.click();
    await dialog.getByRole('button', { name: 'Apply changes' }).click();
    await expect(dialog).toBeHidden();
    expect(saved).toEqual([{ settings: { agent_timeout_s: 7200 } }]);
    await expect(edit).toBeFocused();
    await expect(limit).toHaveCount(0);
    await expect(form.getByText('2 h', { exact: true })).toBeVisible();
  });
}

test('the Web app URL warns when it names another origin, and still saves', async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 1100, height: 760 });
  await page.goto('/admin/settings?tab=application-General');
  const served = new URL(page.url()).origin;
  const warning = (url: string) =>
    `This console is open at ${served}, but the Web app URL is ${url}. Sign-in callbacks and ` +
    `links in emails are built from the Web app URL. If ${url} is not another address of ` +
    'this app, change it.';
  await expect(page.getByText(/^This console is open at/)).toHaveText(warning(ALIAS));
  await expect(page.getByText('Web app URL', { exact: true })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('warning.png') });

  await page.getByRole('button', { name: 'Edit Public addresses settings' }).click();
  const field = page.getByRole('textbox', { name: 'Web app URL' });
  await expect(field).toHaveAccessibleDescription(/This console is open at/);
  const other = 'https://other.example.org';
  await field.fill(other);
  await expect(page.getByText(/^This console is open at/)).toHaveText(warning(other));
  await page.getByRole('button', { name: 'Review Public addresses changes' }).click();

  const dialog = page.getByRole('dialog', { name: 'Review changes' });
  await expect(dialog.getByText(warning(other))).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('warning-review.png') });
  await dialog.getByRole('button', { name: 'Apply changes' }).click();
  await expect(dialog).toBeHidden();
  expect(saved).toEqual([{ settings: { web_base_url: other }, expected_revision: 1 }]);
  // By its id: the closed dialog's fading copy repeats the sentence for a moment.
  await expect(page.locator('#application-setting-web_base_url-warning')).toHaveText(
    warning(other),
  );
});

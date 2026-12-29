import type { Page } from '@playwright/test';
import { routeAdmin } from './adminTabFixtures';
import { expect, test } from './network-change';

// Add server, which leads to the settings it needs and is come back to.

const ADMIN = '**/api/admin/agent';

const connection = (id: string, provider_id: string) => ({
  id,
  name: id,
  provider_id,
  configuration: {},
  status: 'verified',
  masked_summary: '',
  revision: 1,
  blocked_reasons: [],
  observed_at: '2026-12-20T00:00:00Z',
  host_keys: [],
});
const provider = (id: string, label: string, modes: string[]) => ({
  id,
  label,
  modes,
  capabilities: {},
  fields: [
    { key: 'project', label: 'Project', type: 'text', setting: true, default: 'example-project' },
  ],
  connection_fields: [],
  secret_label: 'API token',
  requires_ssh_connection: true,
});

async function openAddServer(page: Page) {
  await routeAdmin(page);
  await page.route(`${ADMIN}/compute-providers`, (route) =>
    route.fulfill({
      json: {
        revision: 1,
        providers: [
          provider('cloudlab', 'CloudLab', ['provision', 'attach']),
          { ...provider('existing_ssh', 'Existing SSH server', ['attach']), fields: [] },
        ],
        deployment_profiles: [{ id: 'automatic-1', label: 'Prepared 1' }],
        secret_store_configured: true,
        ssh_connection_id: 'servers',
      },
    }),
  );
  await page.route(`${ADMIN}/compute-connections`, (route) =>
    route.fulfill({
      json: { connections: [connection('servers', 'existing_ssh'), connection('lab', 'cloudlab')] },
    }),
  );
  await page.goto('/admin/servers/add');
  await page.getByText('One I have', { exact: true }).click();
  await page.getByLabel('Name', { exact: true }).fill('willow');
}

async function expectTyped(page: Page) {
  await expect(page.getByLabel('Name', { exact: true })).toHaveValue('willow');
  await expect(page.getByRole('radio', { name: 'One I have' })).toBeChecked();
}

test('what was typed is there after a look at the settings, by the link and by Back', async ({
  page,
}) => {
  await openAddServer(page);
  await page.getByRole('link', { name: 'Add another account' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click();
  await expect(page).toHaveURL(/cloud-accounts\?from=add-server$/);
  await page.getByRole('link', { name: 'Back to Add server' }).click();
  await expectTyped(page);

  await page.getByRole('link', { name: 'CloudLab settings' }).click();
  await expect(page.getByRole('link', { name: 'Back to Add server' })).toBeVisible();
  await page.goBack();
  await expectTyped(page);
});

test('Cancel forgets what was typed', async ({ page }) => {
  await openAddServer(page);
  await page.getByRole('link', { name: 'Cancel' }).click();
  await expect(page).toHaveURL(/\/admin\/servers$/);
  await page.goBack();
  await expect(page.getByLabel('Name', { exact: true })).toHaveValue('');
});

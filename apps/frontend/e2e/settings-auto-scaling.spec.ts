import { type Page } from '@playwright/test';
import { connectionFields } from '../src/test/compute';
import { noUnknownCalls } from './fixture';
import { heldAdministrator, readsOf } from './adminPages';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

// A pool that is off follows the defaults of new servers, and stores them as it is turned on.

const LEASE = 'cloudlab.duration';
const SAVED = {
  // The control plane's own default is 4.
  [`compute/${LEASE}`]: { value: 168 },
  // What a pool needs before it can be on.
  'compute/ssh_connection_id': { value: 'key' },
  'autoscaling/connection_id': { value: 'lab' },
  'autoscaling/max_hosts': { value: 1 },
  'autoscaling/deployment_profiles': { value: 'setup-0' },
  'autoscaling/cloudlab.project': { value: 'project-a' },
  'autoscaling/cloudlab.profile_project': { value: 'project-a' },
  'autoscaling/cloudlab.profile_name': { value: 'profile-a' },
  'autoscaling/cloudlab.ssh_username': { value: 'ada' },
};
const connections = [
  { id: 'lab', provider_id: 'cloudlab' },
  { id: 'key', provider_id: 'existing_ssh' },
].map((one) => ({
  ...connectionFields,
  ...one,
  name: one.id,
  configuration: {},
  status: 'verified',
  masked_summary: '',
  revision: 1,
  blocked_reasons: [],
}));

let server: SettingsServer;

test.beforeEach(async ({ page }) => {
  const { answer } = await heldAdministrator(page, 'few', { connections: { connections } });
  // One test goes on to Servers.
  for (const page of ['auto-scaling', 'servers'] as const)
    for (const read of readsOf(`/admin/settings/${page}`)) await answer(read);
  server = new SettingsServer(SAVED);
  await server.route(page);
});

test.afterEach(noUnknownCalls);

const row = (page: Page, key: string) => page.locator(`[data-setting="autoscaling//${key}"]`);

for (const width of [1440, 390])
  test(`the saved defaults are shown, reviewed and stored with the pool at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/admin/settings/auto-scaling');
    await expect(row(page, LEASE).getByRole('textbox')).toHaveValue('7');
    await expect(row(page, LEASE)).toContainText('Default of new servers');
    await page.getByRole('switch', { name: 'Auto-scaling' }).click();
    const bar = page.getByRole('region', { name: 'Unsaved changes' });
    await bar.getByRole('button', { name: 'Review' }).click();
    const dialog = page.getByRole('dialog', { name: 'Review 1 change' });
    const stored = dialog.locator('dl, li').filter({ hasText: 'Lease length' }).last();
    await expect(dialog.getByText('Takes the values of new servers')).toBeVisible();
    await expect(stored).toContainText('7 days');

    // The default is another one before this is saved.
    server.changeElsewhere({ [LEASE]: 24 }, 'compute');
    await dialog.getByRole('button', { name: 'Save' }).click();
    const became = dialog.getByText(/Lease length went from 7 days to 1 day, changed by Ada Marsh/);
    await expect(became).toBeVisible();
    await expect(stored).toContainText('1 day');
    expect(server.saved).toEqual([]);
    await dialog.getByRole('button', { name: 'Save with these' }).click();
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog).toBeHidden();
    expect(server.requests.map(({ documents }) => documents)).toEqual([
      [expect.objectContaining({ changes: { enabled: true }, defaults_revision: 1 })],
      [expect.objectContaining({ changes: { enabled: true }, defaults_revision: 2 })],
    ]);
  });

for (const width of [1440, 1280, 1180, 1024])
  test(`a long refusal leaves the name of its number as it is at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    // The link opens the settings that are folded.
    await page.goto('/admin/settings/auto-scaling#renewal_policy.stop_claims_before_seconds');
    const refused = row(page, 'renewal_policy.stop_new_groups_before_seconds');
    const name = refused.locator('label', { hasText: 'Refuse sandboxes before the end' });
    const before = (await name.boundingBox())!;
    await refused.getByRole('textbox').fill('9999');
    await expect(refused.getByRole('alert')).toHaveText(
      'Must be shorter than Ask before the end, which is 1 hour.',
    );
    const { width: now, height } = (await name.boundingBox())!;
    expect({ width: now, height }).toEqual({ width: before.width, height: before.height });
    const was = refused.getByText('Was 30 minutes');
    expect(await was.evaluate((line) => line.scrollWidth - line.clientWidth)).toBe(0);
    await expect(refused.getByRole('button', { name: /^Undo/ })).toBeVisible();
    expect((await refused.boundingBox())!.height).toBeLessThan(170);
  });

for (const width of [1024, 390])
  test(`a reason may be wider than a number without a unit at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/admin/settings/auto-scaling');
    const most = row(page, 'max_hosts');
    await most.getByRole('textbox').fill('999');
    await expect(most.getByRole('alert')).toHaveText(/^Between 0 and \d+\.$/);
    // One line of it.
    expect((await most.getByRole('alert').boundingBox())!.height).toBe(16);
  });

test('the switch says what is missing, and each leads to where it is solved', async ({ page }) => {
  server = new SettingsServer({ 'servers/active_host': { value: 'compute-000' } });
  await server.route(page);
  await page.goto('/admin/settings/auto-scaling');
  await page.getByRole('switch', { name: 'Auto-scaling' }).click();
  const needs = row(page, 'enabled').getByRole('alert');
  await expect(needs.getByRole('button')).toHaveText([
    'Account',
    'SSH key',
    'Most servers',
    'Server setups',
    'Project',
    'Template project',
    'Template name',
    'SSH user',
    'Start on',
  ]);
  await needs.getByRole('button', { name: 'Most servers' }).click();
  await expect(row(page, 'max_hosts').getByRole('textbox')).toBeFocused();
  // One of another page, which keeps what is entered here.
  await needs.getByRole('button', { name: 'SSH key' }).click();
  await expect(page).toHaveURL(/\/admin\/settings\/servers/);
  await expect(
    page.locator('[data-setting="compute//ssh_connection_id"]').getByRole('combobox'),
  ).toBeFocused();
  await expect(page.getByRole('region', { name: 'Unsaved changes' })).toContainText(
    '1 unsaved change',
  );
});

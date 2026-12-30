import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { heldAdministrator, readsOf } from './adminPages';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

// A pool that is off follows the defaults of new servers, and stores them as it is turned on.

const LEASE = 'cloudlab.duration';
/** The control plane's own default is 4. */
const SAVED = { [`compute/${LEASE}`]: { value: 168 } };

let server: SettingsServer;

test.beforeEach(async ({ page }) => {
  const { answer } = await heldAdministrator(page, 'few');
  for (const read of readsOf('/admin/settings/auto-scaling')) await answer(read);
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
    await expect(dialog.getByText(/Lease length is now 1 day, changed by Ada Marsh/)).toBeVisible();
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

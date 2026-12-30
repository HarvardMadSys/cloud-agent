import type { Page } from '@playwright/test';
import { connectionFields } from '../src/test/compute';
import { heldAdministrator, readsOf } from './adminPages';
import { changeEveryRow, expectApart, openEveryFold } from './finger';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

// What a finger presses on the settings. The word under a name takes back what was entered, so a
// tap that was meant for something beside it must not run it.

test.use({ hasTouch: true, isMobile: true });

const SUBJECTS = [
  'general',
  'sign-in',
  'messages',
  'tasks',
  'models',
  'integrations',
  'sandboxes',
  'servers',
  'auto-scaling',
  'security',
  'alerts',
];

const connections = ['cloudlab', 'existing_ssh'].map((provider_id) => ({
  ...connectionFields,
  id: provider_id,
  provider_id,
  name: provider_id,
  configuration: {},
  status: 'verified',
  masked_summary: '',
  revision: 1,
  blocked_reasons: [],
}));

/** As high as the longest page, so that all of it is on screen. */
const resize = (page: Page, width: number) => page.setViewportSize({ width, height: 9_000 });

test.beforeEach(async ({ page }) => {
  await resize(page, 390);
  const { answer } = await heldAdministrator(page, 'few', { connections: { connections } });
  for (const read of readsOf('/admin/settings/servers')) await answer(read);
  await new SettingsServer().route(page);
});

for (const subject of SUBJECTS)
  test(`no two controls of ${subject} share a place under a finger`, async ({ page }) => {
    await page.goto(`/admin/settings/${subject}`);
    await expect(page.locator('[data-setting]').first()).toBeVisible();
    await openEveryFold(page);
    await expectApart(page);
    await changeEveryRow(page);
    for (const width of [390, 320]) {
      await resize(page, width);
      const areas = await expectApart(page);
      expect(areas.filter(({ inLine }) => inLine).length).toBeGreaterThan(1);
    }
  });

test('no two controls of found settings share a place under a finger', async ({ page }) => {
  await page.goto('/admin/settings');
  await page.getByRole('searchbox', { name: 'Find a setting' }).fill('timeout');
  await expect(page.locator('[data-setting]').first()).toBeVisible();
  await expectApart(page);
  await changeEveryRow(page);
  for (const width of [390, 320]) {
    await resize(page, width);
    await expectApart(page);
  }
});

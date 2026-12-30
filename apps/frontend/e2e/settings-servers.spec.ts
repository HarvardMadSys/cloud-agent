import { type Page } from '@playwright/test';
import { connectionFields } from '../src/test/compute';
import { noUnknownCalls } from './fixture';
import { heldAdministrator, readsOf, withoutLongTimers, type Read } from './adminPages';
import { holdParts } from './buildParts';
import { settled } from './motion';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

// The rows for the accounts, keys and setups of new servers. The names stand on the right, and what
// is to be done under the name of the row. Both need room, on a phone too.

const PAGE = '/admin/settings/servers';
const ACCOUNTS = ['Example CloudLab', 'Example CloudLab spare', 'Example Chameleon'];
const KEYS = ['key-of-the-first-lab', 'key-of-the-second-lab', 'key-of-the-third-lab'];

/** With three accounts, of which `waiting` need their token, and no key chosen for new servers. */
async function open(page: Page, waiting: string[], keys = KEYS) {
  const saved = (name: string, provider_id: string) => ({
    ...connectionFields,
    id: name,
    provider_id,
    name,
    configuration: {},
    status: waiting.includes(name) ? 'needs_token' : 'verified',
    masked_summary: '',
    revision: 1,
    blocked_reasons: [],
  });
  const connections = [
    ...ACCOUNTS.map((name) => saved(name, 'cloudlab')),
    ...keys.map((name) => saved(name, 'existing_ssh')),
  ];
  const { answer } = await heldAdministrator(page, 'few', { connections: { connections } });
  for (const read of readsOf(PAGE)) await answer(read);
  await new SettingsServer().route(page);
  await page.goto(PAGE);
}

/** The height of the row that leads to `place`. */
async function heightOf(page: Page, place: string) {
  const link = page.getByRole('link', { name: `Manage ${place}` });
  const row = page
    .getByRole('region', { name: 'New servers' })
    .locator('.border-b')
    .filter({ has: link });
  return (await row.boundingBox())!.height;
}

test.afterEach(noUnknownCalls);

for (const [width, most] of [
  [390, 150],
  [768, 110],
])
  test(`what is to be done leaves the names their room at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await open(page, [ACCOUNTS[1]]);
    await expect(page.getByText(`${ACCOUNTS[1]} needs its token again.`)).toBeVisible();
    expect(await heightOf(page, 'Cloud accounts')).toBeLessThan(most);
    await expect(page.getByText('New servers have no key to accept yet.')).toBeVisible();
    expect(await heightOf(page, 'SSH keys')).toBeLessThan(most);
  });

const LEASE = `${PAGE}#cloudlab.duration`;
const lease = (page: Page) =>
  page.locator('[data-setting="compute//cloudlab.duration"]').getByRole('textbox');
const find = (page: Page) => page.getByRole('searchbox', { name: 'Find a setting' });
const subjects = (page: Page) => page.getByRole('navigation', { name: 'Settings' });

/** Opens `address` with every read answered but `last`, whose answers come with `answer`. */
async function openWithout(page: Page, address: string, last: Read) {
  await withoutLongTimers(page);
  const { answer } = await heldAdministrator(page, 'few');
  for (const read of readsOf(PAGE)) if (read !== last) await answer(read);
  await page.goto(address);
  await expect(page.locator('[data-outline]')).toHaveCount(1);
  return { answer: () => answer(last) };
}

test('the settings are there at once when they are gone back to after a save', async ({ page }) => {
  await withoutLongTimers(page);
  await open(page, []);
  await expect(lease(page)).toBeVisible();
  await subjects(page).getByRole('link', { name: 'General' }).click();
  await page.locator('[data-setting$="/site.app_name"]').getByRole('textbox').fill('Lab agents');
  const bar = page.getByRole('region', { name: 'Unsaved changes' });
  await bar.getByRole('button', { name: /^Review/ }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click();
  await expect(bar).toBeHidden();
  // From now on it does not answer.
  await page.route('**/api/admin/agent/compute-automatic-setup', () => undefined);
  await subjects(page).getByRole('link', { name: 'Servers' }).click();
  await expect(lease(page)).toBeVisible();
  await expect(page.getByRole('link', { name: 'Manage Server setup' })).toBeVisible();
});

test('the settings are awaited under one outline, which is said once', async ({ page }) => {
  await page.addInitScript(() => {
    const said = ((window as unknown as { said: Node[] }).said = []) as Node[];
    new MutationObserver(() => {
      for (const one of document.querySelectorAll('[role="status"]'))
        if (one.textContent === 'Loading settings…' && !said.includes(one)) said.push(one);
    }).observe(document, { childList: true, subtree: true });
  });
  await withoutLongTimers(page);
  const code = await holdParts(page, ['ComputeGroups']);
  const { answer } = await heldAdministrator(page, 'few');
  for (const read of readsOf(PAGE))
    if (read !== 'configuration' && read !== 'setupStatus') await answer(read);
  await page.goto(PAGE);
  await expect(page.locator('[data-outline]')).toHaveCount(1);
  await answer('configuration');
  await expect(find(page)).toBeVisible();
  code.release();
  await expect(page.getByText('Loading settings…')).toHaveCount(1);
  await answer('setupStatus');
  await expect(lease(page)).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { said: Node[] }).said.length)).toBe(1);
});

for (const last of ['configuration', 'setupStatus'] as const) {
  test(`a setting that comes late with the ${last} has the focus`, async ({ page }) => {
    const { answer } = await openWithout(page, LEASE, last);
    await answer();
    await expect(lease(page)).toBeFocused();
    await expect(lease(page)).toBeInViewport();
  });

  test(`a setting that comes late with the ${last} leaves who is at another where they are`, async ({
    page,
  }) => {
    const { answer } = await openWithout(page, LEASE, last);
    await find(page).click();
    await answer();
    await expect(lease(page)).toBeVisible();
    await settled(page.locator('main'));
    await expect(find(page)).toBeInViewport();
    await page.keyboard.type('12');
    await expect(find(page)).toHaveValue('12');
    await expect(page.getByRole('region', { name: 'Unsaved changes' })).toBeHidden();
  });
}

test('a setting that comes late does nothing to who has scrolled', async ({ page }) => {
  // So low that the outline can be scrolled.
  await page.setViewportSize({ width: 1084, height: 420 });
  const { answer } = await openWithout(page, LEASE, 'setupStatus');
  const scrolled = () => page.locator('#agents-workspace').evaluate((pane) => pane.scrollTop);
  await page.mouse.move(700, 300);
  await page.mouse.wheel(0, 60);
  await expect.poll(scrolled).toBe(60);
  await answer();
  await expect(lease(page)).toBeVisible();
  await settled(page.locator('main'));
  expect(await scrolled()).toBe(60);
  await page.keyboard.type('12');
  await expect(page.getByRole('region', { name: 'Unsaved changes' })).toBeHidden();
});

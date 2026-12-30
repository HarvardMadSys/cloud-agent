import { type Page } from '@playwright/test';
import { connectionFields } from '../src/test/compute';
import { noUnknownCalls } from './fixture';
import { heldAdministrator, readsOf } from './adminPages';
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

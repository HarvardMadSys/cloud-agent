import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { SETTINGS_TABS, routeSettings } from './settingsFixtures';

// Moving between the settings pages never waits for the control plane: a page opens with the
// answers read ahead of the click (`settingsPreload.ts`) or left by the last visit
// (`settingsReads.ts`), and reads again behind them. The reads are held here from a point on, so
// what a page shows after it was there before.

/** The reads that Settings sends ahead of any click on its other pages. */
const AHEAD = [
  '/auth/account',
  '/auth/options',
  '/agent/model-connections',
  '/agent/memories',
  '/agent/mcp/connections',
  '/agent/ssh-servers',
  '/agent/environments',
  '/agent/teams/team-1/members',
  '/agent/usage/containers',
  '/agent/usage/tokens',
  '/agent/usage/resources',
  '/agent/integrations',
];

/** Opens a page that reads nothing, and waits until the others' reads have been sent. */
async function openSettings(page: Page) {
  let held = false;
  const asked = await routeSettings(page, () =>
    held ? new Promise<void>(() => undefined) : Promise.resolve(),
  );
  await page.goto('/settings/keyboard-shortcuts');
  await expect.poll(() => AHEAD.filter((path) => !asked.includes(path))).toEqual([]);
  return {
    asked,
    /** No read sent from now on is answered. */
    hold: () => {
      held = true;
    },
  };
}

const open = (page: Page, name: string) =>
  page.locator('#agents-sidebar').getByRole('link', { name, exact: true }).click();

/** What the page says, with what its fields hold. */
const content = (page: Page) =>
  page
    .locator('#agents-workspace')
    .evaluate((main: HTMLElement) =>
      [main.innerText, ...Array.from(main.querySelectorAll('input'), ({ value }) => value)].join(
        '\n',
      ),
    );

/** In the first list of the Usage page. */
const USAGE_AHEAD = 'Fixture task 1';

test.afterEach(noUnknownCalls);

test('each settings page opens with its content, before it has ever been visited', async ({
  page,
}) => {
  const reads = await openSettings(page);
  // The context insights are the one part not read ahead: they stand below what Usage opens on.
  expect(reads.asked).not.toContain('/agent/usage/context');
  reads.hold();
  for (const { name, answered } of SETTINGS_TABS) {
    await open(page, name);
    await expect.poll(() => content(page)).toContain(name === 'Usage' ? USAGE_AHEAD : answered);
  }
});

test('a settings page visited before shows all of its content while it is read again', async ({
  page,
}) => {
  const reads = await openSettings(page);
  for (const { name, answered } of SETTINGS_TABS) {
    await open(page, name);
    await expect.poll(() => content(page)).toContain(answered);
  }
  reads.hold();
  const before = reads.asked.length;
  for (const { name, answered } of [...SETTINGS_TABS].reverse()) {
    await open(page, name);
    await expect.poll(() => content(page)).toContain(answered);
    await expect(page.locator('#agents-workspace').getByRole('status')).toHaveCount(0);
  }
  expect(reads.asked.length).toBeGreaterThan(before);
});

test('clicks that follow one another quickly end on the last page, with its content', async ({
  page,
}) => {
  const reads = await openSettings(page);
  reads.hold();
  for (const name of ['Integrations', 'Teams', 'Account', 'Memory', 'Environments', 'General']) {
    await open(page, name);
  }
  await expect(page).toHaveURL(/\/settings\/my-settings$/);
  await expect.poll(() => content(page)).toContain('browser@example.invalid');
  await expect(
    page.locator('#agents-workspace').getByRole('heading', { level: 1, name: 'General' }),
  ).toBeVisible();
});

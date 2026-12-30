import { type Page } from '@playwright/test';
import { ADMIN_TABS, routeAdmin } from './adminTabFixtures';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// Moving between the admin pages waits for the control plane at most once: a page opens with the
// answers read ahead of the click (`adminPreload.ts`) or left by the last visit
// (`admin/reads/`), and reads again behind them. The reads are held here from a point on, so
// what a page shows after it was there before.

/** The last reads that Admin sends ahead of any click. */
const AHEAD = ['/v1/admin/accounts/signup-domains', '/v1/admin/account-mail'];

/**
 * Not read ahead: they add up many records, or ask another service. So Usage is outlined on a first
 * visit, Measurements opens with its startups, Models with its prices and without what a week cost,
 * and Overview without the week's usage.
 */
const HEAVY = [
  '/admin/agent/usage',
  '/admin/agent/startups/summary',
  '/admin/agent/profiling-runs',
  '/admin/agent/profiling-runs/prun-1/summary',
  '/admin/agent/operator-model-connections/oconn_0/usage',
  '/admin/agent/database-tools',
];
const FIRST: Record<string, string> = { Measurements: '31.20 s', Models: '$3.00 / $15.00' };
const AHEAD_OF = ADMIN_TABS.filter(({ name }) => name !== 'Usage').map((tab) => ({
  ...tab,
  answered: FIRST[tab.name] ?? tab.answered,
}));

/** Opens the Audit log, and waits until the other pages' reads have been sent. */
async function openAdmin(page: Page) {
  let held = false;
  const asked = await routeAdmin(page, () =>
    held ? new Promise<void>(() => undefined) : Promise.resolve(),
  );
  await page.goto('/admin/audit');
  await expect.poll(() => AHEAD.filter((path) => !asked.includes(path))).toEqual([]);
  await expect.poll(() => content(page)).toContain('Paused new work on runner-a');
  return {
    asked,
    /** No read sent from now on is answered. */
    hold: () => {
      held = true;
    },
  };
}

/** What a page says while it reads. Measurements has a stage named "Checking out the code". */
const UNREAD = /Loading|Checking(?! out the code)/;

const workspace = (page: Page) => page.locator('#agents-workspace');
const open = (page: Page, name: string) =>
  page.locator('#agents-sidebar').getByRole('link', { name, exact: true }).click();
/** What the page says, with what its fields hold. */
const content = (page: Page) =>
  workspace(page).evaluate((main: HTMLElement) =>
    [main.innerText, ...Array.from(main.querySelectorAll('input'), ({ value }) => value)].join(
      '\n',
    ),
  );

test.afterEach(noUnknownCalls);

test('admin pages open with their content before they have ever been visited', async ({ page }) => {
  const reads = await openAdmin(page);
  expect(HEAVY.filter((path) => reads.asked.includes(path))).toEqual([]);
  reads.hold();
  for (const { name, answered } of AHEAD_OF) {
    await open(page, name);
    await expect.poll(() => content(page)).toContain(answered);
  }
});

test('an admin page visited before shows all of its content while it is read again', async ({
  page,
}) => {
  const reads = await openAdmin(page);
  for (const { name, answered } of ADMIN_TABS) {
    await open(page, name);
    await expect.poll(() => content(page)).toContain(answered);
    await expect.poll(() => content(page)).not.toMatch(UNREAD);
  }
  reads.hold();
  const before = reads.asked.length;
  for (const { name, answered } of [...ADMIN_TABS].reverse()) {
    await open(page, name);
    await expect.poll(() => content(page)).toContain(answered);
    expect(await content(page)).not.toMatch(UNREAD);
  }
  expect(reads.asked.length).toBeGreaterThan(before);
});

test('clicks that follow one another quickly end on the last page, with its content', async ({
  page,
}) => {
  const reads = await openAdmin(page);
  reads.hold();
  for (const name of ['Database', 'Users', 'Activity', 'Overview', 'Sandboxes', 'Servers'])
    await open(page, name);
  await expect(page).toHaveURL(/\/admin\/servers$/);
  await expect(workspace(page).getByRole('heading', { level: 1, name: 'Servers' })).toBeVisible();
  await expect.poll(() => content(page)).toContain('cloudlab-node-7');
});

test('no page shows what was there before a change, even while the change is being sent', async ({
  page,
}) => {
  await openAdmin(page);
  let answer = () => {};
  const answered = new Promise<void>((resolve) => {
    answer = resolve;
  });
  let changed = false;
  await page.route('**/api/admin/agent/runner-hosts/active', async (route) => {
    await answered;
    changed = true;
    await route.fulfill({ status: 503, json: { detail: 'Try again' } });
  });
  await page.route('**/api/admin/agent/audit-log*', async (route) => {
    if (changed)
      return route.fulfill({
        json: { entries: [], next_before: null, write_failures: { count: 0, latest_at: null } },
      });
    return route.fallback();
  });
  await open(page, 'Servers');
  await workspace(page).getByRole('combobox', { name: 'New sandbox location' }).click();
  await page.getByRole('option').last().click();
  await open(page, 'Audit log');
  await expect(workspace(page).getByRole('heading', { level: 1, name: 'Audit log' })).toBeVisible();
  await expect(workspace(page).getByText('Loading entries…')).toBeVisible();
  expect(await content(page)).not.toContain('Paused new work on runner-a');
  answer();
  await expect(workspace(page).getByText('Nothing recorded here yet.')).toBeVisible();
});

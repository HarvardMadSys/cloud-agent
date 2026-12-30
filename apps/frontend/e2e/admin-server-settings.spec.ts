import type { Page } from '@playwright/test';
import { connectionFields } from '../src/test/compute';
import { ADA, configurationOf } from '../src/test/settings';
import { account, answerTo } from './adminPages';
import { routeAdmin } from './adminTabFixtures';
import { changeEveryRow, expectApart, fingerHeight, openEveryFold } from './finger';
import { settled } from './motion';
import { expect, test } from './network-change';

// What is set for one server alone, on its own page: its values, its turns and its lease.

const SERVER = '/admin/servers/alloc-0';

const ada = {
  ...account(0),
  id: ADA.actor_account_id,
  identity: { ...account(0).identity, user_name: ADA.actor_label },
};

/** What the server is signed in to with, and who added it. */
const KEY = {
  ...connectionFields,
  id: 'key',
  provider_id: 'existing_ssh',
  name: 'Example key',
  configuration: {},
  status: 'verified',
  masked_summary: '',
  revision: 1,
  blocked_reasons: [],
  public_key_fingerprint: 'SHA256:c29tZS1maW5nZXJwcmludC1vZi1hLWtleS1mb3ItdGVzdHM',
  created_at: '2026-12-20T00:00:00Z',
  added_by: ADA,
};

type Changes = Record<string, unknown>;

/**
 * The first server, with these values of its own, and its lease, which take the saves of the page.
 * Gives what is saved, by document.
 */
async function routeServer(page: Page, own: Changes = {}) {
  await routeAdmin(page);
  const servers = structuredClone(answerTo('servers', 'many')) as {
    allocations: (Changes & { policy: Changes; policy_revision: number })[];
  };
  const pool = structuredClone(answerTo('hosts', 'many')) as { hosts: Changes[] };
  const [allocation] = servers.allocations;
  const [host] = pool.hosts;
  Object.assign(allocation, { management_mode: 'manage', policy_revision: 4 });
  Object.assign(allocation, { ssh_connection_id: KEY.id });
  allocation.policy.renew_before_seconds = 7200;
  Object.assign(host, { settings_desired: own, settings_revision: 3, slots_desired: null });
  const saved: Changes[] = [];

  function save({ document, changes }: { document: string; changes: Changes }) {
    saved.push(changes);
    if (document === 'lease') {
      const before = { ...allocation.policy };
      Object.assign(allocation.policy, changes);
      return { before, revision: (allocation.policy_revision += 1) };
    }
    const { slots = host.slots_desired, ...own } = changes;
    const before = { ...(host.settings_desired as Changes), slots: host.slots_desired };
    const desired = Object.entries({ ...(host.settings_desired as Changes), ...own });
    const revision = (host.settings_revision as number) + 1;
    Object.assign(host, {
      slots_desired: slots,
      settings_desired: Object.fromEntries(desired.filter(([, value]) => value !== null)),
      settings_revision: revision,
    });
    return { before, revision };
  }

  await page.route('**/api/admin/agent/compute-connections', (route) =>
    route.fulfill({ json: { connections: [KEY] } }),
  );
  await page.route('**/api/v1/admin/accounts/lookup?*', (route) =>
    route.fulfill({
      json: { accounts: [ada] },
    }),
  );
  await page.route('**/api/admin/agent/servers', (route) => route.fulfill({ json: servers }));
  await page.route('**/api/admin/agent/runner-hosts', (route) => route.fulfill({ json: pool }));
  await page.route('**/api/admin/agent/configuration', (route) => {
    if (route.request().method() !== 'PUT') return route.fulfill({ json: configurationOf() });
    const { documents } = route.request().postDataJSON();
    const answered = documents.map(
      ({ changes, ...document }: { document: string; changes: Changes }) => {
        const { before, revision } = save({ ...document, changes });
        const changed = Object.entries(changes).map(([key, value]) => ({
          key,
          value,
          previous: (before as Changes)[key] ?? null,
          secret: false,
          final: null,
          previous_cut: null,
        }));
        return { host: null, allocation_id: null, ...document, revision, changes: changed };
      },
    );
    return route.fulfill({ json: { documents: answered } });
  });
  return saved;
}

const control = (page: Page, label: string) => page.getByLabel(label, { exact: true });
const section = (page: Page, name: string) => page.getByRole('region', { name, exact: true });
const bar = (page: Page) => page.getByRole('region', { name: 'Unsaved changes' });
const tabs = (page: Page) => page.getByRole('navigation', { name: 'Server sections' });

for (const width of [1440, 1024, 390])
  test(`a value of its own moves to its section and back, with the focus, at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    const saved = await routeServer(page);
    await page.goto(`${SERVER}/settings`);
    await expect(section(page, 'Capacity')).toBeVisible();
    await expect(section(page, 'Only on this server')).toHaveCount(0);
    await page.getByText('Terminals', { exact: true }).click();
    const terminals = control(page, 'Terminals per server');
    await terminals.fill('8');

    await tabs(page).getByRole('link', { name: 'Lease' }).click();
    await control(page, 'Ask before the end').fill('3');
    await expect(bar(page)).toContainText('2 unsaved changes');
    await settled(bar(page));
    await bar(page).getByRole('button', { name: 'Review' }).click();
    const dialog = page.getByRole('dialog', { name: 'Review 2 changes' });
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog).toBeHidden();
    expect(saved).toEqual([{ terminal_max_sessions: 8 }, { renew_before_seconds: 10_800 }]);

    await tabs(page).getByRole('link', { name: 'Settings' }).click();
    const own = section(page, 'Only on this server');
    await expect(own.getByRole('textbox', { name: 'Terminals per server' })).toHaveValue('8');
    await page.getByRole('button', { name: 'Undo', exact: true }).click();
    await expect(page.getByText('Changed back')).toBeVisible();
    expect(saved.slice(2)).toEqual([
      { terminal_max_sessions: null },
      { renew_before_seconds: 7200 },
    ]);
    await expect(section(page, 'Only on this server')).toHaveCount(0);
    await expect(section(page, 'Same as every server')).toContainText('Terminals per server');
    await expect(terminals).toBeFocused();
    await expect(terminals).toBeInViewport();
  });

for (const width of [1440, 390])
  test(`an earlier value of the lease comes back as a change at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    const saved = await routeServer(page);
    const asked = new Set<string>();
    const key = 'renew_before_seconds';
    const lease = { document: 'lease', key, allocation_id: 'alloc-0', host: 'compute-000' };
    const whole = { secret: false, final: null, value_final: null };
    const cut = { value_cut: null, previous_cut: null };
    const record = { ...lease, ...whole, ...cut, by: ADA, note: null, origin: 'save' };
    const changes = [
      { value: 7200, previous: 18_000, in_use: true, id: 2, revision: 4 },
      { value: 18_000, previous: 3600, in_use: false, id: 1, revision: 3 },
    ].map((one) => ({ ...record, ...one, at: `2026-12-0${one.id}T10:00:00Z` }));
    await page.route('**/configuration/history?*key=*', (route) => {
      const { searchParams } = new URL(route.request().url());
      searchParams.delete('limit');
      asked.add(searchParams.toString());
      return route.fulfill({ json: { changes, next_before: null } });
    });
    await page.goto(`${SERVER}/lease`);
    await page.getByRole('button', { name: 'About Ask before the end' }).click();
    const notes = page.getByRole('dialog', { name: 'About Ask before the end' });
    await expect(notes).toContainText('by Ada Marsh');
    await notes.getByRole('button', { name: 'History' }).click();
    const drawer = page.getByRole('dialog', { name: 'Ask before the end', exact: true });
    const values = drawer.getByRole('listitem');
    await expect(values).toHaveText([/^2 hoursIn use/, /^5 hours/, /^1 hour/]);
    await values.nth(1).getByRole('button', { name: 'Use again' }).click();
    await expect(drawer).toBeHidden();
    await expect(control(page, 'Ask before the end')).toHaveValue('5');
    await expect(control(page, 'Ask before the end')).toBeFocused();
    await expect(bar(page)).toContainText('1 unsaved change');
    expect([...asked]).toEqual([`document=lease&key=${key}&allocation_id=alloc-0`]);
    expect(saved).toEqual([]);
  });

for (const width of [1440, 1024])
  test(`a long refusal leaves the name of a lease setting as it is at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    await routeServer(page);
    await page.goto(`${SERVER}/lease`);
    const field = control(page, 'Ask before the end');
    const row = page.locator('[data-setting$="/renew_before_seconds"]');
    const name = row.locator('label', { hasText: 'Ask before the end' });
    await expect(field).toBeVisible();
    const { width: before } = (await name.boundingBox())!;
    await field.fill('30');
    await expect(row.getByRole('alert')).toHaveText(
      'Must be shorter than Extend by, which is 4 hours.',
    );
    expect((await name.boundingBox())!.width).toBe(before);
    await expect(row).toContainText('Was 2 hours');
    await expect(row.getByRole('button', { name: /^Undo/ })).toBeVisible();
    expect((await row.boundingBox())!.height).toBeLessThan(170);
  });

test('leaving a server with unsaved changes asks first, and its tabs do not', async ({ page }) => {
  const saved = await routeServer(page);
  await page.goto(`${SERVER}/lease`);
  await control(page, 'Ask before the end').fill('3');
  await tabs(page).getByRole('link', { name: 'History' }).click();
  await expect(page).toHaveURL(/\/history$/);
  await expect(bar(page)).toContainText('1 unsaved change');
  const servers = page
    .getByRole('navigation', { name: 'Admin sections' })
    .getByRole('link', { name: 'Servers', exact: true });
  await servers.click();
  const question = page.getByRole('dialog', { name: 'Leave without saving?' });
  await expect(question).toContainText('1 change is not saved: Ask before the end.');
  await question.getByRole('button', { name: 'Stay' }).click();
  await expect(page).toHaveURL(/\/history$/);
  await servers.click();
  await question.getByRole('button', { name: 'Leave' }).click();
  await expect(page).toHaveURL(/\/admin\/servers$/);
  expect(saved).toEqual([]);
});

test.describe('with a finger', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 844 } });

  test('what is pressed on both tabs is 44px high, and nothing is wider than the page', async ({
    page,
  }) => {
    await routeServer(page, { sandbox_memory_mib: 16_384 });
    await page.goto(`${SERVER}/settings`);
    await expect(section(page, 'Capacity')).toBeVisible();
    const fits = () =>
      page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
    expect(await fingerHeight(control(page, 'Turns at once'))).toBeGreaterThanOrEqual(44);
    const shared = page.getByText(/^Every server: \d+ GiB$/);
    expect(await shared.evaluate((text) => text.scrollWidth - text.clientWidth)).toBe(0);
    const use = page.getByRole('button', { name: 'Use here too' });
    expect(await fingerHeight(use)).toBeGreaterThanOrEqual(24);
    for (const group of ['Size', 'Terminals']) {
      const fold = page.getByText(group, { exact: true });
      expect(await fingerHeight(fold.locator('xpath=ancestor::summary'))).toBeGreaterThanOrEqual(
        44,
      );
      await fold.click();
    }
    const every = page.getByRole('link', { name: 'Change for every server' });
    expect(await fingerHeight(every)).toBeGreaterThanOrEqual(44);
    expect(await fits()).toBe(true);
    const person = section(page, 'Sign-in to this server').getByRole('link', { name: /Ada/ });
    expect(await fingerHeight(person)).toBeGreaterThanOrEqual(44);
    const initial = section(page, 'Sign-in to this server').getByRole('button', { name: /Ada/ });
    expect(await fingerHeight(initial)).toBeGreaterThanOrEqual(44);

    await tabs(page).getByRole('link', { name: 'Lease' }).click();
    const renew = page.getByRole('switch', { name: 'Renew automatically' });
    await expect(renew).toBeVisible();
    expect(await fingerHeight(renew)).toBeGreaterThanOrEqual(44);
    expect(await fingerHeight(control(page, 'Ask before the end'))).toBeGreaterThanOrEqual(44);
    expect(await fits()).toBe(true);
  });

  for (const tab of ['settings', 'lease'])
    test(`no two controls of the ${tab} share a place`, async ({ page }) => {
      await routeServer(page, { sandbox_memory_mib: 16_384, sandbox_disk_mib: 20_480 });
      const resize = (width: number) => page.setViewportSize({ width, height: 6_000 });
      await resize(390);
      await page.goto(`${SERVER}/${tab}`);
      const rows = page.locator('[data-setting]').filter({ visible: true });
      await expect(rows.first()).toBeVisible();
      await openEveryFold(page);
      await expectApart(page);
      await resize(320);
      await expectApart(page);
      await changeEveryRow(page);
      for (const width of [320, 390]) {
        await resize(width);
        const areas = await expectApart(page);
        expect(areas.filter(({ inLine }) => inLine).length).toBeGreaterThan(5);
      }
    });
});

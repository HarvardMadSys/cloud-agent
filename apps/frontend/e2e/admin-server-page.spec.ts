import type { Page } from '@playwright/test';
import { host } from '../src/app/(agents)/admin/hosts/capacityTestFixtures';
import { heldAdministrator, readsOf, step, watchShifts, type Read } from './adminPages';
import { routeAdmin } from './adminTabFixtures';
import { expect, test } from './network-change';

const SERVER = '/admin/servers/alloc-0';
const NAME = 'cloudlab-node-0';

const tabs = (page: Page) => page.getByRole('navigation', { name: 'Server sections' });
const title = (page: Page, name: string) => page.getByRole('heading', { level: 1, name });

test("a link to a server on the old address opens that server's page", async ({ page }) => {
  await routeAdmin(page);
  for (const old of [
    '/admin/hosts?server=alloc-0&from=mail',
    '/admin/hosts?from=mail#server=alloc-0',
  ]) {
    await page.goto(old);
    await expect(title(page, NAME)).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`${SERVER}\\?from=mail$`));
  }
});

test("a server's tabs open without reading the server again, and Back returns", async ({
  page,
}) => {
  const asked = await routeAdmin(page);
  await page.goto('/admin/servers');
  await page.getByRole('link', { name: NAME, exact: true }).click();
  await expect(title(page, NAME)).toBeVisible();
  await expect(page.getByText('exp-0')).toBeVisible();
  const reads = () => asked.filter((path) => path === '/admin/agent/servers').length;
  const before = reads();

  await tabs(page).getByRole('link', { name: 'Settings' }).click();
  await expect(page).toHaveURL(new RegExp(`${SERVER}/settings$`));
  const turns = page.getByLabel(/^Turns at once for/);
  await turns.fill('9');
  await tabs(page).getByRole('link', { name: 'History' }).click();
  await expect(page.getByText('Paused new work on runner-a').first()).toBeVisible();
  expect(reads()).toBe(before);

  await page.goBack();
  await expect(tabs(page).getByRole('link', { name: 'Settings' })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await expect(turns).toHaveValue('9');
  await page.goBack();
  await page.goBack();
  await expect(title(page, 'Servers')).toBeVisible();
});

/** Hosts added by hand, on one machine; `boxes` is what is left of them. */
async function routeBoxes(page: Page, boxes: ReturnType<typeof host>[]) {
  await routeAdmin(page);
  await page.route('**/api/admin/agent/servers', (route) =>
    route.fulfill({
      json: {
        allocations: [],
        hosts: boxes.map((box) => ({
          host: box.host,
          labels: box.labels,
          retained_groups: 0,
          status: box.status,
        })),
        active_host: null,
        observed_at: null,
      },
    }),
  );
  await page.route('**/api/admin/agent/runner-hosts', (route) =>
    route.fulfill({
      json: {
        hosts: boxes,
        active_host: null,
        execution_profile: 'trusted-v1',
        host_settings: {},
        host_setting_definitions: [],
        runtime_versions: {},
        observed_at: null,
      },
    }),
  );
}

const labels = { physical_host: 'GPU box 1' };

test('a server is found by a name that an address has to encode', async ({ page }) => {
  await routeBoxes(page, [host({ host: 'gpu-box-kata', labels })]);
  await page.goto('/admin/servers/GPU%20box%201');
  await expect(title(page, 'GPU box 1')).toBeVisible();
  await expect(tabs(page).getByRole('link', { name: 'History' })).toHaveAttribute(
    'href',
    '/admin/servers/GPU%20box%201/history',
  );
});

test('a server keeps its page, and the answer, when the host its address names is forgotten', async ({
  page,
}) => {
  const boxes = ['old host', 'new host'].map((name) =>
    host({ host: name, labels, status: 'offline' }),
  );
  await routeBoxes(page, boxes);
  await page.route('**/api/admin/agent/runner-hosts/*', async (route) => {
    if (!route.request().url().endsWith('old%20host'))
      return route.fulfill({
        status: 409,
        json: { detail: { code: 'retained_groups_present', message: 'It keeps sandboxes.' } },
      });
    boxes.shift();
    return route.fulfill({ json: { hosts: boxes, runtime_versions: {} } });
  });
  await page.goto('/admin/servers/old%20host/settings');
  await page.getByRole('button', { name: 'Server actions' }).click();
  await page.getByRole('menuitem', { name: 'Forget server' }).click();
  const dialog = page.getByRole('dialog', { name: 'Forget GPU box 1' });
  await dialog.getByRole('checkbox').check();
  await dialog.getByLabel('Type the server name to confirm').fill('GPU box 1');
  await dialog.getByRole('button', { name: 'Forget server' }).click();

  await expect(page).toHaveURL(/\/admin\/servers\/new%20host\/settings$/);
  await expect(dialog.getByRole('alert')).toContainText('1 host record removed.');
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await tabs(page).getByRole('link', { name: 'History' }).click();
  await expect(page).toHaveURL(/\/admin\/servers\/new%20host\/history$/);
  await expect(title(page, 'GPU box 1')).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/admin\/servers\/new%20host\/settings$/);
  await expect(page.getByLabel(/^Turns at once for/)).toBeVisible();
});

test('an address that names no tab of a server says so', async ({ page }) => {
  await routeAdmin(page);
  await page.goto(`${SERVER}/elsewhere`);
  await expect(page.getByText('Page not found')).toBeVisible();
});

const HISTORY = '**/api/admin/agent/runner-hosts/*/capacity-history*';
const minute = (index: number) => new Date(Date.now() - (60 - index) * 60_000).toISOString();

for (const [name, viewport] of [
  ['desktop', { width: 1084, height: 1400 }],
  ['400 px', { width: 400, height: 2000 }],
] as const)
  for (const order of ['in turn', 'the other way round'])
    test(`a server's page stays where it is as each read answers ${order}, ${name}`, async ({
      page,
    }) => {
      await page.setViewportSize(viewport);
      const reads = await heldAdministrator(page, 'few');
      let release!: () => void;
      const released = new Promise<void>((resolve) => {
        release = resolve;
      });
      await page.route(HISTORY, async (route) => {
        await released;
        await route.fulfill({
          json: {
            host: 'compute-000',
            capacity_epoch: 'epoch-1',
            since: minute(0),
            until: minute(60),
            observed_at: minute(60),
            resolution_seconds: 60,
            semantics: 'sampled_observation',
            points: Array.from({ length: 60 }, (_, index) => ({
              bucket_at: minute(index),
              sampled_at: minute(index),
              linux_boot_id: 'boot-a',
              cpu_percent: 40,
              cpu_logical_count: 32,
              cpu_window_seconds: 30,
              cpu_missing_reason: null,
              memory_total_bytes: 128,
              memory_available_bytes: 86,
              memory_used_bytes: 42,
              memory_used_percent: 32.8,
              memory_missing_reason: null,
            })),
          },
        });
      });
      await watchShifts(page);
      await page.goto(SERVER);
      await expect(page.locator('[data-outline="admin:server"]')).toBeVisible();
      const asked: Read[] = readsOf('/admin/servers');
      for (const read of order === 'in turn' ? asked : asked.reverse()) {
        await step(page, read);
        await reads.answer(read);
      }
      await expect(title(page, NAME)).toBeVisible();
      await expect(page.getByText('Loading history…')).toBeVisible();
      const facts = page.getByText('exp-0');
      const before = await facts.boundingBox();
      await step(page, 'history');
      release();
      await expect(page.getByRole('img', { name: 'CPU usage (%)' })).toBeVisible();
      expect(await facts.boundingBox()).toEqual(before);
      await step(page, 'end');
      const shifts = await page.evaluate(() => window.layoutShifts);
      const total = shifts.reduce((sum, { value }) => sum + value, 0);
      expect(total, JSON.stringify(shifts, null, 1)).toBeLessThan(0.01);
    });

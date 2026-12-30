import type { Page } from '@playwright/test';
import type { ComputeSetup } from '../src/lib/api/compute';
import { heldAdministrator, step, watchShifts, type Read } from './adminPages';
import { expect, test } from './network-change';

// The pages behind the server settings: Cloud accounts, SSH keys and Server setup.

const ADMIN = '**/api/admin/agent';

const connection = (index: number, provider_id: string) => ({
  id: `connection-${provider_id}-${index}`,
  name: provider_id === 'existing_ssh' ? `key ${index}` : `account ${index}`,
  provider_id,
  configuration: {},
  status: 'verified',
  masked_summary: '',
  revision: 1,
  blocked_reasons: [],
  observed_at: '2026-12-20T00:00:00Z',
  public_key_fingerprint: 'SHA256:c29tZS1maW5nZXJwcmludC1vZi1hLWtleS1mb3ItdGVzdHM',
  host_keys: [],
});
const connections = ['existing_ssh', 'cloudlab'].flatMap((provider) =>
  Array.from({ length: 4 }, (_, index) => connection(index, provider)),
);

const providers = {
  providers: [],
  deployment_profiles: [],
  secret_store_configured: true,
  ssh_connection_id: connections[0].id,
};

const PROVIDERS = [
  ['cloudlab', 'CloudLab'],
  ['existing_ssh', 'Existing server over SSH'],
].map(([id, label]) => ({
  id,
  label,
  modes: ['provision'],
  capabilities: {},
  fields: [],
  connection_fields: [],
}));

const setups = Array.from(
  { length: 6 },
  (_, index): ComputeSetup => ({
    id: `automatic-${index}`,
    label: `Prepared ${index}`,
    revision: 1,
    automatic: true,
    ready: true,
    pending: false,
    created_at: '2026-12-20T00:00:00Z',
    deployment_sha: 'c'.repeat(40),
    servers: index === 0 ? [{ id: 'server-0', name: 'atlas' }] : [],
    autoscaling: false,
    removable: index !== 0,
    control_plane: null,
  }),
);

const status = {
  available: true,
  deployment_sha: 'c'.repeat(40),
  blocked_reasons: [],
  defaults: {
    control: {
      connection_id: 'connection-existing_ssh-0',
      address: 'control.example.test',
      port: 22,
      username: 'operator',
    },
    chat_network_pool: '172.29.0.0/16',
    dns_server: '192.0.2.53',
    protected_cidrs: ['203.0.113.0/24'],
    slots: 6,
  },
  pending_request_id: null,
};

const PAGES: Record<string, { reads: Read[]; row: string }> = {
  'cloud-accounts': {
    reads: ['connections', 'providers', 'autoScaling', 'servers'],
    row: 'account 3',
  },
  'ssh-keys': { reads: ['servers', 'connections', 'autoScaling', 'providers'], row: 'key 3' },
  setup: { reads: ['providers', 'connections', 'audit'], row: 'Prepared 5' },
};

/** As on a deployment without the parts that a prepared server gets. */
const blocked = {
  ...status,
  available: false,
  blocked_reasons: [
    {
      code: 'release_bundle_missing',
      message:
        'Preparing servers needs the Host bundle included in the control-plane release. Update ' +
        'the deployment, or use Add by hand under Server setup.',
    },
  ],
  defaults: null,
};

async function open(page: Page, name: string, setup: object = status, prepared = setups) {
  const reads = await heldAdministrator(page, 'few', {
    connections: { connections },
    providers,
  });
  await page.route(`${ADMIN}/compute-deployment-profiles`, (route) =>
    route.fulfill({ json: { setups: prepared } }),
  );
  await page.route(`${ADMIN}/compute-automatic-setup`, (route) => route.fulfill({ json: setup }));
  await watchShifts(page);
  await page.goto(`/admin/settings/servers/${name}`);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  return reads;
}

for (const [size, viewport] of [
  ['desktop', { width: 1084, height: 685 }],
  ['400 px', { width: 400, height: 760 }],
] as const)
  test.describe(size, () => {
    test.use({ viewport });

    for (const [name, { reads: order, row }] of Object.entries(PAGES))
      test(`${name} stays where it is as its answers arrive`, async ({ page }) => {
        const reads = await open(page, name);
        await expect(page.locator('[data-outline]').first()).toBeVisible();
        for (const read of [...order, 'configuration', 'queue'] as Read[]) {
          await step(page, read);
          await reads.answer(read);
        }
        await expect(page.getByText(row, { exact: true })).toBeVisible();
        await step(page, 'end');
        const shifts = await page.evaluate(() => window.layoutShifts);
        const total = shifts.reduce((sum, { value }) => sum + value, 0);
        expect(total, JSON.stringify(shifts, null, 1)).toBeLessThan(0.01);
        const beyond = await page
          .locator('#agents-workspace')
          .evaluate((main) => main.scrollWidth - main.clientWidth);
        expect(beyond, 'how far the page scrolls sideways').toBe(0);
      });

    test('the reason why servers cannot be prepared pushes nothing down', async ({ page }) => {
      const reads = await open(page, 'setup', blocked);
      await expect(page.locator('[data-outline]').first()).toBeVisible();
      for (const read of [...PAGES.setup.reads, 'configuration', 'queue'] as Read[]) {
        await step(page, read);
        await reads.answer(read);
      }
      const reason = page.getByRole('alert').filter({ hasText: 'needs the Host bundle' });
      await expect(reason).toBeVisible();
      await expect(page.getByText('Prepared 5', { exact: true })).toBeVisible();
      await step(page, 'end');
      expect(await page.evaluate(() => window.layoutShifts)).toEqual([]);
    });

    test('what stands beside the title stays there, with nothing prepared too', async ({
      page,
    }) => {
      const reads = await open(page, 'setup', status, []);
      const link = page.getByRole('link', { name: 'Add by hand' });
      const prepare = page.getByRole('button', { name: /Prepare/ });
      const places = async () => [await link.boundingBox(), await prepare.boundingBox()];
      await expect(prepare).toBeDisabled();
      const before = await places();
      for (const read of [...PAGES.setup.reads, 'configuration', 'queue'] as Read[])
        await reads.answer(read);
      await expect(page.getByText('Not prepared', { exact: true })).toBeVisible();
      await expect(prepare).toBeEnabled();
      expect(await places()).toEqual(before);
    });

    test('what is needed first pushes the form of a new server nowhere', async ({ page }) => {
      const reads = await heldAdministrator(page, 'few', {
        connections: { connections },
        providers: { ...providers, providers: PROVIDERS },
      });
      let answerSetup = () => {};
      const asked = new Promise<void>((answer) => (answerSetup = answer));
      await page.route(`${ADMIN}/compute-deployment-profiles`, (route) =>
        route.fulfill({ json: { setups: [] } }),
      );
      await page.route(`${ADMIN}/compute-automatic-setup`, async (route) => {
        await asked;
        await route.fulfill({ json: blocked });
      });
      await watchShifts(page);
      await page.goto('/admin/servers/add');
      for (const read of ['servers', 'connections', 'providers', 'audit'] as Read[]) {
        await step(page, read);
        await reads.answer(read);
      }
      await step(page, 'setup');
      answerSetup();
      const needed = page.getByRole('region', { name: 'Needed first' });
      await expect(needed).toContainText('needs the Host bundle');
      await expect(page.getByRole('textbox', { name: 'Name' })).toBeVisible();
      await step(page, 'end');
      expect(await page.evaluate(() => window.layoutShifts)).toEqual([]);
    });
  });

test('a link to a value of the server setup opens the form at it', async ({ page }) => {
  const reads = await open(page, 'setup#server_setup.protected_cidrs');
  for (const read of [...PAGES.setup.reads, 'configuration', 'queue'] as Read[])
    await reads.answer(read);
  const dialog = page.getByRole('dialog', { name: 'Prepare again?' });
  await expect(dialog.getByRole('textbox', { name: 'Blocked networks' })).toBeFocused();
});

test('the search of the console opens that form from the page itself, each time', async ({
  page,
}) => {
  const reads = await open(page, 'setup');
  for (const read of [...PAGES.setup.reads, 'queue', 'configuration'] as Read[])
    await reads.answer(read);
  await expect(page.getByText('Prepared 5', { exact: true })).toBeVisible();
  const search = page.getByRole('dialog', { name: 'Search', exact: true });
  const dialog = page.getByRole('dialog', { name: 'Prepare again?' });
  for (const time of ['first', 'second']) {
    await page.keyboard.press('ControlOrMeta+k');
    await expect(search.getByRole('combobox')).toBeFocused();
    await page.keyboard.type('dns server');
    await expect(search.getByRole('option', { name: /^DNS server/ })).toBeVisible();
    await page.keyboard.press('Enter');
    await expect(dialog.getByRole('textbox', { name: 'DNS server' }), time).toBeFocused();
    await expect(search).toHaveCount(0);
    await expect(page).toHaveURL(/\/servers\/setup#server_setup\.dns_server$/);
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
  }
  // Back leads to the page as it was opened.
  await page.goBack();
  await expect(page).toHaveURL(/\/servers\/setup$/);
  await expect(page.getByText('Prepared 5', { exact: true })).toBeVisible();
});

test('Add server says what is needed first, and is as wide as a phone', async ({ page }) => {
  await page.setViewportSize({ width: 400, height: 760 });
  const reads = await heldAdministrator(page, 'few');
  await page.goto('/admin/servers/add');
  for (const read of ['servers', 'connections', 'providers'] as Read[]) await reads.answer(read);
  await expect(page.getByRole('region', { name: 'Needed first' })).toBeVisible();
  await page.getByRole('radio', { name: 'Own server' }).check({ force: true });
  await expect(page.getByRole('button', { name: 'Check and add' })).toBeDisabled();
  const beyond = await page
    .locator('#agents-workspace')
    .evaluate((main) => main.scrollWidth - main.clientWidth);
  expect(beyond, 'how far the page scrolls sideways').toBe(0);
});

test.describe('under a finger', () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

  for (const name of ['cloud-accounts', 'ssh-keys'])
    test(`a name of ${name} takes a press over 44 px`, async ({ page }) => {
      const reads = await open(page, name);
      for (const read of [...PAGES[name].reads, 'configuration', 'queue'] as Read[])
        await reads.answer(read);
      await expect(page.getByText(PAGES[name].row, { exact: true })).toBeVisible();
      // The line under a name lies in its reach, and must not take the press.
      const reached = await page.locator('[data-row-opener]').evaluateAll((names) =>
        names.map((control) => {
          control.scrollIntoView({ block: 'center' });
          const { x, y, width, height } = control.getBoundingClientRect();
          let rows = 0;
          for (let at = Math.ceil(y); at < y + height; at += 1)
            if (control.contains(document.elementFromPoint(x + width / 2, at))) rows += 1;
          return rows;
        }),
      );
      expect(reached).toHaveLength(4);
      expect(Math.min(...reached)).toBeGreaterThanOrEqual(44);
    });
});

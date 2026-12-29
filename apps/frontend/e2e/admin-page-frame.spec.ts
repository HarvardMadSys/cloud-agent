import { type Page } from '@playwright/test';
import { answerTo, settings } from './adminPages';
import { ADMIN_DETAILS, ADMIN_TABS, routeAdmin } from './adminTabFixtures';
import { expect, test } from './network-change';

// Every admin page scrolls with the app's main column and has no scroll box of its own, so what
// sticks on a page sticks to the window, and a phone never scrolls one sideways.

const OTHERS = [
  { name: 'Teams', path: '/admin/users/teams', answered: 'Fixture team' },
  { name: 'Sign-up policy', path: '/admin/users/policy', answered: 'Older than' },
  { name: 'Announcements', path: '/admin/users/announcements', answered: 'No announcements yet' },
  { name: 'GitHub App', path: '/admin/settings/github-app', answered: 'Back to Integrations' },
];

/** One word, which no line can break by itself. */
const WIDE = 'aNameThatIsWiderThanAPhone'.repeat(4);

const SETTINGS_TABS = [
  { tab: 'general', answered: 'Appearance setting 0' },
  { tab: 'accounts', answered: 'Accounts setting 0' },
  { tab: 'content', answered: 'Attachments setting 0' },
  { tab: 'models', answered: WIDE },
  { tab: 'integrations', answered: 'Source control setting 0' },
  { tab: 'compute', answered: 'Compute setting 0' },
  { tab: 'sandbox', answered: 'Turn time limit' },
  { tab: 'versions', answered: 'Agent versions setting 0' },
  { tab: 'operations', answered: 'Operations setting 0' },
  { tab: 'admin-tokens', answered: WIDE },
];

/** The settings pages with values wider than a phone, where only their own boxes can hold them. */
async function routeLongSettings(page: Page) {
  await routeAdmin(page);
  const saved = settings();
  const pool = answerTo('hosts', 'many') as { hosts: object[] };
  const answers = {
    settings: {
      ...saved,
      values: Object.fromEntries(Object.keys(saved.values).map((key) => [key, WIDE])),
    },
    'runner-hosts': {
      ...pool,
      hosts: pool.hosts.map((host) => ({
        ...host,
        runtime_versions_available: { 'claude-code': ['2.1.0', '2.1.0-beta.20261201'] },
      })),
      host_setting_definitions: [
        {
          key: 'agent_timeout_s',
          label: 'Turn time limit',
          env: 'AGENT_TIMEOUT_S',
          description: 'How long one turn may run.',
          unit: 'seconds',
          default: 3600,
          minimum: 60,
          maximum: 86400,
          scope: 'runner',
        },
      ],
    },
    'runtime-upgrades': { runtimes: [], registry_waiting_on: [] },
    'admin-tokens': {
      tokens: [
        {
          id: 'atok_1',
          name: WIDE,
          purpose: WIDE,
          scope: 'read',
          owner: { account_id: 'browser-owner', label: WIDE, deleted: false },
          created_at: '2026-12-01T00:00:00Z',
          expires_at: '2027-12-01T00:00:00Z',
          revoked_at: null,
          last_used_at: null,
          last_used_ip: null,
          state: 'active',
        },
      ],
      default_expiry_days: 90,
      max_expiry_days: 365,
    },
    'operator-model-connections': {
      connections: [
        {
          id: 'oconn_1',
          name: WIDE,
          base_url: `https://${WIDE}.example.test/v1`,
          models: [WIDE],
          enabled: true,
          prices: {},
          model_status: [
            {
              model: WIDE,
              status: 'ready',
              category: null,
              message: '',
              runtimes: ['claude-code', 'codex'],
              paths: [],
              protocols: {},
              checked_at: '2026-12-01T00:00:00Z',
              efforts: {},
              efforts_checked_at: null,
            },
          ],
          key_refused_at: null,
          created_at: '2026-12-01T00:00:00Z',
          updated_at: '2026-12-01T00:00:00Z',
        },
      ],
      relay_hosts: 1,
      feature_enabled: true,
    },
  };
  for (const [name, json] of Object.entries(answers))
    await page.route(`**/api/admin/agent/${name}`, (route) =>
      route.request().method() === 'GET' ? route.fulfill({ json }) : route.fallback(),
    );
}

/** The boxes around the page's heading that scroll, or would once their content is larger. */
const scrollers = (page: Page) =>
  page.getByRole('heading', { level: 1 }).evaluate((heading) => {
    const found: string[] = [];
    for (let at = heading.parentElement; at; at = at.parentElement) {
      const { overflowX, overflowY } = getComputedStyle(at);
      if (/auto|scroll/.test(`${overflowX} ${overflowY}`)) found.push(at.id || at.className);
    }
    return found;
  });

async function expectOneScroller(page: Page) {
  expect(await scrollers(page)).toEqual(['agents-workspace']);
  const beyond = await page
    .locator('#agents-workspace')
    .evaluate((main) => main.scrollWidth - main.clientWidth);
  expect(beyond, 'how far the page scrolls sideways').toBe(0);
}

for (const width of [390, 1280])
  test.describe(`${width} px wide`, () => {
    test.use({ viewport: { width, height: 760 } });
    for (const { name, path, answered } of [...ADMIN_TABS, ...OTHERS, ...ADMIN_DETAILS])
      test(`${name} scrolls with the main column alone, and not sideways`, async ({ page }) => {
        await routeAdmin(page);
        await page.goto(path);
        await expect(page.getByRole('main').getByText(answered).first()).toBeVisible();
        await expectOneScroller(page);
      });
    for (const { tab, answered } of SETTINGS_TABS)
      test(`the ${tab} settings scroll with the main column alone, and not sideways`, async ({
        page,
      }) => {
        await routeLongSettings(page);
        await page.goto(`/admin/settings?tab=${tab}`);
        const panel = page.getByRole('main').getByRole('tabpanel');
        await expect(panel.getByText(answered).first()).toBeVisible();
        await expectOneScroller(page);
      });
    test('the bar that reviews changed settings is as wide as the page', async ({ page }) => {
      await routeLongSettings(page);
      await page.goto('/admin/settings?tab=accounts');
      await page
        .getByRole('button', { name: /^Edit / })
        .first()
        .click();
      await page.getByRole('textbox', { name: 'Accounts setting 0' }).fill(`${WIDE}2`);
      const review = page.getByRole('button', { name: /^Review .* changes$/ });
      await expect(review).toBeEnabled();
      await expect(review).toBeInViewport({ ratio: 1 });
      await expect(page.getByText('1 unsaved change')).toBeInViewport({ ratio: 1 });
      await expectOneScroller(page);
    });
  });

test('on a phone the one icon of a page stands beside its title', async ({ page }) => {
  await routeAdmin(page);
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto('/admin/sessions/thread_1');
  const title = page.locator('#agents-workspace').getByRole('heading', { level: 1 });
  await expect(title).toContainText('a-name-without-a-break');
  const refresh = page.locator('#agents-workspace').getByRole('button', { name: /^Refresh/ });
  const [text, icon] = [(await title.boundingBox())!, (await refresh.boundingBox())!];
  expect(icon.x).toBeGreaterThanOrEqual(text.x + text.width);
  expect(icon.y).toBeLessThan(text.y + text.height);
  // The column's edge, which the page's other blocks end at.
  const main = (await page.locator('#agents-workspace header').first().boundingBox())!;
  expect(icon.x + icon.width).toBeCloseTo(main.x + main.width, 0);
});

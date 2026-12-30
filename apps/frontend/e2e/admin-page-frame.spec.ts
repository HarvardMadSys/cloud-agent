import { type Page } from '@playwright/test';
import { SETTINGS_PAGES } from '../src/test/settings';
import { answerTo } from './adminPages';
import { ADMIN_DETAILS, ADMIN_TABS, routeAdmin } from './adminTabFixtures';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

// Every admin page scrolls with the app's main column and has no scroll box of its own, so what
// sticks on a page sticks to the window, and a phone never scrolls one sideways.

const OTHERS = [
  { name: 'Teams', path: '/admin/users/teams', answered: 'Fixture team' },
  { name: 'Sign-up policy', path: '/admin/users/policy', answered: 'Delete old sign-in records' },
  { name: 'Announcements', path: '/admin/users/announcements', answered: 'No announcements yet' },
  { name: 'GitHub App', path: '/admin/settings/github-app', answered: 'Back to Integrations' },
];

/** One word, which no line can break by itself. */
const WIDE = 'aNameThatIsWiderThanAPhone'.repeat(4);

const SUBJECTS = [
  { subject: 'general', answered: 'Service name' },
  { subject: 'sign-in', answered: 'Issuer' },
  { subject: 'messages', answered: 'SMTP host' },
  { subject: 'tasks', answered: 'Running turns' },
  { subject: 'models', answered: 'Authorization page' },
  { subject: 'integrations', answered: 'Callback address' },
  { subject: 'sandboxes', answered: 'Longest turn' },
  { subject: 'servers', answered: 'Package registry' },
  { subject: 'auto-scaling', answered: 'Auto-scaling' },
  { subject: 'security', answered: 'Backup download' },
  { subject: 'alerts', answered: 'Webhook' },
];

/** Every text of the settings, saved as one long word. */
const LONG_VALUES = Object.fromEntries(
  SETTINGS_PAGES.flatMap(({ groups }) =>
    groups.flatMap(({ settings }) =>
      settings
        .filter(({ kind, secret, choices, refers_to: refersTo }) =>
          Boolean(kind === 'string' && !secret && !choices && !refersTo),
        )
        .map(({ document, key }) => [`${document}/${key}`, { value: WIDE }]),
    ),
  ),
);

/** The settings pages with values wider than a phone, where only their own boxes can hold them. */
async function routeLongSettings(page: Page) {
  await routeAdmin(page);
  await new SettingsServer(LONG_VALUES).route(page);
  const pool = answerTo('hosts', 'many') as { hosts: object[] };
  const answers = {
    'runner-hosts': {
      ...pool,
      hosts: pool.hosts.map((host) => ({
        ...host,
        runtime_versions_available: { 'claude-code': ['2.1.0', '2.1.0-beta.20261201'] },
      })),
    },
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
        // A list has some of its values twice, for a wide and for a narrow window.
        const shown = page.getByRole('main').getByText(answered).filter({ visible: true });
        await expect(shown.first()).toBeVisible();
        await expectOneScroller(page);
      });
    for (const { subject, answered } of SUBJECTS)
      test(`the ${subject} settings scroll with the main column alone, and not sideways`, async ({
        page,
      }) => {
        await routeLongSettings(page);
        await page.goto(`/admin/settings/${subject}`);
        const main = page.locator('#agents-workspace');
        await expect(main.getByText(answered).filter({ visible: true }).first()).toBeVisible();
        await expectOneScroller(page);
      });
    test('Security with a long token scrolls with the main column alone, and not sideways', async ({
      page,
    }) => {
      await routeLongSettings(page);
      await page.goto('/admin/security');
      await expect(
        page.getByRole('main').getByRole('button', { name: WIDE }).first(),
      ).toBeVisible();
      await expectOneScroller(page);
    });
    test('the bar of unsaved settings fits the window', async ({ page }) => {
      await routeLongSettings(page);
      await page.goto('/admin/settings/general');
      await page.getByRole('textbox', { name: 'Service name' }).fill(`${WIDE}2`);
      const review = page.getByRole('button', { name: 'Review', exact: true });
      await expect(review).toBeEnabled();
      await expect(review).toBeInViewport({ ratio: 1 });
      await expect(page.getByText('1 unsaved change')).toBeInViewport({ ratio: 1 });
      await expectOneScroller(page);
    });
  });

test.describe('on a phone the one icon of a page stands beside its title', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 800 } });
  for (const [path, icon] of [
    ['/admin/users', 'Sign-up rules'],
    ['/admin/users/teams/ateam_1', 'Refresh'],
    ['/admin/sessions/thread_1', 'Refresh task'],
  ])
    test(`${path}, whose title is long`, async ({ page }) => {
      await routeAdmin(page);
      await page.goto(path);
      const head = page.locator('#agents-workspace header').first();
      const action = head.getByLabel(icon, { exact: true });
      await expect(action).toBeVisible();
      const title = head.getByRole('heading', { level: 1 });
      await title.evaluate((h1) => {
        h1.firstChild!.textContent = 'A title that needs more than one line on a phone';
      });
      const [text, box, row] = [
        (await title.boundingBox())!,
        (await action.boundingBox())!,
        (await head.boundingBox())!,
      ];
      expect(text.height).toBeGreaterThan(60);
      expect(box.x).toBeGreaterThanOrEqual(text.x + text.width);
      expect(box.y).toBeLessThan(text.y + 10);
      expect([box.width, box.height].map(Math.round)).toEqual([44, 44]);
      // The column's edge, which the page's other blocks end at.
      expect(box.x + box.width).toBeCloseTo(row.x + row.width, 0);
    });
});

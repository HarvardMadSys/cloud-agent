import { type Page } from '@playwright/test';
import { expect, test } from './network-change';

const lead = {
  id: '01LEAD',
  email: 'lead@example.test',
  email_verified: true,
  status: 'active',
  is_admin: true,
  waitlist: {
    status: 'approved',
    purpose: null,
    review_reason: null,
    version: 3,
    submitted_at: '2026-10-20T00:00:00Z',
    reviewed_at: '2026-10-21T00:00:00Z',
  },
  created_at: '2026-10-20T00:00:00Z',
  last_login_at: '2026-11-02T00:00:00Z',
  last_active_at: '2026-11-19T12:00:00Z',
  identity: { label: 'lead@example.test', user_name: 'Grace Hopper', identity_verified: true },
  teams: [
    { id: 'team-lab', name: 'Compiler lab', role: 'owner' },
    { id: 'team-side', name: 'Side project', role: 'member' },
  ],
};
const applicant = {
  ...lead,
  id: '01APPLICANT',
  email: 'applicant@example.test',
  is_admin: false,
  waitlist: {
    ...lead.waitlist,
    status: 'pending',
    purpose: 'Coursework for a systems class, mostly small repositories.',
    reviewed_at: null,
  },
  last_login_at: null,
  last_active_at: null,
  identity: { label: 'applicant@example.test', user_name: null, identity_verified: true },
  teams: [],
};

const leadCredentials = [
  {
    kind: 'model_key',
    id: 'mconn_1',
    name: 'Compiler lab key',
    provider: 'https://inference.compiler-lab.example/openai/deployments/long-path/v1',
    identifier: null,
    enabled: true,
    added_at: '2026-11-03T12:00:00Z',
    last_used_at: '2026-11-18T12:00:00Z',
  },
  {
    kind: 'kept_sign_in',
    id: 'codex',
    name: 'Codex',
    provider: 'ChatGPT',
    identifier: null,
    enabled: true,
    added_at: '2026-11-10T12:00:00Z',
    last_used_at: null,
  },
  {
    kind: 'ssh_server',
    id: '5d1f0000-0000-4000-8000-000000000001',
    name: 'build-box',
    provider: 'deploy@203.0.113.5:22',
    identifier: 'SHA256:q1w2e3r4t5y6u7i8o9p0a1s2d3f4g5h6j7k8l9z0x1c',
    enabled: true,
    added_at: '2026-11-12T12:00:00Z',
    last_used_at: null,
  },
];

async function asAdministrator(page: Page, listed: URL[]) {
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
  await page.route('**/api/admin/agent/settings', (route) =>
    route.fulfill({
      json: {
        revision: 1,
        definitions: [],
        values: {},
        secret_configured: {},
        setup: { required: false, groups: [], bootstrap_missing: [] },
      },
    }),
  );
  await page.route('**/api/v1/admin/accounts?*', (route) => {
    const url = new URL(route.request().url());
    listed.push(url);
    const pending = url.searchParams.get('status') === 'pending';
    route.fulfill({
      json: {
        accounts: pending ? [applicant] : [lead, applicant],
        total: pending ? 1 : 2,
        counts: { all: 2, 'admission:pending': 1, 'admission:approved': 1 },
      },
    });
  });
  await page.route('**/api/v1/admin/accounts/01LEAD', (route) => route.fulfill({ json: lead }));
  await page.route('**/api/v1/admin/accounts/01LEAD/credentials', (route) =>
    route.fulfill({ json: { credentials: leadCredentials } }),
  );
}

test('Users follows the Overview in the admin sections, and its filter survives a reload', async ({
  page,
}) => {
  const listed: URL[] = [];
  await asAdministrator(page, listed);
  await page.goto('/admin/users');

  const sections = page.getByRole('navigation', { name: 'Admin sections' }).getByRole('link');
  await expect(sections.nth(0)).toHaveText('Overview');
  await expect(sections.nth(1)).toHaveText('Users');
  await expect(sections.nth(1)).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('link', { name: 'Compiler lab (owner)' })).toHaveAttribute(
    'href',
    '/admin/users/teams/team-lab',
  );

  await page
    .getByRole('group', { name: 'Show' })
    .getByRole('button', { name: /Waiting/ })
    .click();
  await expect(page).toHaveURL(/\/admin\/users\?status=pending$/);
  await expect(page.getByText('lead@example.test')).toHaveCount(0);
  expect(listed.at(-1)?.searchParams.get('status')).toBe('pending');

  await page.reload();
  await expect(
    page.getByRole('group', { name: 'Show' }).getByRole('button', { name: /Waiting/ }),
  ).toHaveAttribute('aria-pressed', 'true');
});

test('an account opens at an address of its own from its row', async ({ page }) => {
  await asAdministrator(page, []);
  await page.goto('/admin/users');
  await page.getByRole('row').filter({ hasText: 'Grace Hopper' }).getByText('Active').click();
  await expect(page).toHaveURL(/\/admin\/users\/01LEAD$/);
  await expect(page.getByText('lead@example.test · 01LEAD')).toBeVisible();
  await expect(page.getByRole('region', { name: 'Review lead@example.test' })).toBeVisible();
  await page.reload();
  await expect(page.getByText('Last active', { exact: true })).toBeVisible();
  await expect(page.getByText('11/19/2026')).toBeVisible();
  await page.getByRole('link', { name: 'Back to users' }).click();
  await expect(page).toHaveURL(/\/admin\/users$/);
});

test("an account's page goes back to the view it was opened from", async ({ page }) => {
  await asAdministrator(page, []);
  await page.goto('/admin/users?q=Grace');
  await page.getByRole('link', { name: 'Grace Hopper' }).click();
  await expect(page).toHaveURL(/\/admin\/users\/01LEAD\?from=q%3DGrace$/);
  await expect(page.getByText('Last active', { exact: true })).toBeVisible();
  await page.reload();
  await page.getByRole('link', { name: 'Back to users' }).click();
  await expect(page).toHaveURL(/\/admin\/users\?q=Grace$/);
  await expect(page.getByRole('searchbox')).toHaveValue('Grace');
});

test("an account's page lists what it connected, without widening the page", async ({ page }) => {
  await asAdministrator(page, []);
  await page.goto('/admin/users/01LEAD');
  const connected = page.getByRole('region', { name: 'Connected credentials' });
  await expect(connected.getByRole('heading', { name: 'Model API keys (1)' })).toBeVisible();
  await expect(connected.getByText('Compiler lab key')).toBeVisible();
  await expect(connected.getByText('ChatGPT plan')).toBeVisible();
  await expect(connected.getByText(/^SHA256:q1w2e3/)).toBeVisible();
  const about = page.getByRole('dialog', { name: 'About Connected credentials' });
  await connected.getByRole('button', { name: 'About Connected credentials' }).click();
  await expect(about).toContainText(
    'ends all use of them, but they stay stored until it is erased',
  );
  await page.keyboard.press('Escape');
  await expect(about).toBeHidden();
  const overflow = await page.evaluate(() => {
    const workspace = document.getElementById('agents-workspace')!;
    return {
      page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      workspace: workspace.scrollWidth - workspace.clientWidth,
    };
  });
  expect(overflow.page).toBeLessThanOrEqual(0);
  expect(overflow.workspace).toBeLessThanOrEqual(0);
});

test("the list never scrolls sideways: its last columns fold into the account's page", async ({
  page,
}) => {
  await asAdministrator(page, []);
  const headings = page.getByRole('columnheader');
  for (const [width, shown] of [
    [1440, ['User', 'Access', 'Account', 'Teams', 'Last active', 'Joined']],
    [1084, ['User', 'Access', 'Account', 'Teams', 'Last active']],
    [390, ['User']],
  ] as const) {
    await page.setViewportSize({ width, height: 760 });
    await page.goto('/admin/users');
    await expect(page.getByRole('link', { name: 'Grace Hopper' })).toBeVisible();
    await expect(headings.filter({ visible: true })).toHaveText([...shown]);
    const over = await page.evaluate(() => {
      const main = document.getElementById('agents-workspace')!;
      return main.scrollWidth - main.clientWidth;
    });
    expect(over, `at ${width}px`).toBeLessThanOrEqual(0);
  }
  // What no column says, the row says under or beside the name.
  await expect(page.getByRole('row').filter({ hasText: 'applicant@' })).toContainText('Waiting');
});

test('a filter combines the states, and is named under the bar', async ({ page }) => {
  await asAdministrator(page, []);
  await page.goto('/admin/users');
  const views = page.getByRole('group', { name: 'Show' });
  await views.getByRole('button', { name: /^Approved/ }).click();
  await expect(views.getByRole('button', { pressed: true })).toHaveText(/^Approved/);
  await page.getByRole('button', { name: 'Sort and filter' }).click();
  await page.getByRole('combobox', { name: 'Account state' }).click();
  await page.getByRole('option', { name: 'Suspended' }).click();
  await expect(page).toHaveURL(/\/admin\/users\?status=approved&state=suspended$/);
  await expect(views.getByRole('button', { pressed: true })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Remove the filter Account state' }).click();
  await expect(page).toHaveURL(/\/admin\/users\?status=approved$/);
});

test('applications ticked are named before they are approved, and only they are', async ({
  page,
}) => {
  await asAdministrator(page, []);
  const people = ['ada', 'bo', 'cy'].map((id) => ({
    ...applicant,
    id,
    identity: { ...applicant.identity, label: `${id}@example.test`, user_name: `Person ${id}` },
  }));
  const decided: string[] = [];
  await page.route('**/api/v1/admin/accounts?*', (route) => {
    const accounts = people.filter(({ id }) => !decided.includes(id));
    return route.fulfill({
      json: { accounts, total: accounts.length, counts: { 'admission:pending': accounts.length } },
    });
  });
  for (const person of people)
    await page.route(`**/api/v1/admin/accounts/${person.id}`, (route) => {
      expect(route.request().postDataJSON()).toEqual({
        action: 'approve',
        reason: '',
        expected_version: 3,
      });
      decided.push(person.id);
      return route.fulfill({ json: person });
    });
  await page.goto('/admin/users?status=pending');
  const table = page.getByRole('table', { name: 'People' });
  const place = await table.boundingBox();
  await page.getByRole('checkbox', { name: 'Select ada@example.test' }).check();
  await page.getByRole('checkbox', { name: 'Select cy@example.test' }).check();
  // The bar for them stands in the place of the search, so the rows stay where they are.
  const bar = page.getByRole('group', { name: '2 selected' });
  expect(await table.boundingBox()).toEqual(place);
  await bar.getByRole('button', { name: 'Approve' }).click();
  const question = page.getByRole('dialog', { name: 'Approve access for 2 people' });
  await expect(question.getByRole('listitem')).toHaveCount(2);
  await expect(question.getByRole('button', { name: 'Cancel' })).toBeFocused();
  await question.getByRole('button', { name: 'Approve access for 2 people' }).click();
  await expect(question).toBeHidden();
  await expect(page.getByText('Approved 2 people')).toBeVisible();
  expect(decided).toEqual(['ada', 'cy']);
  await expect(page.getByRole('link', { name: 'Person bo' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Person ada' })).toHaveCount(0);
  await expect(bar).toHaveCount(0);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

  test("an account's connected credentials wrap inside the phone's width", async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/users/01LEAD');
    const connected = page.getByRole('region', { name: 'Connected credentials' });
    await expect(connected.getByText('Compiler lab key')).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(0);
    const card = (await connected.boundingBox())!;
    for (const text of [/^https:\/\/inference\.compiler-lab/, /^SHA256:q1w2e3/]) {
      const line = (await connected.getByText(text).boundingBox())!;
      expect(line.x).toBeGreaterThanOrEqual(card.x);
      expect(line.x + line.width).toBeLessThanOrEqual(card.x + card.width);
    }
    expect(card.x + card.width).toBeLessThanOrEqual(390);
  });

  test('every control of the list is a touch-sized target', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/users?status=pending');
    await expect(page.getByRole('table')).toBeVisible();
    await page.getByRole('checkbox', { name: 'Select applicant@example.test' }).check();
    const bar = page.getByRole('group', { name: '1 selected' });
    const inBar = await bar.getByRole('button').all();
    expect(inBar).toHaveLength(3);
    for (const target of inBar) {
      const box = (await target.boundingBox())!;
      expect(box.height).toBeGreaterThanOrEqual(44);
      expect(box.x + box.width).toBeLessThanOrEqual(390);
    }
    await bar.getByRole('button', { name: 'Clear' }).click();
    const targets = [
      ...(await page.getByRole('group', { name: 'Show' }).getByRole('button').all()),
      page.getByRole('button', { name: 'Sort and filter' }),
      page.getByRole('button', { name: 'Refresh' }),
      page.getByRole('link', { name: 'Sign-up rules' }),
    ];
    expect(targets.length).toBeGreaterThan(5);
    for (const target of targets) {
      expect((await target.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    }
  });

  test('an application says how long it has waited and whose name it shares', async ({ page }) => {
    await asAdministrator(page, []);
    const namesake = {
      ...applicant,
      waitlist: {
        ...applicant.waitlist,
        submitted_at: new Date(Date.now() - 3 * 86_400_000 - 3_600_000).toISOString(),
      },
      identity: { ...applicant.identity, user_name: 'Grace Hopper' },
      same_name: {
        total: 1,
        accounts: [
          {
            id: '01LEAD',
            label: 'a-long-sign-in-address-for-the-lead@example.test',
            is_admin: true,
          },
        ],
      },
    };
    await page.route('**/api/v1/admin/accounts?*', (route) =>
      route.fulfill({
        json: {
          accounts: [namesake, lead],
          total: 2,
          counts: { all: 2, 'admission:pending': 1, 'admission:approved': 1 },
        },
      }),
    );
    await page.goto('/admin/users');
    await page.route('**/api/v1/admin/accounts/01APPLICANT', (route) =>
      route.fulfill({ json: namesake }),
    );
    await page.route('**/api/v1/admin/accounts/01APPLICANT/credentials', (route) =>
      route.fulfill({ json: { credentials: [] } }),
    );
    const row = page.getByRole('row').filter({ hasText: 'applicant@example.test' });
    await expect(row.getByText('3 days', { exact: true }).filter({ visible: true })).toBeVisible();

    await row.getByRole('link', { name: 'Grace Hopper' }).click();
    const panel = page.locator('#agents-workspace');
    await expect(
      panel.getByText('Another account already has the name “Grace Hopper”:'),
    ).toBeVisible();
    const link = panel.getByRole('link', {
      name: 'a-long-sign-in-address-for-the-lead@example.test',
    });
    const fit = await link.evaluate((element) => {
      const box = element.getBoundingClientRect();
      return {
        page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        inside: box.left >= 0 && box.right <= document.documentElement.clientWidth,
      };
    });
    expect(fit.page).toBeLessThanOrEqual(0);
    expect(fit.inside).toBe(true);
    await link.click();
    await expect(page).toHaveURL(/\/admin\/users\/01LEAD$/);
  });
});

test('suspending says what it stops before it applies, and the four actions compare', async ({
  page,
}) => {
  await asAdministrator(page, []);
  const impact = {
    running_turns: 2,
    queued_turns: 0,
    waiting_messages: 1,
    active_goals: 0,
    live_sandboxes: 1,
    resident_chats: 1,
    environment_runs: 0,
    environment_actions: 0,
    sessions: 3,
    teams_alone: 0,
    teams_shared: 1,
    sandboxes: 1,
    unsettled_environment_runs: 0,
    retained_archives: 0,
    retained_snapshots: 0,
    hosts_to_clear: [],
    left_on_removed_hosts: [],
    team_environments: 0,
    termination_open: false,
  };
  const counted: string[] = [];
  await page.route('**/api/v1/admin/accounts/01LEAD/impact', (route) => {
    counted.push(route.request().url());
    return route.fulfill({ json: impact });
  });
  await page.goto('/admin/users/01LEAD');
  await page.getByText('Compare Withdraw access, Suspend, Close and Erase').click();
  const table = page.getByRole('table', {
    name: 'What each of the four actions does to an account',
  });
  await expect(table.getByRole('columnheader')).toHaveText([
    'Effect',
    'Withdraw access',
    'Suspend',
    'Close',
    'Erase',
  ]);
  await page.getByRole('combobox', { name: 'Action' }).click();
  await page.getByRole('option', { name: 'Suspend account' }).click();
  expect(counted).toHaveLength(0);
  await page.getByRole('button', { name: 'Suspend account' }).click();
  const confirm = page.getByRole('alertdialog');
  const list = confirm.getByRole('list', { name: 'What this affects, counted now' });
  await expect(list.getByRole('listitem')).toHaveText([
    'Stops 2 running turns',
    'No queued turns',
    'Closes the agents and terminals in 1 running sandbox; its files stay',
    'No environment tests, prebuilds or actions running',
    'Pauses 1 waiting message',
    'No active goals',
    'Signs out 3 sessions',
    'Owns no team alone',
    'Owns 1 team other members use',
  ]);
  await expect(confirm.getByRole('button', { name: 'Suspend account' })).toBeEnabled();
  expect(counted).toHaveLength(1);
});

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
    .getByRole('group', { name: 'Account counts' })
    .getByRole('button', { name: /Waiting/ })
    .click();
  await expect(page).toHaveURL(/\/admin\/users\?status=pending$/);
  await expect(page.getByText('lead@example.test')).toHaveCount(0);
  // Security's list of administrators is read ahead, from the same address.
  const users = listed.filter((url) => !url.searchParams.has('admin'));
  expect(users.at(-1)?.searchParams.get('status')).toBe('pending');

  await page.reload();
  await expect(
    page.getByRole('group', { name: 'Account counts' }).getByRole('button', { name: /Waiting/ }),
  ).toHaveAttribute('aria-pressed', 'true');
});

test('an account opens at an address of its own from its name', async ({ page }) => {
  await asAdministrator(page, []);
  await page.goto('/admin/users');
  await page.getByRole('link', { name: 'Grace Hopper' }).click();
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

test.describe('beside the task list at 1,084px', () => {
  test.use({ viewport: { width: 1084, height: 685 } });

  const covered = (page: Page) =>
    page.evaluate(() => {
      const button = document
        .querySelector('[data-testid="columns-strip"] button')!
        .getBoundingClientRect();
      // Its outline, hidden from assistive technology, may still be fading over it.
      const table = document.querySelector('table:not([aria-hidden] *)')!;
      const card = table.parentElement!.getBoundingClientRect();
      const hits: string[] = [];
      for (const cell of table.querySelectorAll('thead th')) {
        const range = document.createRange();
        range.selectNodeContents(cell);
        for (const text of range.getClientRects()) {
          const left = Math.max(text.left, card.left);
          const right = Math.min(text.right, card.right);
          const across = left < button.right && right > button.left && right > left;
          if (across && text.top < button.bottom && text.bottom > button.top) {
            hits.push(cell.textContent ?? '');
          }
        }
      }
      return hits;
    });

  test('the columns past the card are faded at its edge, and a button beside the header scrolls to them', async ({
    page,
  }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/users');
    const scroller = page.getByRole('table').locator('..');
    const joined = page.getByRole('columnheader', { name: 'Joined' });
    await expect(joined).toBeAttached();
    const inView = async () => {
      const card = (await scroller.boundingBox())!;
      const header = (await joined.boundingBox())!;
      // A pixel of slack for the fractions of one a layout leaves.
      return header.x + header.width <= card.x + card.width + 1;
    };
    expect(await inView()).toBe(false);
    const fade = page.getByTestId('more-columns-fade');
    await expect(fade).toBeVisible();
    const head = (await page.getByRole('table').locator('thead').boundingBox())!;
    const strip = (await page.getByTestId('columns-strip').boundingBox())!;
    expect(Math.abs(strip.y - head.y)).toBeLessThanOrEqual(1);
    expect(Math.abs(strip.height - head.height)).toBeLessThanOrEqual(1);
    expect(await covered(page)).toEqual([]);

    await scroller.evaluate((element) => {
      element.scrollLeft = (element.scrollWidth - element.clientWidth) / 2;
    });
    expect(await covered(page)).toEqual([]);

    await page.getByRole('button', { name: 'Show the remaining columns' }).click();
    await expect.poll(inView).toBe(true);
    await expect(fade).toBeHidden();
    expect(await covered(page)).toEqual([]);
    await page.getByRole('button', { name: 'Back to the first columns' }).click();
    await expect.poll(() => scroller.evaluate((element) => element.scrollLeft)).toBe(0);
    await expect(fade).toBeVisible();
  });

  test('the account state sits in the row of views, and combines with any status', async ({
    page,
  }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/users');
    const views = page.getByRole('group', { name: 'Account counts' });
    const state = page.getByRole('combobox', { name: 'Account state' });
    await expect(state).toHaveText('Any state');
    const first = (await views.getByRole('button').first().boundingBox())!;
    const box = (await state.boundingBox())!;
    expect(Math.abs(box.y + box.height / 2 - (first.y + first.height / 2))).toBeLessThanOrEqual(1);
    const card = (await page.getByRole('table').locator('xpath=../../..').boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(card.x + card.width);

    await views.getByRole('button', { name: /^Approved/ }).click();
    await state.click();
    await page.getByRole('option', { name: 'Suspended' }).click();
    await expect(page).toHaveURL(/\/admin\/users\?status=approved&state=suspended$/);
    await expect(state).toHaveText('Suspended');
    await expect(views.getByRole('button', { pressed: true })).toHaveCount(0);

    await page.goto('/admin/users?status=revoked');
    await expect(page.getByRole('combobox', { name: 'Application status' })).toHaveText(
      'Access withdrawn',
    );
    await expect(state).toHaveText('Any state');
    await expect(views.getByRole('button', { pressed: true })).toHaveCount(0);
  });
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

  test('the quick views and the account state are touch-sized targets', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/users');
    await expect(page.getByRole('table')).toBeVisible();
    const targets = [
      ...(await page.getByRole('group', { name: 'Account counts' }).getByRole('button').all()),
      ...(await page.getByRole('group', { name: 'Density' }).getByRole('button').all()),
      page.getByRole('combobox', { name: 'Account state' }),
    ];
    expect(targets.length).toBeGreaterThan(3);
    for (const target of targets) {
      expect((await target.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    }
  });

  test('an icon in a row is a 44px target that leaves the row its height', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/users');
    const toggle = page.getByRole('button', { name: 'Details for lead@example.test' });
    const target = (await toggle.boundingBox())!;
    expect(target.width).toBeGreaterThanOrEqual(44);
    expect(target.height).toBeGreaterThanOrEqual(44);
    const row = page.getByRole('row').filter({ has: toggle });
    expect((await row.boundingBox())!.height).toBeLessThanOrEqual(42);
    // A second one right beside it keeps its whole 44px, and so does the first.
    const [first, second] = await toggle.evaluate((button) => {
      const other = button.cloneNode(true) as HTMLElement;
      button.after(other);
      button.parentElement!.style.gap = '0';
      const edges = [button, other].map((each) => each.getBoundingClientRect());
      other.remove();
      return edges.map(({ left, right }) => ({ left, right }));
    });
    expect(second.right - second.left).toBeGreaterThanOrEqual(44);
    expect(second.left - first.right).toBeGreaterThan(-0.01);
  });

  test('the table scrolls inside its own box, not the page', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/users');
    await expect(page.getByRole('table')).toBeVisible();

    const overflow = await page.evaluate(() => {
      const workspace = document.getElementById('agents-workspace')!;
      const table = document.querySelector('table:not([aria-hidden] *)')!.parentElement!;
      return {
        page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        workspace: workspace.scrollWidth - workspace.clientWidth,
        table: table.scrollWidth - table.clientWidth,
      };
    });
    expect(overflow.page).toBeLessThanOrEqual(0);
    expect(overflow.workspace).toBeLessThanOrEqual(0);
    expect(overflow.table).toBeGreaterThan(0);
  });
  test('an open account fits the phone, however far the table is scrolled', async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/users');
    const scroller = page.getByRole('table').locator('..');
    await scroller.evaluate((element) => {
      element.scrollLeft = element.scrollWidth;
    });
    const toggle = page.getByRole('button', { name: 'Details for applicant@example.test' });
    await toggle.focus();
    await page.keyboard.press('Enter');
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const panel = page.locator('#account-detail-01APPLICANT > td > div');
    await expect(panel.getByRole('combobox', { name: 'Action' })).toBeVisible();

    const fit = await page.evaluate(() => {
      const box = document
        .querySelector('#account-detail-01APPLICANT > td > div')!
        .getBoundingClientRect();
      const action = document.getElementById('account-action')!.getBoundingClientRect();
      const scroller = document
        .querySelector('table:not([aria-hidden] *)')!
        .parentElement!.getBoundingClientRect();
      return {
        page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        panelLeft: box.left - scroller.left,
        panelRight: scroller.right - box.right,
        actionInside: action.left >= scroller.left && action.right <= scroller.right,
      };
    });
    expect(fit.page).toBeLessThanOrEqual(0);
    expect(Math.abs(fit.panelLeft)).toBeLessThanOrEqual(1);
    expect(Math.abs(fit.panelRight)).toBeLessThanOrEqual(1);
    expect(fit.actionInside).toBe(true);
    await expect(panel.getByText('Coursework for a systems class', { exact: false })).toBeVisible();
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
    const row = page.getByRole('row', { name: /^Details for applicant@example\.test / });
    await expect(row.getByText('3 days', { exact: true })).toBeVisible();

    await page.getByRole('button', { name: 'Details for applicant@example.test' }).click();
    const panel = page.locator('#account-detail-01APPLICANT > td > div');
    await expect(
      panel.getByText('Another account already has the name “Grace Hopper”:'),
    ).toBeVisible();
    const link = panel.getByRole('link', {
      name: 'a-long-sign-in-address-for-the-lead@example.test',
    });
    const fit = await link.evaluate((element) => {
      const scroller = document
        .querySelector('table:not([aria-hidden] *)')!
        .parentElement!.getBoundingClientRect();
      const box = element.getBoundingClientRect();
      return {
        page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        inside: box.left >= scroller.left && box.right <= scroller.right,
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

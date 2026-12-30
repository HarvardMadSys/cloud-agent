import type { Locator, Page } from '@playwright/test';
import { expectStill, step, watchShifts } from './adminPages';
import { settled } from './motion';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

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
  running_turns: { mode: 'default', limit: null, default_limit: 6 },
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
  await new SettingsServer({
    'application/accounts.approval_policy': { value: 'domains' },
    'application/accounts.signup_domains': { value: 'example.test' },
  }).route(page);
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
  await page.route('**/api/admin/agent/usage?*', (route) =>
    route.fulfill({
      json: { summary: { run_count: 214, totals: { tokens_in: 8_000_000, tokens_out: 200_000 } } },
    }),
  );
}

const backToUsers = (page: Page) =>
  page.locator('#agents-workspace').getByRole('link', { name: 'Users', exact: true });

/** The value beside `label` on the page of one user. */
const fact = (page: Page, section: string, label: string) =>
  page
    .getByRole('region', { name: section })
    .locator('dt', { hasText: label })
    .locator('xpath=following-sibling::dd[1]');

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
  // Security's list of administrators is read ahead, from the same address.
  const users = listed.filter((url) => !url.searchParams.has('admin'));
  expect(users.at(-1)?.searchParams.get('status')).toBe('pending');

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
  await expect(page.getByRole('heading', { level: 1, name: 'Grace Hopper' })).toBeVisible();
  await expect(fact(page, 'Account', 'Account ID')).toContainText('01LEAD');
  await expect(page.getByRole('button', { name: 'Change access' })).toBeVisible();
  await page.reload();
  await expect(fact(page, 'Account', 'Last active').locator('time')).toHaveAttribute(
    'dateTime',
    '2026-11-19T12:00:00Z',
  );
  await expect(fact(page, 'Usage, last 7 days', 'Turns')).toHaveText('214');
  await expect(fact(page, 'Usage, last 7 days', 'Tokens')).toHaveText('8.2M');
  await backToUsers(page).click();
  await expect(page).toHaveURL(/\/admin\/users$/);
});

test("an account's page goes back to the view it was opened from", async ({ page }) => {
  await asAdministrator(page, []);
  await page.goto('/admin/users?q=Grace');
  await page.getByRole('link', { name: 'Grace Hopper' }).click();
  await expect(page).toHaveURL(/\/admin\/users\/01LEAD\?from=q%3DGrace$/);
  await expect(page.getByText('Last active', { exact: true })).toBeVisible();
  await page.reload();
  await backToUsers(page).click();
  await expect(page).toHaveURL(/\/admin\/users\?q=Grace$/);
  await expect(page.getByRole('searchbox')).toHaveValue('Grace');
});

test("an account's page lists what it connected, without widening the page", async ({ page }) => {
  await asAdministrator(page, []);
  await page.goto('/admin/users/01LEAD');
  const connected = page.getByRole('region', { name: 'Connected credentials' });
  // One of a kind is named in its row; unfolded, it says the rest.
  await connected.getByText('Model API keys').click();
  await expect(connected.getByText(/^https:\/\/inference\.compiler-lab/)).toBeVisible();
  await connected.getByText('Kept agent sign-ins').click();
  await expect(connected.getByText('ChatGPT plan')).toBeVisible();
  await connected.getByText('SSH servers').click();
  await expect(connected.getByText(/^SHA256:q1w2e3/)).toBeVisible();
  await expect(connected.getByRole('listitem').filter({ hasText: 'GitLab' })).toHaveText(
    'GitLabNone',
  );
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

/** `count` people waiting, fifty to a page. `left` says who has gone from the list since. */
async function manyWaiting(page: Page, count: number, left: (id: string) => boolean = () => false) {
  const all = Array.from({ length: count }, (_, at) => {
    const id = `u${String(at + 1).padStart(3, '0')}`;
    return {
      ...applicant,
      id,
      email: `${id}@example.test`,
      identity: { ...applicant.identity, label: `${id}@example.test`, user_name: `Person ${id}` },
    };
  });
  await page.route('**/api/v1/admin/accounts?*', (route) => {
    const from = Number(new URL(route.request().url()).searchParams.get('offset') ?? 0);
    const now = all.filter(({ id }) => !left(id));
    return route.fulfill({
      json: {
        accounts: now.slice(from, from + 50),
        total: now.length,
        next_offset: from + 50 < now.length ? from + 50 : null,
        counts: { 'admission:pending': now.length },
      },
    });
  });
  return all;
}

/** Shows all 130 who wait and opens the 120th; where that row was. */
async function openFromLaterPage(page: Page) {
  await page.goto('/admin/users?status=pending');
  for (const count of [100, 130]) {
    await page.getByRole('button', { name: 'Show more' }).click();
    await expect(names(page)).toHaveCount(count);
  }
  const opened = page.getByRole('link', { name: 'Person u120', exact: true });
  await opened.scrollIntoViewIfNeeded();
  const { y } = (await opened.boundingBox())!;
  await opened.click();
  await expect(page).toHaveURL(/\/admin\/users\/u120/);
  await expect(backToUsers(page)).toBeVisible();
  return y;
}
const names = (page: Page) => page.getByRole('table', { name: 'People' }).getByRole('rowheader');

for (const reloaded of [false, true])
  test(`Back from an account${reloaded ? ' read anew' : ''} is at its row again, in a list of several pages`, async ({
    page,
  }) => {
    await deciding(page, 130);
    const before = await openFromLaterPage(page);
    if (reloaded) {
      // The tab has none of the list's pages any more, as after a change to the account.
      await page.reload();
      await expect(backToUsers(page)).toBeVisible();
    }
    const opened = page.getByRole('link', { name: 'Person u120', exact: true });
    const again = page.waitForResponse((answer) => answer.url().includes('offset=100'));
    await page.goBack();
    await expect(opened).toBeFocused();
    await again;
    await expect(names(page)).toHaveCount(130);
    await expect(opened).toBeFocused();
    expect(Math.abs((await opened.boundingBox())!.y - before)).toBeLessThan(2);
  });

for (const [way, back] of [
  ['Back', (page: Page) => page.goBack()],
  ['the link over the name', (page: Page) => backToUsers(page).click()],
] as const)
  test(`${way} after a decision is at the same place, with the next person there`, async ({
    page,
  }) => {
    await deciding(page, 130);
    const before = await openFromLaterPage(page);
    await page.getByRole('button', { name: 'Approve access' }).click();
    const question = page.getByRole('dialog', { name: 'Approve access' });
    await question.getByRole('button', { name: 'Approve access' }).click();
    const title = (name: string) => page.getByRole('heading', { level: 1, name });
    await expect(page.getByText('Approved Person u120')).toBeVisible();
    await expect(title('Person u120')).toBeFocused();

    await back(page);
    const next = page.getByRole('link', { name: 'Person u121', exact: true });
    await expect(next).toBeFocused();
    await expect(names(page)).toHaveCount(129);
    expect(Math.abs((await next.boundingBox())!.y - before)).toBeLessThan(2);
  });

test('leaving while applications are decided stops after the one that is out', async ({ page }) => {
  await asAdministrator(page, []);
  const all = await manyWaiting(page, 4);
  const sent: string[] = [];
  let answer = () => {};
  for (const person of all)
    await page.route(`**/api/v1/admin/accounts/${person.id}`, async (route) => {
      sent.push(person.id);
      if (person.id === 'u002')
        return route.fulfill({ status: 503, json: { detail: 'The service is down.' } });
      if (person.id === 'u003') await new Promise<void>((resolve) => (answer = resolve));
      return route.fulfill({ json: person });
    });
  await page.goto('/admin/users');
  await page
    .getByRole('group', { name: 'Show' })
    .getByRole('button', { name: /^Waiting/ })
    .click();
  await page.getByRole('navigation', { name: 'Admin sections' }).getByRole('link').first().click();
  await expect(page).not.toHaveURL(/\/admin\/users/);
  await page.goBack();
  await page.getByRole('checkbox', { name: 'Select all' }).check();
  await page
    .getByRole('group', { name: '4 selected' })
    .getByRole('button', { name: 'Approve' })
    .click();
  await page.getByRole('button', { name: 'Approve access for 4 people' }).click();
  await expect.poll(() => sent).toEqual(['u001', 'u002', 'u003']);
  await page.goForward();
  await expect(page).not.toHaveURL(/\/admin\/users/);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  answer();
  await expect(page.getByText('Approved 2 people · 1 failed · 1 not tried')).toBeVisible();
  expect(sent).toEqual(['u001', 'u002', 'u003']);
});

test('closing the tab asks while applications are decided, and not after', async ({ page }) => {
  await asAdministrator(page, []);
  const [person] = await manyWaiting(page, 1);
  let answer = () => {};
  await page.route(`**/api/v1/admin/accounts/${person.id}`, async (route) => {
    await new Promise<void>((resolve) => (answer = resolve));
    return route.fulfill({ json: person });
  });
  await page.goto('/admin/users?status=pending');
  await page.getByRole('checkbox', { name: 'Select all' }).check();
  await page.getByRole('button', { name: 'Approve', exact: true }).click();
  const asked: string[] = [];
  page.on('dialog', (dialog) => {
    asked.push(dialog.type());
    return dialog.dismiss();
  });
  await page.getByRole('button', { name: 'Approve access for 1 person' }).click();
  await expect(page.getByRole('dialog')).toHaveAttribute('aria-busy', 'true');
  await page.close({ runBeforeUnload: true });
  await expect.poll(() => asked).toEqual(['beforeunload']);
  answer();
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test.describe('at 1,024px', () => {
  test.use({ viewport: { width: 1024, height: 760 } });
  const lines = (target: Locator) =>
    target.evaluate((element) => {
      const { height } = element.getBoundingClientRect();
      return Math.round(height / parseFloat(getComputedStyle(element).lineHeight));
    });
  const listed = async (page: Page, identity: object) => {
    await asAdministrator(page, []);
    const accounts = [{ ...applicant, identity: { ...applicant.identity, ...identity } }];
    await page.route('**/api/v1/admin/accounts?*', (route) =>
      route.fulfill({ json: { accounts, total: 1, counts: { all: 1 } } }),
    );
  };

  test('an address that stands for a name is on one line, also beside a tick box', async ({
    page,
  }) => {
    await listed(page, { label: 'u001@example.test', user_name: null });
    for (const path of ['/admin/users', '/admin/users?status=pending']) {
      await page.goto(path);
      const address = page.getByRole('rowheader').getByText('u001@example.test').first();
      await expect(address).toBeVisible();
      expect(await lines(address), path).toBe(1);
    }
  });

  test('every state is a whole word, and the headings are level', async ({ page }) => {
    await listed(page, { user_name: 'Person u001' });
    await page.route('**/api/v1/admin/accounts?*', (route) => {
      const withdrawn = { ...applicant.waitlist, status: 'revoked' };
      const accounts = [
        { ...applicant, waitlist: withdrawn },
        {
          ...applicant,
          id: 'paused',
          status: 'suspended',
          waitlist: withdrawn,
          // The widest time.
          last_active_at: `${new Date(Date.now() - 86_400_000).toISOString().slice(0, 10)}T20:44:00Z`,
        },
        { ...lead, teams: [{ id: 'team-1', name: 'Compilers', role: 'member' }] },
      ];
      return route.fulfill({ json: { accounts, total: 3, counts: { all: 3 } } });
    });
    // The second is the narrowest with a column for each.
    for (const width of [1024, 932]) {
      await page.setViewportSize({ width, height: 760 });
      await page.goto('/admin/users');
      for (const word of ['Withdrawn', 'Suspended', 'Compilers']) {
        const cell = page.getByRole('cell').getByText(word, { exact: true }).last();
        await expect(cell).toBeVisible();
        expect(await lines(cell), `${word} at ${width}px`).toBe(1);
      }
      const over = await page
        .getByRole('table', { name: 'People' })
        .evaluate((table) => table.scrollWidth - table.parentElement!.clientWidth);
      expect(over).toBeLessThanOrEqual(0);
    }
    const tops = await page
      .getByRole('columnheader')
      .evaluateAll((cells) =>
        cells
          .filter((cell) => cell.getClientRects().length > 0)
          .map((cell) => Math.round(cell.querySelector('span')!.getBoundingClientRect().top)),
      );
    expect(new Set(tops).size).toBe(1);
  });

  test('a long name is cut after two lines, and is whole on hover', async ({ page }) => {
    const name =
      'Wolfeschlegelsteinhausenbergerdorff the Younger of the Compiler Laboratory, Group 4';
    await listed(page, { user_name: name });
    await page.goto('/admin/users');
    const long = page.getByRole('rowheader').getByText(name);
    await expect(long).toBeVisible();
    expect(await lines(long)).toBe(2);
    await expect(long).toHaveAttribute('title', name);
  });
});

test('what Last active counts is behind an icon that the keyboard reaches', async ({ page }) => {
  await asAdministrator(page, []);
  await page.goto('/admin/users');
  const icon = page
    .getByRole('columnheader', { name: 'Last active', exact: true })
    .getByRole('button', { name: 'About Last active' });
  // With the rows, since the focus would go past an icon that is not drawn yet.
  await expect(page.getByRole('rowheader')).toHaveCount(2);
  await expect(icon).toBeVisible();
  const refresh = page.getByRole('button', { name: 'Refresh' });
  await refresh.focus();
  await expect(refresh).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(icon).toBeFocused();
  await page.keyboard.press('Enter');
  const about = page.getByRole('dialog', { name: 'About Last active' });
  await expect(about).toContainText('When this account last signed in');
  // Nothing of the table cuts it off.
  const box = (await about.boundingBox())!;
  const seen = await about.evaluate((element, { x, y, width, height }) => {
    const corners = [
      [x + 4, y + 4],
      [x + width - 4, y + height - 4],
    ];
    return corners.every(([left, top]) => element.contains(document.elementFromPoint(left, top)));
  }, box);
  expect(seen).toBe(true);
  await page.keyboard.press('Escape');
  await expect(about).toHaveCount(0);
  await expect(icon).toBeFocused();
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

  test("an account's connected credentials wrap inside the phone's width", async ({ page }) => {
    await asAdministrator(page, []);
    await page.goto('/admin/users/01LEAD');
    const connected = page.getByRole('region', { name: 'Connected credentials' });
    for (const kind of ['Model API keys', 'SSH servers']) await connected.getByText(kind).tap();
    await expect(connected.getByText(/^SHA256:q1w2e3/)).toBeVisible();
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
    // The label around a tick box is what a finger hits. By its role, since the outline that fades
    // over the list has the same head.
    for (const name of ['Select all', 'Select applicant@example.test']) {
      const tick = page.getByRole('checkbox', { name });
      const box = (await tick.locator('xpath=ancestor::label').boundingBox())!;
      expect(box.width, name).toBeGreaterThanOrEqual(44);
      expect(box.height, name).toBeGreaterThanOrEqual(44);
    }
    await page.getByRole('checkbox', { name: 'Select applicant@example.test' }).check();
    const bar = page.getByRole('group', { name: '1 selected' });
    await expect(bar.getByRole('button')).toHaveCount(3);
    for (const target of await bar.getByRole('button').all()) {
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

  test('who left the list is said within the bar for ticked rows', async ({ page }) => {
    await asAdministrator(page, []);
    let gone = false;
    await manyWaiting(page, 3, (id) => gone && id === 'u002');
    await page.goto('/admin/users?status=pending');
    await page.getByRole('checkbox', { name: 'Select all' }).check();
    gone = true;
    // Under the bar, as a read that comes by itself.
    await page.getByRole('button', { name: 'Refresh', includeHidden: true }).dispatchEvent('click');
    const bar = page.getByRole('group', { name: '2 selected' });
    await expect(bar.getByText('1 no longer waiting')).toBeVisible();
    for (const target of await bar.getByRole('button').all()) {
      const box = (await target.boundingBox())!;
      expect(box.x + box.width).toBeLessThanOrEqual(390);
    }
  });

  for (const width of [390, 320])
    test(`at ${width} px the bar for ticked rows has everything in sight`, async ({ page }) => {
      await page.setViewportSize({ width, height: 844 });
      await asAdministrator(page, []);
      await manyWaiting(page, 12);
      await page.goto('/admin/users?status=pending');
      await page.getByRole('checkbox', { name: 'Select all' }).check();
      const bar = page.getByRole('group', { name: '12 selected' });
      await expect(bar.getByRole('button')).toHaveText(['Approve', 'More', 'Clear']);
      const inSight = async (target: Locator) => {
        // A menu grows as it opens.
        await target.evaluate((element) =>
          Promise.all(
            document
              .getAnimations()
              .filter(({ effect }) => (effect as KeyframeEffect).target?.contains(element))
              .map(({ finished }) => finished),
          ),
        );
        const box = (await target.boundingBox())!;
        expect(box.x).toBeGreaterThanOrEqual(0);
        expect(box.x + box.width).toBeLessThanOrEqual(width);
        expect(box.height).toBeGreaterThanOrEqual(44);
      };
      for (const button of await bar.getByRole('button').all()) await inSight(button);
      await expect(bar.getByText('12 selected')).toBeInViewport({ ratio: 1 });
      // On one line.
      expect((await bar.getByRole('status').boundingBox())!.height).toBeLessThan(24);
      // Nothing in it is wider than it is, so it does not scroll.
      expect(await bar.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);

      await bar.getByRole('button', { name: 'More' }).tap();
      const decline = page.getByRole('menuitem', { name: 'Decline' });
      await inSight(decline);
      await decline.tap();
      await expect(page.getByRole('dialog', { name: 'Decline 12 applications' })).toBeVisible();
      await page.getByRole('button', { name: 'Cancel' }).tap();
      await expect(bar.getByRole('button', { name: 'More' })).toBeFocused();
    });

  test('the page of somebody who waits has its decision in reach of a thumb', async ({ page }) => {
    await deciding(page, 2);
    await page.goto('/admin/users/u001?from=status%3Dpending');
    await expect(page.getByText('1 of 2 waiting')).toBeVisible();
    const main = page.getByRole('main');
    const controls = [
      main.getByRole('link', { name: 'Previous person waiting' }),
      main.getByRole('link', { name: 'Next person waiting' }),
      main.getByRole('button', { name: 'Decline' }),
      main.getByRole('button', { name: 'Approve access' }),
      main.getByRole('button', { name: /^More actions for/ }),
    ];
    for (const control of controls) {
      const box = (await control.boundingBox())!;
      expect(box.height).toBeGreaterThanOrEqual(44);
      expect(box.width).toBeGreaterThanOrEqual(44);
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(390);
    }
    const [decline, approve] = await Promise.all(
      [controls[2], controls[3]].map((one) => one.boundingBox()),
    );
    expect(decline!.y).toBe(approve!.y);
    // Over everything there is to read about the person.
    const application = await main.getByRole('heading', { name: 'Application' }).boundingBox();
    expect(approve!.y + approve!.height).toBeLessThanOrEqual(application!.y);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ),
    ).toBeLessThanOrEqual(0);
  });

  test('a reason that is typed stays as the phone is turned', async ({ page }) => {
    await deciding(page, 2);
    await page.goto('/admin/users/u001');
    await page.getByRole('button', { name: 'Decline' }).click();
    const question = page.getByRole('dialog');
    await question.getByRole('textbox').fill('No place this term');
    for (const [width, height] of [
      [844, 390],
      [390, 844],
    ]) {
      await page.setViewportSize({ width, height });
      // Where the buttons stand follows the width a frame later.
      await page.evaluate(() => new Promise((next) => setTimeout(next, 200)));
      await expect(question.getByRole('textbox')).toHaveValue('No place this term');
    }
  });

  test('every link and Copy on the page of one user are touch-sized', async ({ page }) => {
    await asAdministrator(page, []);
    const other = { id: '01OTHER', label: 'ed@example.test', is_admin: false };
    await page.route('**/api/v1/admin/accounts/01APPLICANT', (route) =>
      route.fulfill({
        json: {
          ...applicant,
          identity: { ...applicant.identity, user_name: 'Ed Lind' },
          same_name: { total: 1, accounts: [other] },
        },
      }),
    );
    await page.route('**/api/v1/admin/accounts/01APPLICANT/credentials', (route) =>
      route.fulfill({ json: { credentials: [] } }),
    );
    await page.goto('/admin/users/01APPLICANT');
    const main = page.locator('#agents-workspace');
    for (const target of [
      main.getByRole('link', { name: 'ed@example.test' }),
      main.getByRole('link', { name: 'Activity' }),
      main.getByRole('link', { name: 'Audit log' }),
      main.getByRole('button', { name: 'Copy the account ID' }),
    ]) {
      const box = (await target.boundingBox())!;
      expect(box.height).toBeGreaterThanOrEqual(44);
      expect(box.width).toBeGreaterThanOrEqual(44);
      expect(box.x + box.width).toBeLessThanOrEqual(390);
    }
  });

  test('a long name leaves Change access beside it, whole', async ({ page }) => {
    await asAdministrator(page, []);
    const long = { ...lead, identity: { ...lead.identity, user_name: 'Averylongname'.repeat(5) } };
    await page.route('**/api/v1/admin/accounts/01LEAD', (route) => route.fulfill({ json: long }));
    await page.goto('/admin/users/01LEAD');
    const box = (await page.getByRole('button', { name: 'Change access' }).boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(390);
    expect(box.height).toBeGreaterThanOrEqual(44);
    const title = (await page.getByRole('heading', { level: 1 }).boundingBox())!;
    expect(title.x + title.width).toBeLessThanOrEqual(box.x);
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
  await page.getByRole('button', { name: 'Change access' }).click();
  await expect(page.getByRole('menuitem')).toHaveText([
    'Withdraw access',
    'Remove administrator',
    'Suspend account',
    'Close account',
  ]);
  expect(counted).toHaveLength(0);
  await page.getByRole('menuitem', { name: 'Suspend account' }).click();
  const confirm = page.getByRole('dialog', { name: 'Suspend account' });
  await expect(confirm).toContainText('Grace Hopper lead@example.test');
  await expect(confirm.getByRole('button', { name: 'Cancel' })).toBeFocused();
  await confirm.getByText('Compare Withdraw access, Suspend, Close and Erase').click();
  const table = confirm.getByRole('table', {
    name: 'What each of the four actions does to an account',
  });
  await expect(table.getByRole('columnheader')).toHaveText([
    'Effect',
    'Withdraw access',
    'Suspend',
    'Close',
    'Erase',
  ]);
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
  await confirm.getByRole('button', { name: 'Cancel' }).click();
  await expect(page.getByRole('button', { name: 'Change access' })).toBeFocused();
});

/** The pages of `people`, who all wait until each is decided, and what was sent for them. */
async function deciding(page: Page, count: number) {
  await asAdministrator(page, []);
  const sent: string[] = [];
  const decided = (id: string) => sent.some((one) => one.startsWith(`${id} `));
  const people = await manyWaiting(page, count, decided);
  for (const person of people) {
    const at = `**/api/v1/admin/accounts/${person.id}`;
    await page.route(at, async (route) => {
      if (route.request().method() === 'PATCH') {
        const { action } = route.request().postDataJSON();
        sent.push(`${person.id} ${action}`);
      }
      await route.fulfill({
        json: decided(person.id)
          ? { ...person, waitlist: { ...person.waitlist, status: 'approved', version: 9 } }
          : person,
      });
    });
    await page.route(`${at}/credentials`, (route) => route.fulfill({ json: { credentials: [] } }));
  }
  return sent;
}

// The buttons of a decision stand under the name up to some width, which the sidebar takes from.
for (const [who, address, widths] of [
  ['somebody who is in', '/admin/users/01LEAD', [390, 1440]],
  ['somebody who waits', '/admin/users/u001', [390, 600, 800, 1440]],
  ['the next who waits', '/admin/users/u001?from=status%3Dpending', [390, 600, 800, 1440]],
] as const)
  for (const width of widths)
    test(`the page of ${who} stays where it is as its reads answer, ${width} px`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height: 844 });
      await watchShifts(page);
      await deciding(page, 3);
      const release = new Map<string, () => void>();
      // The list of those who wait may answer after the account.
      const reads = [`accounts/${address.split(/[/?]/)[3]}`, 'accounts?*'];
      for (const read of reads) {
        const answered = new Promise<void>((resolve) => release.set(read, resolve));
        await page.route(`**/api/v1/admin/${read}`, async (route) => {
          await answered;
          await route.fallback();
        });
      }
      await page.goto(address);
      await expect(page.getByRole('heading', { level: 1, name: 'User' })).toBeVisible();
      for (const read of reads) {
        await step(page, read);
        release.get(read)!();
        await expect(page.getByRole('region', { name: 'Connected credentials' })).toBeVisible();
      }
      if (address.includes('u001')) await expect(page.getByText('1 of 3 waiting')).toBeVisible();
      await step(page, 'end');
      await expectStill(page);
    });

test('people who wait are gone through and decided one after another', async ({ page }) => {
  const sent = await deciding(page, 3);
  await page.goto('/admin/users?status=pending');
  await page.getByRole('link', { name: 'Person u001', exact: true }).click();
  const title = (name: string) => page.getByRole('heading', { level: 1, name });
  await expect(title('Person u001')).toBeVisible();
  await expect(fact(page, 'Application', 'Reason given')).toHaveText(
    'Coursework for a systems class, mostly small repositories.',
  );
  await expect(fact(page, 'Application', 'Domain')).toHaveText('example.test on the domain list');
  await expect(page.getByText('1 of 3 waiting')).toBeVisible();
  await page.getByRole('link', { name: 'Next person waiting' }).click();
  await expect(title('Person u002')).toBeFocused();
  await expect(page.getByText('2 of 3 waiting')).toBeVisible();

  await page.getByRole('button', { name: 'Approve access' }).click();
  const question = page.getByRole('dialog', { name: 'Approve access' });
  await expect(question).toContainText('Person u002 u002@example.test');
  // Enter presses Cancel, which has the focus.
  await page.keyboard.press('Enter');
  await expect(question).toHaveCount(0);
  expect(sent).toEqual([]);
  await page.getByRole('button', { name: 'Approve access' }).click();
  await question.getByRole('button', { name: 'Approve access' }).click();
  await expect(page.getByText('Approved Person u002')).toBeVisible();
  await expect(title('Person u003')).toBeFocused();
  await expect(page.getByText('2 of 2 waiting')).toBeVisible();
  expect(sent).toEqual(['u002 approve']);
  await expect(page.getByRole('dialog')).toHaveCount(0);

  // Back is at the one just decided, who has the menu of an account that is approved.
  await page.goBack();
  await expect(title('Person u002')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Change access' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve access' })).toHaveCount(0);
});

test('what is not saved outlives a decision, and leaving it asks first', async ({ page }) => {
  const sent = await deciding(page, 3);
  await page.goto('/admin/users?status=pending');
  await page.getByRole('link', { name: 'Person u001', exact: true }).click();
  await expect(page.getByText('1 of 3 waiting')).toBeVisible();
  const note = page.getByRole('textbox', { name: 'Note for administrators' });
  await note.fill('Met at the workshop');
  await page.getByRole('button', { name: 'Approve access' }).click();
  await page
    .getByRole('dialog', { name: 'Approve access' })
    .getByRole('button', { name: 'Approve access' })
    .click();
  const title = (name: string) => page.getByRole('heading', { level: 1, name });
  await expect(page.getByText('2 more waiting')).toBeVisible();
  await expect(title('Person u001')).toBeFocused();
  await expect(note).toHaveValue('Met at the workshop');
  expect(sent).toEqual(['u001 approve']);

  // By a link, and by the browser's Back.
  const question = page.getByRole('dialog', { name: 'Leave without saving?' });
  const next = page.getByRole('link', { name: 'Next person waiting' });
  await next.click();
  await expect(question).toContainText('Not saved: Note for administrators.');
  // Enter presses Stay, which has the focus.
  await page.keyboard.press('Enter');
  await expect(question).toHaveCount(0);
  await expect(next).toBeFocused();
  await page.evaluate(() => window.history.back());
  await expect(question).toBeVisible();
  await question.getByRole('button', { name: 'Stay' }).click();
  await expect(page).toHaveURL(/\/admin\/users\/u001\?/);
  await expect(note).toHaveValue('Met at the workshop');

  await next.click();
  await question.getByRole('button', { name: 'Leave', exact: true }).click();
  await expect(title('Person u002')).toBeFocused();
  await expect(page.getByText('1 of 2 waiting')).toBeVisible();
  await expect(note).toHaveValue('');
});

test('an erasure says how it ended after its page was left', async ({ page }) => {
  await asAdministrator(page, []);
  const closed = { ...applicant, id: 'closed', status: 'deleted', waitlist: lead.waitlist };
  await page.route('**/api/v1/admin/accounts?*', (route) =>
    route.fulfill({ json: { accounts: [closed], total: 1, counts: {} } }),
  );
  const at = '**/api/v1/admin/accounts/closed';
  await page.route(at, (route) => route.fulfill({ json: closed }));
  await page.route(`${at}/credentials`, (route) => route.fulfill({ json: { credentials: [] } }));
  await page.route(`${at}/teams`, (route) => route.fulfill({ json: { teams: [] } }));
  let finish = () => {};
  const finished = new Promise<void>((resolve) => (finish = resolve));
  await page.route(`${at}/erase`, async (route) => {
    await finished;
    await route.fulfill({
      json: {
        account: { ...closed, erased_at: '2026-12-01T00:00:00Z' },
        deleted: { agent_jobs: 3 },
        retained_archives: ['sandbox-archives/x/archive.tar.zst'],
        retained_snapshots: [],
      },
    });
  });
  await page.goto('/admin/users');
  await page.getByRole('table', { name: 'People' }).getByRole('link').first().click();
  await page.getByRole('button', { name: 'Change access' }).click();
  await page.getByRole('menuitem', { name: 'Erase permanently' }).click();
  await page.getByRole('dialog').getByRole('textbox').fill('closed');
  const asked = page.waitForRequest((request) => request.url().endsWith('/erase'));
  await page.getByRole('button', { name: 'Erase account' }).click();
  await asked;
  await page.goBack();
  await expect(page.getByRole('heading', { level: 1, name: 'Users' })).toBeVisible();
  finish();
  await expect(page.getByText('Erased the account of applicant@example.test.')).toBeVisible();
  await page.getByRole('link', { name: 'Details in the Audit log' }).click();
  await expect(page).toHaveURL('/admin/audit?user=closed');
});

for (const width of [1100, 390])
  test(`a limit and a note are reviewed and saved together at ${width}px`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width, height: 800 });
    await asAdministrator(page, []);
    let account: Record<string, unknown> = { ...lead, admin_note: 'Met at the workshop' };
    const sent: unknown[] = [];
    const now = (version: number, changes: object) =>
      (account = { ...account, ...changes, waitlist: { ...lead.waitlist, version } });
    await page.route('**/api/v1/admin/accounts/01LEAD', (route) =>
      route.fulfill({ json: account }),
    );
    await page.route('**/api/v1/admin/accounts/01LEAD/values', async (route) => {
      const asked = route.request().postDataJSON();
      sent.push(asked);
      if (asked.expected_version !== (account.waitlist as { version: number }).version)
        return route.fulfill({
          status: 409,
          json: { detail: { code: 'version_conflict', message: 'The account changed.' } },
        });
      const { running_turns: cap } = asked;
      now(asked.expected_version + 1, {
        running_turns: { ...lead.running_turns, ...(cap ?? { mode: 'default', limit: null }) },
        admin_note: asked.admin_note,
      });
      return route.fulfill({ json: account });
    });
    await page.goto('/admin/users/01LEAD');
    const limit = page.getByRole('textbox', { name: 'Running turns' });
    const note = page.getByRole('textbox', { name: 'Note for administrators' });
    await expect(limit).toHaveValue('6');
    await expect(limit).toHaveAccessibleDescription('Same as every user');
    await limit.fill('12');
    await note.fill('Course staff');
    const bar = page.getByRole('region', { name: 'Unsaved changes' });
    await expect(bar).toContainText('2 unsaved changes');
    await expect(bar.getByRole('button', { name: 'Review' })).toBeInViewport({ ratio: 1 });
    await settled(bar);
    await page.screenshot({ path: testInfo.outputPath('unsaved.png') });

    // Somebody writes the suspension message meanwhile, which holds up neither change.
    now(4, { suspension_message: 'Write to the lab.' });
    await bar.getByRole('button', { name: 'Review' }).click();
    const review = page.getByRole('dialog', { name: 'Review 2 changes' });
    await settled(review);
    await page.screenshot({ path: testInfo.outputPath('review.png') });
    await review.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByText('2 changes saved')).toBeVisible();
    await expect(review).toBeHidden();
    const values = {
      running_turns: { mode: 'limited', limit: 12 },
      admin_note: 'Course staff',
    };
    expect(sent).toEqual([3, 4].map((expected_version) => ({ ...values, expected_version })));
    await expect(limit).toHaveAccessibleDescription(/^Every user: 6/);
    await expect(page.getByRole('textbox', { name: 'Suspension message' })).toHaveValue(
      'Write to the lab.',
    );
    await expect(bar).toHaveCount(0);

    await page.getByRole('button', { name: 'Undo' }).click();
    await expect(page.getByText('Changed back')).toBeVisible();
    await expect(limit).toHaveValue('6');
    await expect(note).toHaveValue('Met at the workshop');
    expect(sent[2]).toEqual({
      running_turns: null,
      admin_note: 'Met at the workshop',
      expected_version: 5,
    });
  });

for (const width of [1440, 390])
  test(`what is read after the account moves no field at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await asAdministrator(page, []);
    let answer = () => {};
    const late = new Promise<void>((resolve) => (answer = resolve));
    await page.route('**/api/v1/admin/accounts/01LEAD', (route) =>
      route.fulfill({ json: { ...lead, status: 'deleted' } }),
    );
    await page.route('**/api/v1/admin/accounts/01LEAD/teams', async (route) => {
      await late;
      const team = { id: 'lab', name: 'Lab', members: [], ineligible_members: 0, revision: 1 };
      await route.fulfill({ json: { teams: [team] } });
    });
    for (const path of ['v1/admin/accounts/01LEAD/credentials', 'admin/agent/usage?*'])
      await page.route(`**/api/${path}`, async (route) => {
        await late;
        await route.fallback();
      });
    await page.goto('/admin/users/01LEAD');
    const fields = page.getByRole('textbox', { name: /^(Running|Note|Suspension)/ });
    await expect(fields).toHaveCount(3);
    const places = () =>
      fields.evaluateAll((all) => all.map((field) => field.getBoundingClientRect().top));
    const before = await places();
    answer();
    await expect(page.getByRole('region', { name: 'Teams it owns' })).toBeVisible();
    await expect(page.getByText('Model API keys')).toBeVisible();
    await expect(fact(page, 'Usage, last 7 days', 'Turns')).toHaveText('214');
    expect(await places()).toEqual(before);
  });

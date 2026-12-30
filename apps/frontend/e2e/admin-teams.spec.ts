import type { Page } from '@playwright/test';
import { routeAdmin } from './adminTabFixtures';
import { expect, test } from './network-change';

const person = (id: string, name: string) => ({
  user_id: id,
  display_name: name,
  email: `${id.toLowerCase()}@example.test`,
  avatar_data_url: '',
});
const team = (id: string, name: string, change = {}) => ({
  id,
  name,
  state: 'active',
  owner: person('01FAY', 'Fay Corliss'),
  owner_standing: 'active',
  member_count: 3,
  admin_count: 1,
  pending_request_count: 0,
  created_at: '2026-11-08T10:00:00Z',
  deleted_at: null,
  ...change,
});
const TEAMS = [
  team('ateam_storage', 'Storage', { pending_request_count: 1 }),
  team('ateam_archive', 'Archive', {
    owner: person('01JUNE', 'June Pell'),
    owner_standing: 'suspended',
    member_count: 1,
    admin_count: 0,
  }),
  team('ateam_long', 'Programming languages and distributed systems reading group', {
    member_count: 128,
  }),
];
/** Without a name, the server gives the email in its place. */
const LONG_MAIL =
  'administrator-of-the-shared-computing-cluster@department.university.example.test';
TEAMS.push(
  team('ateam_mail', 'Cluster', {
    owner: { ...person('01LONG', LONG_MAIL), email: LONG_MAIL },
  }),
);
const member = (id: string, name: string, role: string, change = {}) => ({
  ...person(id, name),
  role,
  state: 'active',
  standing: 'active',
  joined_at: '2026-11-09T10:00:00Z',
  departed_at: null,
  ...change,
});

/** Answers for the list and for two teams; the queries the list asked with. */
async function teams(page: Page) {
  await routeAdmin(page);
  const asked: URLSearchParams[] = [];
  await page.route(/\/api\/admin\/agent\/teams/, async (route) => {
    const { pathname, searchParams } = new URL(route.request().url());
    const found = TEAMS.find(({ id }) => pathname.includes(id));
    if (!found) {
      asked.push(searchParams);
      const q = (searchParams.get('q') ?? '').toLowerCase();
      const rows = TEAMS.filter(({ name }) => name.toLowerCase().includes(q));
      return route.fulfill({ json: { teams: rows, next_before: null } });
    }
    if (pathname.endsWith('/audit-events'))
      return route.fulfill({
        json: {
          events: [
            ['join_requested', person('01KIT', 'Kit Rowan'), null],
            ['member_removed', found.owner, person('01HANA', 'Hana Moss')],
            ['team_created', found.owner, null],
          ].map(([action, actor, target_user], at) => ({
            id: 9 - at,
            action,
            actor,
            target_user,
            target_id: null,
            created_at: '2026-12-20T16:20:00Z',
          })),
          next_before: 7,
        },
      });
    const { owner, owner_standing } = found;
    return route.fulfill({
      json: {
        team: found,
        members: [
          member(owner.user_id, owner.display_name, 'owner', {
            standing: owner_standing,
          }),
          member('01GIL', 'Gil Arden', 'member'),
          member('01HANA', 'Hana Moss', 'member', {
            state: 'removed',
            standing: null,
            departed_at: '2026-12-20T10:00:00Z',
          }),
        ],
        join_requests: [
          {
            ...person('01KIT', 'Kit Rowan'),
            id: 'atjr_1',
            state: 'pending',
            created_at: '2026-12-20T16:20:00Z',
            expires_at: '2026-12-27T16:20:00Z',
          },
        ],
        invitations: { open: 1, expired: 1, claimed: 2, revoked: 0 },
        departed_member_count: 1,
      },
    });
  });
  return asked;
}

test('a search and a view stay in the address, also on Back from a team', async ({ page }) => {
  const asked = await teams(page);
  await page.goto('/admin/users/teams');
  await page.getByRole('searchbox', { name: 'Search teams' }).fill('arch');
  await expect(page.getByRole('link', { name: 'Storage' })).toHaveCount(0);
  await page.getByRole('button', { name: 'All', exact: true }).click();
  await expect(page).toHaveURL(/teams\?q=arch&state=all$/);
  await expect.poll(() => asked.at(-1)?.toString()).toContain('state=all');
  // The rows take no press until the answer is there.
  await expect(page.getByRole('table')).not.toHaveAttribute('aria-busy');
  // A press beside the name opens the team as the name does.
  await page
    .getByRole('row', { name: /Archive/ })
    .getByText('Nov')
    .last()
    .click({ force: true });
  await expect(page.getByRole('heading', { name: 'Archive' })).toBeVisible();
  await expect(page.getByText('The owner’s account is suspended.')).toBeVisible();
  await page.goBack();
  await expect(page.getByRole('searchbox', { name: 'Search teams' })).toHaveValue('arch');
});

test('a team keeps its line of states and its ID in place while it is read', async ({ page }) => {
  await teams(page);
  let answer = () => {};
  const held = new Promise<void>((resolve) => {
    answer = resolve;
  });
  await page.route(/api\/admin\/agent\/teams\/ateam_storage/, async (route) => {
    await held;
    await route.fallback();
  });
  await page.goto('/admin/users/teams/ateam_storage');
  const id = page.getByText('ateam_storage', { exact: true });
  const before = await id.boundingBox();
  answer();
  await expect(page.getByRole('heading', { name: 'Storage' })).toBeVisible();
  await expect(
    page.locator('#agents-workspace').getByText('Active', { exact: true }),
  ).toBeVisible();
  expect(await id.boundingBox()).toEqual(before);
});

test.describe('on a phone', () => {
  test.use({
    hasTouch: true,
    isMobile: true,
    viewport: { width: 390, height: 844 },
  });

  test('the list and a team fit, and every button is large enough for a finger', async ({
    page,
  }) => {
    await teams(page);
    for (const [path, ready] of [
      ['/admin/users/teams', 'Archive'],
      ['/admin/users/teams/ateam_archive', 'Open the owner’s account'],
      ['/admin/users/teams/ateam_mail', 'Show in People'],
    ]) {
      await page.goto(path);
      const main = page.locator('#agents-workspace');
      await expect(main.getByRole('link', { name: ready, exact: true })).toBeVisible();
      expect(await main.evaluate((box) => box.scrollWidth - box.clientWidth)).toBe(0);
      const low = await main
        .locator('.ui-button:visible')
        .evaluateAll((buttons) =>
          buttons
            .filter((button) => button.getBoundingClientRect().height < 44)
            .map((button) => button.textContent),
        );
      expect(low, path).toEqual([]);
    }
    // What the list leaves out on a phone stands under the name.
    await page.goto('/admin/users/teams');
    const row = page.getByRole('row', { name: /Archive/ });
    await expect(row.getByText('June Pell').first()).toBeVisible();
    await expect(row.getByText('Suspended').first()).toBeVisible();
    await expect(row.getByText(/^Admins 0 · Created 8 Nov/)).toBeVisible();
    // A press anywhere in the 44px around a name opens what it names, also where two are close.
    const names = page.getByRole('table', { name: 'Teams' }).locator('tbody a:visible');
    const missed = await names.evaluateAll((links) =>
      links
        .filter((link) => {
          link.scrollIntoView({ block: 'center' });
          const { x, y, height } = link.getClientRects()[0];
          const hit = [1, height - 1].map((at) => document.elementFromPoint(x + 4, y + at));
          return height < 44 || hit.some((element) => !link.contains(element));
        })
        .map((link) => link.textContent),
    );
    expect(missed).toEqual([]);
  });
});

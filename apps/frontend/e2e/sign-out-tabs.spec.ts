import { type Page } from '@playwright/test';
import { heldAdministrator, type Read } from './adminPages';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { routeSignedOut } from './signedOutFixtures';

test.afterEach(noUnknownCalls);

/** Where the tab still holds what was typed in it. */
function whereTyped(page: Page) {
  return page.evaluate(() => [
    ...Object.entries({ ...sessionStorage, ...localStorage })
      .filter(([, value]) => value.includes('secret'))
      .map(([key]) => key),
    ...[...document.querySelectorAll('textarea')]
      .filter(({ value }) => value.includes('secret'))
      .map((box) => (box.ariaHidden ? 'the measuring copy' : box.ariaLabel)),
  ]);
}

test('a sign-out leaves nothing that was typed in the other tabs', async ({ page, context }) => {
  let signedIn = true;
  await context.route('**/api/v1/session/me', (route) =>
    signedIn ? route.fallback() : route.fulfill({ status: 401, json: { detail: 'Not signed in' } }),
  );
  await context.route('**/api/v1/session/logout', (route) => {
    signedIn = false;
    return route.fulfill({ json: { ok: true } });
  });

  await page.goto('/source');
  await page.getByRole('textbox', { name: 'Add a follow-up' }).fill('A secret follow-up');
  await page.getByRole('button', { name: 'Open workspace' }).click();
  await page.getByRole('button', { name: 'New side chat', exact: true }).click();
  await page.getByRole('textbox', { name: 'Message side chat' }).fill('A secret question');
  expect(await whereTyped(page)).toHaveLength(5);

  const other = await context.newPage();
  await other.goto('/');
  await other.getByRole('button', { name: /^Account menu/ }).click();
  await other.getByRole('menuitem', { name: 'Log out', exact: true }).click();

  await expect(page.getByRole('textbox')).toHaveCount(0);
  expect(await whereTyped(page)).toEqual([]);
});

const RELEASE = 'c'.repeat(40);
const TYPED = {
  'SSH address': 'secret.example.test',
  'SSH user': 'secret-operator',
  'Sandbox networks': '172.29.0.0/16',
  'DNS server': '192.0.2.53',
  'Blocked networks': '203.0.113.0/24',
};

/** Who is signed in, in every tab of the browser. */
interface Session {
  account: string | null;
}

async function administrators(page: Page, session: Session) {
  await routeSignedOut(page);
  await page.route('**/api/v1/auth/accounts', (route) =>
    route.fulfill({ json: { accounts: [], max_accounts: 5 } }),
  );
  const reads = await heldAdministrator(page, 'none', {
    connections: {
      connections: [
        {
          id: 'key',
          name: 'key',
          provider_id: 'existing_ssh',
          configuration: {},
          status: 'verified',
          masked_summary: '',
          revision: 1,
          blocked_reasons: [],
          public_key_fingerprint: null,
        },
      ],
    },
    providers: {
      providers: [],
      deployment_profiles: [],
      secret_store_configured: true,
      ssh_connection_id: 'key',
    },
  });
  const agent = '**/api/admin/agent';
  await page.route(`${agent}/compute-deployment-profiles`, (route) =>
    route.fulfill({ json: { setups: [] } }),
  );
  await page.route(`${agent}/compute-automatic-setup`, (route) =>
    route.fulfill({
      json: { available: true, revision: 0, deployment_sha: RELEASE, blocked_reasons: [] },
    }),
  );
  // Lost on its way, so that only the tab knows of it.
  await page.route(`${agent}/compute-deployment-profiles/automatic`, (route) => route.abort());
  await page.route('**/api/v1/session/me', (route) => {
    const { account: id } = session;
    if (!id) return route.fulfill({ status: 401, json: { detail: 'Not signed in' } });
    const permissions = ['agent.use', 'agent.admin'];
    return route.fulfill({ json: { id, agent_access: { allowed: true, permissions } } });
  });
  await page.route('**/api/v1/session/logout', (route) => {
    session.account = null;
    return route.fulfill({ json: { ok: true } });
  });
  for (const read of ['providers', 'connections', 'audit', 'configuration', 'queue'] as Read[])
    await reads.answer(read);
}

async function openSetup(page: Page) {
  await page.goto('/admin/settings/servers/setup');
  await page.getByRole('button', { name: /^(Prepare|Try again)$/ }).click();
}

async function signOut(page: Page) {
  await page.getByRole('button', { name: /^Account menu/ }).click();
  await page.getByRole('menuitem', { name: 'Log out', exact: true }).click();
}

for (const where of ['this tab', 'another tab'])
  test(`the server setup an administrator typed is gone once they sign out in ${where}`, async ({
    page,
    context,
  }) => {
    const session: Session = { account: 'first' };
    await administrators(page, session);
    await openSetup(page);
    for (const [label, value] of Object.entries(TYPED)) await page.getByLabel(label).fill(value);
    const dialog = page.getByRole('dialog', { name: 'Prepare servers' });
    await dialog.getByRole('button', { name: 'Prepare' }).click();
    await expect(dialog.getByRole('alert')).toBeVisible();
    expect(await whereTyped(page)).toHaveLength(1);
    await dialog.getByRole('button', { name: 'Close' }).click();
    await expect(page.getByText('Not finished', { exact: true })).toBeVisible();

    // What the sign-in page reads has to be there before the page is left again.
    const signedOut = Promise.all(
      ['config', 'options', 'accounts'].map((read) =>
        page.waitForResponse(`**/api/v1/auth/${read}`),
      ),
    );
    if (where === 'this tab') await signOut(page);
    else {
      const other = await context.newPage();
      await administrators(other, session);
      await other.goto('/admin/settings/servers/setup');
      await signOut(other);
    }
    await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
    await signedOut;
    expect(await whereTyped(page)).toEqual([]);

    session.account = 'second';
    await openSetup(page);
    await expect(page.getByText('Not prepared', { exact: true })).toBeVisible();
    for (const label of Object.keys(TYPED)) await expect(page.getByLabel(label)).toHaveValue('');
  });

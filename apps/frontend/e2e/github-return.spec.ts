import type { Page, Route } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// Back from GitHub on `/connected`: the page always ends, whatever becomes of the answer.

const INSTALL = 'https://github.com/apps/fixture/installations/new?state=next';
const AUTHORIZE = 'https://github.com/login/oauth/authorize?client_id=fixture&state=again';
const CALLBACK = '/connected?provider=github&code=one-time-code&state=signed-state';

async function integrations(page: Page, github: { connected: boolean; accounts?: string[] }) {
  await page.route('**/api/v1/agent/integrations', (route) =>
    route.fulfill({
      json: {
        providers: [
          {
            provider: 'github',
            configured: true,
            connected: github.connected,
            connect_url: AUTHORIZE,
            manage_url: github.connected ? INSTALL : null,
            capabilities: [],
            accounts: (github.accounts ?? []).map((id) => ({ id, label: 'acme' })),
            repositories: [],
            withheld: [],
            load_status: 'ready',
          },
        ],
      },
    }),
  );
}

/** What the service says became of this trip's own authorization. */
const outcome = (page: Page, saved: boolean) =>
  page.route('**/api/v1/agent/integrations/connect/outcome', (route) =>
    route.fulfill({
      json: { saved, connections: saved ? [{ installation_id: 77 }] : [], install_url: null },
    }),
  );

const connect = (page: Page, answer: (route: Route) => unknown) =>
  page.route('**/api/v1/agent/integrations/github/connect', async (route) => {
    await answer(route);
  });

/** What the page noted before it left for GitHub from New task. */
const leftFromNewTask = (page: Page) =>
  page.addInitScript(() => {
    if (sessionStorage.getItem('left')) return;
    sessionStorage.setItem('left', '1');
    sessionStorage.setItem(
      'agents.github.return',
      JSON.stringify({ value: '/', savedAt: Date.now() }),
    );
  });

const atNewTask = async (page: Page) => {
  await expect(page).toHaveURL((url) => url.pathname === '/', { timeout: 20_000 });
  await expect(page.getByText('GitHub connected.')).toBeVisible();
};

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route('https://github.com/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<title>GitHub</title>' }),
  );
  await leftFromNewTask(page);
});

test.afterEach(noUnknownCalls);

test('goes back and says so', async ({ page }) => {
  await integrations(page, { connected: true, accounts: ['77'] });
  await connect(page, (route) =>
    route.fulfill({
      json: { connections: [{ installation_id: 77 }], repos: [], install_url: null },
    }),
  );
  await page.goto(CALLBACK);
  await atNewTask(page);
  // Nimbo is glad too, and leaves the words to the notice.
  const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
  await expect(page.locator('.ui-nimbo-line')).toHaveCount(0);
});

test('goes back when the connection was saved but no answer comes', async ({ page }) => {
  await integrations(page, { connected: true, accounts: ['77'] });
  await outcome(page, true);
  await connect(page, () => new Promise(() => {}));
  await page.goto(CALLBACK);
  await atNewTask(page);
});

test('goes back when the connection was saved but its answer was lost', async ({ page }) => {
  await integrations(page, { connected: true, accounts: ['77'] });
  await outcome(page, true);
  await connect(page, (route) => route.abort('connectionreset'));
  await page.goto(CALLBACK);
  await atNewTask(page);
});

test('does not ask to install again after installing on an organization', async ({ page }) => {
  await integrations(page, { connected: true, accounts: ['77'] });
  await connect(page, (route) =>
    route.fulfill({
      json: { connections: [{ installation_id: 77 }], repos: [], install_url: INSTALL },
    }),
  );
  await page.goto(`${CALLBACK}&installation_id=77&setup_action=install`);
  await atNewTask(page);
});

test('says when a reconnect was not made, and starts it again', async ({ page }) => {
  await integrations(page, { connected: true, accounts: ['77'] });
  await outcome(page, false);
  await connect(page, (route) => route.abort('connectionreset'));
  await page.goto(CALLBACK);
  await expect(page.getByRole('heading', { name: 'Could not connect GitHub' })).toBeVisible({
    timeout: 25_000,
  });
  await page.getByRole('button', { name: 'Try again' }).click();
  await page.waitForURL(AUTHORIZE);
});

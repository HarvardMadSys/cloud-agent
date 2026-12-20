import { expect, test } from './network-change';

// A Getting started step that leaves for GitHub opens in place first, saying
// what GitHub will be asked, and only its own button goes there. Checked in a
// browser for what jsdom cannot show: Enter and Space on the step, where focus
// is after each, and that the opened step fits a phone's width.

const AUTHORIZE = 'https://github.com/login/oauth/authorize?client_id=fixture';
// The fixture names the deployment (AGENT_WEB_APP_NAME in e2e/server.mjs).
const CONNECT_ABOUT =
  'Authorize Browser Regression Fixture on GitHub so that agents can push branches and open pull requests as you, only in the repository each task works on.';
const PHONE = { width: 404, height: 685 };

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  // An owner who has connected nothing, on a first visit.
  await page.route('**/api/v1/agent/config', async (route) => {
    const config = await (await route.fetch()).json();
    await route.fulfill({
      json: {
        ...config,
        repos: [],
        github_connected: false,
        github_install_url: 'https://github.com/apps/fixture/installations/new',
      },
    });
  });
  await page.route('**/api/v1/agent/conversations?*', (route) =>
    route.fulfill({ json: { conversations: [], next_cursor: null } }),
  );
  await page.route('**/api/v1/agent/environment-globals', (route) =>
    route.fulfill({
      json: {
        id: null,
        name: 'Global',
        repo: null,
        revision: 0,
        variables: [],
        setup_script: '',
        start_script: '',
        verify_script: '',
        actions: [],
      },
    }),
  );
  await page.route('**/api/v1/agent/integrations', (route) =>
    route.fulfill({
      json: {
        providers: [
          {
            provider: 'github',
            configured: true,
            connected: false,
            connect_url: AUTHORIZE,
            manage_url: null,
            capabilities: [],
            accounts: [],
            repositories: [],
            load_status: 'ready',
          },
        ],
      },
    }),
  );
  // GitHub itself, standing in for the authorization page.
  await page.route('https://github.com/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<title>GitHub</title>' }),
  );
});

test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
});

test('a GitHub step opens from the keyboard, and only its own button goes to GitHub', async ({
  page,
}) => {
  await page.setViewportSize({ width: 884, height: 685 });
  await page.goto('/');
  const checklist = page.getByRole('region', { name: 'Getting started' });
  const step = checklist.getByRole('button', { name: 'Connect GitHub', exact: true });
  await expect(step).toHaveAttribute('aria-expanded', 'false');

  await step.focus();
  await page.keyboard.press('Enter');
  await expect(step).toHaveAttribute('aria-expanded', 'true');
  await expect(step).toBeFocused();
  await expect(checklist.getByText(CONNECT_ABOUT)).toBeVisible();
  expect(new URL(page.url()).hostname).not.toBe('github.com');

  // Space closes it and opens it again, as on any button.
  await page.keyboard.press('Space');
  await expect(step).toHaveAttribute('aria-expanded', 'false');
  await expect(checklist.getByText(CONNECT_ABOUT)).toBeHidden();
  await page.keyboard.press('Space');
  await expect(step).toHaveAttribute('aria-expanded', 'true');

  // The next stop is the button that goes, described by the sentence.
  await page.keyboard.press('Tab');
  const go = checklist.getByRole('button', { name: 'Continue to GitHub' });
  await expect(go).toBeFocused();
  await expect(go).toHaveAccessibleDescription(CONNECT_ABOUT);
  await page.keyboard.press('Enter');
  await page.waitForURL(AUTHORIZE);
});

test.describe('on a phone', () => {
  test.use({ viewport: PHONE, isMobile: true, hasTouch: true });

  test('an opened GitHub step fits the screen on Settings → Getting started', async ({ page }) => {
    await page.goto('/settings/getting-started');
    const steps = page.getByRole('list', { name: 'Getting started' });
    const step = steps.getByRole('button', { name: 'Grant a repository', exact: true });
    await step.tap();
    await expect(step).toHaveAttribute('aria-expanded', 'true');

    const about = steps.getByText(/may work on\. You can change the choice there at any time\.$/);
    const go = steps.getByRole('button', { name: 'Continue to GitHub' });
    for (const part of [about, go]) {
      await expect(part).toBeInViewport({ ratio: 1 });
      const box = (await part.boundingBox())!;
      expect(box.x + box.width).toBeLessThanOrEqual(PHONE.width);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      PHONE.width,
    );
  });
});

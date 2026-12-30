import type { Page } from '@playwright/test';
import { routeAdmin } from './adminTabFixtures';
import { fileList, firstLoad, part, sentTwice } from './buildParts';
import { expect, test } from './network-change';
import { NO_SESSION } from './session';

// What a page downloads before it can be used, read from the build that the specs run against. A
// step up is most often one import that brings a whole feature with it: put the feature behind
// `onDemand` or `next/dynamic`, or move the shared piece to a file of its own. Raise a limit only
// for code that the page needs at once, and lower it when the page shrinks well below it. Next's
// screens for an error and for an unknown address count, since every page downloads them.

// In bytes, so that a limit can move by less than a kilobyte.
for (const [name, page, limit] of [
  ['New task', '/(agents)/page', 324_270],
  ['a task', '/(agents)/[jobId]/page', 515_970],
  ['the sign-in page', '/login/page', 172_392],
  ['a page of the settings', '/(agents)/admin/settings/(subjects)/[subject]/page', 366_000],
] as const) {
  test(`${name} loads at most ${limit.toLocaleString('en-US')} bytes of scripts first`, () => {
    expect(firstLoad(page)).toBeLessThanOrEqual(limit);
  });
}

// `sendLayoutsOnce` in `next.config.js` gives the root layout, the shell and the admin layout a file
// each for this. A layout that fails here needs one too.
test('no page is sent a module twice with the layouts around it', () => {
  expect(sentTwice()).toEqual([]);
});

// VS Code's files take some 220 bytes of it, more or less with their names. A build without them
// has the lower limit, so that what passes there passes with them too.
const list = process.env.CLOUD_AGENT_BUILD_WITHOUT_VSCODE === '1' ? 4_700 : 5_000;
test(`the list of files that load later is at most ${list.toLocaleString('en-US')} bytes`, () => {
  expect(fileList()).toBeLessThanOrEqual(list);
});

test("a signed-in reader gets the visitors' home page with signing out, not before", async ({
  page,
}) => {
  // As the signed-in app needs it. The waiting list's own page has less of it loaded already.
  const landing = part('LandingPage', 'app/(agents)/layout.tsx -> ');
  const requested = new Set<string>();
  page.on('request', (request) => {
    const file = landing.find((name) => request.url().endsWith(name));
    if (file) requested.add(file);
  });

  await page.goto('/');
  await expect(page.getByRole('textbox', { name: 'What shall we build?' })).toBeVisible();
  expect([...requested]).toEqual([]);

  // While the service still ends the session.
  await page.route('**/api/v1/session/logout', () => undefined);
  await page.getByRole('button', { name: /^Account menu/ }).click();
  await page.getByRole('menuitem', { name: 'Log out', exact: true }).click();
  await expect.poll(() => landing.filter((file) => !requested.has(file))).toEqual([]);
});

const nextStep = (page: Page) =>
  page.locator('#agents-sidebar').getByRole('region', { name: 'Getting started' });

/** Somebody without a task, whose steps are known after `until`. Counts the reads of them. */
async function routeNewcomer(page: Page, until: Promise<void> = Promise.resolve()) {
  let reads = 0;
  await page.route('**/api/v1/agent/conversations?*', (route) =>
    route.fulfill({ json: { conversations: [], next_cursor: null } }),
  );
  await page.route('**/api/v1/agent/config', async (route) => {
    reads += 1;
    await until;
    const config = await (await route.fetch()).json();
    const github = { github_connected: false, github_install_url: 'https://github.com/apps/a' };
    await route.fulfill({ json: { ...config, repos: [], ...github } });
  });
  return () => reads;
}

test('notifications and the outline of Archived come once the page is open, and the next step only for a newcomer', async ({
  page,
}) => {
  const soon = [...part('AgentNotifications'), ...part('ArchiveOutline')];
  const row = part('GettingStarted');
  const requested = new Set<string>();
  page.on('request', (request) => {
    const file = [...soon, ...row].find((name) => request.url().endsWith(name));
    if (file) requested.add(file);
  });
  const missing = (files: string[]) => files.filter((file) => !requested.has(file));

  await page.goto('/');
  await expect.poll(() => missing(soon)).toEqual([]);
  // Nor a little later, with what the page fetches ahead.
  await page.waitForTimeout(1_000);
  expect(missing(row)).toEqual(row);

  let answer = () => {};
  const coming = new Promise<void>((resolve) => (answer = resolve));
  const asked = await routeNewcomer(page, coming);
  requested.clear();
  await page.goto('/usage');
  // Asked for beside the read that brings the steps, so that it does not come later than them.
  await expect.poll(asked).toBeGreaterThan(0);
  await expect.poll(() => missing(row)).toEqual([]);
  answer();
  await expect(nextStep(page)).toBeVisible();
});

test('the next step that could not be downloaded comes once the network is back', async ({
  page,
}) => {
  const row = part('GettingStarted');
  let offline = true;
  let refused = 0;
  await page.route('**/_next/static/chunks/**', (route) => {
    if (!offline || !row.some((file) => route.request().url().endsWith(file))) {
      return route.fallback();
    }
    refused += 1;
    return route.abort('internetdisconnected');
  });
  await routeNewcomer(page);
  await page.goto('/usage');
  // Asked for ahead, and again once its place is on the page.
  await expect.poll(() => refused).toBeGreaterThan(1);
  await expect(nextStep(page)).toHaveCount(0);
  offline = false;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await expect(nextStep(page)).toBeVisible();
});

test.describe("the admin console's sidebar", () => {
  const frame = () => [...part('AdminSidebar'), ...part('AdminOutline')];
  const sections = (page: Page) => page.getByRole('navigation', { name: 'Admin sections' });

  test('is downloaded for an administrator before Admin is opened, and for nobody else', async ({
    page,
  }) => {
    const files = frame();
    const requested = new Set<string>();
    page.on('request', (request) => {
      const file = files.find((name) => request.url().endsWith(name));
      if (file) requested.add(file);
    });
    const message = page.getByRole('textbox', { name: 'What shall we build?' });
    const menu = page.getByRole('button', { name: /^Account menu/ });
    const admin = page.getByRole('menuitem', { name: 'Admin', exact: true });
    await page.goto('/');
    await expect(message).toBeVisible();
    await menu.click();
    await expect(page.getByRole('menuitem', { name: 'Settings' })).toBeVisible();
    await expect(admin).toHaveCount(0);
    // Nor a little later, with what the page fetches ahead.
    await page.waitForTimeout(1_000);
    expect([...requested]).toEqual([]);

    await routeAdmin(page);
    await page.reload();
    await expect(message).toBeVisible();
    await expect.poll(() => files.filter((file) => !requested.has(file))).toEqual([]);
    // Drawn whole by the click, with nothing left to fetch.
    await menu.click();
    const links = await admin.evaluate(async (item) => {
      (item as HTMLElement).click();
      await new Promise(requestAnimationFrame);
      return document.querySelectorAll('[aria-label="Admin sections"] a').length;
    });
    expect(links).toBeGreaterThan(0);
    await expect(sections(page).getByRole('link')).toHaveCount(links);
  });

  test('comes with an admin page that is opened by its address', async ({ page }) => {
    const files = frame();
    await routeAdmin(page);
    await page.route('**/_next/static/chunks/**', (route) =>
      files.some((file) => route.request().url().endsWith(file))
        ? route.abort('internetdisconnected')
        : route.fallback(),
    );
    // From the first time the sidebar is drawn.
    await page.addInitScript(() => {
      new MutationObserver(() => {
        const sidebar = document.getElementById('agents-sidebar');
        if (!sidebar || 'linksAtFirst' in window) return;
        Object.assign(window, { linksAtFirst: sidebar.querySelectorAll('nav a').length });
      }).observe(document, { childList: true, subtree: true });
    });
    await page.goto('/admin/usage');
    await expect(sections(page).getByRole('link', { name: 'Usage' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    const drawn = await sections(page).getByRole('link').count();
    expect(
      await page.evaluate(() => (window as unknown as { linksAtFirst: number }).linksAtFirst),
    ).toBe(drawn);
  });
});

test('the environment editor says that its download failed, over the page, and tries again', async ({
  page,
}) => {
  const editor = part('EnvironmentDialog');
  await page.route('**/api/v1/agent/environments?**', (route) =>
    route.fulfill({
      json: {
        environments: [],
        globals: {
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
      },
    }),
  );
  let refused = 0;
  let offline = true;
  await page.route('**/_next/static/chunks/**', async (route) => {
    if (!offline || !editor.some((file) => route.request().url().endsWith(file))) {
      return route.fallback();
    }
    refused += 1;
    return route.abort('internetdisconnected');
  });

  await page.goto('/?repo=fixture%2Frepository');
  const message = page.getByRole('textbox', { name: 'What shall we build?' });
  await message.fill('Keep this draft');
  await page.getByRole('button', { name: 'Add to message' }).click();
  await page.getByRole('menuitem', { name: /^Environment/ }).click();
  // Asked for with the picker, before anything opens the editor.
  await expect.poll(() => refused).toBeGreaterThan(0);

  const opener = page.getByRole('button', { name: 'New environment', exact: true });
  await opener.click();
  const failure = page.getByRole('dialog').getByRole('alert');
  await expect(failure).toContainText('could not be loaded');
  await expect(message).toHaveValue('Keep this draft');
  await page.keyboard.press('Escape');
  await expect(failure).toBeHidden();
  await expect(opener).toBeFocused();

  await opener.click();
  await expect(failure).toBeVisible();
  offline = false;
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await expect(page.getByRole('dialog', { name: 'New environment' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(opener).toBeFocused();
});

test.describe('an account that waits for access', () => {
  test.use({ storageState: NO_SESSION });

  test('leaves the home page of visitors while its own page downloads, and may try that again', async ({
    page,
  }) => {
    const form = part('WaitlistPanel');
    const waitlist = {
      status: 'pending',
      purpose: 'Research tooling',
      review_reason: null,
      version: 1,
      submitted_at: '2026-10-28T00:00:00Z',
      reviewed_at: null,
    };
    const applicant = {
      id: 'local-applicant',
      email: 'applicant@example.test',
      agent_access: { allowed: false, permissions: [] },
      waitlist,
    };
    let signIn = () => {};
    const signedIn = new Promise<void>((resolve) => (signIn = resolve));
    await page.route('**/api/v1/session/me', async (route) => {
      await signedIn;
      await route.fulfill({ json: applicant });
    });
    await page.route('**/api/v1/waitlist', (route) => route.fulfill({ json: waitlist }));
    let offline = true;
    let fail = () => {};
    const failed = new Promise<void>((resolve) => (fail = resolve));
    await page.route('**/_next/static/chunks/**', async (route) => {
      if (!offline || !form.some((file) => route.request().url().endsWith(file))) {
        return route.fallback();
      }
      await failed;
      return route.abort('internetdisconnected');
    });

    await page.goto('/');
    const visitors = page.getByRole('link', { name: 'Sign in' }).first();
    await expect(visitors).toBeVisible();
    signIn();
    await expect(page.getByRole('status').filter({ hasText: 'Loading' })).toBeVisible();
    await expect(visitors).toBeHidden();

    fail();
    await expect(page.getByRole('alert').filter({ hasText: 'could not be loaded' })).toBeVisible();
    offline = false;
    await page.getByRole('button', { name: 'Retry', exact: true }).click();
    await expect(page.getByText('Waiting for review', { exact: true })).toBeVisible();
  });
});

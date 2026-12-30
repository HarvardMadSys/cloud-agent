import { type Locator, type Page, type Request, type Route } from '@playwright/test';
import { listButton, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// A click on Archived, a settings page or an admin page draws that page's heading at once, with the
// route's payload still on its way (`SectionStage.tsx`), and nothing moves when the page takes
// over. Every payload is held here until a test releases it, prefetches included, so no page opened
// has been visited or fetched before.

const isRoutePayload = (request: Request) => request.headers().rsc === '1';

interface Payloads {
  /** The pages asked for so far, and those whose request is over. */
  asked: string[];
  over: string[];
  release: (path: string) => void;
}

async function holdPayloads(page: Page, held: (path: string) => boolean = () => true) {
  const gates = new Map<string, { opened: Promise<void>; open: () => void }>();
  const gate = (path: string) => {
    let found = gates.get(path);
    if (!found) {
      let open!: () => void;
      const opened = new Promise<void>((resolve) => {
        open = resolve;
      });
      found = { opened, open };
      gates.set(path, found);
    }
    return found;
  };
  const asked: string[] = [];
  const over: string[] = [];
  const end = (request: Request) => {
    if (isRoutePayload(request)) over.push(new URL(request.url()).pathname);
  };
  page.on('requestfinished', end);
  // Next closes some of these streams itself once it has read the whole payload.
  page.on('requestfailed', end);
  await page.route(
    () => true,
    async (route: Route) => {
      const request = route.request();
      if (!isRoutePayload(request)) return route.fallback();
      const path = new URL(request.url()).pathname;
      asked.push(path);
      if (held(path)) await gate(path).opened;
      // The page may be gone by the time a gate opens.
      return route.continue().catch(() => undefined);
    },
  );
  const payloads: Payloads = { asked, over, release: (path) => gate(path).open() };
  return payloads;
}

async function asAdministrator(page: Page) {
  await page.route(/\/api\/(v1\/)?admin\//, (route) =>
    route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
  );
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
}

const workspace = (page: Page) => page.locator('#agents-workspace');
const heading = (page: Page) => workspace(page).getByRole('heading', { level: 1 });
/** The settings' links, or the task list's. */
const sidebar = (page: Page) => page.locator('#agents-sidebar');
const adminLinks = (page: Page) => page.getByRole('navigation', { name: 'Admin sections' });

/** A page's action beside the heading takes some of its width, and moves nothing. */
const place = (locator: Locator) =>
  locator.evaluate((element) => {
    const { x, y, height } = element.getBoundingClientRect();
    return { x, y, height };
  });

/** What the heading says, and where it and its row stand. */
async function head(page: Page) {
  const title = heading(page);
  return {
    text: await title.textContent(),
    title: await place(title),
    row: await place(title.locator('xpath=..')),
  };
}

/** The page a test's tab is loaded on is the one it cannot open as a page never visited. */
const GENERAL = ['General', '/settings/my-settings'] as const;
const OVERVIEW = ['Overview', '/admin'] as const;

const SETTINGS = [
  ['Account', '/settings/account'],
  ['Models', '/settings/models'],
  ['Memory', '/settings/memory'],
  ['Keyboard shortcuts', '/settings/keyboard-shortcuts'],
  ['Plugins & MCPs', '/settings/plugins'],
  ['Integrations', '/settings/integrations'],
  ['SSH connections', '/settings/ssh-connections'],
  ['Environments', '/settings/environments'],
  ['Teams', '/settings/teams'],
  ['Getting started', '/settings/getting-started'],
] as const;

const ADMIN = [
  ['Users', '/admin/users'],
  ['Usage', '/admin/usage'],
  ['Security', '/admin/security'],
  ['Audit log', '/admin/audit'],
  ['Servers', '/admin/servers'],
  ['Sandboxes', '/admin/sandboxes'],
  ['Agents', '/admin/agents'],
  ['Models', '/admin/models'],
  ['Activity', '/admin/activity'],
  ['Measurements', '/admin/measurements'],
  ['Database', '/admin/database'],
  ['Settings', '/admin/settings'],
] as const;

/** Some admin pages put the range they read in the query. */
const at = (path: string) => (url: URL) => url.pathname === path;

/** Open each page with its payload held, then let the payload in and see that nothing moved. */
async function opensEach(
  page: Page,
  payloads: Payloads,
  links: Locator,
  pages: readonly (readonly [string, string])[],
  tabTitle: (name: string) => string,
) {
  for (const [name, path] of pages) {
    await test.step(name, async () => {
      const link = links.getByRole('link', { name, exact: true });
      const before = page.url();
      await link.click();

      await expect(heading(page)).toHaveText(name);
      await expect(link).toHaveAttribute('aria-current', 'page');
      await expect(links.locator('[aria-current="page"]')).toHaveCount(1);
      await expect(workspace(page).getByRole('status').first()).toHaveText('Loading…');
      await expect(page).toHaveTitle(tabTitle(name));
      expect(page.url()).toBe(before);
      const opening = await head(page);

      payloads.release(path);
      await expect(page).toHaveURL(at(path));
      await expect(heading(page)).toHaveText(name);
      expect(await head(page)).toEqual(opening);
      await expect(link).toBeFocused();
      await expect(page).toHaveTitle(tabTitle(name));
    });
  }
}

/** What the settings pages read and the API fixture does not serve. */
const SETTINGS_READS =
  /\/api\/v1\/(auth|agent\/(model-connections|memories|usage|integrations|teams|team-join-requests))\b/;

const withoutSettingsReads = (page: Page) =>
  page.route(SETTINGS_READS, (route) =>
    route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
  );

/** An archive with nothing in it, once the returned function is called. */
async function emptyArchive(page: Page) {
  let answer!: () => void;
  const answered = new Promise<void>((resolve) => {
    answer = resolve;
  });
  await page.route(
    (url) =>
      url.pathname === '/api/v1/agent/sessions' && url.searchParams.get('archived') === 'true',
    async (route) => {
      await answered;
      await route.fulfill({ json: { sessions: [], total: 0, next_cursor: null, projects: [] } });
    },
  );
  return answer;
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
});
test.afterEach(noUnknownCalls);

test('each settings page shows its heading at the click', async ({ page }) => {
  // The entrance moves the page while it fades.
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await withoutSettingsReads(page);
  const payloads = await holdPayloads(page);
  await page.goto('/settings/my-settings');
  await expect(heading(page)).toHaveText('General');
  const title = (name: string) => `${name} · Browser Regression Fixture`;
  await opensEach(page, payloads, sidebar(page), SETTINGS, title);
  await page.goto('/settings/account');
  await opensEach(page, payloads, sidebar(page), [GENERAL], title);
});

test('Usage shows its heading at the click on it in the account menu', async ({ page }) => {
  // The entrance moves the page while it fades.
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await withoutSettingsReads(page);
  const payloads = await holdPayloads(page);
  await page.goto('/');
  const account = page.getByRole('button', { name: /^Account menu/ });
  const item = page.getByRole('menuitem', { name: 'Usage', exact: true });
  await account.click();
  await item.click();

  await expect(heading(page)).toHaveText('Usage');
  await expect(workspace(page).getByRole('status').first()).toHaveText('Loading…');
  await expect(page).toHaveTitle('Usage · Browser Regression Fixture');
  expect(new URL(page.url()).pathname).toBe('/');
  const opening = await head(page);
  // The tasks stay beside it, and none of their rows is marked.
  await expect(sidebar(page).getByRole('link', { name: 'Archived' })).toBeVisible();
  await expect(sidebar(page).locator('[aria-current="page"]')).toHaveCount(0);
  await account.click();
  await expect(item).toHaveAttribute('aria-current', 'page');
  await page.keyboard.press('Escape');

  payloads.release('/usage');
  await expect(page).toHaveURL(at('/usage'));
  await expect(heading(page)).toHaveText('Usage');
  expect(await head(page)).toEqual(opening);
  await expect(page).toHaveTitle('Usage · Browser Regression Fixture');
});

test('each admin page shows its heading at the click', async ({ page }) => {
  // The entrance moves the page while it fades.
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await asAdministrator(page);
  const payloads = await holdPayloads(page);
  await page.goto('/admin');
  await expect(heading(page)).toHaveText('Overview');
  const title = (name: string) => `${name} · Admin · Browser Regression Fixture`;
  await opensEach(page, payloads, adminLinks(page), ADMIN, title);
  await page.goto('/admin/users');
  await opensEach(page, payloads, adminLinks(page), [OVERVIEW], title);
});

test('Archived shows its heading, filters and outline at the click, and goes on from them', async ({
  page,
}) => {
  const answer = await emptyArchive(page);
  const payloads = await holdPayloads(page);
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  // The outline from where it is first drawn: whether it was ever unseen or drawn anew after that.
  await page.evaluate(() => {
    const seen = { shown: false, broken: false, entrances: 0 };
    Object.assign(window, { outlineSeen: seen });
    document.addEventListener(
      'animationstart',
      (event) => {
        if ((event.target as Element).querySelector('[data-archive-skeleton]')) seen.entrances += 1;
      },
      true,
    );
    new MutationObserver(() => {
      const outline = document.querySelector('[data-archive-skeleton]');
      if (outline?.getAttribute('data-archive-skeleton') === 'shown') seen.shown = true;
      else if (seen.shown) seen.broken = true;
    }).observe(document.body, { subtree: true, childList: true, attributes: true });
  });
  const link = sidebar(page).getByRole('link', { name: 'Archived', exact: true });
  await link.click();

  await expect(heading(page)).toHaveText('Archived tasks');
  await expect(link).toHaveAttribute('aria-current', 'page');
  // The task left is no longer marked as the open one.
  await expect(sidebar(page).locator('[aria-current="page"]')).toHaveCount(1);
  await expect(workspace(page).getByRole('status')).toHaveText('Loading archived tasks…');
  await expect(page).toHaveTitle('Archived tasks · Browser Regression Fixture');
  const outline = page.locator('[data-archive-skeleton="shown"]');
  await expect(outline).toBeVisible();
  expect(page.url()).toContain('/source');
  const search = page.getByRole('searchbox', { name: 'Search archived tasks' });
  const settled = () =>
    expect
      .poll(() =>
        workspace(page).evaluate(
          (element) =>
            element
              .getAnimations({ subtree: true })
              .filter((each) => each.effect?.getComputedTiming().iterations !== Infinity).length,
        ),
      )
      .toBe(0);
  await settled();
  const drawn = async () => ({
    ...(await head(page)),
    search: await workspace(page)
      .locator('input[type="search"]')
      .evaluate((element) => element.getBoundingClientRect().toJSON()),
    outline: await outline.evaluate((element) => element.getBoundingClientRect().toJSON()),
  });
  const opening = await drawn();

  payloads.release('/archived');
  await expect(page).toHaveURL(at('/archived'));
  // The page's own filter can be used.
  await expect(search).toBeEditable();
  await settled();
  expect(await drawn()).toEqual(opening);
  expect(
    await page.evaluate(
      () => (window as unknown as { outlineSeen: { broken: boolean } }).outlineSeen.broken,
    ),
  ).toBe(false);

  answer();
  await expect(outline).toHaveCount(0);
  await expect(page.getByText('No archived tasks')).toBeVisible();
});

test('a page whose payload was fetched ahead opens with no request to the web server', async ({
  page,
}) => {
  await withoutSettingsReads(page);
  let holding = false;
  const payloads = await holdPayloads(page, () => holding);
  await page.goto('/settings/my-settings');
  await expect(heading(page)).toHaveText('General');
  const ahead = SETTINGS.map(([, path]) => path);
  await expect.poll(() => ahead.filter((path) => !payloads.over.includes(path))).toEqual([]);
  // One request for each link, and none for the pages behind them.
  expect([...payloads.asked].sort()).toEqual(['/', ...ahead].sort());

  holding = true;
  payloads.asked.length = 0;
  for (const [name, path] of [SETTINGS[9], SETTINGS[4]]) {
    await sidebar(page).getByRole('link', { name, exact: true }).click();
    await expect(page).toHaveURL(at(path));
    await expect(heading(page)).toHaveText(name);
  }
  expect(payloads.asked).toEqual([]);
});

test('the last of several clicks wins, and Back leaves the section being opened', async ({
  page,
}) => {
  await withoutSettingsReads(page);
  (await emptyArchive(page))();
  const payloads = await holdPayloads(page);
  await page.goto('/archived');
  await expect(heading(page)).toHaveText('Archived tasks');
  payloads.release('/settings/my-settings');
  await page.getByRole('button', { name: /^Account menu/ }).click();
  await page.getByRole('menuitem', { name: 'My settings', exact: true }).click();
  await expect(page).toHaveURL(at('/settings/my-settings'));
  const link = (name: string) => sidebar(page).getByRole('link', { name, exact: true });

  await test.step('clicks in a row', async () => {
    await link('Memory').click();
    await expect(heading(page)).toHaveText('Memory');
    await link('Teams').click();
    await expect(heading(page)).toHaveText('Teams');
    payloads.release('/settings/memory');
    await link('Account').click();
    await expect(heading(page)).toHaveText('Account');
    payloads.release('/settings/account');
    payloads.release('/settings/teams');
    await expect(page).toHaveURL(at('/settings/account'));
    await expect(heading(page)).toHaveText('Account');
  });

  await test.step('one entry in the history', async () => {
    await page.goBack();
    await expect(page).toHaveURL(at('/settings/my-settings'));
    await expect(heading(page)).toHaveText('General');
  });

  await test.step('the page still shown is clicked', async () => {
    await link('Integrations').click();
    await expect(heading(page)).toHaveText('Integrations');
    await link('General').click();
    await expect(heading(page)).toHaveText('General');
    await expect(link('General')).toHaveAttribute('aria-current', 'page');
    payloads.release('/settings/integrations');
    await expect(page).toHaveURL(at('/settings/my-settings'));
  });

  await test.step('Back while a page is opening', async () => {
    await link('Environments').click();
    await expect(heading(page)).toHaveText('Environments');
    await page.goBack();
    await expect(page).toHaveURL(at('/archived'));
    await expect(heading(page)).toHaveText('Archived tasks');
    await expect(link('Archived')).toHaveAttribute('aria-current', 'page');
    payloads.release('/settings/environments');
    await page.goForward();
    await expect(page).toHaveURL(at('/settings/my-settings'));
    await expect(heading(page)).toHaveText('General');
  });
});

test('a section fades in once, at its top, at the click', async ({ page }) => {
  await withoutSettingsReads(page);
  await page.addInitScript(() => {
    const entrances: string[] = [];
    Object.assign(window, { entrances });
    const animate = Element.prototype.animate;
    Element.prototype.animate = function (this: Element, ...rest) {
      if (this.parentElement?.id === 'agents-workspace') entrances.push(window.location.pathname);
      return animate.apply(this, rest);
    };
  });
  const entrances = () =>
    page.evaluate(() => (window as unknown as { entrances: string[] }).entrances);
  await page.setViewportSize({ width: 1084, height: 360 });
  const payloads = await holdPayloads(page);
  await page.goto('/settings/my-settings');
  await expect(heading(page)).toHaveText('General');
  await workspace(page).evaluate((element) => element.scrollTo({ top: element.scrollHeight }));
  expect(await workspace(page).evaluate((element) => element.scrollTop)).toBeGreaterThan(0);

  await sidebar(page).getByRole('link', { name: 'Memory', exact: true }).click();
  await expect(heading(page)).toHaveText('Memory');
  await expect(heading(page)).toBeInViewport();
  await expect.poll(entrances).toEqual(['/settings/my-settings']);
  await expect
    .poll(() =>
      workspace(page).evaluate((element) =>
        [...element.children].some((child) => child.getAnimations().length > 0),
      ),
    )
    .toBe(false);

  payloads.release('/settings/memory');
  await expect(page).toHaveURL(at('/settings/memory'));
  await expect(workspace(page).getByRole('alert').first()).toBeVisible();
  await expect(heading(page)).toBeInViewport();
  expect(await entrances()).toEqual(['/settings/my-settings']);
});

test('a task opened while a section is on its way takes its place', async ({ page }) => {
  await holdPayloads(page);
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await sidebar(page).getByRole('link', { name: 'Archived', exact: true }).click();
  await expect(heading(page)).toHaveText('Archived tasks');

  const task = sidebar(page).getByRole('link', { name: 'Other conversation', exact: true });
  await task.click();
  await expect(task).toHaveAttribute('aria-current', 'page');
  await expect(sidebar(page).locator('[aria-current="page"]')).toHaveCount(1);
  await expect(page.getByRole('heading', { name: 'Archived tasks' })).toHaveCount(0);
  await expect(workspace(page).getByRole('heading', { name: 'Other conversation' })).toBeVisible();
});

test('a click on the page still shown takes the reader back to it at once', async ({ page }) => {
  await holdPayloads(page);
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  const archived = sidebar(page).getByRole('link', { name: 'Archived', exact: true });
  const back = async (name: string) => {
    await archived.click();
    await expect(heading(page)).toHaveText('Archived tasks');
    const link = sidebar(page).getByRole('link', { name, exact: true });
    await link.click();
    await expect(link).toHaveAttribute('aria-current', 'page');
    await expect(sidebar(page).locator('[aria-current="page"]')).toHaveCount(1);
    await expect(page.getByRole('heading', { name: 'Archived tasks' })).toHaveCount(0);
  };
  await back('Source conversation');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeEnabled();

  await page.goto('/');
  await expect(heading(page)).toHaveText('What shall we build?');
  await back('New task');
  await expect(heading(page)).toHaveText('What shall we build?');
});

for (const [name, from, link] of [
  ['New task', '/', { name: 'New task', exact: true }],
  ['the app’s name', '/', { name: 'Browser Regression Fixture', exact: true }],
  ['a project’s New task', '/', { name: /^New task in / }],
  ['Archived', '/archived', { name: 'Archived', exact: true }],
] as const) {
  test(`a task on its way is not marked once ${name} takes the reader back`, async ({ page }) => {
    (await emptyArchive(page))();
    const payloads = await holdPayloads(page, (path) => path === '/source');
    await page.goto(from);
    const task = sidebar(page).getByRole('link', { name: 'Source conversation', exact: true });
    await task.click();
    await expect(task).toHaveAttribute('aria-current', 'page');
    await expect.poll(() => payloads.asked).toContain('/source');

    await sidebar(page).getByRole('link', link).first().click();
    await expect(sidebar(page).locator('[aria-current="page"]')).toHaveText(
      from === '/' ? 'New task' : 'Archived',
    );
    payloads.release('/source');
    await expect.poll(() => payloads.over).toContain('/source');
    await expect(task).not.toHaveAttribute('aria-current');
    await expect.poll(() => new URL(page.url()).pathname).toBe(from);
  });
}

test('a phone shows the section over the list it was chosen from', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await holdPayloads(page);
  await page.goto('/source');
  await listButton(page).click();
  await sidebar(page).getByRole('button', { name: 'View options' }).click();
  await page.getByRole('menuitem', { name: 'Archived', exact: true }).click();
  const title = page.getByRole('heading', { level: 1 });
  await expect(title).toHaveText('Archived tasks');
  await expect(title).toBeInViewport();
  await expect(sidebar(page)).toBeHidden();
});

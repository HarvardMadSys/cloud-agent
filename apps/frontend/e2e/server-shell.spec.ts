// The app reads the session before it renders these pages (`e2e/controlPlane.mjs`), so a signed-in
// reader's page has the frame of the app in its HTML. Its JavaScript is held back here, which is
// what a slow connection does.
import { createServer, request as httpRequest } from 'node:http';
import { type AddressInfo } from 'node:net';
import { type Page, type Request } from '@playwright/test';
import { part } from './buildParts';
import { box } from './fixture';
import { expect, test } from './network-change';
import { signedInState } from './session';
import { routeSignedOut } from './signedOutFixtures';

/** The account the API fixture answers the browser's own session read with. */
const OWNER = 'browser-owner';

const heading = (page: Page) => page.getByRole('heading', { level: 1 });
const prompt = (page: Page) => page.locator('#new-task-prompt');
/** In the toolbar once the composer has its config. */
const project = (page: Page) => page.getByRole('button', { name: /^(Project:|项目[:：])/ });

function as(session: string) {
  test.use({
    storageState: async ({ baseURL }, provide) => provide(signedInState(baseURL!, session)),
  });
}

/** Holds back the app's JavaScript until `release`. */
async function holdScripts(page: Page) {
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route('**/_next/static/chunks/**', async (route) => {
    await held;
    await route.continue();
  });
  return release;
}

/**
 * The app behind a slow connection: a page's HTML stops before `cut` until `release`. Everything
 * else passes straight through.
 */
async function slowHtml(app: string, cut: string) {
  let release = () => {};
  const rest = new Promise<void>((resolve) => (release = resolve));
  const server = createServer((asked, answer) => {
    // The body is cut as text, so it must not come compressed.
    const headers = { ...asked.headers, 'accept-encoding': 'identity' };
    const passed = httpRequest(new URL(asked.url!, app), { method: asked.method, headers });
    passed.on('response', async (came) => {
      answer.writeHead(came.statusCode!, came.headers);
      if (!came.headers['content-type']?.startsWith('text/html')) {
        came.pipe(answer);
        return;
      }
      const parts: Buffer[] = [];
      for await (const part of came) parts.push(part as Buffer);
      const html = Buffer.concat(parts);
      const at = html.indexOf(cut);
      expect(at, `"${cut}" in the HTML`).toBeGreaterThan(0);
      answer.write(html.subarray(0, at));
      await rest;
      answer.end(html.subarray(at));
    });
    passed.on('error', () => answer.destroy());
    asked.pipe(passed);
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  return {
    url: `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
    release,
    close: () => {
      release();
      server.closeAllConnections();
      server.close();
    },
  };
}

/** What the browser complained of, a hydration mismatch among it. */
function complaints(page: Page) {
  const found: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'error' || message.type() === 'warning') found.push(message.text());
  });
  page.on('pageerror', (error) => found.push(String(error)));
  return found;
}

async function watchShifts(page: Page) {
  await page.addInitScript(() => {
    const store = window as unknown as { shifted: number };
    store.shifted = 0;
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        store.shifted += (entry as unknown as { value: number }).value;
      }
    }).observe({ type: 'layout-shift', buffered: true });
  });
  return () => page.evaluate(() => (window as unknown as { shifted: number }).shifted);
}

/** Where the parts of the frame are that the app draws again. */
async function places(page: Page) {
  const parts = {
    list: page.locator('aside'),
    newTask: page.locator('aside').getByRole('link', { name: 'New task', exact: true }),
    archived: page.getByRole('link', { name: 'Archived' }),
    heading: heading(page),
    prompt: prompt(page),
    composer: page.locator('.ui-composer'),
  };
  const found: Record<string, Awaited<ReturnType<typeof box>>> = {};
  for (const [name, part] of Object.entries(parts)) {
    if (await part.isVisible()) found[name] = await box(part);
  }
  return found;
}

function expectSamePlaces(
  after: Awaited<ReturnType<typeof places>>,
  before: Awaited<ReturnType<typeof places>>,
) {
  expect(Object.keys(after)).toEqual(Object.keys(before));
  for (const [name, was] of Object.entries(before)) {
    for (const side of ['x', 'y', 'width', 'height'] as const) {
      expect(Math.abs(after[name][side] - was[side]), `${name} ${side}`).toBeLessThan(1);
    }
  }
}

test.describe('a signed-in reader', () => {
  as(`as-${OWNER}`);

  for (const [name, use, parts] of [
    ['desktop', { viewport: { width: 1084, height: 685 } }, 6],
    ['narrow window', { viewport: { width: 780, height: 700 } }, 6],
    ['phone', { viewport: { width: 412, height: 839 }, hasTouch: true, isMobile: true }, 3],
  ] as const) {
    test.describe(name, () => {
      test.use(use);

      test('has the frame before the app runs, and the app takes its place in place', async ({
        page,
      }) => {
        const shifted = await watchShifts(page);
        const found = complaints(page);
        const release = await holdScripts(page);
        await page.goto('/', { waitUntil: 'commit' });
        await expect(heading(page)).toBeVisible();
        await expect(heading(page)).toHaveText('What shall we build?');
        const before = await places(page);
        expect(Object.keys(before)).toHaveLength(parts);

        await prompt(page).click();
        await page.keyboard.type('Fix the login page');
        await page.keyboard.press('ArrowLeft');
        release();
        await expect(project(page)).toBeVisible();

        await expect(prompt(page)).toHaveValue('Fix the login page');
        await expect(prompt(page)).toBeFocused();
        await page.keyboard.type('!');
        await expect(prompt(page)).toHaveValue('Fix the login pag!e');
        expectSamePlaces(await places(page), before);
        expect(await shifted()).toBeLessThan(0.01);
        expect(found).toEqual([]);
      });

      test('shows the frame at once, however its HTML arrives', async ({ page, baseURL }) => {
        // In the box of New task, whose heading and prompt have arrived by then.
        const slow = await slowHtml(baseURL!, '<div class="p-2">');
        try {
          const shifted = await watchShifts(page);
          await holdScripts(page);
          await page.goto(slow.url, { waitUntil: 'commit' });
          await expect(prompt(page)).toBeAttached();
          await page.waitForFunction(() => performance.getEntriesByType('paint').length > 0);
          await expect(heading(page)).toBeHidden();
          slow.release();
          await expect(heading(page)).toBeVisible();
          expect(Object.keys(await places(page))).toHaveLength(parts);
          expect(await shifted()).toBe(0);
        } finally {
          slow.close();
        }
      });
    });
  }

  test('opens the task list at the width and fold this browser kept', async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('agents.sidebar.width', '400'));
    let release = await holdScripts(page);
    await page.goto('/', { waitUntil: 'commit' });
    await expect(heading(page)).toBeVisible();
    const wide = await places(page);
    expect(wide.list.width).toBe(400);
    release();
    await expect(project(page)).toBeVisible();
    expectSamePlaces(await places(page), wide);

    await page.addInitScript(() => localStorage.setItem('agents.sidebar.collapsed', '1'));
    await page.unrouteAll({ behavior: 'wait' });
    release = await holdScripts(page);
    await page.goto('/', { waitUntil: 'commit' });
    await expect(heading(page)).toBeVisible();
    await expect(page.locator('aside')).toBeHidden();
    const folded = await places(page);
    release();
    await expect(project(page)).toBeVisible();
    await expect(page.locator('aside')).toBeHidden();
    expectSamePlaces(await places(page), folded);
  });

  test('gets the lists and the choices without waiting for a second session read', async ({
    page,
  }) => {
    let answer = () => {};
    const held = new Promise<void>((resolve) => (answer = resolve));
    await page.route('**/api/v1/session/me', async (route) => {
      await held;
      await route.continue();
    });
    await page.goto('/');
    await expect(project(page)).toBeVisible();
    await expect(page.getByRole('link', { name: /Source conversation/ })).toBeVisible();
    const confirmed = page.waitForResponse('**/api/v1/session/me');
    answer();
    await confirmed;
    await expect(project(page)).toBeVisible();
  });

  test('keeps the task box in place when it learns that this is a first visit', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1084, height: 685 });
    const shifted = await watchShifts(page);
    let answer = () => {};
    const held = new Promise<void>((resolve) => (answer = resolve));
    await page.route('**/api/v1/agent/conversations?*', async (route) => {
      await held;
      await route.fulfill({ json: { conversations: [], next_cursor: null } });
    });
    await page.goto('/');
    await expect(project(page)).toBeVisible();
    await expect(prompt(page)).toBeFocused();
    const before = await box(prompt(page));
    const step = page.getByRole('region', { name: 'Try one on fixture/repository' });
    await expect(step).toHaveCount(0);
    answer();
    await expect(step).toBeVisible();
    expect(await box(prompt(page))).toEqual(before);
    expect(await shifted()).toBeLessThan(0.01);
  });

  test.describe('in Chinese', () => {
    test.use({ locale: 'zh-CN' });

    test('has no English on the way', async ({ page }) => {
      const found = complaints(page);
      await page.addInitScript(() => {
        const store = window as unknown as { headings: string[] };
        store.headings = [];
        new MutationObserver(() => {
          const text = document.querySelector('h1')?.textContent;
          if (text && store.headings.at(-1) !== text) store.headings.push(text);
        }).observe(document, { childList: true, subtree: true, characterData: true });
      });
      await page.goto('/');
      await expect(project(page)).toBeVisible();
      await expect(heading(page)).toHaveText('我们来做点什么？');
      expect(
        await page.evaluate(() => (window as unknown as { headings: string[] }).headings),
      ).toEqual(['我们来做点什么？']);
      expect(found).toEqual([]);
    });
  });
});

// The frame is the first HTML of a page load. From then on a click on a section draws its outline
// (`section-opening.spec.ts`), which only the app can do.
test.describe('the sections of the app', () => {
  as('as-admin');
  test.use({ viewport: { width: 1084, height: 685 } });

  test.beforeEach(async ({ page }) => {
    await page.route('**/api/v1/session/me', (route) =>
      route.fulfill({
        json: {
          id: 'admin',
          agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
        },
      }),
    );
    await page.route(/\/api\/(v1\/)?admin\//, (route) =>
      route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
    );
    await page.route('**/api/v1/agent/usage/*', (route) =>
      route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
    );
  });

  for (const [path, title] of [
    ['/archived', 'Archived tasks'],
    ['/usage', 'Usage'],
    ['/settings/my-settings', 'General'],
    ['/admin', 'Overview'],
  ] as const) {
    test(`a load of ${path} has the frame first, and the page in it`, async ({ page }) => {
      const found: string[] = [];
      page.on('pageerror', (error) => found.push(String(error)));
      const release = await holdScripts(page);
      await page.goto(path, { waitUntil: 'commit' });
      const list = page.locator('aside');
      await expect(list).toBeVisible();
      const before = [await box(list), await box(page.locator('main'))];
      // The task list's own links, only where the task list is.
      await expect(page.getByRole('link', { name: 'Archived' })).toHaveCount(
        path === '/archived' || path === '/usage' ? 1 : 0,
      );
      release();
      await expect(heading(page)).toHaveText(title);
      const after = [
        await box(page.locator('#agents-sidebar')),
        await box(page.locator('#agents-workspace')),
      ];
      expect(after).toEqual(before);
      expect(found).toEqual([]);
    });
  }

  test('a section can be opened from the frame before the app runs', async ({ page }) => {
    const release = await holdScripts(page);
    await page.goto('/', { waitUntil: 'commit' });
    await expect(heading(page)).toHaveText('What shall we build?');
    await page.getByRole('link', { name: 'Archived' }).click();
    await expect(page).toHaveURL(/\/archived$/);
    await expect(page.getByRole('link', { name: 'Archived' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    release();
    await expect(heading(page)).toHaveText('Archived tasks');
  });

  test('Archived is fetched before it is clicked, and opens without a request', async ({
    page,
  }) => {
    const payload = (request: Request) =>
      request.headers().rsc === '1' && new URL(request.url()).pathname === '/archived';
    let asked = 0;
    let over = 0;
    page.on('request', (request) => (asked += Number(payload(request))));
    page.on('requestfinished', (request) => (over += Number(payload(request))));
    // Next closes some of these streams itself once it has read the whole payload.
    page.on('requestfailed', (request) => (over += Number(payload(request))));
    await page.goto('/');
    await expect(project(page)).toBeVisible();
    await expect.poll(() => over).toBe(1);
    await page.getByRole('link', { name: 'Archived' }).click();
    await expect(heading(page)).toHaveText('Archived tasks');
    await expect(page).toHaveURL(/\/archived$/);
    expect(asked).toBe(1);
  });

  test.describe('in Chinese', () => {
    test.use({ locale: 'zh-CN' });

    test('a section can be opened from the frame while the strings load', async ({ page }) => {
      let deliver = () => {};
      const held = new Promise<void>((resolve) => (deliver = resolve));
      let holding = 0;
      // The dictionary's chunk, which the app waits for behind the frame.
      await page.route('**/_next/static/chunks/**', async (route) => {
        const response = await route.fetch();
        const body = await response.text();
        if (body.includes('我们来做点什么')) {
          holding += 1;
          await held;
        }
        await route.fulfill({ response, body });
      });
      await page.goto('/', { waitUntil: 'commit' });
      await expect(heading(page)).toHaveText('我们来做点什么？');
      await expect.poll(() => holding).toBeGreaterThan(0);
      await page.evaluate(() => ((window as unknown as { kept: boolean }).kept = true));
      await page.getByRole('link', { name: '已归档' }).click();
      await expect(page).toHaveURL(/\/archived$/);
      deliver();
      await expect(page.locator('#agents-sidebar')).toBeVisible();
      await expect(heading(page)).toHaveText('已归档任务');
      // The app ran the click itself: the page was not loaded again.
      expect(await page.evaluate(() => (window as unknown as { kept?: boolean }).kept)).toBe(true);
      // A chunk still being read as the test ends would fail it.
      await page.unrouteAll({ behavior: 'ignoreErrors' });
    });
  });
});

test.describe('a reader whose session has ended', () => {
  as('ended');

  test('gets the home page in the HTML, not the frame', async ({ page }) => {
    await page.route('**/api/v1/session/me', (route) =>
      route.fulfill({ status: 401, json: { error: 'unauthenticated' } }),
    );
    const release = await holdScripts(page);
    await page.goto('/', { waitUntil: 'commit' });
    await expect(heading(page)).toHaveText('Free coding agents, a click away.');
    await expect(prompt(page)).toHaveCount(0);
    release();
    await page.waitForResponse('**/api/v1/session/me');
    await expect(heading(page)).toHaveText('Free coding agents, a click away.');
  });

  test.describe('in Chinese', () => {
    test.use({ locale: 'zh-CN' });

    test('gets the sign-in page with no English on the way', async ({ page }) => {
      await routeSignedOut(page);
      const strings = part('zh-CN-core');
      let deliver = () => {};
      const held = new Promise<void>((resolve) => (deliver = resolve));
      let caught = 0;
      await page.route('**/_next/static/chunks/**', async (route) => {
        if (strings.some((file) => route.request().url().endsWith(file))) {
          caught += 1;
          await held;
        }
        await route.fallback();
      });
      await page.addInitScript(() => {
        const store = Object.assign(window, { english: [] as string[] });
        new MutationObserver(() => {
          const said = document.querySelector('main')?.textContent ?? '';
          if (/[a-z]{3}/i.test(said) && store.english.at(-1) !== said) store.english.push(said);
        }).observe(document, { childList: true, subtree: true, characterData: true });
      });
      await page.goto('/login', { waitUntil: 'commit' });
      // The app runs by now, and has asked what the deployment offers.
      await expect(page.getByLabel('密码', { exact: true })).toBeVisible();
      await expect(page.getByRole('button', { name: '登录', exact: true })).toBeVisible();
      expect(caught).toBeGreaterThan(0);
      expect(
        await page.evaluate(() => (window as unknown as { english: string[] }).english),
      ).toEqual([]);
      deliver();
    });
  });
});

test.describe('when the control plane does not answer the web server', () => {
  as('unanswered');

  test('the page still comes, and the browser reads the session', async ({ page }) => {
    await page.goto('/');
    await expect(project(page)).toBeVisible();
    await expect(heading(page)).toHaveText('What shall we build?');
  });
});

// The router keeps opened pages for some minutes (`staleTimes` in `next.config.js`), so Back shows
// this tab pages that it opened as the earlier account.
test.describe('a tab whose account changes', () => {
  as('as-alice-zh');

  for (const [how, signOut] of [
    ['by a sign-out and a sign-in', true],
    ['by another tab', false],
  ] as const) {
    test(`${how} shows nothing of the earlier account again`, async ({ context, baseURL }) => {
      let session: string | null = 'alice-zh';
      const chosen = () => (session?.endsWith('-zh') ? 'zh-CN' : 'en');
      await context.route('**/api/v1/session/me', (route) => {
        if (!session) return route.fulfill({ status: 401, json: { error: 'unauthenticated' } });
        const agent_access = { allowed: true, permissions: ['agent.use'] };
        const identity = { label: session, locale: chosen() };
        return route.fulfill({ json: { id: session, agent_access, identity } });
      });
      await context.route('**/api/v1/session/logout', (route) => {
        session = null;
        return route.fulfill({ json: { ok: true } });
      });
      // Each account's own name, list and repositories.
      await context.route('**/api/v1/agent/profile', async (route) => {
        const response = await route.fetch();
        const profile = { ...(await response.json()), first_name: session };
        return route.fulfill({ response, json: profile });
      });
      await context.route('**/api/v1/agent/conversations?*', async (route) => {
        const response = await route.fetch();
        const list = await response.json();
        for (const row of list.conversations) row.title = `${row.title} of ${session}`;
        return route.fulfill({ response, json: list });
      });
      await context.route('**/api/v1/agent/config', async (route) => {
        const response = await route.fetch();
        const config = { ...(await response.json()), repos: [`${session}/repository`] };
        return route.fulfill({ response, json: config });
      });

      const page = await context.newPage();
      /** Whose names the page draws, each time that changes. */
      await page.addInitScript(() => {
        const store = window as unknown as { drawn: string[] };
        store.drawn = [];
        const note = () => {
          const text = document.body?.innerText ?? '';
          const who = ['alice', 'bob'].filter((name) => text.includes(name)).join('+');
          if (store.drawn.at(-1) !== who) store.drawn.push(who);
        };
        new MutationObserver(note).observe(document, {
          childList: true,
          subtree: true,
          characterData: true,
        });
      });
      const task = (name: string) =>
        page.getByRole('link', { name: `Source conversation of ${name}` }).first();
      const repositories = async (name: string) => {
        await project(page).click();
        await expect(page.getByText(`${name}/`).first()).toBeVisible();
        await page.keyboard.press('Escape');
      };

      await page.goto('/');
      await expect(heading(page)).toHaveText('我们来做点什么？');
      await expect(task('alice-zh')).toBeVisible();
      // Pages of this document that Back returns to, each opened as Alice.
      await page.getByRole('link', { name: '已归档' }).click();
      await expect(page).toHaveURL(/\/archived$/);
      await expect(heading(page)).toHaveText('已归档任务');
      await page.locator('aside').getByRole('link', { name: '新建任务', exact: true }).click();
      await repositories('alice-zh');

      if (signOut) {
        await page.getByRole('button', { name: /^账号菜单/ }).click();
        await page.getByRole('menuitem', { name: '退出登录' }).click();
        await expect(prompt(page)).toHaveCount(0);
      }
      // Another tab signs in as Bob, and this one follows without loading its page again.
      session = 'bob';
      await context.clearCookies({ name: 'agents_locale' });
      await context.addCookies(signedInState(baseURL!, 'as-bob').cookies);
      const other = await context.newPage();
      await other.goto('/');

      await expect(task('bob')).toBeVisible();
      await expect(heading(page)).toHaveText('What shall we build?');
      await page.goBack();
      await expect(page).toHaveURL(/\/archived$/);
      await expect(heading(page)).toHaveText('Archived tasks');
      await expect(task('bob')).toBeVisible();
      await page.goBack();
      await expect(heading(page)).toHaveText('What shall we build?');
      await expect(task('bob')).toBeVisible();
      await repositories('bob');
      await expect(page.locator('html')).toHaveAttribute('lang', 'en');

      const drawn = await page.evaluate(() => (window as unknown as { drawn: string[] }).drawn);
      const left = drawn.findIndex((who, index) => index > drawn.indexOf('alice') && !who);
      expect(left).toBeGreaterThan(0);
      expect(drawn.slice(left).join()).toContain('bob');
      expect(drawn.slice(left).join()).not.toContain('alice');
    });
  }
});

test('requests served at the same time each get their own account and no other', async ({
  baseURL,
}) => {
  const accounts = Array.from({ length: 12 }, (_, index) => `reader-${index}-end`);
  const pages = await Promise.all(
    accounts.map(async (account) => {
      const response = await fetch(baseURL!, {
        headers: { cookie: `cloud_agent_local_session=as-${account}` },
      });
      expect(response.headers.get('cache-control')).toContain('no-store');
      return response.text();
    }),
  );
  for (const [index, html] of pages.entries()) {
    const named = new Set(html.match(/reader-\d+-end/g));
    expect([...named]).toEqual([accounts[index]]);
    expect(html).not.toContain('cloud_agent_local_session');
  }
});

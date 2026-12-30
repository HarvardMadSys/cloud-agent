import type { Page, Request, Route } from '@playwright/test';
import { state } from './fixture';
import { expect, test } from './network-change';

// New task opened within the app: the page is there without an answer from the server, and what the
// answers bring later leaves the reader's words and choices alone.

/** The payload the router asks the server for to open a page. */
const PAYLOAD = /[?&]_rsc=/;
const CREATE = /\/v1\/agent\/jobs$/;
const READS = [
  '**/api/v1/agent/config',
  '**/api/v1/agent/skills',
  '**/api/v1/agent/mcp/connections',
  '**/api/v1/agent/insights',
  '**/api/v1/agent/profile',
];

test.beforeEach(({ page }) => page.emulateMedia({ reducedMotion: 'reduce' }));
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

const heading = (page: Page) => page.getByRole('heading', { level: 1 });
const taskBox = (page: Page) => page.getByRole('textbox', { name: 'What shall we build?' });
const project = (page: Page) => page.getByRole('button', { name: /^Project:/ });
const newTask = (page: Page) => page.getByRole('link', { name: 'New task', exact: true });

/** Leaves every request for `urls` unanswered from now on, until the returned function runs. */
async function hold(page: Page, urls: (string | RegExp)[]) {
  const waiting: Route[] = [];
  let open = false;
  const seen: Request[] = [];
  for (const url of urls) {
    await page.route(url, async (route) => {
      seen.push(route.request());
      if (open) await route.fallback();
      else waiting.push(route);
    });
  }
  return {
    seen,
    release: async () => {
      open = true;
      await Promise.all(waiting.map((route) => route.fallback()));
    },
  };
}

/** Counts the loading outlines drawn from now on. */
async function watchOutlines(page: Page) {
  await page.evaluate(() => {
    const watched = window as Window & { outlines?: number };
    watched.outlines = 0;
    new MutationObserver(() => {
      if (document.querySelector('#agents-workspace [aria-busy=true]')) watched.outlines! += 1;
    }).observe(document.body, { childList: true, subtree: true });
  });
  return () => page.evaluate(() => (window as Window & { outlines?: number }).outlines);
}

async function openTask(page: Page) {
  await page
    .getByRole('link', { name: /Source conversation/ })
    .first()
    .click();
  await expect(page).toHaveURL(/\/source$/);
  await expect(page.getByRole('textbox', { name: 'Add a follow-up' })).toBeVisible();
}

for (const session of ['on New task', 'on a task'] as const) {
  test(`a session opened ${session}: the click draws the page while every request waits`, async ({
    page,
  }) => {
    if (session === 'on New task') {
      await page.goto('/');
      await expect(project(page)).toBeVisible();
      await openTask(page);
    } else {
      const payload = page.waitForResponse(
        (response) => PAYLOAD.test(response.url()) && new URL(response.url()).pathname === '/',
      );
      await page.goto('/source');
      await expect(page.getByRole('textbox', { name: 'Add a follow-up' })).toBeVisible();
      await payload;
    }
    const stylesheets: string[] = [];
    page.on('request', (request) => {
      if (request.resourceType() === 'stylesheet') stylesheets.push(request.url());
    });
    const outlines = await watchOutlines(page);
    const reads = await hold(page, [...READS, PAYLOAD]);

    await newTask(page).click();
    await expect(heading(page)).toHaveText('What shall we build?');
    await expect(project(page)).toBeVisible();
    await expect(
      page.getByRole('button', { name: 'Agent, model and reasoning' }),
    ).toHaveAccessibleDescription(/fixture-model/);
    expect(await outlines()).toBe(0);
    // React holds what it draws next until a stylesheet it has just been given is in.
    expect(stylesheets).toEqual([]);

    await expect(taskBox(page)).toBeFocused();
    await page.keyboard.type('Fix the flaky test');
    await project(page).click();
    await page.getByRole('button', { name: 'fixture/repository' }).click();
    await expect(page.getByRole('button', { name: 'Run' })).toBeDisabled();

    await reads.release();
    await expect(page.getByRole('button', { name: 'Run' })).toBeEnabled();
    await expect(taskBox(page)).toHaveValue('Fix the flaky test');
    await expect(project(page)).toHaveAccessibleName(/repository$/);
    expect(await outlines()).toBe(0);
  });
}

test('a project’s New task is there on the click that follows the pointer', async ({ page }) => {
  await page.goto('/');
  await expect(project(page)).toBeVisible();
  await openTask(page);
  const link = page.getByRole('link', { name: /^New task in / }).first();
  const payload = page.waitForResponse(
    (response) => PAYLOAD.test(response.url()) && new URL(response.url()).searchParams.has('repo'),
  );
  await link.hover();
  await payload;
  await hold(page, [...READS, PAYLOAD]);
  await link.click();
  await expect(project(page)).toHaveAccessibleName(/repository$/);
});

test('a project’s New task keeps an address of its own, also on Back and Forward', async ({
  page,
}) => {
  await page.goto('/');
  await expect(project(page)).toHaveAccessibleName(/Select project/);
  await page
    .getByRole('link', { name: /^New task in / })
    .first()
    .click();
  await expect(page).toHaveURL(/\/\?repo=/);
  await expect(project(page)).toHaveAccessibleName(/repository$/);

  await newTask(page).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(project(page)).toHaveAccessibleName(/Select project/);
  await page.goBack();
  await expect(project(page)).toHaveAccessibleName(/repository$/);
  await page.goForward();
  await expect(project(page)).toHaveAccessibleName(/Select project/);
});

test('another account in this tab gets its own page and answers, none kept from the last', async ({
  page,
}) => {
  await page.goto('/');
  await expect(project(page)).toBeVisible();
  await openTask(page);

  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: { id: 'second-owner', agent_access: { allowed: true, permissions: ['agent.use'] } },
    }),
  );
  const reads = await hold(page, READS);
  const refreshed = page.waitForRequest(
    (request) =>
      PAYLOAD.test(request.url()) &&
      new URL(request.url()).pathname === '/' &&
      !request.headers()['next-router-prefetch'],
  );
  await page.evaluate(() => {
    const tab = new BroadcastChannel('cloud-agent:session');
    tab.postMessage({ userId: 'second-owner' });
    tab.close();
  });
  await expect(page).toHaveURL(/\/$/);
  await refreshed;
  // The last account's projects and model would show here.
  await expect(newTask(page)).toBeVisible();
  await expect(project(page)).toHaveCount(0);

  await reads.release();
  await expect(project(page)).toBeVisible();
});

test('New task clicked before the page of the task just made is there gives a new one', async ({
  page,
  request,
}) => {
  await page.goto('/?repo=fixture%2Frepository');
  const run = page.getByRole('button', { name: /^(Run|Starting)/ });
  // Halfway through a text, the click changes nothing.
  await taskBox(page).fill('Fix the flaky');
  await newTask(page).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(taskBox(page)).toHaveValue('Fix the flaky');
  await newTask(page).click();
  await expect(taskBox(page)).toHaveValue('Fix the flaky');

  await project(page).click();
  await page.getByRole('button', { name: 'fixture/repository' }).click();
  await taskBox(page).fill('Fix the flaky test');
  const task = await hold(page, [/\/created-1\?_rsc=/]);
  await expect(run).toBeEnabled();
  await page.keyboard.press('Enter');
  await expect.poll(() => task.seen.length).toBeGreaterThan(0);
  await expect(run).toHaveText('Starting…');
  await expect(taskBox(page)).toHaveValue('Fix the flaky test');

  await newTask(page).click();
  await expect(taskBox(page)).toHaveValue('');
  await expect(run).toHaveText('Run');
  await task.release();
  await expect(page).toHaveURL(/\/$/);
  const made = page.getByRole('link', { name: /Fix the flaky test/ });
  await expect(made).toBeVisible();
  await expect(made).not.toHaveAttribute('aria-current');

  await taskBox(page).fill('Write the notes');
  await project(page).click();
  await page.getByRole('button', { name: 'fixture/repository' }).click();
  await run.click();
  await expect(page).toHaveURL(/\/created-2$/);
  expect((await state(request)).creates.map((made: { prompt: string }) => made.prompt)).toEqual([
    'Fix the flaky test',
    'Write the notes',
  ]);
});

async function pickScratch(page: Page) {
  // Scratch reads the account's global environment.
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
  await project(page).click();
  await page.getByRole('button', { name: 'Scratch' }).click();
  await expect(project(page)).toHaveAccessibleName(/Scratch/);
}

for (const when of ['before', 'after'] as const) {
  test(`a project picked ${when} the task just sent is there does not bring its text back`, async ({
    page,
    request,
  }) => {
    await page.goto('/?repo=fixture%2Frepository');
    const run = page.getByRole('button', { name: /^(Run|Starting)/ });
    const create = await hold(page, [CREATE]);
    const task = await hold(page, [/\/created-1\?_rsc=/]);
    await taskBox(page).fill('First task');
    await expect(run).toBeEnabled();
    await page.keyboard.press('Enter');
    await expect(run).toHaveText('Starting…');
    const created = async () => {
      await create.release();
      await expect.poll(() => task.seen.length).toBeGreaterThan(0);
    };
    if (when === 'after') await created();
    await pickScratch(page);
    if (when === 'before') await created();
    await expect(run).toHaveText('Starting…');

    await newTask(page).click();
    await expect(taskBox(page)).toHaveValue('');
    await expect(run).toHaveText('Run');
    await task.release();
    await page.reload();
    await expect(project(page)).toHaveAccessibleName(/Scratch/);
    await expect(taskBox(page)).toHaveValue('');
    expect((await state(request)).creates).toHaveLength(1);
  });
}

test('the text of a task is kept over a reload while its create is out', async ({ page }) => {
  await page.goto('/?repo=fixture%2Frepository');
  await hold(page, [CREATE]);
  await taskBox(page).fill('First task');
  const run = page.getByRole('button', { name: /^(Run|Starting)/ });
  await expect(run).toBeEnabled();
  await page.keyboard.press('Enter');
  await expect(run).toHaveText('Starting…');
  await pickScratch(page);
  await page.reload();
  await expect(taskBox(page)).toHaveValue('First task');
});

import { type Page } from '@playwright/test';
import { ago, configure, emitEvents, event, messageBox, noUnknownCalls, state } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// Somebody's first minutes: an example task, the run, and what the finished run says.

const GITHUB = 'Connect GitHub to use your code';

/** A newcomer without GitHub, or with the one repository they granted. */
async function newcomer(page: Page, repos: string[] = []) {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await page.route('**/api/v1/agent/config', async (route) => {
    const config = await (await route.fetch()).json();
    await route.fulfill({
      json: {
        ...config,
        repos,
        github_connected: repos.length > 0,
        github_install_url: 'https://github.com/apps/fixture/installations/new',
      },
    });
  });
  await page.route('**/api/v1/agent/conversations?*', (route) =>
    route.fulfill({ json: { conversations: [], next_cursor: null } }),
  );
  await globals(page);
}

// The page reads this only where GitHub is not connected; the fixture has no answer of its own.
async function globals(page: Page) {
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
}

/** `source` is their first and only task. */
async function onlyTask(page: Page) {
  await page.route('**/api/v1/agent/conversations?*', async (route) => {
    const list = await (await route.fetch()).json();
    const [first] = list.conversations.filter(
      (row: { job: { id: string } }) => row.job.id === 'source',
    );
    await route.fulfill({ json: { conversations: [first], next_cursor: null } });
  });
  await page.route('**/jobs/source/artifacts/images**', (route) =>
    route.fulfill({ json: { images: [] } }),
  );
}

const box = (page: Page) => page.getByRole('textbox', { name: 'What shall we build?' });
const top = async (page: Page) => (await messageBox(page).boundingBox())!.y;

test.afterEach(noUnknownCalls);

for (const { name, viewport } of [
  { name: 'a laptop', viewport: { width: 1084, height: 685 } },
  { name: 'a phone', viewport: { width: 390, height: 844 } },
]) {
  test(`on ${name} an example and Run start a first task, and the box stays where it is`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize(viewport);
    await newcomer(page);
    await page.goto('/');

    const guide = page.getByRole('region', { name: 'Try one in Scratch, an empty workspace' });
    await expect(guide).toBeVisible();
    await expect(page.getByRole('region', { name: 'Getting started' })).toHaveCount(0);
    const heading = page.getByRole('heading', { name: 'What shall we build?' });
    await expect(heading).toBeInViewport({ ratio: 1 });
    await settled(page.locator('body'));
    // Nothing is said over the title on arrival.
    await expect(heading).toHaveCSS('opacity', '1');
    await expect(page.locator('.ui-nimbo-line')).toHaveCount(0);
    const before = await top(page);

    const example = guide.getByRole('button', { name: 'Chart a year of sales' });
    await example.click();
    await expect(box(page)).toHaveValue(/^Make up monthly sales for one year/);
    expect((await state(request)).creates).toEqual([]);
    expect(Math.abs((await top(page)) - before)).toBeLessThan(1);

    const run = page.getByRole('button', { name: /^Run/ });
    await expect(run).toBeInViewport({ ratio: 1 });
    const [submitted] = await Promise.all([
      page.waitForRequest((sent) => sent.method() === 'POST' && /\/agent\/jobs$/.test(sent.url())),
      run.click(),
    ]);
    const job = submitted.postDataJSON();
    expect(job.task_prompt).toMatch(/^Make up monthly sales for one year/);
    // How the API spells Scratch.
    expect(job.repo).toBeNull();
    expect(job.project_id ?? null).toBeNull();
    await expect.poll(async () => (await state(request)).creates.length).toBe(1);
  });
}

test('an example on the only repository chooses it, and nothing runs before Run', async ({
  page,
  request,
}) => {
  await newcomer(page, ['fixture/repository']);
  await page.goto('/');
  const guide = page.getByRole('region', { name: 'Try one on fixture/repository' });
  await expect(page.getByRole('button', { name: 'Project: Select project' })).toBeVisible();
  const before = await top(page);
  await guide.getByRole('button', { name: 'Explain this project' }).click();
  await expect(page.getByRole('button', { name: 'Project: fixture/repository' })).toBeVisible();
  await expect(box(page)).toHaveValue(/Do not change any files\.$/);
  await expect(page.getByRole('button', { name: /^Run/ })).toBeEnabled();
  expect(Math.abs((await top(page)) - before)).toBeLessThan(1);
  expect((await state(request)).creates).toEqual([]);
});

test('the guide works from the keyboard, Skip and Undo included', async ({ page }) => {
  await newcomer(page);
  await page.goto('/');
  const guide = page.getByRole('region', { name: /^Try one/ });
  const skip = guide.getByRole('button', { name: 'Skip' });
  await skip.focus();
  await page.keyboard.press('Tab');
  await expect(guide.getByRole('button', { name: 'Make a Snake game' })).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Enter');
  const undo = page.getByRole('button', { name: 'Undo' });
  await expect(undo).toBeFocused();
  await expect(guide).toHaveCount(0);
  await page.keyboard.press('Enter');
  await expect(skip).toBeFocused();
});

test('on a phone the GitHub offer opens in view', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await newcomer(page);
  await page.goto('/');
  await page.getByRole('button', { name: GITHUB }).click();
  await expect(page.getByRole('button', { name: 'Continue to GitHub' })).toBeInViewport({
    ratio: 1,
  });
});

for (const width of [390, 1100]) {
  test(`at ${width}px the finished first task says where its files are, and offers GitHub`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 844 });
    await newcomer(page);
    await onlyTask(page);
    await configure(request, {
      jobs: {
        source: {
          repo: ':temporary',
          current_attempt_id: 1,
          started_at: ago(60),
          finished_at: ago(5),
        },
      },
      changes: { source: [{ code: '??', path: 'sales.png' }] },
      threadEvents: { source: [event(1, 'message', { text: 'The chart is in sales.png.' }, 10)] },
    });
    await page.goto('/source');

    await expect(page.getByText('Your first task is done')).toBeVisible();
    // Opened later, Nimbo is a still picture on the card.
    const nimbo = page.locator('.ui-nimbo-glad');
    await expect(nimbo).toBeVisible();
    expect(await nimbo.evaluate((art) => art.getAnimations({ subtree: true }).length)).toBe(0);
    await expect(
      page.getByText(/^See the files with View changes, or download them/),
    ).toBeVisible();
    const step = page.getByRole('button', { name: GITHUB });
    await step.click();
    await expect(page.getByRole('button', { name: 'Continue to GitHub' })).toBeInViewport({
      ratio: 1,
    });
    // One ask on the page: the sidebar's row leaves it to the card.
    await expect(page.getByRole('region', { name: 'Getting started' })).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
  });
}

test('Nimbo hops once on the card of a first task that ends in front of its owner', async ({
  page,
  request,
}) => {
  await newcomer(page);
  await onlyTask(page);
  // Each movement a script starts on the card's Nimbo.
  await page.addInitScript(() => {
    const animate = Element.prototype.animate;
    Element.prototype.animate = function (...how) {
      if (this.closest('.ui-nimbo-glad')) document.body.dataset.hops += '1';
      return animate.apply(this, how);
    };
  });
  const running = { state: 'running', conversation_state: 'running' };
  await configure(request, {
    jobs: {
      source: { repo: ':temporary', current_attempt_id: 1, started_at: ago(60), ...running },
    },
    threadEvents: { source: [event(1, 'lifecycle', { phase: 'turn_started' }, 57)] },
  });
  await page.goto('/source');
  await expect(page.getByRole('button', { name: /^Stop/ })).toBeVisible();
  await page.evaluate(() => (document.body.dataset.hops = ''));
  const done = { state: 'succeeded', conversation_state: 'idle', finished_at: ago(0) };
  await configure(request, { jobs: { source: done } });
  await emitEvents(request, [
    event(2, 'message', { text: 'The chart is in sales.png.' }),
    { id: 3, event_type: 'job_finished', state: 'succeeded', published_pr_url: null },
  ]);
  await expect(page.getByText('Your first task is done')).toBeVisible();
  await expect(page.locator('body')).toHaveAttribute('data-hops', '1');
  // Then it keeps still beside what the reader reads.
  const moving = () =>
    page.locator('.ui-nimbo-glad').evaluate((art) => art.getAnimations({ subtree: true }).length);
  await expect.poll(moving).toBe(0);
  await expect(page.locator('body')).toHaveAttribute('data-hops', '1');
});

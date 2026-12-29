import { type Page } from '@playwright/test';
import { contextPoint, threadContext } from '../src/test/threadContext';
import { configure, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { answer, attempt, call, text } from './turns';

// The first opening of the Trajectory and the Context tab: their code is loaded while the page is
// idle, and Context's read starts with the reader's first move toward the tab.

const CONTEXT = threadContext({
  requests: [
    contextPoint(0, {
      job_id: 'source',
      prompt_tokens: 42_000,
      context_window: 200_000,
      categories: [4000, 30_000],
    }),
  ],
  category_keys: ['user', 'tool_results'],
});

/** A string only the view's own code holds, which tells its files from the page's others. */
const CODE_OF = {
  trajectory: 'trajectory-overview-toolbar',
  context: 'agents.context.diagnostics.open',
};

/** The page's script files: which are still on their way, and which views' code has come. */
function followScripts(page: Page) {
  const isScript = (url: string) => new URL(url).pathname.startsWith('/_next/static/chunks/');
  let underWay = 0;
  const loaded = new Set<string>();
  page.on('request', (request) => {
    if (isScript(request.url())) underWay += 1;
  });
  page.on('response', async (response) => {
    if (!isScript(response.url())) return;
    const code = await response.text().catch(() => '');
    for (const [view, mark] of Object.entries(CODE_OF)) if (code.includes(mark)) loaded.add(view);
    underWay -= 1;
  });
  return { loaded: () => (underWay === 0 ? [...loaded].sort() : []) };
}

const tab = (page: Page, name: string) =>
  page.getByRole('navigation', { name: 'Run views' }).getByRole('button', { name });

/** Holds the answer to Context's read, and counts how often it is asked. */
async function holdContext(page: Page) {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const asked: string[] = [];
  await page.route('**/api/v1/agent/jobs/*/thread/context', async (route) => {
    asked.push(route.request().url());
    await gate;
    await route.fulfill({ json: CONTEXT });
  });
  for (const part of ['timing', 'dna**', 'requests/**'])
    await page.route(`**/api/v1/agent/jobs/*/thread/context/${part}`, (route) =>
      route.fulfill({ status: 404, json: { detail: 'Not in this fixture' } }),
    );
  return { asked, release };
}

const MAKE = call('Bash', { command: 'make' }, 'built');

test.beforeEach(async ({ request }) => {
  const turn = attempt([answer(), MAKE, text('The build passes.')]);
  await configure(request, { attempts: [turn] });
});
test.afterEach(noUnknownCalls);

test('Trajectory first opens on its steps, whose code the idle page has loaded', async ({
  page,
}) => {
  const scripts = followScripts(page);
  await page.goto('/source');
  await expect.poll(scripts.loaded).toEqual(['context', 'trajectory']);
  await page.evaluate(async () => {
    // The files have run by the time the page is idle again.
    await new Promise((resolve) => requestIdleCallback(resolve));
    const said: string[] = [];
    Object.assign(window, { said });
    new MutationObserver(() => {
      for (const status of document.querySelectorAll('[role="status"]'))
        if (status.textContent?.startsWith('Loading')) said.push(status.textContent);
    }).observe(document.body, { childList: true, subtree: true, characterData: true });
  });
  await tab(page, 'trajectory').click();
  await expect(tab(page, 'trajectory')).toHaveAttribute('aria-current', 'page');
  await expect(page.locator('[data-step-key]').first()).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { said: string[] }).said)).toEqual([]);
});

for (const [move, toward] of [
  ['points at it', (page: Page) => tab(page, 'context').hover()],
  ['moves focus to it', (page: Page) => tab(page, 'context').focus()],
] as const) {
  test(`Context is read once the reader ${move}, and opens on that read`, async ({ page }) => {
    const { asked, release } = await holdContext(page);
    await page.goto('/source');
    await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeEnabled();
    expect(asked).toHaveLength(0);

    await toward(page);
    await expect.poll(() => asked).toHaveLength(1);
    await expect(tab(page, 'chat')).toHaveAttribute('aria-current', 'page');

    await tab(page, 'context').press('Enter');
    await expect(tab(page, 'context')).toHaveAttribute('aria-current', 'page');
    await expect(page.getByRole('status').filter({ hasText: 'Loading context…' })).toBeAttached();
    release();
    await expect(page.getByRole('heading', { name: 'What the agent sees now' })).toBeVisible();
    expect(asked).toHaveLength(1);
  });
}

test('Trajectory opens at its top each time, and Chat comes back at its end', async ({
  page,
  request,
}) => {
  const parts = Array.from({ length: 60 }, (_, index) => [
    answer(),
    text(`Part ${index} is next.`),
    MAKE,
  ]);
  await configure(request, { attempts: [attempt(parts.flat())] });
  await page.goto('/source');
  const scroller = page.getByRole('region', { name: 'Task progress', exact: true });
  const top = () => scroller.evaluate((node) => Math.round(node.scrollTop));
  const chatAtEnd = () =>
    scroller.evaluate(
      ({ scrollTop, scrollHeight, clientHeight }) =>
        scrollTop > 400 && scrollHeight - clientHeight - scrollTop <= 1,
    );
  await expect.poll(chatAtEnd).toBe(true);
  for (const opening of ['first', 'second']) {
    await tab(page, 'trajectory').click();
    await expect(page.locator('[data-step-key]').first(), opening).toBeInViewport();
    expect(await top(), opening).toBe(0);
    await tab(page, 'chat').click();
    await expect(page.locator('[data-step-key]'), opening).toHaveCount(0);
    await expect.poll(chatAtEnd, opening).toBe(true);
  }
});

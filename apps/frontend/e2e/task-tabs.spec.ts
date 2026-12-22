import { type Page } from '@playwright/test';
import { configure, event, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// The first opening of the Trajectory and the Context tab: their code is loaded while the page is
// idle, and Context's read starts with the reader's first move toward the tab.

const POINT = {
  index: 0,
  job_id: 'source',
  turn_no: 1,
  attempt_id: 1,
  seq: 1,
  event_id: 100,
  at: null,
  prompt_tokens: 42_000,
  cache_read_tokens: 0,
  cache_write_tokens: 0,
  uncached_input_tokens: 42_000,
  output_tokens: 900,
  context_window: 200_000,
  model: 'fixture-model',
  delta_tokens: null,
  after_compaction: false,
  categories: [4000, 30_000],
  step_ms: 4000,
  usage_id: 'r0',
};
const CONTEXT = {
  thread_id: 'thread-source',
  generated_at: '2026-10-17T00:00:00Z',
  latest: { point: POINT, compacted_after: false, turn_active: false },
  peak: POINT,
  turns: [],
  requests: [POINT],
  compactions: [],
  coverage: { attempts_observed: 1, main_requests: 1, subagent_requests: 0 },
  events: [],
  event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
  events_omitted: 0,
  event_capabilities: [],
  category_keys: ['user', 'tool_results'],
  tokens: null,
};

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

test.beforeEach(async ({ request }) => {
  const events = [
    event(1, 'tool_use', { id: 'call-1', name: 'Bash', input: { command: 'make' } }),
    event(2, 'tool_result', { tool_use_id: 'call-1', content: 'built' }),
    event(3, 'message', { text: 'The build passes.', usage_id: 'm1' }),
  ];
  await configure(request, { threadEvents: { source: events } });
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
  const events = Array.from({ length: 60 }, (_, at) => [
    event(3 * at + 1, 'message', { text: `Part ${at} is next.`, usage_id: `m${at}` }),
    event(3 * at + 2, 'tool_use', { id: `call-${at}`, name: 'Bash', input: { command: 'make' } }),
    event(3 * at + 3, 'tool_result', { tool_use_id: `call-${at}`, content: 'built' }),
  ]).flat();
  await configure(request, { threadEvents: { source: events } });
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

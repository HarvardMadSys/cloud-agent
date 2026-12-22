import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Only a browser lays the page out, so how wide Chat's column is on each
// screen is measured here. On a 1880px screen, beside the sidebar, the column
// stayed 896px (56rem) with about 350px empty on each side, while Context's
// cards were already 1152px wide. The column now grows with the room Chat
// has, up to 74rem, which puts its code on Context's edges; the turn rail
// then sits beside the column instead of taking 2.5rem of it. Its prose keeps
// the 54rem it had, so lines of text get no longer. Up to 1440px with the
// sidebar open nothing changes.

const PARAGRAPH = 'The writer quoted every field, which broke the importer.';
const CODE = "export const measure = '54rem';";
// A fence, then enough prose to scroll, so Back to bottom has somewhere to come back from.
const REPLY = [
  `\`\`\`ts\n${CODE}\n\`\`\``,
  ...Array.from({ length: 40 }, (_, index) => `Paragraph ${index + 1}: ${PARAGRAPH}`),
].join('\n\n');
const LAST_LINE = `Paragraph 40: ${PARAGRAPH}`;

function point(index: number, prompt: number) {
  return {
    index,
    job_id: 'source',
    turn_no: 1,
    attempt_id: 1,
    seq: index + 1,
    event_id: 500 + index,
    at: '2026-10-17T00:00:00Z',
    prompt_tokens: prompt,
    cache_read_tokens: 1000,
    cache_write_tokens: 0,
    uncached_input_tokens: 10,
    output_tokens: 20,
    context_window: null,
    model: null,
    delta_tokens: null,
    after_compaction: false,
  };
}

/** What `GET …/thread/context` returns for a turn of two model requests. */
function contextView() {
  const requests = [point(0, 1_010), point(1, 6_010)];
  return {
    thread_id: 'thread-source',
    generated_at: '2026-10-17T01:00:00Z',
    capabilities: [],
    latest: { point: requests[1], window_share: null, compacted_after: false, turn_active: false },
    peak: requests[1],
    turns: [],
    requests,
    compactions: [],
    largest_changes: [],
    coverage: {
      turns: 1,
      attempts: 1,
      attempts_observed: 1,
      main_requests: 2,
      subagent_requests: 0,
      compactions: 0,
      compactions_unknown_outcome: 0,
      points_omitted: 0,
      unparsed_raw: 0,
    },
    category_keys: [],
    tokens: null,
    events: [],
    event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
    events_omitted: 0,
    event_capabilities: [],
  };
}

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error('Not laid out');
  return found;
}

/** Chat's scroller, the column in it, a paragraph of the reply and its code block. */
async function chat(page: Page, path = '/source') {
  await page.goto(path);
  const region = page.getByRole('region', { name: 'Task progress' });
  const paragraph = region.getByText(LAST_LINE);
  await expect(paragraph).toBeVisible();
  const column = region.locator(':scope > div').first();
  const code = region.locator('pre', { hasText: CODE });
  return { region, column, paragraph, code };
}

/** The width inside the scroller, without its scrollbar: what the column is a share of. */
async function roomIn(region: Locator) {
  return region.evaluate((element) => element.clientWidth);
}

/** A reply stored for a turn of the conversation. */
function message(id: number, jobId: string, turnNo: number, text: string) {
  return {
    id,
    attempt_id: turnNo,
    seq: 1,
    event_type: 'message',
    payload: { text },
    created_at: '2026-10-17T00:00:01Z',
    job_id: jobId,
    turn_no: turnNo,
  };
}

/** A second turn, which brings the turn rail; the long reply moves to it. Returns its page. */
async function secondTurn(request: APIRequestContext) {
  const sent = await request.post('/api/v1/agent/threads/thread-source/messages', {
    data: { prompt: 'Now accept quoted numbers too.' },
    headers: { 'Idempotency-Key': 'second-turn' },
  });
  expect(sent.ok()).toBe(true);
  const events = [
    message(1, 'source', 1, 'I read the writer.'),
    message(2, 'followup-1', 2, REPLY),
  ];
  const config = {
    jobs: { 'followup-1': { state: 'succeeded', conversation_state: 'idle' } },
    threadEvents: { 'followup-1': events },
  };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
  return '/followup-1';
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  const config = { threadEvents: { source: [message(1, 'source', 1, REPLY)] } };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

test.describe('at 1880 px', () => {
  test.use({ viewport: { width: 1880, height: 1140 } });

  test('the column grows to 74rem, centred, and Back to bottom sits on its composer', async ({
    page,
  }) => {
    const { region, column, paragraph, code } = await chat(page);
    const room = await roomIn(region);
    const scroller = await box(region);
    const drawn = await box(column);
    expect(drawn.width).toBe(74 * 16);
    // Centred in the room it has: the same gap on each side.
    const left = drawn.x - scroller.x;
    expect(Math.abs(room - drawn.width - 2 * left)).toBeLessThanOrEqual(1);
    // Code takes the column inside its 1rem padding; prose stops at 54rem.
    const fence = await box(code);
    expect(fence.x).toBeCloseTo(drawn.x + 16, 0);
    expect(fence.width).toBe(72 * 16);
    const text = await box(paragraph);
    expect(text.x).toBeCloseTo(drawn.x + 16, 0);
    expect(text.width).toBe(54 * 16);

    // With one turn there is no rail: Back to bottom sits on the composer's
    // top edge at its right end, as it does on a narrower screen. That edge is
    // the status line's 28px on the box, kept while it has nothing to say.
    await region.evaluate((element) => element.scrollTo({ top: 0 }));
    const back = page.getByRole('button', { name: 'Back to bottom' });
    await expect(back).toBeVisible();
    const button = await box(back);
    const field = page.locator('.ui-composer');
    const composer = await box(field);
    const line = await box(field.locator('xpath=preceding-sibling::*[1]'));
    expect(line.height).toBeCloseTo(28, 0);
    expect(line.y + line.height).toBeCloseTo(composer.y, 0);
    expect(button.x + button.width).toBeCloseTo(composer.x + composer.width, 0);
    expect(button.y + button.height).toBeLessThanOrEqual(line.y);
    expect(line.y - (button.y + button.height)).toBeLessThan(16);
  });

  test('Chat’s code has the same edges as Context’s cards', async ({ page }) => {
    await page.route('**/api/v1/agent/jobs/source/thread/context', (route) =>
      route.fulfill({ json: contextView() }),
    );
    // What the sections below the dashboard read is not what this measures.
    await page.route('**/api/v1/agent/jobs/source/thread/context/**', (route) =>
      route.fulfill({ status: 404, json: { detail: 'Not recorded' } }),
    );
    await page.route('**/api/v1/agent/jobs/source/thread/files**', (route) =>
      route.fulfill({ status: 404, json: { detail: 'Not recorded' } }),
    );
    const { region, code } = await chat(page);
    const fence = await box(code);

    await page
      .getByRole('navigation', { name: 'Run views' })
      .getByRole('button', { name: 'context' })
      .click();
    const tokens = region.getByRole('heading', { name: 'Token stats' });
    await expect(tokens).toBeVisible();
    const cards = await box(region.locator('[data-layout]'));
    expect(cards.width).toBe(72 * 16);
    expect(cards.x).toBeCloseTo(fence.x, 0);
    expect(cards.width).toBe(fence.width);
  });
});

test.describe('at 1880 px with the turn rail', () => {
  test.use({ viewport: { width: 1880, height: 1140 } });

  test('the rail sits beside the column, which keeps 1rem on each side', async ({
    page,
    request,
  }) => {
    const { column, code } = await chat(page, await secondTurn(request));
    const rail = page.getByRole('navigation', { name: 'Runs in this task' });
    await expect(rail).toBeVisible();
    const drawn = await box(column);
    expect(drawn.width).toBe(74 * 16);
    expect((await box(rail)).x).toBeGreaterThan(drawn.x + drawn.width);
    // Code keeps both of Context's edges with the rail showing.
    const fence = await box(code);
    expect(fence.x).toBeCloseTo(drawn.x + 16, 0);
    expect(fence.width).toBe(72 * 16);
  });
});

test.describe('at 1440 px', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test('the column stays 56rem beside the sidebar, and grows when the sidebar closes', async ({
    page,
  }) => {
    const { column, paragraph, code } = await chat(page);
    expect((await box(column)).width).toBe(56 * 16);
    // Prose and code share the column's 54rem of text, as before.
    expect((await box(paragraph)).width).toBe(54 * 16);
    expect((await box(code)).width).toBe(54 * 16);

    // It follows the room Chat has, not the window's width: without the
    // sidebar, Chat has the whole 1440px, enough for 74rem and 8rem each side.
    await page.getByRole('button', { name: 'Collapse task list' }).click();
    await expect.poll(async () => (await box(column)).width).toBe(74 * 16);
    expect((await box(paragraph)).width).toBe(54 * 16);
  });
});

for (const [width, height] of [
  [1046, 685],
  [404, 685],
] as const) {
  test.describe(`at ${width} px`, () => {
    test.use({ viewport: { width, height } });

    test('the column takes all the room Chat has, as before', async ({ page }) => {
      const { region, column, paragraph, code } = await chat(page);
      const room = await roomIn(region);
      expect(room).toBeLessThan(56 * 16);
      expect((await box(column)).width).toBe(room);
      // Prose and code both take the column inside its padding.
      expect((await box(paragraph)).width).toBe(room - 32);
      expect((await box(code)).width).toBe(room - 32);
    });
  });
}

test.describe('at 1046 px with the turn rail', () => {
  test.use({ viewport: { width: 1046, height: 685 } });

  test('the column still leaves the rail 2.5rem on the right', async ({ page, request }) => {
    const { region, column, code } = await chat(page, await secondTurn(request));
    await expect(page.getByRole('navigation', { name: 'Runs in this task' })).toBeVisible();
    const room = await roomIn(region);
    expect((await box(column)).width).toBe(room);
    expect((await box(code)).width).toBe(room - 16 - 40);
  });
});

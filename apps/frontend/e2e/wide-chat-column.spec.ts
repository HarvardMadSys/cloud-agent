import { type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Only a browser lays the page out, so how wide Chat's column is on each
// screen is measured here. On a 1880px screen, beside the sidebar, the column
// stayed 896px (56rem) with about 350px empty on each side, while Context's
// cards were already 1152px wide. The column now grows with the room Chat
// has, up to 74rem, which puts its text on Context's edges. Up to 1440px with
// the sidebar open nothing changes.

const PARAGRAPH = 'The writer quoted every field, which broke the importer.';
// Enough of the reply to scroll, so Back to bottom has somewhere to come back from.
const REPLY = Array.from({ length: 40 }, (_, index) => `Paragraph ${index + 1}: ${PARAGRAPH}`).join(
  '\n\n',
);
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

/** Chat's scroller, the column in it, and the width the column can take. */
async function chat(page: Page) {
  await page.goto('/source');
  const region = page.getByRole('region', { name: 'Task progress' });
  await expect(region.getByText(LAST_LINE)).toBeVisible();
  const column = region.locator(':scope > div').first();
  return { region, column };
}

/** The width inside the scroller, without its scrollbar: what the column is a share of. */
async function roomIn(region: Locator) {
  return region.evaluate((element) => element.clientWidth);
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  const message = {
    id: 1,
    attempt_id: 1,
    seq: 1,
    event_type: 'message',
    payload: { text: REPLY },
    created_at: '2026-10-17T00:00:01Z',
    job_id: 'source',
    turn_no: 1,
  };
  const config = { threadEvents: { source: [message] } };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

test.describe('at 1880 px', () => {
  test.use({ viewport: { width: 1880, height: 1140 } });

  test('the column grows to 74rem, centred, and Back to bottom stays centred on it', async ({
    page,
  }) => {
    const { region, column } = await chat(page);
    const room = await roomIn(region);
    const scroller = await box(region);
    const drawn = await box(column);
    expect(drawn.width).toBe(74 * 16);
    // Centred in the room it has: the same gap on each side.
    const left = drawn.x - scroller.x;
    expect(Math.abs(room - drawn.width - 2 * left)).toBeLessThanOrEqual(1);
    // The text takes the column inside its 1rem padding.
    const text = await box(region.getByText(LAST_LINE));
    expect(text.x).toBeCloseTo(drawn.x + 16, 0);

    // Back to bottom is centred on the column, as it is on a narrower one.
    await region.evaluate((element) => element.scrollTo({ top: 0 }));
    const back = page.getByRole('button', { name: 'Back to bottom' });
    await expect(back).toBeVisible();
    const button = await box(back);
    expect(button.x + button.width / 2).toBeCloseTo(drawn.x + drawn.width / 2, 0);
  });

  test('Chat’s text has the same edges as Context’s cards', async ({ page }) => {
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
    const { region } = await chat(page);
    const text = await box(region.getByText(LAST_LINE));

    await page
      .getByRole('navigation', { name: 'Run views' })
      .getByRole('button', { name: 'context' })
      .click();
    const tokens = region.getByRole('heading', { name: 'Token stats' });
    await expect(tokens).toBeVisible();
    const cards = await box(region.locator('[data-layout]'));
    expect(cards.width).toBe(72 * 16);
    expect(cards.x).toBeCloseTo(text.x, 0);
  });
});

test.describe('at 1440 px', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test('the column stays 56rem beside the sidebar, and grows when the sidebar closes', async ({
    page,
  }) => {
    const { region, column } = await chat(page);
    expect((await box(column)).width).toBe(56 * 16);

    // It follows the room Chat has, not the window's width: 8rem each side, up to 74rem.
    await page.getByRole('button', { name: 'Collapse task list' }).click();
    await expect
      .poll(async () => {
        const room = await roomIn(region);
        return (await box(column)).width - Math.min(74 * 16, room - 16 * 16);
      })
      .toBe(0);
    expect((await box(column)).width).toBeGreaterThan(60 * 16);
  });
});

for (const [width, height] of [
  [1046, 685],
  [404, 685],
] as const) {
  test.describe(`at ${width} px`, () => {
    test.use({ viewport: { width, height } });

    test('the column takes all the room Chat has, as before', async ({ page }) => {
      const { region, column } = await chat(page);
      const room = await roomIn(region);
      expect(room).toBeLessThan(56 * 16);
      expect((await box(column)).width).toBe(room);
    });
  });
}

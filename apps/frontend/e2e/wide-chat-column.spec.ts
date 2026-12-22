import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Only a browser lays the page out, so how wide Chat's column is on each
// screen is measured here. The column is 48rem at every width of Chat that
// has room for it, centred, and takes all of Chat where Chat is narrower. It
// once grew to 74rem on a wide screen, which gave code Context's edges and
// left the prompt, the prose and the composer on three different ones. Prose,
// code and tables now fill the same 46rem inside the column's padding. The
// turn rail sits beside the column once Chat is 64rem wide (the column and
// 8rem on each side); below that the column leaves it 2.5rem on the right.

const COLUMN = 48 * 16;
/** The room inside the column's 1rem padding, which is also the prose measure. */
const TEXT = 46 * 16;
/** The width of Chat from which the rail sits beside the column. */
const RAIL_BESIDE_FROM = 64 * 16;

const PARAGRAPH = 'The writer quoted every field, which broke the importer.';
const CODE = "export const measure = '46rem';";
const CELL = 'Quoted fields';
// A fence and a table, then enough prose to scroll, so Back to bottom has
// somewhere to come back from.
const REPLY = [
  `\`\`\`ts\n${CODE}\n\`\`\``,
  `| Case | Result |\n| --- | --- |\n| ${CELL} | Rejected |`,
  ...Array.from({ length: 40 }, (_, index) => `Paragraph ${index + 1}: ${PARAGRAPH}`),
].join('\n\n');
const LAST_LINE = `Paragraph 40: ${PARAGRAPH}`;

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error('Not laid out');
  return found;
}

/** Chat's scroller, the column in it, and the reply's last paragraph, code block and table. */
async function chat(page: Page, path = '/source') {
  await page.goto(path);
  const region = page.getByRole('region', { name: 'Task progress' });
  const paragraph = region.getByText(LAST_LINE);
  await expect(paragraph).toBeVisible();
  const column = region.locator(':scope > div').first();
  const code = region.locator('pre', { hasText: CODE });
  // The block that scrolls a table wider than the column, which is what has the column's edges.
  const table = region.locator('table', { hasText: CELL }).locator('..');
  return { region, column, paragraph, code, table };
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

/** Prose, code and the table's block start and end on the same edges, `width` apart. */
async function expectSharedEdges(
  { column, paragraph, code, table }: Awaited<ReturnType<typeof chat>>,
  width: number,
) {
  const left = (await box(column)).x + 16;
  for (const block of [paragraph, code, table]) {
    const drawn = await box(block);
    expect(drawn.x).toBeCloseTo(left, 0);
    expect(drawn.width).toBe(width);
  }
}

test.describe('at 1880 px', () => {
  test.use({ viewport: { width: 1880, height: 1140 } });

  test('the column is 48rem, centred, and Back to bottom sits on its composer', async ({
    page,
  }) => {
    const parts = await chat(page);
    const { region, column } = parts;
    const room = await roomIn(region);
    const scroller = await box(region);
    const drawn = await box(column);
    // It does not grow with the room: over 50rem of Chat is left beside it.
    expect(room).toBeGreaterThan(COLUMN + 50 * 16);
    expect(drawn.width).toBe(COLUMN);
    // Centred in the room it has: the same gap on each side.
    const left = drawn.x - scroller.x;
    expect(Math.abs(room - drawn.width - 2 * left)).toBeLessThanOrEqual(1);
    await expectSharedEdges(parts, TEXT);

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
    // The composer has the column's text edges, so the button ends on them too.
    expect(composer.x).toBeCloseTo(drawn.x + 16, 0);
    expect(composer.width).toBe(TEXT);
    expect(button.x + button.width).toBeCloseTo(composer.x + composer.width, 0);
    expect(button.y + button.height).toBeLessThanOrEqual(line.y);
    expect(line.y - (button.y + button.height)).toBeLessThan(16);
  });

  test('prose, code and tables end on the same right edge', async ({ page }) => {
    const parts = await chat(page);
    const edges = await Promise.all(
      [parts.paragraph, parts.code, parts.table].map(async (block) => {
        const drawn = await box(block);
        return drawn.x + drawn.width;
      }),
    );
    const column = await box(parts.column);
    for (const edge of edges) expect(edge).toBeCloseTo(column.x + column.width - 16, 0);
    // The prompt above the reply ends there as well.
    const prompt = await box(parts.region.getByText('Source conversation').first());
    expect(prompt.x + prompt.width).toBeLessThanOrEqual(edges[0] + 0.5);
  });
});

test.describe('at 1880 px with the turn rail', () => {
  test.use({ viewport: { width: 1880, height: 1140 } });

  test('the rail sits beside the column, which keeps 1rem on each side', async ({
    page,
    request,
  }) => {
    const parts = await chat(page, await secondTurn(request));
    const rail = page.getByRole('navigation', { name: 'Runs in this task' });
    await expect(rail).toBeVisible();
    const drawn = await box(parts.column);
    expect(drawn.width).toBe(COLUMN);
    expect((await box(rail)).x).toBeGreaterThan(drawn.x + drawn.width);
    // The reply keeps both of its edges with the rail showing.
    await expectSharedEdges(parts, TEXT);
  });
});

test.describe('at 1440 px', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test('the column is 48rem beside the sidebar, and stays 48rem when the sidebar closes', async ({
    page,
  }) => {
    const parts = await chat(page);
    const { region, column } = parts;
    expect((await box(column)).width).toBe(COLUMN);
    await expectSharedEdges(parts, TEXT);

    // Without the sidebar Chat has the whole 1440px. The column once grew
    // into it; it now keeps its width and stays centred.
    const before = await roomIn(region);
    await page.getByRole('button', { name: 'Collapse task list' }).click();
    await expect.poll(() => roomIn(region)).toBeGreaterThan(before + 100);
    // Once the sidebar has finished closing, the gap is the same on each side.
    const offCentre = async () => {
      const left = (await box(column)).x - (await box(region)).x;
      return Math.abs((await roomIn(region)) - COLUMN - 2 * left);
    };
    await expect.poll(offCentre).toBeLessThanOrEqual(1);
    expect((await box(column)).width).toBe(COLUMN);
    await expectSharedEdges(parts, TEXT);
  });

  test('the rail sits beside the column from 64rem of Chat, and in its padding below that', async ({
    page,
    request,
  }) => {
    const parts = await chat(page, await secondTurn(request));
    const { region, column, code } = parts;
    const rail = page.getByRole('navigation', { name: 'Runs in this task' });
    await expect(rail).toBeVisible();
    // Chat is narrower than the window by what the sidebar and the scrollbar take.
    const beside = 1440 - (await roomIn(region));

    // Exactly 64rem of Chat: the column has 8rem free on each side, where the rail is.
    await page.setViewportSize({ width: RAIL_BESIDE_FROM + beside, height: 900 });
    await expect.poll(() => roomIn(region)).toBe(RAIL_BESIDE_FROM);
    await expect(rail).toBeVisible();
    let drawn = await box(column);
    expect(drawn.width).toBe(COLUMN);
    expect((await box(rail)).x).toBeGreaterThan(drawn.x + drawn.width);
    await expectSharedEdges(parts, TEXT);

    // One pixel less: the column is still 48rem, and gives the rail 2.5rem of it.
    await page.setViewportSize({ width: RAIL_BESIDE_FROM + beside - 1, height: 900 });
    await expect.poll(() => roomIn(region)).toBe(RAIL_BESIDE_FROM - 1);
    await expect.poll(async () => (await box(code)).width).toBe(COLUMN - 16 - 40);
    await expect(rail).toBeVisible();
    drawn = await box(column);
    expect(drawn.width).toBe(COLUMN);
    await expectSharedEdges(parts, COLUMN - 16 - 40);
  });
});

for (const [width, height] of [
  [1046, 685],
  [404, 685],
] as const) {
  test.describe(`at ${width} px`, () => {
    test.use({ viewport: { width, height } });

    test('the column takes all the room Chat has, as before', async ({ page }) => {
      const parts = await chat(page);
      const room = await roomIn(parts.region);
      expect(room).toBeLessThan(COLUMN);
      expect((await box(parts.column)).width).toBe(room);
      // Prose, code and the table all take the column inside its padding.
      await expectSharedEdges(parts, room - 32);
    });
  });
}

test.describe('at 1046 px with the turn rail', () => {
  test.use({ viewport: { width: 1046, height: 685 } });

  test('the column still leaves the rail 2.5rem on the right', async ({ page, request }) => {
    const parts = await chat(page, await secondTurn(request));
    const rail = page.getByRole('navigation', { name: 'Runs in this task' });
    await expect(rail).toBeVisible();
    const room = await roomIn(parts.region);
    expect(room).toBeLessThan(COLUMN);
    expect((await box(parts.column)).width).toBe(room);
    await expectSharedEdges(parts, room - 16 - 40);
    // The rail is in the padding the column left it. Its box is 2rem wide and
    // 0.75rem from Chat's edge, so it starts 0.25rem inside the reply's edge;
    // its marks are drawn further right.
    const fence = await box(parts.code);
    const marks = await box(rail);
    expect(marks.x).toBeGreaterThanOrEqual(fence.x + fence.width - 4);
    expect(marks.x + marks.width).toBeGreaterThan(fence.x + fence.width);
  });
});

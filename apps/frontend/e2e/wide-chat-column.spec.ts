import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { box, configure, messageBox, noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// The column is 48rem at every width of Chat that has room for it, centred, and takes all of Chat
// where it is narrower. The turn rail sits beside it once Chat is 64rem wide; below that the column
// leaves it 2.5rem.

const COLUMN = 48 * 16;
const TEXT = 46 * 16;
const RAIL_BESIDE_FROM = 64 * 16;

const PARAGRAPH = 'The writer quoted every field, which broke the importer.';
const CODE = "export const measure = '46rem';";
const CELL = 'Quoted fields';
const REPLY = [
  `\`\`\`ts\n${CODE}\n\`\`\``,
  `| Case | Result |\n| --- | --- |\n| ${CELL} | Rejected |`,
  ...Array.from({ length: 40 }, (_, index) => `Paragraph ${index + 1}: ${PARAGRAPH}`),
].join('\n\n');
const LAST_LINE = `Paragraph 40: ${PARAGRAPH}`;

async function chat(page: Page, path = '/source') {
  await page.goto(path);
  const region = page.getByRole('region', { name: 'Task progress' });
  const paragraph = region.getByText(LAST_LINE);
  await expect(paragraph).toBeVisible();
  const column = region.locator(':scope > div').first();
  const code = region.locator('pre', { hasText: CODE });
  // The block that scrolls a table wider than the column has the column's edges.
  const table = region.locator('table', { hasText: CELL }).locator('..');
  return { region, column, paragraph, code, table };
}

/** Without its scrollbar: what the column is a share of. */
async function roomIn(region: Locator) {
  return region.evaluate((element) => element.clientWidth);
}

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
  await configure(request, config);
  return '/followup-1';
}

test.beforeEach(async ({ request }) => {
  const config = { threadEvents: { source: [message(1, 'source', 1, REPLY)] } };
  await configure(request, config);
});
test.afterEach(noUnknownCalls);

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

  test('the column is 48rem, centred, and Back to bottom sits in its margin', async ({ page }) => {
    const parts = await chat(page);
    const { region, column } = parts;
    const room = await roomIn(region);
    const scroller = await box(region);
    const drawn = await box(column);
    expect(room).toBeGreaterThan(COLUMN + 50 * 16);
    expect(drawn.width).toBe(COLUMN);
    const left = drawn.x - scroller.x;
    expect(Math.abs(room - drawn.width - 2 * left)).toBeLessThanOrEqual(1);
    await expectSharedEdges(parts, TEXT);

    // With one turn there is no rail, and Back to bottom has the place it has under one: at Chat's
    // right edge, 16px above the composer, whose top edge is 8px above the status line.
    await region.evaluate((element) => element.scrollTo({ top: 0 }));
    const back = page.getByRole('button', { name: 'Back to bottom' });
    await expect(back).toBeVisible();
    await settled(back.locator('..'));
    const button = await box(back);
    const field = messageBox(page);
    const composer = await box(field);
    const line = await box(field.locator('xpath=preceding-sibling::*[1]'));
    expect(line.height).toBeCloseTo(28, 0);
    expect(line.y + line.height).toBeCloseTo(composer.y, 0);
    expect(composer.x).toBeCloseTo(drawn.x + 16, 0);
    expect(composer.width).toBe(TEXT);
    expect(button.x).toBeGreaterThan(drawn.x + drawn.width);
    expect(scroller.x + room - (button.x + button.width)).toBeCloseTo(4, 0);
    expect(line.y - 8 - (button.y + button.height)).toBeCloseTo(16, 0);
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

    const before = await roomIn(region);
    await page.getByRole('button', { name: 'Collapse task list' }).click();
    await expect.poll(() => roomIn(region)).toBeGreaterThan(before + 100);
    const offCentre = async () => {
      const left = (await box(column)).x - (await box(region)).x;
      return Math.abs((await roomIn(region)) - COLUMN - 2 * left);
    };
    // The column can look centred while it and its blocks still slide there.
    await settled(page.locator('body'));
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
    const beside = 1440 - (await roomIn(region));

    await page.setViewportSize({ width: RAIL_BESIDE_FROM + beside, height: 900 });
    await expect.poll(() => roomIn(region)).toBe(RAIL_BESIDE_FROM);
    await expect(rail).toBeVisible();
    let drawn = await box(column);
    expect(drawn.width).toBe(COLUMN);
    expect((await box(rail)).x).toBeGreaterThan(drawn.x + drawn.width);
    await expectSharedEdges(parts, TEXT);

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
      if (width > 640) return expectSharedEdges(parts, room - 32);
      // On a phone code and tables reach both edges of the screen (`phone-reading.spec.ts`).
      expect(await box(parts.paragraph)).toMatchObject({ x: 16, width: room - 32 });
      for (const block of [parts.code, parts.table])
        expect(await box(block)).toMatchObject({ x: 0, width: room });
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
    const fence = await box(parts.code);
    const marks = await box(rail);
    expect(marks.x).toBeGreaterThanOrEqual(fence.x + fence.width - 4);
    expect(marks.x + marks.width).toBeGreaterThan(fence.x + fence.width);
  });
});

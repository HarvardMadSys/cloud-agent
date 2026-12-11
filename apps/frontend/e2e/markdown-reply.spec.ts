import { type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Only a browser applies the stylesheet, so how an agent's reply draws its
// Markdown is measured here. The CSS reset draws an element no class styles as
// body text: `####` read as one more paragraph, `#` and `##` shared a size, a
// heading sat on the table under it, and inline code in a table was 10px.

// One block a line, apart from the table, whose rows are one block.
const REPLY = [
  '# Level 1',
  'The body of the reply.',
  '## Level 2',
  '### Level 3',
  '#### Level 4',
  ['| File | Lines |', '|:--|--:|', '| `src/export/csv.test.ts` | 120 |'].join('\n'),
  '##### Level 5',
  '###### Level 6',
].join('\n\n');

type Drawn = { size: number; weight: number; top: number; bottom: number };

async function drawn(element: Locator): Promise<Drawn> {
  return element.evaluate((node) => {
    const style = getComputedStyle(node);
    const box = node.getBoundingClientRect();
    return {
      size: parseFloat(style.fontSize),
      weight: Number(style.fontWeight),
      top: box.top,
      bottom: box.bottom,
    };
  });
}

async function openReply(page: Page): Promise<Locator> {
  await page.goto('/source');
  const reply = page.getByText('The body of the reply.').locator('..');
  await expect(reply.getByRole('heading', { name: 'Level 6' })).toBeVisible();
  return reply;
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

test.use({ viewport: { width: 1280, height: 900 } });

test('each heading level is drawn above the body, and smaller than the one before', async ({
  page,
}) => {
  const reply = await openReply(page);
  const body = await drawn(reply.getByText('The body of the reply.'));
  const headings: Drawn[] = [];
  for (const level of [1, 2, 3, 4, 5, 6]) {
    headings.push(await drawn(reply.getByRole('heading', { name: `Level ${level}` })));
  }
  for (const heading of headings) expect(heading.weight).toBeGreaterThan(body.weight);
  // `#` to `###` are larger than the body, and each smaller than the one before.
  const [one, two, three, four, five, six] = headings;
  expect(one.size).toBeGreaterThan(two.size);
  expect(two.size).toBeGreaterThan(three.size);
  expect(three.size).toBeGreaterThan(body.size);
  // `####` is the body's size, set apart by its weight; the two deepest are smaller.
  expect(four.size).toBe(body.size);
  expect(five.size).toBeLessThan(four.size);
  expect(six.size).toBe(five.size);
});

test('a heading keeps more room above than below, and a table its own size', async ({ page }) => {
  const reply = await openReply(page);
  const body = await drawn(reply.getByText('The body of the reply.'));
  const one = await drawn(reply.getByRole('heading', { name: 'Level 1' }));
  const two = await drawn(reply.getByRole('heading', { name: 'Level 2' }));
  const four = await drawn(reply.getByRole('heading', { name: 'Level 4' }));
  const table = reply.getByRole('table');
  // A heading is closer to the text it heads than to the text before it.
  expect(body.top - one.bottom).toBeLessThan(two.top - body.bottom);
  // The table no longer touches the heading above it.
  expect((await drawn(table)).top - four.bottom).toBeGreaterThan(0);

  // Its text is a size under the body's, and the code in it still readable.
  const cell = await drawn(table.getByRole('cell', { name: '120' }));
  expect(cell.size).toBe(13);
  expect((await drawn(table.locator('code'))).size).toBeGreaterThanOrEqual(11);
  // The delimiter row's `--:` right-aligns its column.
  for (const lines of [
    table.getByRole('columnheader', { name: 'Lines' }),
    table.getByRole('cell', { name: '120' }),
  ]) {
    expect(await lines.evaluate((node) => getComputedStyle(node).textAlign)).toBe('right');
  }
  // As wide as its columns, not the whole reply.
  const width = await table.evaluate((node) => node.getBoundingClientRect().width);
  const replyWidth = await reply.evaluate((node) => node.getBoundingClientRect().width);
  expect(width).toBeLessThan(replyWidth / 2);
});

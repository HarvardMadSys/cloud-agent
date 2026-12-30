import { type Locator, type Page } from '@playwright/test';
import { configure, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { attempt, text } from './turns';

// One block a line, apart from the table.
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
  await configure(request, { attempts: [attempt([text(REPLY)])] });
});
test.afterEach(noUnknownCalls);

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
  const [one, two, three, four, five, six] = headings;
  expect(one.size).toBeGreaterThan(two.size);
  expect(two.size).toBeGreaterThan(three.size);
  expect(three.size).toBeGreaterThan(body.size);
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
  expect(body.top - one.bottom).toBeLessThan(two.top - body.bottom);
  expect((await drawn(table)).top - four.bottom).toBeGreaterThan(0);

  const cell = await drawn(table.getByRole('cell', { name: '120' }));
  expect(cell.size).toBe(13);
  expect((await drawn(table.locator('code'))).size).toBeGreaterThanOrEqual(11);
  for (const lines of [
    table.getByRole('columnheader', { name: 'Lines' }),
    table.getByRole('cell', { name: '120' }),
  ]) {
    expect(await lines.evaluate((node) => getComputedStyle(node).textAlign)).toBe('right');
  }
  const width = await table.evaluate((node) => node.getBoundingClientRect().width);
  const replyWidth = await reply.evaluate((node) => node.getBoundingClientRect().width);
  expect(width).toBeLessThan(replyWidth / 2);
});

test('right-to-left text starts at the right, and code in it still reads left to right', async ({
  page,
  request,
}) => {
  const blocks = ['# عنوان', '`npm test` فقرة (123).', '- بند', '```\ncode\n```', 'English.'];
  await configure(request, { attempts: [attempt([text(blocks.join('\n\n'))])] });
  await page.goto('/source');
  const reply = page.getByText('English.').locator('..');
  const direction = (element: Locator) =>
    element.evaluate((node) => getComputedStyle(node).direction);
  const heading = reply.getByRole('heading', { name: 'عنوان' });
  const list = reply.getByRole('list');
  for (const block of [heading, reply.getByText('فقرة'), list]) {
    expect(await direction(block)).toBe('rtl');
  }
  for (const block of [
    reply.locator('pre'),
    reply.getByText('npm test'),
    reply.getByText('English.'),
  ]) {
    expect(await direction(block)).toBe('ltr');
  }
  // The bullet has its room at the right.
  const room = await list.evaluate((node) => {
    const item = node.firstElementChild!.getBoundingClientRect();
    const box = node.getBoundingClientRect();
    return { left: item.left - box.left, right: box.right - item.right };
  });
  expect(room.left).toBe(0);
  expect(room.right).toBeGreaterThan(10);
});

test('each item, paragraph and cell reads in its own direction, on the side of its block', async ({
  page,
  request,
}) => {
  const blocks = [
    '- GitHub: مستودع.\n- هذا بند عربي.\n- Plain.',
    'First.',
    '- هذا بند.\n- Run the tests (again).\n  - Nested (inner).\n\n  ```\n  npm test\n  ```',
    '> اقتباس.\n>\n> Quoted (words).',
    '| ملف | Note |\n|---|---|\n| القارئ | Reads (all). |',
  ];
  await configure(request, { attempts: [attempt([text(blocks.join('\n\n'))])] });
  await page.goto('/source');
  const reply = page.getByText('First.', { exact: true }).locator('..');
  /** Which way `words` run to the full stop that ends them, and their side of what holds them. */
  const drawn = (words: string) =>
    reply.getByText(words).evaluate((node, words) => {
      const written = [...node.childNodes].find((part) => part.textContent!.includes(words))!;
      const at = (index: number) => {
        const range = document.createRange();
        range.setStart(written, index);
        range.setEnd(written, index + 1);
        return range.getBoundingClientRect();
      };
      const from = written.textContent!.indexOf(words);
      const [first, last] = [at(from), at(from + words.length - 1)];
      const box = node.getBoundingClientRect();
      const left = Math.min(first.left, last.left) - box.left;
      const right = box.right - Math.max(first.right, last.right);
      return `${first.left < last.left ? 'ltr' : 'rtl'} at the ${left < right ? 'left' : 'right'}`;
    }, words);
  expect(await drawn('GitHub: مستودع.')).toBe('ltr at the left');
  expect(await drawn('هذا بند عربي.')).toBe('rtl at the left');
  expect(await drawn('Plain.')).toBe('ltr at the left');
  expect(await drawn('هذا بند.')).toBe('rtl at the right');
  expect(await drawn('Run the tests (again).')).toBe('ltr at the right');
  expect(await drawn('Nested (inner).')).toBe('ltr at the right');
  await expect(reply.locator('pre')).toHaveCSS('text-align', 'left');
  expect(await drawn('Quoted (words).')).toBe('ltr at the right');
  // The columns go from right to left.
  const [file, note] = await reply.getByRole('columnheader').all();
  expect((await file.boundingBox())!.x).toBeGreaterThan((await note.boundingBox())!.x);
  expect(await drawn('Reads (all).')).toMatch(/^ltr/);
});

test('a task shows its checkbox and no bullet', async ({ page, request }) => {
  await configure(request, {
    attempts: [attempt([text('- [ ] Write it\n- [x] Test it\n- Plain\n\n1. [x] Numbered')])],
  });
  await page.goto('/source');
  await expect(page.getByRole('checkbox', { name: 'Done' })).toHaveCount(3);
  const mark = (words: string) =>
    page
      .getByRole('listitem')
      .filter({ hasText: words })
      .evaluate((node) => getComputedStyle(node).listStyleType);
  expect(await mark('Write it')).toBe('none');
  expect(await mark('Test it')).toBe('none');
  expect(await mark('Plain')).toBe('disc');
  expect(await mark('Numbered')).toBe('decimal');
});

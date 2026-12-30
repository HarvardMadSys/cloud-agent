import type { APIRequestContext, Page } from '@playwright/test';
import { configure, event, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// An answer on a phone: its sizes, what reaches the edges of the screen, and where it opens.

const PARAGRAPH =
  'The total was wrong because the discount was applied twice, once per line and once more for the whole cart. ';
const LONG = `First line of the answer.

${PARAGRAPH.repeat(3)}

- \`total.ts\` takes the price as it is
- a list with code of its own:

  \`\`\`ts
  const inside = 'the list';
  \`\`\`

\`\`\`ts
export function checkout(cart: Cart, discounts: Discount[]): Money { return cart.lines.reduce(add, ZERO).round(); }
\`\`\`

| Case | Before | After |
|---|---|---|
| Two discounts | 65.61 | 81.00 |

${PARAGRAPH.repeat(6)}

Last line of the answer.`;

async function answered(request: APIRequestContext, text = LONG, files = 2) {
  const changes = [
    { code: 'M', path: 'src/total.ts' },
    { code: 'A', path: 'src/total.test.ts' },
  ].slice(0, files);
  await configure(request, {
    jobs: { source: { current_attempt_id: 1, result: text } },
    changes: { source: changes },
    threadEvents: {
      source: [
        event(1, 'lifecycle', { phase: 'started' }, 60),
        event(2, 'tool_use', { id: 'c1', name: 'commandExecution', input: 'npm test' }, 50),
        event(3, 'tool_result', { tool_use_id: 'c1', content: '142 passed' }, 40),
        event(4, 'message', { text }, 10),
      ],
    },
  });
}

const edges = (page: Page, selector: string) =>
  page.locator(selector).evaluate((element) => {
    const { left, right } = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    return { left, right, inset: parseFloat(style.paddingLeft), radius: style.borderRadius };
  });

test.use({ viewport: { width: 390, height: 664 }, isMobile: true, hasTouch: true });
test.afterEach(noUnknownCalls);

test('an answer is set to be read at arm’s length', async ({ page, request }) => {
  await answered(request);
  await page.goto('/source');
  const text = page.getByText('First line of the answer.');
  await expect(text).toBeVisible();
  const size = await text.evaluate((element) => {
    const { fontSize, lineHeight } = getComputedStyle(element);
    return { fontSize, lineHeight };
  });
  expect(size).toEqual({ fontSize: '16px', lineHeight: '26px' });

  // Code and steps go from edge to edge, with their words in line with the text.
  const code = await edges(page, '[data-answer] > [data-markdown] > pre');
  expect(code).toEqual({ left: 0, right: 390, inset: 16, radius: '0px' });
  const steps = await edges(page, '[data-step-group]');
  expect(steps).toEqual({ left: 0, right: 390, inset: 16, radius: '0px' });
  // Code in a list keeps to the list.
  const inside = await edges(page, '[data-answer] li pre');
  expect(inside.left).toBeGreaterThan(16);
  expect(inside.right).toBeLessThanOrEqual(374);

  // A table has lines between its rows and none beside its cells.
  const cell = await page.getByRole('cell', { name: 'Two discounts' }).evaluate((element) => {
    const style = getComputedStyle(element);
    const { left } = element.getBoundingClientRect();
    return { left, sides: style.borderLeftWidth + style.borderRightWidth, font: style.fontSize };
  });
  expect(cell).toEqual({ left: 16, sides: '0px0px', font: '15px' });
  // Only code and tables scroll sideways.
  const wide = await page.evaluate(() => document.scrollingElement!.scrollWidth);
  expect(wide).toBe(390);
});

test('a result opens at its first line once, and at its end after that', async ({
  page,
  request,
}) => {
  await answered(request);
  await page.goto('/source');
  const first = page.getByText('First line of the answer.');
  const last = page.getByText('Last line of the answer.');
  await expect(first).toBeInViewport();
  await expect(last).not.toBeInViewport();
  // It stays there as the page settles, with the way to the end in reach.
  const top = (await first.boundingBox())!.y;
  expect(top).toBeGreaterThan(52);
  expect(top).toBeLessThan(140);
  await page.getByRole('button', { name: 'Back to bottom' }).tap();
  await expect(last).toBeInViewport();

  await page.reload();
  await expect(last).toBeInViewport();
  await expect(first).not.toBeInViewport();
});

test('a result opened from the list is at its first line too', async ({ page, request }) => {
  await answered(request);
  await page.goto('/');
  await page.locator('#agents-sidebar-toggle').tap();
  await page
    .locator('#agents-sidebar')
    .getByRole('link', { name: /Source conversation/ })
    .tap();
  await expect(page.getByText('First line of the answer.')).toBeInViewport();
  await expect(page.getByText('Last line of the answer.')).not.toBeInViewport();
});

test('a run that failed opens at why, and not at an earlier answer', async ({ page, request }) => {
  await answered(request);
  await configure(request, {
    jobs: { source: { state: 'failed', result: null, error: 'The run was stopped by a fault.' } },
  });
  await page.goto('/source');
  await expect(page.getByText('Last line of the answer.')).toBeInViewport();
  await expect(page.getByText('First line of the answer.')).not.toBeInViewport();
});

test('a window that becomes a phone’s later stays where it is', async ({ page, request }) => {
  await page.setViewportSize({ width: 1100, height: 664 });
  await answered(request);
  await page.goto('/source');
  const last = page.getByText('Last line of the answer.');
  await expect(last).toBeInViewport();
  await page.setViewportSize({ width: 390, height: 664 });
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  await expect(last).toBeInViewport();
  await expect(page.getByText('First line of the answer.')).not.toBeInViewport();
});

test('on its side, code keeps to the column where that is narrower', async ({ page, request }) => {
  await page.setViewportSize({ width: 844, height: 390 });
  await answered(request);
  await page.goto('/source');
  await expect(page.getByText('First line of the answer.')).toBeVisible();
  const code = await edges(page, '[data-answer] > [data-markdown] > pre');
  expect(code.left).toBeGreaterThan(38);
  expect(code.radius).not.toBe('0px');
});

test('a short result opens as before, with the question over it', async ({ page, request }) => {
  await answered(request, 'The checkout tests pass.');
  await page.goto('/source');
  await expect(page.getByText('The checkout tests pass.')).toBeInViewport();
  await expect(page.locator('[data-step-group]')).toBeInViewport();
  await expect(page.getByRole('button', { name: 'Back to bottom' })).toBeHidden();
});

test('the button under a result says how many files changed', async ({ page, request }) => {
  await answered(request, 'The checkout tests pass.');
  await page.goto('/source');
  const changed = page.getByRole('button', { name: '2 changed files' });
  await expect(changed).toBeVisible();
  const box = (await changed.boundingBox())!;
  expect(Math.round(box.x)).toBe(16);
  expect(box.height).toBeGreaterThanOrEqual(44);
  await changed.tap();
  await expect(page.getByRole('heading', { name: 'Changes' })).toBeVisible();
});

test('one changed file is not called files', async ({ page, request }) => {
  await answered(request, 'The checkout tests pass.', 1);
  await page.goto('/source');
  await expect(page.getByRole('button', { name: '1 changed file', exact: true })).toBeVisible();
});

import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { emitEvents as emit, fromEnd, newSteps, noUnknownCalls, view } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

const TODOS = ['Generate logs', 'Write analyze.py', 'Write the tests', 'Run the checks'];
const CALLS = 12;

let nextId = 0;
function stored(event_type: string, payload: object, secondsAgo = 0) {
  nextId += 1;
  return {
    id: nextId,
    seq: nextId,
    attempt_id: 1,
    job_id: 'source',
    turn_no: 1,
    event_type,
    payload,
    created_at: new Date(Date.now() - secondsAgo * 1000).toISOString(),
  };
}

function call(id: string, name: string, input: object, content = 'ok', failed = false) {
  const ago = Math.max(0, 600 - nextId);
  return [
    stored('tool_use', { id, name, input }, ago),
    stored('tool_result', { tool_use_id: id, content, is_error: failed }, ago - 1),
  ];
}
const move = (todo: number, status: string) =>
  call(`move-${todo}-${status}`, 'TaskUpdate', { taskId: String(todo), status });
const command = (todo: number, index: number) =>
  call(`c${todo}-${index}`, 'Bash', { command: `part ${todo}.${index}` }, 'ok', index === 5);

function history(through: number, open: boolean) {
  nextId = 0;
  return [
    stored('lifecycle', { phase: 'turn_started' }, 600),
    ...TODOS.flatMap((subject, at) =>
      call(
        `new-${at + 1}`,
        'TaskCreate',
        { subject },
        `Task #${at + 1} created successfully: ${subject}`,
      ),
    ),
    ...Array.from({ length: through }, (_, at) => [
      ...move(at + 1, 'in_progress'),
      ...Array.from({ length: CALLS }, (_, index) => command(at + 1, index)).flat(),
      ...(open && at + 1 === through ? [] : move(at + 1, 'completed')),
    ]).flat(),
  ];
}

const finished = {
  state: 'succeeded',
  current_attempt_id: 1,
  task_prompt: 'Build a log analyzer with tests, then run every check.',
};
const running = {
  ...finished,
  state: 'running',
  conversation_state: 'running',
  started_at: new Date(Date.now() - 600_000).toISOString(),
};

async function configure(request: APIRequestContext, job: object, events: object[]) {
  const data = { jobs: { source: job }, threadEvents: { source: events } };
  expect((await request.post('/__fixture/config', { data })).ok()).toBe(true);
}

const header = (page: Page, todo: number) =>
  page.locator('[data-section-key]').filter({ hasText: `#${todo} ${TODOS[todo - 1]}` });
const row = (page: Page, todo: number, index: number) =>
  page.locator(`[data-step-key="tool:source:1:c${todo}-${index}"]`);
async function top(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error(`Not laid out: ${locator}`);
  return found.y;
}
async function wheel(page: Page, by: number) {
  const box = await view(page).boundingBox();
  if (!box) throw new Error('Not laid out: the list');
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.wheel(0, by);
}

async function scrollToTop(page: Page, target: Locator) {
  await target.evaluate((node) => node.scrollIntoView({ block: 'start' }));
  const edge = await page
    .locator('[data-trajectory-header]')
    .evaluate((node) => node.getBoundingClientRect().bottom);
  await wheel(page, Math.round((await top(target)) - edge));
  await expect.poll(async () => Math.abs((await top(target)) - edge)).toBeLessThanOrEqual(2);
}

async function openTrajectory(page: Page) {
  await page.goto('/source');
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
  await expect(header(page, 1)).toBeAttached();
}

test.use({ viewport: { width: 1084, height: 685 } });

test.afterEach(noUnknownCalls);

test.describe('a finished run', () => {
  test.beforeEach(async ({ request }) => {
    await configure(request, finished, [
      ...history(4, false),
      stored('message', { text: 'The analyzer and its tests are in place.', usage_id: 'end' }),
    ]);
  });

  test('reads as its plan, and a header stays under the pointer as it opens and folds', async ({
    page,
  }) => {
    await openTrajectory(page);
    for (const todo of [1, 2, 3, 4])
      await expect(header(page, todo)).toHaveAttribute('aria-expanded', 'false');
    await expect(header(page, 2)).toContainText('1 failed');
    await expect(page.getByRole('region', { name: 'Run outcome' })).toContainText('Completed');

    await wheel(page, 5000);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    const before = await top(header(page, 3));
    await header(page, 3).click();
    await expect(row(page, 3, 0)).toBeVisible();
    expect(await top(header(page, 3))).toBeCloseTo(before, 0);
    await expect(newSteps(page)).toHaveCount(0);

    await header(page, 3).click();
    await expect(row(page, 3, 0)).toHaveCount(0);
    await expect(header(page, 3)).toBeInViewport();
    await expect(newSteps(page)).toHaveCount(0);
  });

  test('folding the section being read leaves its header at the top', async ({ page }) => {
    await openTrajectory(page);
    await page.keyboard.press('Shift+O');
    await expect(row(page, 4, 11)).toBeAttached();
    // The browser scrolls to where a row is drawn, not to where it is sliding.
    await settled(view(page));
    await row(page, 3, 6).evaluate((node) => node.scrollIntoView({ block: 'start' }));
    await expect(header(page, 3)).not.toBeInViewport();
    await page.keyboard.press('o');
    await expect(row(page, 3, 6)).toHaveCount(0);
    await expect(header(page, 3)).toBeInViewport();
  });

  test('a link and the search reach steps in folded sections', async ({ page }) => {
    await page.goto('/source#run-1/step-tool:1:c3-7');
    await expect(row(page, 3, 7)).toHaveAttribute('aria-current', 'true');
    await expect(row(page, 3, 7)).toBeInViewport();
    await expect(header(page, 2)).toHaveAttribute('aria-expanded', 'false');

    await expect(page.getByRole('button', { name: 'Close details' })).toBeFocused();
    await page.keyboard.press('/');
    const search = page.getByRole('searchbox', { name: 'Search steps' });
    await expect(search).toBeFocused();
    await page.keyboard.type('part 1.4');
    await expect(row(page, 1, 4)).toBeVisible();
    await page.getByRole('button', { name: 'Close details' }).click();
    await expect(page.getByRole('button', { name: 'Close details' })).toHaveCount(0);
    await expect(page.locator('[data-step-key][aria-current="true"]')).toHaveCount(0);
    const before = await top(header(page, 1));
    await search.fill('');
    await expect(row(page, 1, 0)).toBeAttached();
    await expect(header(page, 1)).toHaveAttribute('aria-expanded', 'true');
    expect(await top(header(page, 1))).toBeCloseTo(before, 0);
  });

  test('a bar and an interval on the overview open the section they reach', async ({ page }) => {
    await page.addInitScript(() =>
      localStorage.setItem('agents.trajectory.overview.expanded', '1'),
    );
    await openTrajectory(page);
    const bar = (todo: number, index: number) =>
      page.locator(`[data-span-key="tool:source:1:c${todo}-${index}"]`);

    // Drag over the bars from 3.2 on: an interval, which selects no step.
    const from = await bar(3, 2).boundingBox();
    const to = await bar(3, 9).boundingBox();
    if (!from || !to) throw new Error('Not laid out: the overview');
    await page.mouse.move(from.x + 1, from.y + from.height / 2);
    await page.mouse.down();
    await page.mouse.move(to.x, to.y + to.height / 2, { steps: 6 });
    await page.mouse.up();
    await expect(header(page, 3)).toHaveAttribute('aria-expanded', 'true');
    await expect(row(page, 3, 2)).toBeInViewport();
    await expect(page.locator('[data-step-key][aria-current="true"]')).toHaveCount(0);

    await bar(2, 6).click();
    await expect(row(page, 2, 6)).toHaveAttribute('aria-current', 'true');
    await expect(row(page, 2, 6)).toBeInViewport();
    await expect(header(page, 1)).toHaveAttribute('aria-expanded', 'false');
  });

  test('o acts on the section in view once the selected step is scrolled away', async ({
    page,
  }) => {
    await page.goto('/source#run-1/step-tool:1:c1-3');
    await expect(page.getByRole('button', { name: 'Close details' })).toBeFocused();
    await expect(row(page, 1, 3)).toBeInViewport();
    await page.keyboard.press('o');
    await expect(row(page, 1, 3)).toHaveCount(0);
    await page.keyboard.press('Shift+O');
    await expect(row(page, 4, 11)).toBeAttached();
    // The browser scrolls to where a row is drawn, not to where it is sliding.
    await settled(view(page));
    await row(page, 3, 6).evaluate((node) => node.scrollIntoView({ block: 'start' }));
    await expect(header(page, 1)).not.toBeInViewport();
    await page.keyboard.press('o');
    await expect(row(page, 3, 6)).toHaveCount(0);
    await expect(row(page, 1, 3)).toBeAttached();
  });

  test('with a filter on, o acts on the section whose header is at the top', async ({ page }) => {
    await page.setViewportSize({ width: 1084, height: 480 });
    await openTrajectory(page);
    await page.keyboard.press('f');
    await page.keyboard.press('e');
    await expect(row(page, 2, 5)).toBeAttached();
    await scrollToTop(page, header(page, 2));
    await page.keyboard.press('o');
    await expect(row(page, 2, 5)).toHaveCount(0);
    await expect(row(page, 1, 5)).toBeAttached();
  });

  test('o acts on the section at the top before the page has heard of the scroll', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1084, height: 480 });
    await openTrajectory(page);
    await page.keyboard.press('f');
    await page.keyboard.press('e');
    await expect(row(page, 2, 5)).toBeAttached();
    // The scroll event comes with the next frame. A key can be handled before it.
    await header(page, 2).evaluate((node) => {
      const bar = document.querySelector<HTMLElement>('[data-trajectory-header]')!;
      node.style.scrollMarginTop = `${bar.offsetHeight}px`;
      node.scrollIntoView({ block: 'start' });
      document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'o', bubbles: true }));
    });
    await expect(row(page, 2, 5)).toHaveCount(0);
    await expect(row(page, 1, 5)).toBeAttached();
  });

  test('O keeps focus in the list, on the header of the row it folds', async ({ page }) => {
    await openTrajectory(page);
    await page.keyboard.press('Shift+O');
    await row(page, 3, 6).focus();
    await page.keyboard.press('Shift+O');
    await expect(row(page, 3, 6)).toHaveCount(0);
    await expect(header(page, 3)).toBeFocused();
    await expect(header(page, 3)).toBeInViewport();
  });

  test('1, 2 and 3 switch the views from any of them, but not in the message box', async ({
    page,
  }) => {
    await openTrajectory(page);
    await page.keyboard.press('?');
    const keys = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
    await expect(keys).toBeVisible();
    expect(await keys.evaluate((node) => node.scrollHeight - node.clientHeight)).toBe(0);
    await page.keyboard.press('Escape');
    await expect(keys).toHaveCount(0);
    const current = page.getByRole('navigation', { name: 'Run views' }).locator('[aria-current]');
    await page.keyboard.press('3');
    await expect(current).toHaveText(/context/i);
    await page.keyboard.press('1');
    await expect(current).toHaveText(/chat/i);
    await page.keyboard.press('2');
    await expect(current).toHaveText(/trajectory/i);
    await page.getByRole('textbox').first().focus();
    await page.keyboard.type('1');
    await expect(current).toHaveText(/trajectory/i);
  });
});

test('o leaves a section alone once the view is past it', async ({ page, request }) => {
  const plan = history(4, false);
  const after = Array.from({ length: 40 }, (_, index) =>
    call(`after-${index}`, 'Bash', { command: `after ${index}` }),
  ).flat();
  await configure(request, finished, [...plan, ...after]);
  await openTrajectory(page);
  await scrollToTop(page, page.locator('[data-step-key="tool:source:1:after-15"]'));
  await expect(header(page, 4)).not.toBeInViewport();
  const before = await fromEnd(page);
  await page.keyboard.press('o');
  await page.keyboard.press('?');
  await expect(page.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeVisible();
  await expect(header(page, 4)).toHaveAttribute('aria-expanded', 'false');
  expect(await fromEnd(page)).toBe(before);
});

test('a long last message is cut with a cue, and Tab skips the links below the cut', async ({
  page,
  request,
}) => {
  const lines = Array.from({ length: 30 }, (_, at) => `- Line ${at + 1}`).join('\n');
  const text = `See [the first note](https://example.com/1).\n\n${lines}\n\nThen [the last note](https://example.com/2).`;
  await configure(request, finished, [
    ...history(1, false),
    stored('message', { text, usage_id: 'end' }),
  ]);
  await openTrajectory(page);
  const outcome = page.getByRole('region', { name: 'Run outcome' });
  await outcome.getByRole('link', { name: 'the first note' }).focus();
  await page.keyboard.press('Tab');
  const more = outcome.getByRole('button', { name: 'Show more' });
  await expect(more).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(outcome.getByRole('button', { name: 'Show less' })).toBeFocused();
  await outcome.getByRole('link', { name: 'the last note' }).focus();
  await expect(outcome.getByRole('link', { name: 'the last note' })).toBeInViewport();
});

test('focus that leaves a toggle at once is not scrolled away again', async ({ page, request }) => {
  const lines = Array.from({ length: 60 }, (_, at) => `- Line ${at + 1}`).join('\n');
  const text = `Done.\n\n${lines}\n\nThen [the last note](https://example.com/2).`;
  await configure(request, finished, [
    ...history(1, false),
    stored('message', { text, usage_id: 'end' }),
  ]);
  await openTrajectory(page);
  const outcome = page.getByRole('region', { name: 'Run outcome' });
  const more = outcome.getByRole('button', { name: 'Show more' });
  await expect(more).toBeVisible();
  // Before the page has measured what the button opened.
  await outcome.evaluate(async (card) => {
    const button = [...card.querySelectorAll('button')].find((one) =>
      one.textContent?.includes('Show more'),
    )!;
    const link = [...card.querySelectorAll('a')].at(-1)!;
    button.click();
    while (link.closest('[inert]') || document.activeElement !== link) {
      await Promise.resolve();
      link.focus();
    }
  });
  // Two frames: the page has measured it now.
  await page.evaluate(
    () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))),
  );
  await expect(outcome.getByRole('link', { name: 'the last note' })).toBeInViewport();
});

test('what the outcome card opens and folds stays where the reader has it', async ({
  page,
  request,
}) => {
  const lines = Array.from({ length: 60 }, (_, at) => `- Line ${at + 1}`).join('\n');
  const diff = Array.from({ length: 30 }, (_, at) =>
    [
      `diff --git a/f${at}.py b/f${at}.py`,
      `--- a/f${at}.py`,
      `+++ b/f${at}.py`,
      '@@ -1 +1 @@',
      '-a',
      '+b',
    ].join('\n'),
  ).join('\n');
  await configure(request, finished, [
    ...history(2, false),
    stored('message', { text: `All done.\n\n${lines}`, usage_id: 'end' }),
    stored('diff', { text: diff }),
  ]);
  await openTrajectory(page);
  await wheel(page, 5000);
  await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
  const outcome = page.getByRole('region', { name: 'Run outcome' });
  const more = outcome.getByRole('button', { name: 'Show more' });
  const less = outcome.getByRole('button', { name: 'Show less' });
  const files = outcome.getByRole('button', { name: 'Show all 30 files' });
  const drawn = () =>
    page.evaluate(
      () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))),
    );

  for (const [open, opened] of [
    [files, outcome.getByRole('button', { name: 'Show fewer files' })],
    [more, less],
  ]) {
    await wheel(page, 5000);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    if (open === more) await more.evaluate((node) => node.scrollIntoView({ block: 'center' }));
    await drawn();
    const before = await top(outcome);
    await open.click();
    await expect(opened).toBeAttached();
    await drawn();
    expect(await top(outcome)).toBeCloseTo(before, 0);
  }

  await less.evaluate((node) => node.scrollIntoView({ block: 'center' }));
  await drawn();
  const before = await top(less);
  await less.click();
  await expect(more).toBeAttached();
  await drawn();
  expect(await top(more)).toBeCloseTo(before, 0);
  await expect(more).toBeFocused();
  await expect(newSteps(page)).toHaveCount(0);
});

test('Show more at the end of the list keeps the message’s first line in place', async ({
  page,
  request,
}) => {
  const lines = Array.from({ length: 60 }, (_, at) => `- Line ${at + 1}`).join('\n');
  await configure(request, finished, [
    ...history(2, false),
    stored('message', { text: `All done.\n\n${lines}`, usage_id: 'end' }),
  ]);
  await openTrajectory(page);
  await wheel(page, 5000);
  await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
  const outcome = page.getByRole('region', { name: 'Run outcome' });
  const before = await top(outcome);
  await outcome.getByRole('button', { name: 'Show more' }).click();
  await expect(outcome.getByRole('button', { name: 'Show less' })).toBeAttached();
  await page.waitForTimeout(200);
  expect(await top(outcome)).toBeCloseTo(before, 0);
  await outcome.getByRole('button', { name: 'Show less' }).click();
  await expect(outcome.getByText('All done.')).toBeInViewport();
});

test.describe('a live run', () => {
  test.beforeEach(async ({ request }) => {
    await configure(request, running, history(3, true));
  });

  test('a step that comes in the frame of a scroll leaves the list where it was scrolled', async ({
    page,
    request,
  }) => {
    await openTrajectory(page);
    await expect(row(page, 3, 11)).toBeInViewport();
    await settled(view(page));
    await wheel(page, -100);
    await expect.poll(() => fromEnd(page)).toBe(100);
    // The list scrolls as the new row is put in it, before the page has heard of the scroll.
    await view(page).evaluate((scroller) => {
      const insertBefore = Node.prototype.insertBefore;
      const appendChild = Node.prototype.appendChild;
      const NEW = '[data-step-key="tool:source:1:c3-20"]';
      const scrollFor = (node: Node) => {
        if (!(node instanceof Element) || !(node.matches(NEW) || node.querySelector(NEW))) return;
        Node.prototype.insertBefore = insertBefore;
        Node.prototype.appendChild = appendChild;
        scroller.scrollTop -= 150;
      };
      Node.prototype.insertBefore = function <T extends Node>(node: T, next: Node | null) {
        if (scroller.contains(this)) scrollFor(node);
        return insertBefore.call(this, node, next) as T;
      };
      Node.prototype.appendChild = function <T extends Node>(node: T) {
        if (scroller.contains(this)) scrollFor(node);
        return appendChild.call(this, node) as T;
      };
    });
    const before = await top(row(page, 3, 11));

    await emit(request, command(3, 20));

    await expect(newSteps(page)).toHaveText(/1 new step$/);
    expect(await top(row(page, 3, 11))).toBeCloseTo(before + 150, 0);
  });

  test('its section is open and followed, and a fold neither moves nor counts steps', async ({
    page,
    request,
  }) => {
    await openTrajectory(page);
    await expect(header(page, 2)).toHaveAttribute('aria-expanded', 'false');
    await expect(header(page, 3)).toHaveAttribute('aria-expanded', 'true');
    await expect(row(page, 3, 11)).toBeInViewport();
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);

    await wheel(page, -260);
    await expect(header(page, 2)).toBeInViewport();
    const before = await top(header(page, 2));
    await header(page, 2).click();
    await expect(row(page, 2, 0)).toBeVisible();
    expect(await top(header(page, 2))).toBeCloseTo(before, 0);
    await expect(newSteps(page)).toHaveCount(0);

    await emit(request, command(3, 20));
    await expect(newSteps(page)).toHaveText(/1 new step$/);
    expect(await top(header(page, 2))).toBeCloseTo(before, 0);
    await newSteps(page).click();
    await expect(row(page, 3, 20)).toBeInViewport();
  });

  test('the next to-do opens as it starts, and the one before it stays open', async ({
    page,
    request,
  }) => {
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await emit(request, [...move(3, 'completed'), ...move(4, 'in_progress'), ...command(4, 0)]);
    await expect(row(page, 4, 0)).toBeInViewport();
    await expect(header(page, 3)).toHaveAttribute('aria-expanded', 'true');
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await expect(newSteps(page)).toHaveCount(0);
  });

  test('at the end, a folded live section counts its new steps on its header alone', async ({
    page,
    request,
  }) => {
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await expect(header(page, 3)).toContainText('13 steps');
    await page.keyboard.press('o');
    await expect(row(page, 3, 0)).toHaveCount(0);
    await wheel(page, 3000);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await emit(request, command(3, 30));
    await expect(header(page, 3)).toContainText('14 steps');
    await expect(newSteps(page)).toHaveCount(0);
  });

  test('new steps under a folded section open it when the reader goes to them', async ({
    page,
    request,
  }) => {
    await openTrajectory(page);
    await expect.poll(() => fromEnd(page)).toBeLessThanOrEqual(2);
    await page.keyboard.press('Shift+O');
    await expect(row(page, 1, 0)).toBeAttached();
    await wheel(page, -1500);
    await expect(row(page, 1, 3)).toBeAttached();
    await row(page, 3, 0).evaluate((node) => node.closest('[data-section]')?.scrollIntoView());
    await header(page, 3).click();
    await expect(row(page, 3, 0)).toHaveCount(0);
    await wheel(page, -600);
    await emit(request, command(3, 30));
    await expect(newSteps(page)).toHaveText(/1 new step$/);
    await newSteps(page).click();
    await expect(row(page, 3, 30)).toBeInViewport();
  });
});

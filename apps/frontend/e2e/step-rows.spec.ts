import { type Locator, type Page } from '@playwright/test';
import { chooseLevel, evidence, foldLine, stepRow, stepRows, workLines } from './chatLevels';
import {
  STANDARD_ACTIVITY,
  box,
  configure,
  emitRecords,
  noUnknownCalls,
  outlineGone,
  view,
} from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';
import { at, attempt, call, ends, opens } from './turns';

// One run of twelve calls, three of which start subagents. Standard draws a row for each of the
// first five and a line that opens the rest, and Compact one line that opens to them all.
interface Call {
  name: string;
  input: Record<string, unknown>;
  /** What its row says it did. */
  title: string;
}

const CALLS: Call[] = [
  ...['Review the backend changes', 'Review the frontend changes', 'Check the documentation'].map(
    (description) => ({
      name: 'Agent',
      input: { description, prompt: `${description}.`, run_in_background: true },
      title: description,
    }),
  ),
  ...['ChatMessages.tsx', 'transcriptGeometry.ts'].map((file) => ({
    name: 'Read',
    input: { file_path: `apps/frontend/src/components/features/agents/conversation/${file}` },
    title: `Read ${file}`,
  })),
  {
    name: 'Grep',
    input: { pattern: 'flex-nowrap', path: 'apps/frontend/src' },
    title: 'Search for flex-nowrap',
  },
  {
    name: 'Edit',
    input: { file_path: 'apps/frontend/e2e/service.mjs' },
    title: 'Edit service.mjs',
  },
  ...[
    'npx vitest run src/components/features/agents/conversation',
    'git status --short',
    'npm run lint',
    'npm run type-check',
    'npm run format:check',
  ].map((command) => ({ name: 'Bash', input: { command }, title: `Run ${command}` })),
];

const done = ({ name, input }: Call) => call(name, input, 'ok', { facts: { status: 'completed' } });

async function openRun(page: Page, wide: boolean) {
  await page.goto('/source');
  if (wide) {
    const boxes = page
      .getByRole('region', { name: 'Subagents', exact: true })
      .getByRole('list', { name: 'Subagents of this run' })
      .getByRole('article');
    await expect(boxes).toHaveCount(3);
    await expect(page.getByRole('region', { name: 'Subagents pane' })).toHaveCount(0);
  } else {
    await expect(page.getByRole('button', { name: 'Show subagents' })).toBeVisible();
    await expect(page.locator('#job-activity-window')).toHaveCount(0);
  }
  await expect(stepRows(page).first()).toBeVisible();
  await outlineGone(page);
}

/** Every call has its own row, in order, inside the turn and the window. */
async function expectEveryRowShown(page: Page, calls: Call[] = CALLS) {
  const rows = stepRows(page);
  await expect(rows).toHaveCount(calls.length);
  await settled(page.locator('body'));
  const turn = await box(page.locator('[data-turn-key]').last());
  const window = page.viewportSize()!.width;
  let above = -Infinity;
  for (const [index, { title }] of calls.entries()) {
    const row = rows.nth(index);
    await expect(row).toContainText(title);
    const { x, y, width, height } = await box(row);
    // A row's hover ground reaches 10px past the text's column.
    expect(x).toBeGreaterThanOrEqual(turn.x - 10.5);
    expect(x + width).toBeLessThanOrEqual(turn.x + turn.width + 10.5);
    expect(x + width).toBeLessThanOrEqual(window);
    expect(y).toBeGreaterThanOrEqual(above - 0.5);
    above = y + height;
  }
  await expectNoOverflow(page);
}

async function expectNoOverflow(page: Page) {
  const wider = (element: Element) => element.scrollWidth - element.clientWidth;
  expect(await view(page).evaluate(wider)).toBeLessThanOrEqual(0);
  expect(await page.locator('html').evaluate(wider)).toBeLessThanOrEqual(0);
}

/** Each call has one reading place, drawn or folded. */
async function expectEveryAnchor(within: Locator, count: number) {
  // A span's place is named by its attempt and its number.
  const places = within.locator('[data-block-key^="source:e"]');
  await expect(places).toHaveCount(count);
  const keys = await places.evaluateAll((all) =>
    all.map((place) => (place as HTMLElement).dataset.blockKey),
  );
  expect(new Set(keys).size).toBe(count);
}

test.beforeEach(async ({ request, page }) => {
  await page.addInitScript(([key, level]) => localStorage.setItem(key, level), STANDARD_ACTIVITY);
  await configure(request, { attempts: [attempt(CALLS.map(done))] });
});
test.afterEach(noUnknownCalls);

const SCREENS = [
  { screen: 'a 1280px window', wide: true, use: { viewport: { width: 1280, height: 800 } } },
  {
    screen: 'a phone',
    wide: false,
    use: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true },
  },
];

for (const { screen, wide, use } of SCREENS) {
  test.describe(`on ${screen}`, () => {
    test.use(use);

    test('a long run folds after five rows, and is one line in Compact that opens to all', async ({
      page,
    }) => {
      await openRun(page, wide);
      await expect(stepRows(page)).toHaveCount(5);
      await expect(foldLine(page)).toHaveText('7 more steps');
      await expectEveryAnchor(view(page), CALLS.length);
      const last = await box(stepRows(page).last());
      expect((await box(foldLine(page))).y).toBeGreaterThanOrEqual(last.y + last.height - 0.5);
      await foldLine(page).click();
      await expect(foldLine(page)).toHaveText('Show fewer steps');
      await expectEveryRowShown(page);
      await expectEveryAnchor(view(page), CALLS.length);

      await chooseLevel(page, 'Compact');
      await expect(workLines(page)).toHaveText(['12 steps']);
      await expect(stepRows(page)).toHaveCount(0);
      await expectEveryAnchor(view(page), CALLS.length);

      await workLines(page).click();
      await expectEveryRowShown(page);
      await expectEveryAnchor(view(page), CALLS.length);
      await workLines(page).click();
      await expect(stepRows(page)).toHaveCount(0);
    });

    test('Compact’s line and the rows in it are reachable from the keyboard', async ({ page }) => {
      await openRun(page, wide);
      await chooseLevel(page, 'Compact');
      const line = workLines(page);
      await line.focus();
      await page.keyboard.press('Enter');
      await expect(line).toHaveAttribute('aria-expanded', 'true');
      await expect(line).toBeFocused();
      await page.keyboard.press('Tab');
      await expect(stepRow(page, CALLS[0].title)).toBeFocused();

      await page.keyboard.press('Shift+Tab');
      await expect(line).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(line).toHaveAttribute('aria-expanded', 'false');
      await expect(line).toBeFocused();
      await expect(stepRows(page)).toHaveCount(0);
    });

    test('a row’s result is beside its title on a wide screen and under it on a phone', async ({
      page,
    }) => {
      await openRun(page, wide);
      await foldLine(page).click();
      const row = stepRow(page, 'Run git status --short');
      const title = await box(row.getByText('Run git status --short', { exact: true }));
      const result = await box(row.locator('[data-step-result]'));
      if (wide) {
        expect(result.x).toBeGreaterThanOrEqual(title.x + title.width);
        expect(result.x - (title.x + title.width)).toBeLessThanOrEqual(12);
        expect(Math.abs(result.y - title.y)).toBeLessThan(4);
      } else {
        expect(result.y).toBeGreaterThanOrEqual(title.y + title.height - 0.5);
        expect(result.x).toBeCloseTo(title.x, 0);
        // A finger's height, and all but the page's margins wide.
        const touched = await box(row);
        expect(touched.height).toBeGreaterThanOrEqual(44);
        expect(touched.width).toBeGreaterThan(340);
      }
      // What it opens lies under it.
      await row.click();
      const opened = await box(evidence(page, 'Run git status --short'));
      const pressed = await box(row);
      expect(opened.y).toBeGreaterThanOrEqual(pressed.y + pressed.height);
      await expectNoOverflow(page);
    });

    test('what the agent does now is the last row on the ground of its steps', async ({
      page,
      request,
    }) => {
      const steps = [1, 2].map((id) => call('Bash', { command: `make ${id}` }, ''));
      const running = { state: 'running', conversation_state: 'running', current_attempt_id: 1 };
      await configure(request, { jobs: { source: running }, attempts: [attempt(steps)] });
      await page.goto('/source');
      const line = view(page).locator('[data-ground-end]');
      const group = view(page).locator('[data-step-group]');
      const ground = (part: Locator) =>
        part.evaluate((node) => getComputedStyle(node).backgroundColor);
      for (const level of ['Standard', 'Detailed'] as const) {
        await chooseLevel(page, level);
        await expect(line).toContainText('Thinking…');
        await settled(page.locator('body'));
        const [above, here] = [await box(group), await box(line)];
        expect(here.y).toBeCloseTo(above.y + above.height, 1);
        expect([here.x, here.width]).toEqual([above.x, above.width]);
        expect(await ground(line)).toBe(await ground(group));
        // As tall as the row that takes its place, and the end of the ground under it.
        const row = await box(stepRows(page).last());
        expect(here.height).toBeCloseTo(row.height + 4, 1);
      }
    });
  });
}

test('on a phone a subagent’s calls sit under the call that started it', async ({
  page,
  request,
}) => {
  const own = CALLS.slice(3, 7);
  const calls = [CALLS[0], ...own];
  const spans = [done(CALLS[0]), ...own.map((one) => ({ ...done(one), parent: 1, agent: 1 }))];
  await configure(request, { attempts: [attempt(spans)] });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/source');
  await expect(page.locator('#job-activity-window')).toHaveCount(0);

  const { title } = CALLS[0];
  const subagent = page.getByRole('group', { name: `Subagent: ${title}` });
  await expect(stepRows(page)).toHaveCount(1);
  await expect(stepRow(page, title)).toContainText('4 calls');
  await expectEveryAnchor(subagent, calls.length);

  await stepRow(page, title).click();
  const run = subagent.getByRole('group', { name: 'Tool calls' });
  for (const one of own) await expect(run).toContainText(one.title);
  await expectEveryRowShown(page, calls);
  await expectEveryAnchor(subagent, calls.length);
  const group = await box(subagent);
  expect(group.x + group.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  // Its calls are its own: the main agent took one step.
  await chooseLevel(page, 'Compact');
  await expect(workLines(page)).toHaveText(['1 step']);
});

test('the first row a fold opens takes the place of its line, wherever the reader is', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 640 });
  await openRun(page, true);
  await settled(page.locator('body'));
  const line = foldLine(page);
  const place = await box(line);
  const above = await box(stepRows(page).nth(4));

  await line.click();
  await expect(stepRows(page)).toHaveCount(CALLS.length);
  await settled(page.locator('body'));
  const first = await box(stepRow(page, CALLS[5].title));
  expect(first.y).toBeCloseTo(place.y, 0);
  expect((await box(stepRows(page).nth(4))).y).toBeCloseTo(above.y, 0);

  // At the end of the rows, it stays under the pointer as they close above it.
  await line.scrollIntoViewIfNeeded();
  await settled(page.locator('body'));
  await line.click();
  await expect(stepRows(page)).toHaveCount(5);
  await settled(page.locator('body'));
  await expect(line).toBeInViewport();
  await expect(line).toBeFocused();
});

test('while a long run goes on, its folded steps are counted and nothing above them moves', async ({
  page,
  request,
}) => {
  const made = (id: number) => call('Bash', { command: `make ${id}` }, 'ok', at(90 - id, 0));
  const running = (id: number) =>
    call('Bash', { command: `make ${id}` }, null, { state: 'open', ...at(90 - id) });
  await configure(request, {
    jobs: {
      source: { state: 'running', conversation_state: 'running', current_attempt_id: 1 },
    },
    attempts: [attempt([...[1, 2, 3, 4, 5, 6, 7].map(made), running(8)])],
  });
  await page.goto('/source');
  await expect(foldLine(page)).toHaveText('3 more steps');
  await outlineGone(page);
  // The folded row cannot say what runs, so the line at the end does.
  const status = view(page).getByRole('status', { name: 'Agent status' });
  await expect(status).toHaveText('Running make 8');
  await settled(page.locator('body'));
  const before = await box(foldLine(page));

  await emitRecords(request, [ends(8, { output: 'ok' }), opens(9, running(9))]);
  await expect(foldLine(page)).toHaveText('4 more steps');
  await expect(status).toHaveText('Running make 9');
  await settled(page.locator('body'));
  expect((await box(foldLine(page))).y).toBeCloseTo(before.y, 0);
  await expect(stepRows(page)).toHaveCount(5);

  await foldLine(page).click();
  await expect(stepRow(page, 'Run make 9')).toContainText('Running');
  await expect(stepRows(page)).toHaveCount(9);
});

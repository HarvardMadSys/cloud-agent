import { type APIRequestContext, type Page } from '@playwright/test';
import {
  LEVELS,
  chooseLevel,
  evidence,
  levelControl,
  stepRow,
  stepRows,
  workLines,
  type Level,
} from './chatLevels';
import { box, configure, emitEvents, event, noUnknownCalls, outlineGone, view } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// Chat's three levels, in the real page. Going up a level only adds: Compact folds each stretch of
// work into one line, Standard draws a row for each step, and Detailed has the same rows open.

const ANSWER = 'The parser reads both forms, and every test passes.';
const FIRST_WORDS = 'I will read the parser first.';
const LATER_WORDS = 'The test expected the wrong separator.';
const REASONING = 'The two forms differ in their separator.';

/** One finished call, whose result came `took` seconds after it was made. */
function call(
  id: number,
  name: string,
  input: Record<string, unknown>,
  content: string,
  { failed = false, took = 0 } = {},
) {
  const age = 600 - id * 10;
  return [
    event(id, 'tool_use', { id: `call-${id}`, name, input }, age),
    event(
      id + 1,
      'tool_result',
      { tool_use_id: `call-${id}`, content, ...(failed ? { is_error: true } : {}) },
      age - took,
    ),
  ];
}

const numbered = (word: string, count: number) =>
  Array.from({ length: count }, (_, index) => `${word} ${index + 1}`);

const FAILED_TESTS = ['Exit code 1', ...numbered('failing', 29), '2 failed, 5 passed in 0.40s'];
const PASSED_TESTS = [...numbered('passing', 29), '7 passed in 0.31s'];

const said = (id: number, text: string) => event(id, 'message', { text }, 600 - id * 10);
const thought = (id: number, text: string) => event(id, 'thinking', { text }, 600 - id * 10);

/** The run's setup: the workspace took 2 seconds. */
const SETUP = [
  event(1, 'lifecycle', { phase: 'started' }, 610),
  event(2, 'lifecycle', { phase: 'workspace_ready' }, 608),
  event(3, 'lifecycle', { phase: 'turn_started' }, 607),
];

/** Up to the failed command. Six calls are steps in the whole run, and the to-do call is none. */
const WORK = [
  ...SETUP,
  said(4, FIRST_WORDS),
  thought(5, `${REASONING}\n\nBoth are lists of words.`),
  ...call(
    6,
    'TodoWrite',
    { todos: [{ content: 'Read the parser', status: 'in_progress', activeForm: 'Reading' }] },
    'Todos have been modified successfully.',
  ),
  ...call(8, 'Read', { file_path: 'src/parser.py' }, '     1→def parse(text):\n     2→    pass'),
  ...call(
    10,
    'Edit',
    { file_path: 'src/parser.py', old_string: '    pass', new_string: '    return text' },
    'The file src/parser.py has been updated.',
  ),
  thought(12, 'The empty text needs an answer too.'),
  ...call(
    13,
    'Edit',
    { file_path: 'src/parser.py', old_string: 'return text', new_string: 'return text.split()' },
    'The file src/parser.py has been updated.',
  ),
  ...call(
    15,
    'Bash',
    { command: 'python3 -m pytest -v', description: 'Run the parser tests' },
    FAILED_TESTS.join('\n'),
    { failed: true, took: 4 },
  ),
];

const FINISHED = [
  ...WORK,
  said(17, LATER_WORDS),
  ...call(
    18,
    'Write',
    { file_path: 'tests/test_parser.py', content: `${numbered('line', 30).join('\n')}\n` },
    'File created successfully at: tests/test_parser.py',
  ),
  ...call(
    20,
    'Bash',
    { command: 'python3 -m pytest -v tests', description: 'Run the tests again' },
    PASSED_TESTS.join('\n'),
    { took: 2 },
  ),
  said(22, ANSWER),
  event(
    23,
    'diff',
    {
      text: [
        'diff --git a/src/parser.py b/src/parser.py',
        '--- a/src/parser.py',
        '+++ b/src/parser.py',
        '@@ -1,2 +1,2 @@',
        ' def parse(text):',
        '-    pass',
        '+    return text.split()',
        '',
      ].join('\n'),
    },
    360,
  ),
];

/** Each step's title and result, as its row says them. */
const STEPS = [
  ['Read parser.py', '2 lines'],
  ['Edit parser.py', '2 edits'],
  ['Run the parser tests', '2 failed, 5 passed'],
  ['Create test_parser.py', '+30'],
  ['Run the tests again', '7 passed'],
];
const FAILED = 'Run the parser tests';

async function open(page: Page, request: APIRequestContext, events: unknown[], job: object = {}) {
  await configure(request, {
    jobs: { source: { current_attempt_id: 1, ...job } },
    threadEvents: { source: events },
  });
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await expect(view(page).locator('[data-block-key]').first()).toBeAttached();
  await outlineGone(page);
}

const RUNNING = { state: 'running', conversation_state: 'running' };

async function expectNoSidewaysOverflow(page: Page) {
  const wider = await page.evaluate(() => {
    const region = document.querySelector('[role="region"][aria-label="Task progress"]')!;
    return {
      page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      transcript: region.scrollWidth - region.clientWidth,
    };
  });
  expect(wider).toEqual({ page: 0, transcript: 0 });
}

test.use({ viewport: { width: 1280, height: 900 } });
test.afterEach(noUnknownCalls);

test('Standard is the level of an account that chose none, and a chosen level is kept', async ({
  page,
  request,
}) => {
  await open(page, request, FINISHED);
  await expect(levelControl(page)).toHaveText('Activity: Standard');
  await expect(stepRows(page)).toHaveCount(STEPS.length);

  await levelControl(page).click();
  await expect(page.getByRole('menuitemradio', { name: 'Standard', exact: true })).toBeChecked();
  await page.keyboard.press('Escape');

  await chooseLevel(page, 'Compact');
  await page.reload();
  await expect(workLines(page)).toHaveCount(1);
  await expect(levelControl(page)).toHaveText('Activity: Compact');
  await expect(stepRows(page)).toHaveCount(0);
  // It is the account's, so another task opens at it too.
  await page.goto('/other');
  await expect(levelControl(page)).toHaveText('Activity: Compact');
});

for (const width of [390, 1100]) {
  test(`Detailed alone leads straight to a run's measurements, at ${width}px`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await open(page, request, FINISHED);
    const measurements = view(page).getByRole('button', { name: 'Measurements', exact: true });
    const execution = view(page).getByRole('button', { name: 'View execution', exact: true });
    for (const level of ['Compact', 'Standard'] as const) {
      await chooseLevel(page, level);
      await expect(execution).toBeVisible();
      await expect(measurements).toHaveCount(0);
    }
    await chooseLevel(page, 'Detailed');
    // One row, with View execution where it was.
    const [first, second] = [await box(execution), await box(measurements)];
    expect(second.y).toBe(first.y);
    expect(second.x).toBeGreaterThan(first.x);
    await expectNoSidewaysOverflow(page);

    await measurements.click();
    await expect(page.getByRole('tab', { name: 'Measurements' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await expect(page.getByRole('heading', { name: 'Run 1 measurements' })).toBeVisible();
  });
}

test('each level shows its share of one finished run', async ({ page, request }) => {
  await open(page, request, FINISHED);
  const transcript = view(page);
  const words = (text: string) => transcript.getByText(text, { exact: true });
  const always = async () => {
    await expect(words('Source conversation')).toBeVisible();
    await expect(words(ANSWER)).toBeVisible();
    await expect(transcript.getByRole('region', { name: 'Recorded run results' })).toBeVisible();
    // The to-do list is in the bar above the message box.
    await expect(transcript.getByText(/TodoWrite|Todos have been/)).toHaveCount(0);
  };

  await chooseLevel(page, 'Compact');
  await always();
  await expect(workLines(page)).toHaveText(['6 steps, 1 failed and recovered']);
  await expect(stepRows(page)).toHaveCount(0);
  for (const text of [FIRST_WORDS, LATER_WORDS, 'Sandbox ready']) {
    await expect(words(text)).toHaveCount(0);
  }

  await chooseLevel(page, 'Standard');
  await always();
  await expect(workLines(page)).toHaveCount(0);
  await expect(words(FIRST_WORDS)).toBeVisible();
  await expect(words(LATER_WORDS)).toBeVisible();
  await expect(words('Sandbox ready')).toHaveCount(1);
  await expect(words('workspace prepared in 2s')).toBeVisible();
  await expect(stepRows(page)).toHaveCount(STEPS.length);
  for (const [index, [title, result]] of STEPS.entries()) {
    const row = stepRows(page).nth(index);
    await expect(row).toContainText(title);
    await expect(row.locator('[data-step-result]')).toHaveText(result);
    await expect(row).toHaveAttribute('aria-expanded', 'false');
  }
  await expect(stepRow(page, FAILED)).toContainText('4s');
  const inks = await stepRows(page)
    .locator('[data-step-result]')
    .evaluateAll((results) => results.map((result) => getComputedStyle(result).color));
  expect(new Set(inks.filter((_ink, index) => STEPS[index][0] !== FAILED)).size).toBe(1);
  expect(inks.filter((ink) => ink === inks[2])).toHaveLength(1);
  // A command is evidence, and reasoning is Detailed's.
  await expect(transcript).not.toContainText('python3 -m pytest');
  await expect(transcript).not.toContainText(REASONING);

  await chooseLevel(page, 'Detailed');
  await always();
  await expect(words(FIRST_WORDS)).toBeVisible();
  await expect(words(LATER_WORDS)).toBeVisible();
  await expect(words('Sandbox ready')).toHaveCount(1);
  await expect(words('workspace prepared in 2s')).toBeVisible();
  await expect(stepRows(page)).toHaveCount(STEPS.length);
  for (const [index, [title, result]] of STEPS.entries()) {
    const row = stepRows(page).nth(index);
    await expect(row.locator('[data-step-result]')).toHaveText(result);
    await expect(row).toHaveAttribute('aria-expanded', 'true');
    await expect(evidence(page, title)).toBeVisible();
  }
  await expect(evidence(page, FAILED)).toContainText('$ python3 -m pytest -v');
  await expect(evidence(page, FAILED)).toContainText('Exit code 1');
  const reasoning = transcript.locator('summary', { hasText: REASONING });
  await expect(reasoning).toBeVisible();
  await expect(words('Both are lists of words.')).toBeHidden();
  await reasoning.click();
  await expect(words('Both are lists of words.')).toBeVisible();
});

/** The reading places on the page, and the rows drawn for them: a row overlays its other places. */
async function places(page: Page) {
  return view(page).evaluate((region) => {
    const marked = [...region.querySelectorAll<HTMLElement>('[data-block-key]')];
    const drawn = marked.filter(
      (element) => element.ariaHidden !== 'true' && !element.closest('[data-work-stretch]'),
    );
    const keys = (elements: HTMLElement[]) => elements.map(({ dataset }) => dataset.blockKey!);
    return { marked: keys(marked).sort(), drawn: keys(drawn) };
  });
}

for (const { state, job, events } of [
  { state: 'finished', job: {}, events: FINISHED },
  {
    state: 'stopped',
    job: { state: 'cancelled' },
    events: [...WORK, said(17, LATER_WORDS)],
  },
]) {
  test(`going up a level removes no row and moves none, in a ${state} run`, async ({
    page,
    request,
  }) => {
    await open(page, request, events, job);
    const seen: Partial<Record<Level, Awaited<ReturnType<typeof places>>>> = {};
    for (const level of LEVELS) {
      await chooseLevel(page, level);
      seen[level] = await places(page);
    }
    const { Compact: compact, Standard: standard, Detailed: detailed } = seen;
    for (const [lower, higher] of [
      [compact!, standard!],
      [standard!, detailed!],
    ]) {
      // The rows of the lower level, in its order, among those of the higher one.
      expect(higher.drawn.filter((key) => lower.drawn.includes(key))).toEqual(lower.drawn);
      expect(higher.drawn.length).toBeGreaterThan(lower.drawn.length);
      // Every event keeps its reading place, once.
      expect(higher.marked).toEqual(lower.marked);
    }
    expect(new Set(standard!.marked).size).toBe(standard!.marked.length);
  });
}

test('what the reader opened or closed stays so at every level', async ({ page, request }) => {
  await open(page, request, FINISHED);
  await stepRow(page, FAILED).click();
  await expect(evidence(page, FAILED)).toBeVisible();

  await chooseLevel(page, 'Detailed');
  await stepRow(page, 'Read parser.py').click();
  await expect(evidence(page, 'Read parser.py')).toBeHidden();
  await expect(stepRow(page, 'Edit parser.py')).toHaveAttribute('aria-expanded', 'true');

  const chosen = async () => {
    await expect(stepRow(page, FAILED)).toHaveAttribute('aria-expanded', 'true');
    await expect(evidence(page, FAILED)).toContainText('2 failed, 5 passed in 0.40s');
    await expect(stepRow(page, 'Read parser.py')).toHaveAttribute('aria-expanded', 'false');
  };
  await chooseLevel(page, 'Standard');
  await chosen();
  await expect(stepRow(page, 'Edit parser.py')).toHaveAttribute('aria-expanded', 'false');

  await chooseLevel(page, 'Compact');
  await expect(stepRows(page)).toHaveCount(0);
  await workLines(page).click();
  await chosen();
  // The line it opened is still open after a visit to another level.
  await chooseLevel(page, 'Detailed');
  await chosen();
  await chooseLevel(page, 'Compact');
  await expect(workLines(page)).toHaveAttribute('aria-expanded', 'true');
  await chosen();
});

test('what the reader opened or closed stays so while the run goes on', async ({
  page,
  request,
}) => {
  await open(page, request, WORK, RUNNING);
  await stepRow(page, 'Edit parser.py').click();
  await expect(evidence(page, 'Edit parser.py')).toBeVisible();
  await emitEvents(request, [said(17, LATER_WORDS), ...FINISHED.filter(({ id }) => id === 20)]);
  await expect(stepRow(page, 'Run the tests again')).toBeVisible();
  await expect(stepRow(page, 'Edit parser.py')).toHaveAttribute('aria-expanded', 'true');
  await expect(evidence(page, 'Edit parser.py')).toBeVisible();

  await chooseLevel(page, 'Detailed');
  await stepRow(page, 'Run the tests again').click();
  await emitEvents(
    request,
    FINISHED.filter(({ id }) => id === 21),
  );
  await expect(stepRow(page, 'Run the tests again')).toContainText('7 passed');
  await expect(stepRow(page, 'Run the tests again')).toHaveAttribute('aria-expanded', 'false');

  await chooseLevel(page, 'Compact');
  await workLines(page).click();
  await emitEvents(
    request,
    FINISHED.filter(({ id }) => id === 18),
  );
  await expect(stepRow(page, 'Write test_parser.py')).toBeVisible();
  await expect(workLines(page)).toHaveAttribute('aria-expanded', 'true');
  await expect(stepRow(page, 'Edit parser.py')).toHaveAttribute('aria-expanded', 'true');
});

/** A run of many steps, each under words of the agent's. */
const LONG = [
  ...Array.from({ length: 24 }, (_, index) => [
    said(index * 3 + 1, `Now part ${index + 1}.`),
    ...call(
      index * 3 + 2,
      'Bash',
      { command: `make part-${index + 1}`, description: `Build part ${index + 1}` },
      numbered(`part ${index + 1} line`, 14).join('\n'),
    ),
  ]).flat(),
  said(80, ANSWER),
];

test('the row being read stays where it is when the level changes', async ({ page, request }) => {
  await open(page, request, LONG);
  const row = stepRow(page, 'Build part 12');
  await page.mouse.move(640, 400);
  // The reading line is 96px below the view's top.
  const line = (await box(view(page))).y + 96;
  await expect(async () => {
    const { y, height } = await box(row);
    await page.mouse.wheel(0, y + height / 2 - line);
    const now = await box(row);
    expect(now.y).toBeLessThanOrEqual(line);
    expect(now.y + now.height).toBeGreaterThan(line);
  }).toPass();
  await settled(page.locator('body'));
  const { y } = await box(row);

  await chooseLevel(page, 'Detailed');
  await expect(evidence(page, 'Build part 11')).toBeAttached();
  expect(Math.abs((await box(row)).y - y)).toBeLessThanOrEqual(1);
  await chooseLevel(page, 'Standard');
  await expect(row).toHaveAttribute('aria-expanded', 'false');
  expect(Math.abs((await box(row)).y - y)).toBeLessThanOrEqual(1);
  // Compact folds the row into its line, which is then what is on screen.
  await chooseLevel(page, 'Compact');
  await expect(workLines(page)).toHaveText(['24 steps']);
  await expect(workLines(page)).toBeInViewport();
});

/** The mark of an agent that thinks (`ReasoningMark`). */
const thinkingMark = (page: Page) => view(page).locator('[data-reasoning-mark="thinking"]');

/** The line of the task's totals over the composer, whose own dot says that its time runs. */
const totals = (page: Page) => view(page).getByRole('group', { name: 'Task totals', exact: true });

/**
 * Everything on the page that says what the agent does now: its clocks, its region, and its marks,
 * a pulse or reasoning's own. The totals come later, and draw their one dot.
 */
async function expectSaidOnce(page: Page) {
  const transcript = view(page);
  await expect(page.getByRole('status', { name: 'Agent status' })).toHaveCount(1);
  await expect(transcript.locator('[role="timer"]')).toHaveCount(1);
  await expect(totals(page).locator('.ui-pulse')).toHaveCount(1);
  await expect(transcript.locator('.ui-pulse').or(thinkingMark(page))).toHaveCount(2);
}

const AGAIN = FINISHED.filter(({ id }) => id === 20);
const AGAIN_ENDS = FINISHED.filter(({ id }) => id === 21);

for (const level of LEVELS) {
  test(`a live run says once what its agent does, in ${level}`, async ({ page, request }) => {
    await open(page, request, [...WORK, said(17, LATER_WORDS), ...AGAIN], RUNNING);
    await chooseLevel(page, level);
    const status = page.getByRole('status', { name: 'Agent status' });
    if (level === 'Compact') {
      await expect(workLines(page)).toHaveText(['Run the tests again, after 4 steps']);
      await expect(stepRows(page)).toHaveCount(0);
    } else {
      const row = stepRow(page, 'Run the tests again');
      await expect(row.locator('[data-step-result]')).toHaveText('Running');
      await expect(row.locator('[role="timer"]')).toHaveText(/^\d+m \d+s$/);
      await expect(workLines(page)).toHaveCount(0);
    }
    // The status only reads it out: the row, or Compact's line, is what is drawn.
    await expect(status).toHaveText('Running python3 -m pytest -v tests');
    expect(await status.evaluate((region) => region.closest('.sr-only') !== null)).toBe(true);
    await expectSaidOnce(page);
    await expect(thinkingMark(page)).toHaveCount(0);

    // Between two calls no row runs.
    await emitEvents(request, AGAIN_ENDS);
    await expect(status).toHaveText('Thinking…');
    if (level === 'Compact') {
      await expect(workLines(page)).toHaveText(['Thinking, after 5 steps']);
    } else {
      expect((await box(status)).width).toBeGreaterThan(40);
    }
    await expectSaidOnce(page);
    await expect(thinkingMark(page)).toBeVisible();
  });
}

test('the mark of reasoning turns while the agent thinks, and is still with reduced motion', async ({
  page,
  request,
}) => {
  await open(page, request, [...WORK, said(17, LATER_WORDS), ...AGAIN, ...AGAIN_ENDS], RUNNING);
  await chooseLevel(page, 'Detailed');
  const mark = thinkingMark(page);
  const leaves = mark.locator('.ui-reasoning-leaf');
  const loops = () =>
    mark.evaluate((element) =>
      element
        .getAnimations({ subtree: true })
        .filter(({ effect }) => effect?.getComputedTiming().iterations === Infinity)
        .map(({ playState }) => playState),
    );
  // The book and the three leaves.
  await expect.poll(loops).toEqual(Array(4).fill('running'));
  // The leaves follow one another. The last drawn is on top, and leads.
  const delays = await leaves.evaluateAll((all) =>
    all.map((leaf) => getComputedStyle(leaf).animationDelay),
  );
  expect(delays).toEqual(['0.34s', '0.17s', '0s']);
  // Each is paler than the one it follows, which is what makes them a fan.
  const shades = await leaves.evaluateAll((all) =>
    all.map((leaf) => {
      const effect = leaf.getAnimations()[0]?.effect as KeyframeEffect;
      return Math.max(...effect.getKeyframes().map(({ opacity }) => Number(opacity)));
    }),
  );
  expect(shades).toEqual([0.45, 0.7, 1]);
  // Once it has grown in, it stands under the marks of the rows over it.
  await settled(page.locator('body'));
  const recorded = view(page).locator('[data-reasoning-mark="rest"]').first();
  const [live, rest] = [await box(mark), await box(recorded)];
  expect(Math.abs(live.x - rest.x)).toBeLessThanOrEqual(0.5);
  expect(Math.abs(live.width - rest.width)).toBeLessThanOrEqual(0.5);

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect.poll(loops).toEqual([]);
  await expect(mark.locator('.ui-reasoning-book')).toHaveCSS('opacity', '1');
  for (const leaf of await leaves.all()) await expect(leaf).toHaveCSS('opacity', '0');
});

/** Recorded reasoning's row, and the arrow after its words. */
async function reasoningArrow(page: Page) {
  const row = view(page).locator('summary', { hasText: REASONING });
  const arrow = row.locator(':scope > span:last-child');
  await expect(row).toBeVisible();
  const [words, after] = [await box(row.getByText(REASONING)), await box(arrow)];
  expect(after.x).toBeGreaterThanOrEqual(words.x + words.width - 4);
  return { row, arrow };
}

test('the arrow of recorded reasoning shows for the pointer, the keyboard, and while open', async ({
  page,
  request,
}) => {
  await open(page, request, WORK);
  await chooseLevel(page, 'Detailed');
  await page.mouse.move(2, 2);
  const { row, arrow } = await reasoningArrow(page);
  await expect(arrow).toHaveCSS('opacity', '0');

  await row.hover();
  await expect(arrow).toHaveCSS('opacity', '1');
  await page.mouse.move(2, 2);
  await expect(arrow).toHaveCSS('opacity', '0');

  await row.focus();
  await page.keyboard.press('Tab');
  await page.keyboard.press('Shift+Tab');
  await expect(row).toBeFocused();
  await expect(arrow).toHaveCSS('opacity', '1');

  await page.keyboard.press('Enter');
  const opened = view(page).locator('details[open] > summary', { hasText: 'Reasoning' });
  await opened.evaluate((element: HTMLElement) => element.blur());
  await expect(opened.locator(':scope > span:last-child')).toHaveCSS('opacity', '1');
});

test.describe('on a touch screen', () => {
  test.use({ hasTouch: true, isMobile: true });

  test('the arrow of recorded reasoning always shows', async ({ page, request }) => {
    await open(page, request, WORK);
    await chooseLevel(page, 'Detailed');
    const { arrow } = await reasoningArrow(page);
    await expect(arrow).toHaveCSS('opacity', '1');
  });
});

test('a stopped run folds as a finished one does in Compact', async ({ page, request }) => {
  await open(page, request, [...WORK, said(17, LATER_WORDS), ...AGAIN], { state: 'cancelled' });
  await chooseLevel(page, 'Compact');
  const transcript = view(page);
  // Stopped, it recovered from nothing.
  await expect(workLines(page)).toHaveText(['5 steps, 1 failed']);
  await expect(stepRows(page)).toHaveCount(0);
  await expect(transcript.getByText(LATER_WORDS)).toHaveCount(0);
  await expect(transcript.getByText('Run stopped', { exact: true })).toBeVisible();

  await workLines(page).click();
  await expect(stepRows(page)).toHaveCount(4);
  await expect(transcript.getByText(LATER_WORDS)).toBeVisible();
  await chooseLevel(page, 'Standard');
  await expect(stepRows(page)).toHaveCount(4);
  await expect(transcript.getByText('Run stopped', { exact: true })).toBeVisible();
});

test('a run that ended in an error says so alike at every level', async ({ page, request }) => {
  await open(page, request, WORK, { state: 'failed', detail: 'The model provider refused it.' });
  const cards: string[] = [];
  for (const level of LEVELS) {
    await chooseLevel(page, level);
    const card = view(page).getByText('Run failed', { exact: true });
    await expect(card).toBeVisible();
    cards.push(await card.locator('xpath=ancestor::*[.//button][1]').innerText());
  }
  expect(new Set(cards).size).toBe(1);
});

test('an open step shows the end of its output and the start of its diff, and the rest on request', async ({
  page,
  request,
}) => {
  await open(page, request, FINISHED);
  await chooseLevel(page, 'Detailed');

  const passed = evidence(page, 'Run the tests again');
  const output = passed.getByRole('group', { name: 'Result' });
  await expect(output).toHaveText(PASSED_TESTS.slice(-10).join('\n'), { useInnerText: true });
  await passed.getByRole('button', { name: 'Show 20 earlier lines' }).click();
  await expect(output).toHaveText(PASSED_TESTS.join('\n'), { useInnerText: true });
  await passed.getByRole('button', { name: 'Show less' }).click();
  await expect(output).toHaveText(PASSED_TESTS.slice(-10).join('\n'), { useInnerText: true });

  // Its exit code is said apart, so the output is the 30 lines after it.
  const failed = evidence(page, FAILED);
  const failure = failed.getByRole('group', { name: 'Result' });
  await expect(failure).toHaveText(FAILED_TESTS.slice(-20).join('\n'), { useInnerText: true });
  await failed.getByRole('button', { name: 'Show 10 earlier lines' }).click();
  await expect(failure).toContainText('failing 1\n');

  const created = evidence(page, 'Create test_parser.py');
  const lines = created
    .getByRole('group', { name: 'Change to tests/test_parser.py' })
    .locator('code > span');
  await expect(lines).toHaveCount(12);
  await expect(lines.last()).toContainText('line 12');
  await created.getByRole('button', { name: 'Show all 30 lines' }).click();
  await expect(lines).toHaveCount(30);
  await created.getByRole('button', { name: 'Show less' }).click();
  await expect(lines).toHaveCount(12);

  const edits = evidence(page, 'Edit parser.py');
  await expect(edits.getByText('Edit 1 of 2', { exact: true })).toBeVisible();
  await expect(edits.getByText('Edit 2 of 2', { exact: true })).toHaveCount(0);
  await edits.getByRole('button', { name: 'Show the other edit' }).click();
  await expect(edits.getByText('Edit 2 of 2', { exact: true })).toBeVisible();
});

test('Open in Trajectory leads to the step of that call', async ({ page, request }) => {
  await open(page, request, FINISHED);
  await stepRow(page, FAILED).click();
  await page.getByRole('button', { name: `Open in Trajectory: ${FAILED}` }).click();
  const inspector = page.locator('#job-inspector-pane');
  await expect(inspector.getByRole('region', { name: 'Command' })).toContainText(
    '$ python3 -m pytest -v',
  );
  await expect(inspector).toContainText('2 failed, 5 passed in 0.40s');

  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
  const step = page.locator('[data-step-key][aria-current="true"]');
  await expect(step).toHaveCount(1);
  await expect(step).toContainText('Run the parser tests');
  await expect(step).toBeInViewport();
});

test('no level is wider than a phone', async ({ page, request }) => {
  const wide = 'x'.repeat(300);
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, request, [
    ...FINISHED.filter(({ id }) => id < 22),
    ...call(24, 'Bash', { command: `echo ${wide}`, description: `Print ${wide}` }, wide),
    ...call(26, 'Write', { file_path: `src/${wide}.py`, content: `${wide}\n` }, 'ok'),
    thought(28, wide),
    said(30, ANSWER),
  ]);
  for (const level of LEVELS) {
    await chooseLevel(page, level);
    if (level === 'Compact') await workLines(page).click();
    await expect(stepRows(page)).toHaveCount(STEPS.length + 2);
    await expectNoSidewaysOverflow(page);
  }
});

test('the keyboard opens and closes a row, and keeps its focus', async ({ page, request }) => {
  await open(page, request, FINISHED);
  const row = stepRow(page, 'Read parser.py');
  await row.focus();
  await page.keyboard.press('Tab');
  await expect(stepRow(page, 'Edit parser.py')).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(row).toBeFocused();

  await page.keyboard.press('Enter');
  await expect(row).toHaveAttribute('aria-expanded', 'true');
  await expect(row).toBeFocused();
  const opened = evidence(page, 'Read parser.py');
  await expect(opened).toBeVisible();
  expect(await opened.getAttribute('id')).toBe(await row.getAttribute('aria-controls'));
  // What it opened comes next.
  await page.keyboard.press('Tab');
  await expect(
    opened.getByRole('button', { name: 'Open in Trajectory: Read parser.py' }),
  ).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Space');
  await expect(row).toHaveAttribute('aria-expanded', 'false');
  await expect(opened).toBeHidden();
});

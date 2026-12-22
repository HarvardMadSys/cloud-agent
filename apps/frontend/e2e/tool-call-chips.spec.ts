import { type Locator, type Page } from '@playwright/test';
import { STANDARD_ACTIVITY, configure, noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// One run of twelve calls: it keeps the three that start subagents and its latest two in view, and
// folds the seven between.
const CALLS: { name: string; input: Record<string, unknown>; subject: string }[] = [
  ...['Review the backend changes', 'Review the frontend changes', 'Check the documentation'].map(
    (description) => ({
      name: 'Agent',
      input: { description, prompt: `${description}.`, run_in_background: true },
      subject: description,
    }),
  ),
  ...[
    'apps/frontend/src/components/features/agents/conversation/ChatMessages.tsx',
    'apps/frontend/src/components/features/agents/conversation/transcriptGeometry.ts',
  ].map((path) => ({ name: 'Read', input: { file_path: path }, subject: path })),
  {
    name: 'Grep',
    input: { pattern: 'flex-nowrap', path: 'apps/frontend/src' },
    subject: 'flex-nowrap in apps/frontend/src',
  },
  {
    name: 'Edit',
    input: { file_path: 'apps/frontend/e2e/service.mjs' },
    subject: 'apps/frontend/e2e/service.mjs',
  },
  ...[
    'npx vitest run src/components/features/agents/conversation',
    'git status --short',
    'npm run lint',
    'npm run type-check',
    'npm run format:check',
  ].map((command) => ({ name: 'Bash', input: { command }, subject: command })),
];

function summary({ name, subject }: (typeof CALLS)[number]) {
  return `${name}: ${subject}`;
}

async function expectChip(chip: Locator, call: (typeof CALLS)[number]) {
  await expect(chip).toContainText(`${call.name} ${call.subject}`);
  await expect(chip).toHaveAttribute('title', `${summary(call)} · Result received`);
}

function storedEvents(
  jobId: string,
  calls: { name: string; input: Record<string, unknown>; parent?: string }[] = CALLS,
) {
  return calls.map(({ name, input, parent }, index) => ({
    id: index + 1,
    attempt_id: 1,
    seq: index + 1,
    event_type: 'tool_use',
    payload: {
      id: `call_${index + 1}`,
      name,
      input,
      output: 'ok',
      native_tool_status: 'completed',
      ...(parent ? { parent_tool_use_id: parent } : {}),
    },
    created_at: '2026-10-17T00:00:00Z',
    job_id: jobId,
    turn_no: 1,
  }));
}

async function openRun(page: Page, wide: boolean): Promise<Locator> {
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
  const calls = page.getByRole('list', { name: 'Tool calls' });
  await expect(calls).toBeVisible();
  return calls;
}

async function expectEveryChipShown(page: Page, calls: Locator, count: number) {
  const chips = calls.getByRole('listitem');
  await expect(chips).toHaveCount(count);
  const list = await calls.boundingBox();
  if (!list) throw new Error('Not laid out: the list of tool calls');
  const window = page.viewportSize()!.width;
  for (const chip of await chips.all()) {
    await expect(chip).toBeVisible();
    const box = await chip.boundingBox();
    if (!box) throw new Error(`Not laid out: ${await chip.textContent()}`);
    expect(box.x).toBeGreaterThanOrEqual(list.x - 0.5);
    expect(box.x + box.width).toBeLessThanOrEqual(list.x + list.width + 0.5);
    expect(box.x + box.width).toBeLessThanOrEqual(window);
  }
  const overflow = await calls.evaluate((element) => element.scrollWidth - element.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    window,
  );
}

async function expectEveryAnchor(calls: Locator) {
  await expect(calls.locator('[data-block-key]')).toHaveCount(CALLS.length);
}

test.beforeEach(async ({ request, page }) => {
  await page.addInitScript(([key, level]) => localStorage.setItem(key, level), STANDARD_ACTIVITY);
  const config = { threadEvents: { source: storedEvents('source') } };
  await configure(request, config);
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

    test('a long run shows its subagents’ calls and latest two, and opens the rest in place', async ({
      page,
    }) => {
      const calls = await openRun(page, wide);
      await expectEveryChipShown(page, calls, 6);
      const chips = calls.getByRole('listitem');
      for (const [index, call] of [...CALLS.slice(0, 3), ...CALLS.slice(-2)].entries()) {
        await expectChip(chips.nth(index < 3 ? index : index + 1), call);
      }
      await expect(chips.nth(3)).toHaveText('+7 more');
      await expectEveryAnchor(calls);

      await chips.nth(3).getByRole('button', { name: '+7 more' }).click();

      await expectEveryChipShown(page, calls, CALLS.length + 1);
      for (const [index, call] of CALLS.entries()) {
        await expectChip(chips.nth(index), call);
      }
      await expect(chips.last()).toHaveText('Show fewer');
      await expectEveryAnchor(calls);
    });

    test('the run and its fold are reachable from the keyboard', async ({ page }) => {
      const calls = await openRun(page, wide);
      await calls.focus();
      await expect(calls).toBeFocused();

      const fold = calls.getByRole('button', { name: '+7 more' });
      await fold.focus();
      await page.keyboard.press('Enter');
      await expect(
        calls.getByRole('button', { name: `Inspect ${summary(CALLS[3])}`, exact: true }),
      ).toBeFocused();

      await calls.getByRole('button', { name: 'Show fewer' }).focus();
      await page.keyboard.press('Enter');
      await expect(fold).toBeFocused();
      await expectEveryChipShown(page, calls, 6);
    });
  });
}

/** The Detailed transcript, the one view that lists a run's calls under its chips. */
async function detailed(page: Page) {
  await page.getByRole('button', { name: /^Activity/ }).click();
  await page.getByRole('menuitemradio', { name: /^Detailed/ }).click();
  await expect(page.getByRole('menu')).toHaveCount(0);
}

test('on a phone the Detailed transcript’s toggle for the calls sits below the chips', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const calls = await openRun(page, false);
  await detailed(page);
  const toggle = page.getByRole('button', { name: 'Hide tool calls', exact: true });
  const list = await calls.boundingBox();
  const button = await toggle.boundingBox();
  if (!list || !button) throw new Error('Not laid out: the run of calls');
  expect(button.y).toBeGreaterThanOrEqual(list.y + list.height);
  expect(list.width).toBeGreaterThan(340);
});

test('in a wide column the Detailed transcript’s toggle for the calls follows the last chip', async ({
  page,
  request,
}) => {
  // Two short calls leave most of the row empty.
  const config = { threadEvents: { source: storedEvents('source', CALLS.slice(8, 10)) } };
  await configure(request, config);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/source');
  const calls = page.getByRole('list', { name: 'Tool calls' });
  await expect(calls.getByRole('listitem')).toHaveCount(2);
  await detailed(page);
  const last = await calls.getByRole('listitem').last().boundingBox();
  const button = await page
    .getByRole('button', { name: 'Hide tool calls', exact: true })
    .boundingBox();
  if (!last || !button) throw new Error('Not laid out: the run of calls');
  expect(button.x - (last.x + last.width)).toBeLessThanOrEqual(12);
  expect(button.x).toBeGreaterThan(last.x + last.width);
  expect(Math.abs(button.y + button.height / 2 - (last.y + last.height / 2))).toBeLessThan(4);
});

test('on a phone a subagent’s calls sit under the call that started it', async ({
  page,
  request,
}) => {
  const calls = [CALLS[0], ...CALLS.slice(3, 7).map((call) => ({ ...call, parent: 'call_1' }))];
  const config = { threadEvents: { source: storedEvents('source', calls) } };
  await configure(request, config);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/source');
  await expect(page.locator('#job-activity-window')).toHaveCount(0);

  const subagent = page.getByRole('group', { name: `Subagent: ${CALLS[0].subject}` });
  await expect(subagent.locator('[data-block-key]').first()).toContainText('4 calls');
  const run = subagent.getByRole('list', { name: 'Tool calls' });
  await expectEveryChipShown(page, run, 3);
  for (const [index, call] of calls.slice(-2).entries()) {
    await expectChip(run.getByRole('listitem').nth(index + 1), call);
  }
  await expect(subagent.locator('[data-block-key]')).toHaveCount(calls.length);
  const group = await subagent.boundingBox();
  if (!group) throw new Error('Not laid out: the subagent');
  expect(group.x + group.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  await expect(page.getByRole('list', { name: 'Tool calls' })).toHaveCount(1);
});

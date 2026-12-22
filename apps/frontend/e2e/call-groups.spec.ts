import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Only a browser lays out the step list, so where a group of repeated calls
// puts its line and its rows is measured here. One message that adds five
// to-dos is one line that says so; opened, its five calls hang under it.

const SUBJECTS = ['Read the logs', 'Write the parser', 'Add the tests', 'Run the tests', 'Report'];

function stored(id: number, eventType: string, payload: Record<string, unknown>) {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type: eventType,
    payload,
    created_at: `2026-10-17T00:00:${String(id).padStart(2, '0')}Z`,
    job_id: 'source',
    turn_no: 1,
  };
}

function storedEvents() {
  return [
    stored(1, 'message', { text: 'I will plan the work first.', usage_id: 'msg_1' }),
    ...SUBJECTS.flatMap((subject, index) => [
      stored(index * 2 + 2, 'tool_use', {
        id: `t${index + 1}`,
        name: 'Grep',
        input: { pattern: subject, path: 'src' },
        usage_id: 'msg_1',
      }),
      stored(index * 2 + 3, 'tool_result', {
        tool_use_id: `t${index + 1}`,
        content: `src/app.py:${index + 1}: ${subject}`,
      }),
    ]),
    stored(20, 'tool_use', {
      id: 'build',
      name: 'Bash',
      input: { command: 'make build', description: 'Build it' },
      usage_id: 'msg_2',
    }),
    stored(21, 'tool_result', { tool_use_id: 'build', content: 'built' }),
  ];
}

async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error('Not laid out');
  return found;
}

async function openTrajectory(page: Page) {
  await page.goto('/source');
  await page
    .getByRole('navigation', { name: 'Run views' })
    .getByRole('button', { name: 'trajectory' })
    .click();
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  const config = { threadEvents: { source: storedEvents() } };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

for (const width of [1440, 404]) {
  test(`five calls of one tool read as one line that opens to its rows, at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await openTrajectory(page);

    const group = page.locator('[data-call-group]');
    await expect(group).toHaveCount(1);
    await expect(group).toContainText('Grep');
    await expect(group).toContainText('5 calls');
    await expect(group).toHaveAttribute('aria-expanded', 'false');
    const calls = page.locator('[data-grouped] [data-step-key]');
    await expect(calls).toHaveCount(0);

    // The group's line is a row of the list: as tall, and its tool where a call's is.
    const single = page.locator('[data-step-key="tool:source:1:build"]');
    const line = await box(group);
    expect(line.height).toBeLessThanOrEqual((await box(single)).height + 0.5);
    const labelLeft = async (within: Locator) =>
      (await box(within.locator('.font-mono').first())).x;
    expect(await labelLeft(group)).toBeCloseTo(await labelLeft(single), 0);
    if (process.env.CALL_GROUP_SHOTS) {
      await page.screenshot({ path: `${process.env.CALL_GROUP_SHOTS}/group-folded-${width}.png` });
    }

    await group.click();
    await expect(group).toHaveAttribute('aria-expanded', 'true');
    await expect(calls).toHaveCount(5);
    // Opening does not move the line the reader clicked.
    expect((await box(group)).y).toBeCloseTo(line.y, 0);
    // Its calls are set in from it, under a guide line.
    expect((await box(calls.first())).x).toBeGreaterThan(line.x + 8);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
    if (process.env.CALL_GROUP_SHOTS) {
      await page.screenshot({ path: `${process.env.CALL_GROUP_SHOTS}/group-open-${width}.png` });
    }

    // A call inside opens in the detail panel as any other does.
    await calls.nth(2).click();
    await expect(calls.nth(2)).toHaveAttribute('aria-current', 'true');
    if (process.env.CALL_GROUP_SHOTS) {
      await page.screenshot({ path: `${process.env.CALL_GROUP_SHOTS}/group-step-${width}.png` });
    }
  });
}

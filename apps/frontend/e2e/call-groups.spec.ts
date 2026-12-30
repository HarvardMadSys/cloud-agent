import { type Locator } from '@playwright/test';
import { box, configure, noUnknownCalls, openTrajectory } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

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

test.beforeEach(async ({ request }) => {
  const config = { threadEvents: { source: storedEvents() } };
  await configure(request, config);
});
test.afterEach(noUnknownCalls);

for (const width of [1440, 404]) {
  test(`five calls of one tool read as one line that opens to its rows, at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await openTrajectory(page);

    const group = page.locator('[data-call-group]');
    await expect(group).toHaveCount(1);
    // On a phone it is on a page that slides in.
    await settled(page.locator('body'));
    await expect(group).toContainText('Grep');
    await expect(group).toContainText('5 calls');
    await expect(group).toHaveAttribute('aria-expanded', 'false');
    const calls = page.locator('[data-grouped] [data-step-key]');
    await expect(calls).toHaveCount(0);

    const single = page.locator('[data-step-key="tool:source:1:build"]');
    const line = await box(group);
    expect(line.height).toBeLessThanOrEqual((await box(single)).height + 0.5);
    const labelLeft = async (within: Locator) =>
      (await box(within.locator('.font-mono').first())).x;
    expect(await labelLeft(group)).toBeCloseTo(await labelLeft(single), 0);

    await group.click();
    await expect(group).toHaveAttribute('aria-expanded', 'true');
    await expect(calls).toHaveCount(5);
    expect((await box(group)).y).toBeCloseTo(line.y, 0);
    expect((await box(calls.first())).x).toBeGreaterThan(line.x + 8);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );

    await calls.nth(2).click();
    await expect(calls.nth(2)).toHaveAttribute('aria-current', 'true');
  });
}

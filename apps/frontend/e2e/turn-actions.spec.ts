import { type APIRequestContext, type Page } from '@playwright/test';
import { ago, configure, hold, noUnknownCalls, outlineGone } from './fixture';
import { expect, test } from './network-change';
import { at, attempt, text } from './turns';

const REPLY = 'The plots are in the workspace.';

test.afterEach(noUnknownCalls);

/** On a phone the button says how much changed. */
const CHANGES = /^(View changes|1 changed file)$/;

/** Opens a settled chat with changed files and a reply, and gives its row's actions. */
async function open(page: Page, request: APIRequestContext, job: object = {}) {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await page.route('**/tasks/source/artifacts/images**', (route) =>
    route.fulfill({ json: { images: [] } }),
  );
  await configure(request, {
    jobs: {
      source: {
        repo: ':temporary',
        current_attempt_id: 1,
        started_at: ago(60),
        finished_at: ago(5),
        ...job,
      },
    },
    changes: { source: [{ code: '??', path: 'plots/by-age.svg' }] },
    attempts: [attempt([text(REPLY, at(10))])],
  });
  await page.goto('/source');
  const row = page.locator('[data-block-key="source:footer"]');
  const actions = {
    changes: row.getByRole('button', { name: CHANGES }),
    download: row.getByRole('button', { name: 'Download workspace', exact: true }),
    copy: row.getByRole('button', { name: 'Copy message', exact: true }),
    fork: row.getByRole('button', { name: 'Fork from here', exact: true }),
    execution: row.getByRole('button', { name: 'View execution', exact: true }),
  };
  await expect(row.getByRole('button')).toHaveCount(Object.keys(actions).length);
  for (const action of Object.values(actions)) await expect(action).toBeVisible();
  return { row, actions };
}

interface Look {
  middle: number;
  height: number;
  ink: string;
  border: string;
  ground: string;
}

const looks = (page: Page) =>
  page.locator('[data-block-key="source:footer"] button').evaluateAll((buttons) =>
    buttons.map((button): Look => {
      const { top, height } = button.getBoundingClientRect();
      const style = getComputedStyle(button);
      return {
        middle: top + height / 2,
        height,
        ink: style.color,
        border: style.borderTopWidth,
        ground: style.backgroundColor,
      };
    }),
  );

/** Where the row's first ink is, from the left edge of the reply's text. */
const indent = (page: Page) =>
  page.getByText(REPLY).evaluate((reply) => {
    const button = document.querySelector('[data-block-key="source:footer"] button')!;
    const icon = button.querySelector('svg')?.getBoundingClientRect();
    const words = document.createRange();
    words.selectNodeContents(button);
    const left = icon?.width ? icon.left : words.getBoundingClientRect().left;
    return left - reply.getBoundingClientRect().left;
  });

/** Each of the row's buttons: its left and right edges. */
const edges = (page: Page) =>
  page
    .locator('[data-block-key="source:footer"] button')
    .evaluateAll((buttons) =>
      buttons
        .map((button) => button.getBoundingClientRect())
        .map(({ left, right }) => [left, right]),
    );

for (const width of [390, 1100]) {
  test(`at ${width}px preparing a download moves nothing in the row, and shows a spinner`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 800 });
    const { row, actions } = await open(page, request);
    hold(page, (url) => url.pathname.endsWith('/workspace/archive'));
    const before = await edges(page);
    await actions.download.click();
    const preparing = row.getByRole('button', { name: 'Preparing download…', exact: true });
    await expect(preparing).toBeDisabled();
    await expect(preparing.locator('.animate-spin')).toBeVisible();
    expect(await edges(page)).toEqual(before);
  });
}

test('a turn’s actions are one line in one ink, with no border or ground until the pointer is on one', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1100, height: 800 });
  const { actions } = await open(page, request);
  const all = await looks(page);
  for (const look of all) expect(look).toEqual(all[0]);
  expect(all[0]).toMatchObject({ height: 28, border: '0px', ground: 'rgba(0, 0, 0, 0)' });
  // The icon's box is 2px left of the text, since its drawing starts 2px inside it.
  expect(Math.abs((await indent(page)) + 2)).toBeLessThan(1);

  await actions.copy.hover();
  // Not in the accessibility tree, since it is the button's own name.
  await expect(page.locator('[role="tooltip"]:visible')).toHaveText('Copy message');
  await expect.poll(async () => (await looks(page))[2].ink).not.toBe(all[0].ink);
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('a turn’s actions keep to one line, each with a finger’s room', async ({
    page,
    request,
  }) => {
    const { row } = await open(page, request);
    const all = await looks(page);
    for (const look of all) expect(look).toEqual(all[0]);
    expect(all[0].height).toBe(44);
    for (const width of await row
      .getByRole('button')
      .evaluateAll((buttons) => buttons.map((button) => button.getBoundingClientRect().width)))
      expect(width).toBeGreaterThanOrEqual(44);
    // None reaches into its neighbour's room.
    const sides = await edges(page);
    for (const [index, [left]] of sides.entries())
      if (index > 0) expect(left).toBeGreaterThanOrEqual(sides[index - 1][1] - 0.01);
    // The row is no taller for it.
    expect((await row.boundingBox())!.height).toBe(28);
    // The ground of the first starts where the text does.
    expect(Math.abs(await indent(page))).toBeLessThan(1);
  });

  test('a tap on a Fork from here that is unavailable says why', async ({ page, request }) => {
    const { actions } = await open(page, request, {
      native_fork_available: false,
      native_fork_unavailable: 'forking',
    });
    await expect(actions.fork).toHaveAttribute('aria-disabled', 'true');
    await outlineGone(page);
    // Playwright waits for an enabled button before it taps one.
    await actions.fork.tap({ force: true });
    const reason = page.getByRole('tooltip');
    await expect(reason).toHaveText('A fork of this task is being created. Wait for it to finish.');
    await page.getByText(REPLY).tap();
    await expect(reason).toHaveCount(0);
  });
});

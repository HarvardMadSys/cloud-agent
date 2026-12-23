import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import {
  ONE_ROW_FITS_REM,
  ONE_ROW_FROM_REM,
  TITLE_LEAST_REM,
} from '../src/components/features/agents/job-detail/useHeaderRows';
import { box, configure, emit, event, messageBox, pill, taskHeader } from './fixture';
import { expect, test } from './network-change';

function requestOf(id: number, tokens: number) {
  return event(id, 'raw', {
    protocol: 'codex-app-server',
    notification: {
      method: 'thread/tokenUsage/updated',
      params: {
        tokenUsage: {
          total: { inputTokens: tokens },
          last: { inputTokens: tokens, cachedInputTokens: 0, outputTokens: 1 },
          modelContextWindow: 200_000,
        },
      },
    },
  });
}

const PREFIX = event(3, 'lifecycle', {
  phase: 'request_prefix',
  prefix: { tools: { count: 34, chars: 83_600, ascii: 83_600, cjk: 0 } },
});

async function run(request: APIRequestContext, events: unknown[] = []) {
  const config = {
    jobs: {
      source: {
        state: 'running',
        conversation_state: 'running',
        current_attempt_id: 1,
        started_at: new Date(Date.now() - 60_000).toISOString(),
        title:
          'Build the log analyzer and its tests, then write the summary table of every service',
      },
    },
    threadEvents: { source: [event(1, 'lifecycle', { phase: 'started' }), ...events] },
  };
  await configure(request, config);
}

/** An event sent before the page follows the run never reaches it. */
async function streaming(request: APIRequestContext) {
  await expect
    .poll(async () => (await emit(request, { job: 'source' })).streams)
    .toBeGreaterThan(0);
}

async function mcpServer(page: Page) {
  let enabled = true;
  await page.route('**/api/v1/agent/mcp/threads/**', async (route) => {
    if (route.request().method() !== 'GET') enabled = false;
    const binding = {
      connection_id: 1,
      connection_label: 'Notion',
      alias: 'notion',
      location: 'remote',
      enabled,
      selection_pending: false,
      available: true,
      error: null,
      capabilities: [],
      tools: {},
      resources: {},
      prompts: {},
    };
    await route.fulfill({ json: { bindings: [binding] } });
  });
}

const meter = (page: Page) => page.getByRole('button', { name: /^Latest request: / });
const line = (page: Page) => page.getByRole('list', { name: 'Selected for this message' });

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
});

// `shows` is what the meter's place has room for: the share, the size too, or the window and the
// word as well.
for (const { width, rows, shows } of [
  { width: 1720, rows: 'one', shows: 'all' },
  { width: 1620, rows: 'one', shows: 'size' },
  { width: 1512, rows: 'one', shows: 'share' },
  { width: 1460, rows: 'two', shows: 'all' },
  { width: 1084, rows: 'two', shows: 'all' },
  { width: 404, rows: 'two', shows: 'size' },
]) {
  test(`at ${width}px the meter fills its kept place and follows the run`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width, height: 685 });
    const contextReads: string[] = [];
    page.on('request', (sent) => {
      if (sent.url().includes('/thread/context')) contextReads.push(sent.url());
    });
    await run(request);
    await page.goto('/source');
    await expect(pill(page)).toBeVisible();
    await expect(meter(page)).toHaveCount(0);
    const header = taskHeader(page);
    const title = page.getByRole('heading', { level: 1 });
    await streaming(request);
    await expect(header).toHaveAttribute('data-rows', rows);
    const before = [await box(header), await box(title), await box(pill(page))];

    let id = 10;
    for (const [tokens, share, word] of [
      [38_800, '19%', null],
      [148_000, '74%', 'High'],
      [188_800, '94%', 'Nearly full'],
    ] as const) {
      id += 1;
      const data = { job: 'source', events: [requestOf(id, tokens)] };
      await emit(request, data);
      const size = `${tokens / 1000}K`;
      await expect(meter(page)).toHaveAccessibleName(
        `Latest request: ${size} of a 200K token window, ${share}${word ? `. ${word}` : ''}`,
      );
      await expect(meter(page).getByText(size)).toBeVisible({ visible: shows !== 'share' });
      await expect(meter(page).getByText(share)).toBeVisible();
      await expect(meter(page).getByText('/ 200K')).toBeVisible({ visible: shows === 'all' });
      if (word) {
        await expect(meter(page).getByText(word)).toBeVisible({ visible: shows === 'all' });
        await expect(meter(page).locator('svg')).toBeVisible({ visible: shows !== 'all' });
      }
      await expect(header).toHaveAttribute('data-rows', rows);
      expect([await box(header), await box(title), await box(pill(page))]).toEqual(before);
      const place = await box(meter(page));
      expect(place.x).toBeGreaterThanOrEqual(before[1].x + before[1].width);
      expect(place.x + place.width).toBeLessThanOrEqual(before[2].x);
    }

    // A request whose size was not reported: a dash where the words do not fit.
    await emit(request, { job: 'source', events: [requestOf(id + 1, 0)] });
    await expect(meter(page)).toHaveAccessibleName(
      'Latest request: size not reported, in a 200K token window',
    );
    const words = meter(page).getByText('Not reported');
    await expect(words).toBeVisible({ visible: shows !== 'share' });
    await expect(meter(page).getByText('—')).toBeVisible({ visible: shows === 'share' });
    await expect(meter(page).getByText('/ 200K')).toBeVisible({ visible: shows === 'all' });
    expect([await box(header), await box(title), await box(pill(page))]).toEqual(before);
    const place = await box(meter(page));
    expect(place.x).toBeGreaterThanOrEqual(before[1].x + before[1].width);
    expect(place.x + place.width).toBeLessThanOrEqual(before[2].x);
    expect(contextReads).toEqual([]);
  });
}

async function busiest(request: APIRequestContext) {
  const subagents = Array.from({ length: 12 }, (_, index) =>
    event(10 + index, 'tool_use', {
      id: `agent_${index}`,
      name: 'Agent',
      input: { description: `Look ${index}`, subagent_type: 'Explore', prompt: 'Look.' },
    }),
  );
  const todos = [{ content: 'Fix it', status: 'pending', activeForm: 'Fixing it' }];
  await run(request, [
    event(3, 'tool_use', { id: 'call_1', name: 'TodoWrite', input: { todos } }),
    ...subagents,
  ]);
  const config = {
    jobs: {
      parent: { title: 'Parent conversation' },
      source: { forked_from_job_id: 'parent', fork_anchor_job_id: 'parent' },
    },
    changes: { source: [{ code: 'M', path: 'src/app.ts' }] },
  };
  await configure(request, config);
}

async function listAt(page: Page, width: number) {
  await page.addInitScript(
    (value) => localStorage.setItem('agents.sidebar.width', value),
    String(width),
  );
}

async function everyControlShows(header: Locator) {
  await expect(header.locator('button[aria-controls="job-subagent-pane"]')).toHaveText('12');
  await expect(header.locator('button[aria-controls="job-activity-window"]')).toBeVisible();
  await expect(header.getByRole('note')).toBeVisible();
  await expect(header.locator('.agent-conversation-slot[data-shown="true"]')).toHaveCount(5);
}

async function resizeTo(page: Page, element: Locator, target: number) {
  const inside = () =>
    element.evaluate((node) => {
      const { paddingLeft, paddingRight } = getComputedStyle(node);
      return node.clientWidth - parseFloat(paddingLeft) - parseFloat(paddingRight);
    });
  const viewport = page.viewportSize()!;
  const width = Math.round(viewport.width + target - (await inside()));
  await page.setViewportSize({ ...viewport, width });
  await expect.poll(inside).toBe(target);
}

// A pixel over and under each step, since the controls end on a fraction of one. The title keeps
// the 10rem below which the header would take two rows.
for (const locale of ['en', 'zh-CN']) {
  test(`in ${locale} the meter never costs the header its one row or the title its 10rem`, async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 2200, height: 685 });
    await page.addInitScript((value) => localStorage.setItem('agents.locale', value), locale);
    await listAt(page, 520);
    await busiest(request);
    await page.goto('/source');
    const header = taskHeader(page);
    const title = page.getByRole('heading', { level: 1 });
    await everyControlShows(header);
    await expect(header).toHaveAttribute('data-rows', 'one');
    await streaming(request);

    const rem = 16;
    const room = header.locator('.agent-conversation-context');
    const place = header.locator('.agent-conversation-meter');
    await resizeTo(page, header, ONE_ROW_FITS_REM * rem);
    const least = (await box(room)).width;
    const steps = [42.5 * rem, 36 * rem, 32.5 * rem]
      .flatMap((step) => [step + 1, step - 1])
      .filter((width) => width > least);
    if (locale === 'en') expect(steps).toHaveLength(6);
    const titles: number[] = [];
    for (const width of steps) {
      await resizeTo(page, room, width);
      titles.push((await box(title)).width);
    }
    await resizeTo(page, header, ONE_ROW_FITS_REM * rem);
    await expect(header).toHaveAttribute('data-rows', 'one');
    titles.push((await box(title)).width);
    expect(Math.min(...titles)).toBeGreaterThanOrEqual(TITLE_LEAST_REM * rem);

    const data = { job: 'source', events: [requestOf(41, 188_800)] };
    await emit(request, data);
    await expect(place).toHaveAttribute('data-shown', 'true');
    for (const [index, width] of steps.entries()) {
      await resizeTo(page, room, width);
      const shows = {
        '188.8K': width >= 36 * rem,
        '/ 200K': width >= 42.5 * rem,
        '94%': width >= 32.5 * rem,
      };
      for (const [part, visible] of Object.entries(shows)) {
        const text = place.locator('button').getByText(part, { exact: true });
        await expect(text).toBeVisible({ visible });
      }
      expect((await box(title)).width).toBe(titles[index]);
      expect(await header.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
    }
    await resizeTo(page, header, ONE_ROW_FITS_REM * rem);
    await expect(header).toHaveAttribute('data-rows', 'one');
    expect((await box(title)).width).toBe(titles.at(-1));
    await resizeTo(page, header, ONE_ROW_FITS_REM * rem - 1);
    await expect(header).toHaveAttribute('data-rows', 'two');
    await resizeTo(page, header, ONE_ROW_FROM_REM * rem);
    await expect(header).toHaveAttribute('data-rows', 'one');
    await expect(place.locator('button').getByText('94%', { exact: true })).toBeVisible();
  });
}

test('in a 1460px window beside the widest task list the header has the meter and its title', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1460, height: 685 });
  await listAt(page, 520);
  await busiest(request);
  await page.goto('/source');
  const header = taskHeader(page);
  await everyControlShows(header);
  await streaming(request);
  await expect(header).toHaveAttribute('data-rows', 'two');
  const data = { job: 'source', events: [requestOf(41, 188_800)] };
  await emit(request, data);
  await expect(meter(page).getByText('/ 200K')).toBeVisible();
  await expect(header).toHaveAttribute('data-rows', 'two');
  const title = await box(page.getByRole('heading', { level: 1 }));
  expect(title.width).toBeGreaterThanOrEqual(TITLE_LEAST_REM * 16);
});

test('at 320px the header leaves the meter out and the title keeps its room', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 320, height: 685 });
  await run(request);
  await page.goto('/source');
  await expect(pill(page)).toBeVisible();
  const header = taskHeader(page);
  const title = page.getByRole('heading', { level: 1 });
  await streaming(request);
  const before = [await box(header), await box(title), await box(pill(page))];
  expect(before[1].width).toBeGreaterThan(110);
  const data = { job: 'source', events: [requestOf(11, 188_800)] };
  await emit(request, data);
  const place = page.locator('.agent-conversation-meter');
  await expect(place).toHaveAttribute('data-shown', 'true');
  await expect(place).toBeHidden();
  expect([await box(header), await box(title), await box(pill(page))]).toEqual(before);
});

test.describe('in a 1084x685 window', () => {
  test.use({ viewport: { width: 1084, height: 685 } });

  test('the meter opens the Context tab', async ({ page, request }) => {
    await run(request, [requestOf(4, 38_800)]);
    await page.route('**/thread/context', (route) => route.fulfill({ status: 404, json: {} }));
    await page.route('**/thread/stats', (route) => route.fulfill({ status: 404, json: {} }));
    await page.goto('/source');
    await meter(page).click();
    const views = page.getByRole('navigation', { name: 'Run views' });
    await expect(views.getByRole('button', { name: 'context' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  test('the composer’s line is one row, and none while it rests on Trajectory', async ({
    page,
    request,
  }) => {
    await run(request, [PREFIX, requestOf(4, 38_800)]);
    const composer = messageBox(page);
    const trajectory = page
      .getByRole('navigation', { name: 'Run views' })
      .getByRole('button', { name: 'trajectory' });

    await page.goto('/source');
    await expect(line(page)).toHaveCount(0);
    await trajectory.click();
    const resting = (await box(composer)).height;

    await mcpServer(page);
    await page.goto('/source');
    await expect(line(page).getByRole('listitem')).toHaveText([
      /^MCP\s*Notion/,
      /^Tool schemas\s*20\.9K$/,
    ]);
    expect((await box(line(page))).height).toBeLessThanOrEqual(34);
    await trajectory.click();
    await expect(line(page)).toBeHidden();
    expect((await box(composer)).height).toBe(resting);

    await composer.locator('textarea').click();
    await line(page).getByRole('button', { name: 'Remove Notion' }).click();
    await expect(line(page)).toHaveCount(0);
    await expect(composer.locator('textarea')).toBeFocused();
  });

  test('a new task lists what was added to it, and nothing before that', async ({ page }) => {
    const connection = {
      id: 1,
      label: 'Notion',
      enabled: true,
      status: 'ready',
      error_kind: 'none',
      tool_count: 1,
      location: 'remote',
    };
    await page.route('**/api/v1/agent/mcp/connections', (route) =>
      route.fulfill({ json: { connections: [connection] } }),
    );
    await page.route('**/api/v1/agent/mcp/connections/1/capabilities', (route) =>
      route.fulfill({ json: [{ kind: 'tool', name: 'search' }] }),
    );
    await page.goto('/?repo=fixture%2Frepository');
    const message = page.locator('.ui-composer textarea');
    await message.fill('Summarize the design notes');
    await expect(line(page)).toHaveCount(0);
    // The text's place in the box: the page may move the box as it grows.
    const inBox = async () => {
      const [text, frame] = [await box(message), await box(messageBox(page))];
      return { ...text, y: text.y - frame.y };
    };
    const typed = await inBox();

    await page.getByRole('button', { name: 'Add to message' }).click();
    await page.getByRole('menuitem', { name: /MCP servers/ }).click();
    await page.getByRole('switch', { name: /Notion/ }).click();
    await expect(line(page)).toContainText('Notion');
    await page.keyboard.press('Escape');
    await page.keyboard.press('Escape');
    await expect(line(page).getByRole('listitem')).toHaveText([/^MCP\s*Notion/]);
    expect((await box(line(page))).height).toBeLessThanOrEqual(34);
    expect(await inBox()).toEqual(typed);
    const text = await box(message);
    expect((await box(line(page))).y).toBeGreaterThanOrEqual(text.y + text.height);

    await line(page).getByRole('button', { name: 'Remove Notion' }).click();
    await expect(line(page)).toHaveCount(0);
    await expect(message).toBeFocused();
  });
});

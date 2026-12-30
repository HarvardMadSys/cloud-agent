import { type Page } from '@playwright/test';
import { configure, noUnknownCalls, openView } from './fixture';
import { expectSlides, settled } from './motion';
import { expect, test } from './network-change';

function contextView() {
  const sizes = [42_000, 88_000, 121_000, 150_000];
  const requests = sizes.map((prompt_tokens, index) => ({
    index,
    job_id: 'source',
    turn_no: 1,
    attempt_id: 1,
    seq: index + 1,
    event_id: 100 + index,
    at: null,
    prompt_tokens,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    uncached_input_tokens: prompt_tokens,
    output_tokens: 900,
    context_window: 200_000,
    model: 'fixture-model',
    delta_tokens: null,
    after_compaction: false,
    categories: [4000 * (index + 1), 30_000 * (index + 1)],
    step_ms: 4000,
    usage_id: `r${index}`,
  }));
  return {
    thread_id: 'thread-source',
    generated_at: '2026-10-17T00:00:00Z',
    latest: { point: requests[3], compacted_after: false, turn_active: false },
    peak: requests[3],
    turns: [],
    requests,
    compactions: [],
    coverage: {
      attempts_observed: 1,
      main_requests: 4,
      subagent_requests: 0,
    },
    events: [],
    event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
    events_omitted: 0,
    event_capabilities: [],
    category_keys: ['user', 'tool_results'],
    tokens: {
      recorded: [],
      recorded_total: 0,
      not_recorded: ['system_prompt', 'tool_schemas'],
      turns_read: 1,
      turns: 1,
      truncated: false,
    },
  };
}

async function routeContext(page: Page) {
  await page.route('**/api/v1/agent/jobs/source/thread/context**', (route) =>
    new URL(route.request().url()).pathname.endsWith('/thread/context')
      ? route.fulfill({ json: contextView() })
      : route.fulfill({ status: 404, json: { detail: 'Not in this fixture' } }),
  );
  await page.route('**/api/v1/agent/jobs/source/thread/files**', (route) =>
    route.fulfill({ status: 404, json: { detail: 'Not in this fixture' } }),
  );
}

const TIMING = {
  active_ms: 10_000,
  totals: { reasoning: 0, text: 0, toolarg: 0, tools: 4000, unsplit: 6000 },
  executions: 1,
  tool_calls: 1,
  tool_calls_unpaired: 0,
  blocks: {},
  segments: [
    { kind: 'unsplit', start_ms: 0, end_ms: 6000 },
    { kind: 'tools', start_ms: 6000, end_ms: 10_000 },
  ],
  segments_merged: false,
};

async function routeRunTiming(page: Page) {
  await page.route('**/api/v1/agent/jobs/source/thread/context/timing**', (route) =>
    route.fulfill({ json: TIMING }),
  );
  await page.route('**/api/v1/agent/jobs/trajectory-telemetry', (route) =>
    route.fulfill({
      json: {
        jobs: [
          {
            job_id: 'source',
            attempts: [
              {
                attempt_id: 1,
                attempt_no: 1,
                status: 'finished',
                continuity_mode: null,
                context_status: null,
                duration_ms: 100_000,
                tool_time_ms: 4000,
                tool_timing_exact: true,
              },
            ],
          },
        ],
      },
    }),
  );
}

const EVENTS = [
  ['tool_use', { id: 'call-1', name: 'Bash', input: { command: 'make' } }],
  ['tool_result', { tool_use_id: 'call-1', content: 'built' }],
  ['message', { text: 'The build passes.', usage_id: 'm1' }],
].map(([event_type, payload], index) => ({
  id: index + 1,
  seq: index + 1,
  attempt_id: 1,
  job_id: 'source',
  turn_no: 1,
  event_type,
  payload,
  created_at: '2026-10-17T00:00:10.000Z',
}));

const ATTACHMENTS = [
  { id: 'a1', path: 'design-notes.md', size_bytes: 2048, content_type: 'text/markdown' },
  { id: 'a2', path: 'screens/home.png', size_bytes: 180_000, content_type: 'image/png' },
  { id: 'a3', path: 'screens/settings.png', size_bytes: 150_000, content_type: 'image/png' },
];

test.beforeEach(async ({ request }) => {
  const config = { jobs: { source: { attachments: ATTACHMENTS, attachment_count: 3 } } };
  await configure(request, config);
});
test.afterEach(noUnknownCalls);

for (const { screen, width } of [
  { screen: 'a laptop', width: 1046 },
  { screen: 'a phone', width: 404 },
]) {
  test.describe(`on ${screen}`, () => {
    test.use({ viewport: { width, height: 685 } });

    test('a sent prompt names its files over its bubble, inside the Chat column', async ({
      page,
    }) => {
      await page.goto('/source');
      const chips = page.getByRole('list', { name: 'Attached files' }).getByRole('listitem');
      await expect(chips).toHaveCount(2);
      await expect(chips.nth(0)).toHaveText(/design-notes\.md\s*2 KB/);
      await expect(chips.nth(1)).toHaveText(/screens\/\s*2 files/);
      await expect(chips.nth(1)).toHaveAttribute('title', 'In the sandbox at /uploads/screens/');
      for (const chip of await chips.all()) {
        await expect(chip).toBeInViewport({ ratio: 1 });
      }
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
        ),
      ).toBeLessThanOrEqual(0);
    });

    test('the trend keeps its closer views behind Advanced', async ({ page }) => {
      await routeContext(page);
      await page.goto('/source?view=context');
      const trend = page
        .getByRole('heading', { name: 'Context trend' })
        .locator('xpath=ancestor::section[1]');
      const advanced = trend.getByRole('button', { name: 'Advanced' });
      await expect(advanced).toHaveAttribute('aria-expanded', 'false');
      for (const name of ['Delta', 'DNA', 'Adaptive']) {
        await expect(trend.getByRole('button', { name })).toBeHidden();
      }
      await advanced.click();
      await expect(advanced).toHaveAttribute('aria-expanded', 'true');
      for (const name of ['Delta', 'DNA', 'Adaptive']) {
        await expect(trend.getByRole('button', { name })).toBeVisible();
      }
      await expect(
        page.getByText(/^75% of the window used; compaction may follow\./),
      ).toBeVisible();
      await expect(trend.getByTestId('trend-axis')).toContainText('200K');
      await expect(trend.getByTestId('trend-window').locator('line')).toHaveCount(1);
      await expect(trend.getByTestId('trend-gap').locator('polygon')).not.toHaveCount(0);
    });

    test('the notes behind a card’s (i) open by key and stay inside the page', async ({ page }) => {
      await routeContext(page);
      await page.goto('/source?view=context');
      const button = page.getByRole('button', { name: 'About What the agent sees now' });
      await button.focus();
      await page.keyboard.press('Enter');
      const notes = page.getByRole('dialog', { name: 'About What the agent sees now' });
      await expect(notes).toBeFocused();
      await expect(notes).toBeInViewport({ ratio: 1 });
      await expect(notes).toContainText('75% of the reported window is in use.');
      await page.keyboard.press('Escape');
      await expect(notes).toHaveCount(0);
      await expect(button).toBeFocused();
    });

    test('Diagnostics is folded, and keeps the reader’s choice', async ({ page }) => {
      await routeContext(page);
      await page.goto('/source?view=context');
      const fold = page.getByRole('button', { name: /Diagnostics/ });
      const events = page.getByRole('heading', { name: 'Context events' });
      await expect(fold).toHaveAttribute('aria-expanded', 'false');
      await expect(events).toHaveCount(0);
      await fold.click();
      await expect(events).toBeVisible();
      await page.reload();
      await expect(fold).toHaveAttribute('aria-expanded', 'true');
      await expect(events).toBeVisible();
    });

    test('the Timing stats bar shows the Trajectory’s Elapsed, and what the spans leave out', async ({
      page,
      request,
    }) => {
      const config = { threadEvents: { source: EVENTS } };
      await configure(request, config);
      await routeContext(page);
      await routeRunTiming(page);
      await page.goto('/source?view=context');
      const timing = page
        .getByRole('heading', { name: 'Timing stats' })
        .locator('xpath=ancestor::section[1]');
      const centre = timing.locator('[title^="From each run’s start"]');
      await expect(centre).toContainText('1m 40s');
      await expect(centre).toContainText('elapsed');
      const overhead = timing.getByRole('listitem').filter({ hasText: 'Start-up and wrap-up' });
      await expect(overhead).toContainText('1m 30s');
      await expect(overhead).toContainText('90%');
      await expect(timing.getByText(/active/i)).toHaveCount(0);

      await openView(page, 'trajectory');
      const strip = page.getByTestId('trajectory-overview-strip');
      await expect(strip.getByRole('definition')).toHaveText('1m 40s');
      await expect(strip.locator('[title^="Elapsed: 1m 40s"]')).toHaveAttribute(
        'title',
        /Using tools 4s · Other work 1m 36s/,
      );
    });
  });
}

test.describe('on a touch screen', () => {
  test.use({ viewport: { width: 404, height: 685 }, hasTouch: true, isMobile: true });

  test('a tap opens a card’s notes, and a tap outside closes them', async ({ page }) => {
    await routeContext(page);
    await page.goto('/source?view=context');
    const button = page.getByRole('button', { name: 'About What the agent sees now' });
    await expect(button).toBeVisible();
    // On a phone the view slides in as a page, and on its way the box is a fraction smaller.
    await settled(page.locator('body'));
    const box = (await button.boundingBox())!;
    // Whole pixels: a place between two of them leaves the size a hair short.
    expect(Math.round(Math.min(box.width, box.height))).toBeGreaterThanOrEqual(44);
    await button.tap();
    const notes = page.getByRole('dialog', { name: 'About What the agent sees now' });
    await expect(notes).toBeInViewport({ ratio: 1 });
    await page.getByRole('heading', { name: 'What the agent sees now' }).tap();
    await expect(notes).toHaveCount(0);
  });
});

for (const reducedMotion of ['no-preference', 'reduce'] as const) {
  test(`the sections fade in once when they are read, motion: ${reducedMotion}`, async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion });
    await page.addInitScript(() => {
      const faded: { delay: number; duration: number }[] = [];
      Object.assign(window, { faded });
      const animate = Element.prototype.animate;
      Element.prototype.animate = function (this: Element, frames, options) {
        if (this.hasAttribute('data-context-section')) {
          const { delay = 0, duration } = options as KeyframeAnimationOptions;
          faded.push({ delay, duration: Number(duration) });
        }
        return animate.call(this, frames, options);
      };
    });
    const faded = () =>
      page.evaluate(
        () => (window as unknown as { faded: { delay: number; duration: number }[] }).faded,
      );
    await routeContext(page);
    let reads = 0;
    // The view fades in what comes after it. Its own first request says that it is there.
    const viewThere = page.waitForRequest(/\/thread\/stats$/);
    await page.route(/\/thread\/context(\?|$)/, async (route) => {
      await viewThere;
      reads += 1;
      const view = contextView();
      return route.fulfill({ json: { ...view, latest: { ...view.latest, turn_active: true } } });
    });
    await page.goto('/source?view=context');
    await expect(page.getByRole('heading', { name: 'What the agent sees now' })).toBeVisible();
    const first = await faded();
    const readsAtFirst = reads;
    expect(first.length).toBeGreaterThan(2);
    const still = reducedMotion === 'reduce';
    expect(first.slice(0, 3).map(({ delay }) => delay)).toEqual(still ? [0, 0, 0] : [0, 30, 60]);
    expect(new Set(first.map(({ duration }) => duration))).toEqual(new Set([still ? 160 : 240]));

    // The next read of a turn that goes on is drawn over what is there.
    await expect.poll(() => reads, { timeout: 10_000 }).toBeGreaterThan(readsAtFirst);
    await page.evaluate(() => new Promise((done) => setTimeout(done, 100)));
    expect(await faded()).toHaveLength(first.length);
  });
}

/** The files a conversation touched, each with a few operations to open. */
async function routeFiles(page: Page, count: number) {
  await page.route('**/api/v1/agent/jobs/source/thread/files**', (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith('/operations')) {
      const operations = [1, 2, 3].map((event_id) => ({
        call_id: `call-${event_id}`,
        event_id,
        result_event_id: null,
        attempt_id: 1,
        attempt_no: 1,
        job_id: 'source',
        turn_no: 1,
        at: null,
        tool: 'Read',
        action: 'read',
        kind: 'read',
        status: 'succeeded',
        path: url.searchParams.get('path'),
        path_basis: 'absolute',
        added: null,
        removed: null,
        patch_index: null,
        patch_files: null,
        renamed_to: null,
        subagent: false,
        superseded: false,
        clipped: false,
      }));
      return route.fulfill({ json: { total: 3, operations, next_cursor: null } });
    }
    const files = Array.from({ length: count }, (_, index) => ({
      path: `/workspace/file-${index}.ts`,
      name: `file-${index}.ts`,
      type_label: 'TS',
      file_kind: 'code',
      reads: 3,
      writes: 0,
      searches: 0,
      images: 0,
      failed: 0,
      pending: 0,
      not_recorded: 0,
      added: 0,
      removed: 0,
      added_unknown_ops: 0,
      removed_unknown_ops: 0,
      last_at: null,
    }));
    return route.fulfill({
      json: {
        generated_at: '2026-10-17T00:00:00Z',
        totals: {
          files: count,
          added: 0,
          removed: 0,
          added_unknown_files: 0,
          removed_unknown_files: 0,
          unknown_path_operations: 0,
          search_unknown_scope: 0,
        },
        filter_counts: { all: count, read: count },
        coverage: { turns: 1, attempts: 1, events_scanned: 9, events_capped: false },
        files,
        next_cursor: null,
      },
    });
  });
}

test.describe('the files a conversation touched', () => {
  test.use({ viewport: { width: 1280, height: 1100 } });

  const files = (page: Page) => page.getByRole('list', { name: 'File activity' });
  const file = (page: Page, index: number) =>
    files(page)
      .getByRole('listitem')
      .filter({ hasText: `file-${index}.ts` });
  const openFiles = async (page: Page, count: number) => {
    await routeContext(page);
    await routeFiles(page, count);
    await page.goto('/source?view=context');
    await page.getByRole('button', { name: /Diagnostics/ }).click();
  };
  const press = async (page: Page, index: number) => {
    await file(page, index).getByRole('button').first().click();
    await expect(file(page, index).getByRole('button').first()).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  };

  test('an opened file moves the files under it, and what is under a list that grows', async ({
    page,
  }) => {
    await openFiles(page, 4);
    await expect(file(page, 3)).toBeVisible();
    await file(page, 3).evaluate((row) => row.scrollIntoView({ block: 'center' }));
    const under = files(page).locator('xpath=following-sibling::*[1]');
    await expectSlides(page, [file(page, 1), file(page, 3), under], () => press(page, 0));
  });

  test('the operations of an opened file move what is under it as they come', async ({ page }) => {
    await openFiles(page, 4);
    let answer = () => {};
    const asked = new Promise<void>((resolve) => (answer = resolve));
    await page.route('**/thread/files/operations**', async (route) => {
      await asked;
      return route.fallback();
    });
    await press(page, 0);
    await expect(file(page, 0).getByText('Loading…')).toBeVisible();
    await file(page, 3).evaluate((row) => row.scrollIntoView({ block: 'center' }));
    const under = files(page).locator('xpath=following-sibling::*[1]');
    await expectSlides(page, [file(page, 1), file(page, 3), under], async () => {
      answer();
      await expect(file(page, 0).getByRole('listitem')).toHaveCount(3);
    });
  });

  test('a list keeps its place as a file in it opens and closes', async ({ page }) => {
    await openFiles(page, 40);
    await expect(file(page, 0)).toBeVisible();
    await file(page, 20).scrollIntoViewIfNeeded();
    const place = () => files(page).evaluate((list) => list.scrollTop);
    const before = await place();
    expect(before).toBeGreaterThan(100);
    await press(page, 20);
    await settled(page.locator('body'));
    expect(await place()).toBe(before);
    await file(page, 20).getByRole('button').first().click();
    await expect(file(page, 20).getByRole('listitem')).toHaveCount(0);
    expect(await place()).toBe(before);
    await settled(page.locator('body'));
    expect(await place()).toBe(before);
  });
});

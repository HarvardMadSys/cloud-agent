import { type APIRequestContext, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Only a browser applies the stylesheet, so two things jsdom cannot see are
// measured here. The Context trend's closer views wait behind Advanced: the
// group is `hidden`, and a display class on it once overrode that and left
// them on screen. A sent prompt names the files it carried over its bubble,
// from the job the API returns, and the chips fit a laptop's and a phone's
// Chat column.

async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

/** Four requests of one conversation, the latest at 75% of a reported window. */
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
    capabilities: [],
    latest: { point: requests[3], window_share: 0.75, compacted_after: false, turn_active: false },
    peak: requests[3],
    turns: [],
    requests,
    compactions: [],
    largest_changes: [],
    coverage: {
      turns: 1,
      attempts: 1,
      attempts_observed: 1,
      main_requests: 4,
      subagent_requests: 0,
      compactions: 0,
      compactions_unknown_outcome: 0,
      points_omitted: 0,
      unparsed_raw: 0,
    },
    events: [],
    event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
    events_omitted: 0,
    event_capabilities: [],
    category_keys: ['user', 'tool_results'],
    tokens: {
      basis: 'chars_cjk_v1',
      recorded: [],
      recorded_total: 0,
      not_recorded: ['system_prompt', 'tool_schemas'],
      turns_read: 1,
      turns: 1,
      truncated: false,
      provider: {
        requests: 4,
        input_tokens: 401_000,
        cache_read_tokens: 0,
        cache_write_tokens: 0,
        output_tokens: 3600,
        output_unreported: 0,
        subagent_requests: 0,
        subagent_input_tokens: 0,
        subagent_output_tokens: 0,
        cache_hit: null,
      },
      reported_by: 'provider',
    },
  };
}

/** The Context view of `source`; what the trend does not need is not offered. */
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

const ATTACHMENTS = [
  { id: 'a1', path: 'design-notes.md', size_bytes: 2048, content_type: 'text/markdown' },
  { id: 'a2', path: 'screens/home.png', size_bytes: 180_000, content_type: 'image/png' },
  { id: 'a3', path: 'screens/settings.png', size_bytes: 150_000, content_type: 'image/png' },
];

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  const config = { jobs: { source: { attachments: ATTACHMENTS, attachment_count: 3 } } };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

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
      // One chip for the file and one for the folder of two screenshots.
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
      // The latest request is 75% of its window: the card warns of a compaction.
      await expect(page.getByText(/^75% of the reported window is in use\./)).toBeVisible();
    });
  });
}

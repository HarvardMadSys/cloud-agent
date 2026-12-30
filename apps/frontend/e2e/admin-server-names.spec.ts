import type { Page } from '@playwright/test';
import { answerTo } from './adminPages';
import { routeAdmin } from './adminTabFixtures';
import { expect, test } from './network-change';

const SHORT = 'oak-0001';
const USUAL = 'example-borealis';
const LONG = 'example-borealis-rack-1-north-side-gpu-7';
const NAMES = [SHORT, USUAL, LONG];

type Rows = Record<string, unknown>[];
const { sandboxes } = answerTo('sandboxes', 'many') as { sandboxes: Rows };

const measured = (cpu: number | null, memory: number | null) => ({
  cpu_usec: cpu,
  memory_peak_bytes: memory,
  state: 'final',
  observed_through_ms: 1_000,
  cpu: { status: cpu === null ? 'unavailable' : 'available', reason_codes: [] },
  memory: { status: memory === null ? 'unavailable' : 'available', reason_codes: [] },
  storage_io: { status: 'available', reason_codes: [] },
  attempts_measured: 1,
  attempts_total: 1,
});
const USED = [measured(null, 2 ** 30), measured(123_457_000_000, null), null];

const turn = (name: string, index: number) => ({
  id: `ajob_${name}`,
  title: `Task ${index}`,
  thread_id: `thread_${name}`,
  turn_no: 1,
  user_id: sandboxes[index].user_id,
  repo: null,
  project_name: null,
  project_repositories: [],
  runtime: 'claude-code',
  model: 'claude-sonnet-4-5-20250929',
  reasoning_effort: null,
  execution_profile: 'untrusted-kata-v1',
  state: 'running',
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
  hosts: [name],
  physical_hosts: [name],
  tool_calls: 12,
  resource_summary: USED[index],
});

async function serve(page: Page) {
  await routeAdmin(page);
  const rows = NAMES.map((host, index) => ({ ...sandboxes[index], id: `sbx-${index}`, host }));
  await page.route(/\/api\/admin\/agent\/sandboxes(\?.*)?$/, (route) =>
    route.fulfill({
      json: { ...(answerTo('sandboxes', 'few') as object), sandboxes: rows, total_count: 3 },
    }),
  );
  await page.route(/\/api\/admin\/agent\/runs\?/, (route) => {
    const query = new URL(route.request().url()).searchParams;
    const range = { since: query.get('since'), until: query.get('until') };
    return route.fulfill({ json: { runs: NAMES.map(turn), next_cursor: null, ...range } });
  });
}

/** Which names are shown whole. */
const shown = (page: Page) =>
  page.getByRole('table').evaluate((table, names) => {
    const all = [...table.querySelectorAll<HTMLElement>('[title]')];
    return names.map((name) => {
      const it = all.find((each) => each.textContent === name && each.offsetParent !== null);
      if (!it) return 'folded away';
      const whole = it.scrollWidth <= it.clientWidth && it.scrollHeight <= it.clientHeight;
      return whole ? 'whole' : 'cut';
    });
  }, NAMES);

/** On how many lines the text stands that a cell or one of its lines begins with. */
const linesOf = (page: Page, text: string) =>
  page
    .getByRole('table')
    .getByText(new RegExp(`^${text}`))
    .evaluate((it) => {
      const range = document.createRange();
      range.selectNodeContents(it.firstChild!);
      return new Set([...range.getClientRects()].map(({ top }) => Math.round(top))).size;
    });

for (const [list, path, folds] of [
  ['sandboxes', '/admin/sandboxes', false],
  ['turns', '/admin/activity?level=turns', true],
] as const)
  for (const width of [1440, 1280, 1024])
    test(`the list of ${list} shows a server by its whole name, ${width} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await serve(page);
      await page.goto(path);
      await expect(page.getByRole('row')).toHaveCount(NAMES.length + 1);
      const narrow = folds && width === 1024;
      expect(await shown(page)).toEqual(NAMES.map(() => (narrow ? 'folded away' : 'whole')));
      if (width === 1024) return;
      const user = page.getByRole('table').getByText('Researcher 0', { exact: true });
      expect(await user.evaluate((it) => it.scrollWidth <= it.clientWidth)).toBe(true);
    });

test('the list of turns has what a turn used on a line each', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await serve(page);
  await page.goto('/admin/activity?level=turns');
  await expect(page.getByRole('row')).toHaveCount(NAMES.length + 1);
  for (const text of ['CPU unavailable', '1 GiB', '123457 CPU-s'])
    expect(await linesOf(page, text), text).toBe(1);
});

test('a narrow list of sandboxes has the share of the memory without its bar', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await serve(page);
  await page.goto('/admin/sandboxes');
  await expect(page.getByRole('row')).toHaveCount(NAMES.length + 1);
  const memory = page.getByTitle(/iB of .*iB$/).first();
  const bar = memory.locator('[aria-hidden="true"]');
  await expect(bar).toBeVisible();
  await page.setViewportSize({ width: 1024, height: 900 });
  await expect(bar).toBeHidden();
  await expect(memory).toContainText('%');
});

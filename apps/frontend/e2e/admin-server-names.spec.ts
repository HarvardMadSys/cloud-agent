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
  resource_summary: null,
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

/** Which names are shown whole, and what each says when it is pointed at. */
const shown = (page: Page) =>
  page.getByRole('table').evaluate((table, names) => {
    const all = [...table.querySelectorAll<HTMLElement>('[title]')];
    return names.map((name) => {
      const it = all.find((each) => each.textContent === name && each.offsetParent !== null);
      if (!it) return 'folded away';
      if (!it.title.includes(name)) return 'without a title';
      const whole = it.scrollWidth <= it.clientWidth && it.scrollHeight <= it.clientHeight;
      return whole ? 'whole' : 'cut';
    });
  }, NAMES);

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
      const [short, usual, long] = await shown(page);
      const narrow = folds && width === 1024;
      expect([short, usual]).toEqual(Array(2).fill(narrow ? 'folded away' : 'whole'));
      expect(long).toMatch(narrow ? /folded away/ : /^(whole|cut)$/);
      if (width === 1024) return;
      const user = page.getByRole('table').getByText('Researcher 0', { exact: true });
      expect(await user.evaluate((it) => it.scrollWidth <= it.clientWidth)).toBe(true);
    });

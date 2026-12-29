import type { Page } from '@playwright/test';
import { answerTo } from './adminPages';
import { routeAdmin } from './adminTabFixtures';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// The page of the agents and their versions: which one new tasks start with, where it is, what is
// newer, and one change at a time, each asked about first.

const LONG = '2.1.10-beta.20261201.abcdef';
type Upgrades = { runtimes: Record<string, unknown>[]; registry_waiting_on: string[] };

const upgrades = () => answerTo('upgrades', 'many') as Upgrades;

/** An update of Claude Code as the control plane tells of it. */
function updating(over: Record<string, unknown>): Upgrades {
  const answer = upgrades();
  Object.assign(answer.runtimes[0], {
    latest_version: LONG,
    upgrade: {
      version: LONG,
      state: 'downloading',
      progress: 40,
      error: null,
      previous_version: null,
      activated_at: null,
      requested_at: null,
      kind: 'update',
      ...over,
    },
  });
  return answer;
}

/** Answers the updates with what `next` gives, and keeps what is sent. */
async function routeUpgrades(page: Page, next: () => Upgrades) {
  const sent: unknown[] = [];
  await page.route('**/api/admin/agent/runtime-upgrades', (route) => {
    if (route.request().method() === 'POST') sent.push(route.request().postDataJSON());
    return route.fulfill({ json: next() });
  });
  return sent;
}

const row = (page: Page, name: string) =>
  page.getByRole('row').filter({ has: page.getByRole('rowheader', { name }) });

test.beforeEach(async ({ page }) => {
  await routeAdmin(page);
});
test.afterEach(noUnknownCalls);

test('the address of the old settings tab opens the page', async ({ page }) => {
  await page.goto('/admin/settings?tab=versions#agent-version-codex');
  await expect(page).toHaveURL(/\/admin\/agents/);
  await expect(page.getByRole('heading', { name: 'Agents', level: 1 })).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'Codex version for new tasks' })).toBeFocused();
});

test('a search in Settings leads to the agent, and the page back to the registry', async ({
  page,
}) => {
  await page.goto('/admin/settings');
  await page.getByRole('searchbox', { name: 'Search settings' }).fill('codex');
  await page.getByRole('link', { name: 'Open Codex in Agents' }).click();
  await expect(page.getByRole('combobox', { name: 'Codex version for new tasks' })).toBeFocused();
  await expect(page.getByRole('link', { name: 'Package registry' })).toHaveAttribute(
    'href',
    '/admin/settings?tab=compute#application-setting-runtime_registry_url',
  );
});

test('an update is asked about, sent, and shown while it downloads', async ({ page }) => {
  let now = upgrades();
  const sent = await routeUpgrades(page, () => now);
  await page.goto('/admin/agents');
  await expect(row(page, 'Claude Code')).toContainText('All 8 online');
  await expect(row(page, 'Kilo Code')).toContainText('Not checked');
  await page.getByRole('button', { name: 'Update Claude Code to 2.1.9' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  now = updating({});
  await dialog.getByRole('button', { name: 'Update', exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(sent).toEqual([{ runtime: 'claude-code', version: '2.1.9' }]);
  await expect(page.getByRole('progressbar').locator('visible=true')).toHaveCount(1);
  await expect(
    page.getByRole('combobox', { name: 'Claude Code version for new tasks' }),
  ).toBeFocused();
});

test('the servers of an agent are listed one by one', async ({ page }) => {
  await page.goto('/admin/agents');
  await row(page, 'Codex')
    .getByRole('button', { name: /online/ })
    .click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('row')).toHaveCount(9);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
});

for (const width of [320, 390, 800, 1280])
  test(`nothing is cut off or scrolls sideways at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 760 });
    const states = [
      updating({}),
      updating({ state: 'failed', error: 'npm answered 503.' }),
      updating({
        state: 'active',
        previous_version: '2.1.0',
        activated_at: '2026-12-01T00:00:00Z',
      }),
    ];
    let now = states[0];
    await routeUpgrades(page, () => now);
    for (now of states) {
      await page.goto('/admin/agents');
      await expect(
        page.getByText(/Installing|failed|Go back/).locator('visible=true'),
      ).not.toHaveCount(0);
      const boxes = await page.locator('#agents-workspace').evaluate((main) => {
        const table = main.querySelector('table')!;
        const edge = table.parentElement!.getBoundingClientRect().right;
        const beyond = [...table.querySelectorAll('button, [role=combobox], [role=progressbar]')]
          .filter((part) => part.getBoundingClientRect().right > edge + 1)
          .map((part) => part.textContent);
        return { sideways: main.scrollWidth - main.clientWidth, beyond };
      });
      expect(boxes).toEqual({ sideways: 0, beyond: [] });
    }
  });

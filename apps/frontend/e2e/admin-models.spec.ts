import type { Page } from '@playwright/test';
import { answerTo } from './adminPages';
import { routeAdmin } from './adminTabFixtures';
import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

// The page of the model connections a deployment provides: what each offers, what it was used for,
// and one change at a time.

const CONNECTIONS = '**/api/admin/agent/operator-model-connections';
/** One word, which no line can break by itself. */
const WIDE = 'aNameThatIsWiderThanAPhone'.repeat(4);

type Connection = Record<string, unknown> & { model_notes: object };
type List = { connections: Connection[] };

const list = () => answerTo('modelConnections', 'few') as List;
const provider = (page: Page) => page.getByRole('region', { name: 'Provider 0', exact: true });

async function choose(page: Page, item: string) {
  await page.getByRole('button', { name: 'Actions for Provider 0' }).click();
  await page.getByRole('menuitem', { name: item }).click();
}

test.beforeEach(async ({ page }) => {
  await routeAdmin(page);
});
test.afterEach(noUnknownCalls);

test('the address of the old settings tab opens the page, which leads to its settings', async ({
  page,
}) => {
  await page.goto('/admin/settings?tab=models');
  await expect(page).toHaveURL(/\/admin\/models/);
  await expect(page.getByRole('heading', { name: 'Models', level: 1 })).toBeVisible();
  await page
    .locator('#agents-workspace header')
    .getByRole('link', { name: 'Settings', exact: true })
    .click();
  await expect(page.getByRole('tab', { name: 'Models' })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByText('Model sign-in setting 0')).toBeVisible();
  await expect(page.getByText('Bring your own subscription setting 0')).toBeVisible();
});

test('a search in Settings leads to the page', async ({ page }) => {
  await page.goto('/admin/settings');
  await page.getByRole('searchbox', { name: 'Search settings' }).fill('provided models');
  await page.getByRole('link', { name: 'Open Provided models in Models' }).click();
  await expect(page).toHaveURL(/\/admin\/models$/);
  await expect(provider(page)).toContainText('Estimated cost in the last 7 days: $48.20');
});

test('a connection is added: checked first, then listed switched off', async ({ page }) => {
  const [first] = list().connections;
  let answer!: () => void;
  const checked = new Promise<void>((resolve) => {
    answer = resolve;
  });
  const sent: unknown[] = [];
  await page.route(CONNECTIONS, async (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    sent.push(route.request().postDataJSON());
    await checked;
    return route.fulfill({
      status: 201,
      json: { ...first, id: 'oconn_new', name: 'New provider', enabled: false },
    });
  });
  await page.route(`${CONNECTIONS}/oconn_new/usage?*`, (route) =>
    route.fulfill({ json: { rows: [], truncated: false } }),
  );
  await page.goto('/admin/models');
  await expect(provider(page)).toBeVisible();
  await page.getByRole('button', { name: 'Add connection' }).click();
  const dialog = page.getByRole('dialog', { name: 'Add a model connection' });
  await expect(dialog.getByRole('textbox', { name: 'Name' })).toBeFocused();
  await dialog.getByRole('textbox', { name: 'Name' }).fill('New provider');
  await dialog.getByRole('textbox', { name: 'Base URL' }).fill('https://new.example.test/v1');
  await dialog.getByLabel('API key', { exact: true }).fill('sk-fixture');
  await dialog.getByRole('button', { name: 'Check and add' }).click();
  await expect(dialog.getByText(/^Reading its models and checking each one/)).toBeVisible();
  // Not lost to a stray key while the provider is asked.
  await page.keyboard.press('Escape');
  await expect(dialog).toBeVisible();
  answer();
  await expect(dialog).toHaveCount(0);
  const added = page.getByRole('region', { name: 'New provider', exact: true });
  await expect(added.getByText('Off', { exact: true })).toBeVisible();
  await expect(added).toContainText('Estimated cost in the last 7 days: $0.00');
  expect(sent).toEqual([
    { name: 'New provider', base_url: 'https://new.example.test/v1', api_key: 'sk-fixture' },
  ]);
});

test('a model is recommended by one press, and nothing moves', async ({ page }) => {
  const [first] = list().connections;
  const sent: unknown[] = [];
  await page.route(`${CONNECTIONS}/oconn_0/model-notes`, (route) => {
    const { notes } = route.request().postDataJSON() as { notes: object };
    sent.push(notes);
    return route.fulfill({ json: { ...first, model_notes: notes } });
  });
  await page.goto('/admin/models');
  await expect(provider(page)).toContainText('Estimated cost in the last 7 days: $48.20');
  const before = await provider(page).boundingBox();
  const small = page.getByRole('switch', { name: 'Recommend small-1' });
  await small.click();
  await expect(small).toBeChecked();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0]).toEqual({
    'large-1': { description: 'For long work', recommended: true },
    'small-1': { description: '', recommended: true },
  });
  await expect(small).toBeChecked();
  expect(await provider(page).boundingBox()).toEqual(before);
});

test('what a connection is doing takes the place of what it cost', async ({ page }) => {
  let answer!: () => void;
  const read = new Promise<void>((resolve) => {
    answer = resolve;
  });
  await page.route(`${CONNECTIONS}/oconn_0/refresh-models`, async (route) => {
    await read;
    return route.fulfill({ json: list().connections[0] });
  });
  await page.goto('/admin/models');
  await expect(provider(page)).toContainText('Estimated cost in the last 7 days: $48.20');
  const before = await provider(page).boundingBox();
  await choose(page, 'Read models again');
  await expect(provider(page)).toContainText('Reading its models…');
  await expect(provider(page)).not.toContainText('$48.20');
  expect(await provider(page).boundingBox()).toEqual(before);
  answer();
  await expect(provider(page)).toContainText('Estimated cost in the last 7 days: $48.20');
});

test('the usage opens with the week the page has read', async ({ page }) => {
  await page.goto('/admin/models');
  await expect(provider(page)).toContainText('Estimated cost in the last 7 days: $48.20');
  await page.getByRole('button', { name: 'Usage by day of Provider 0' }).click();
  const dialog = page.getByRole('dialog', { name: 'Usage by day of Provider 0' });
  await expect(dialog.getByText('$48.20')).toBeVisible();
  await expect(dialog.getByRole('row')).toHaveCount(3);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
});

for (const width of [390, 1440])
  test(`the usage of any range stays in its dialog at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    const day = (ago: number) => new Date(Date.now() - ago * 86_400_000).toISOString().slice(0, 10);
    await page.goto('/admin/models');
    await page.getByRole('button', { name: 'Usage by day of Provider 0' }).click();
    const dialog = page.getByRole('dialog');
    const show = dialog.getByRole('button', { name: 'Show usage' });
    for (const days of [7, 8, 14, 31, 92]) {
      await dialog.getByLabel('From (UTC day)').fill(day(days - 1));
      await expect(show).toBeEnabled();
      await show.click();
      await expect(dialog.getByTestId('cost-chart').locator('.group')).toHaveCount(days);
      const beyond = await dialog.getByTestId('cost-chart').evaluate((chart) => {
        const { left, right } = chart.getBoundingClientRect();
        return [...chart.querySelectorAll('*')].filter((part) => {
          const box = part.getBoundingClientRect();
          return box.left < left - 1 || box.right > right + 1;
        }).length;
      });
      expect(beyond).toBe(0);
      // Only the table scrolls sideways, in a box of its own.
      expect(
        await dialog.getByTestId('cost-chart').evaluate((chart) => {
          const over: number[] = [];
          for (let box = chart.parentElement; box; box = box.parentElement)
            over.push(box.scrollWidth - box.clientWidth);
          return Math.max(...over);
        }),
      ).toBe(0);
    }
  });

for (const width of [320, 390, 800, 1280])
  test(`the longest names stay in the page at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 760 });
    const answer = list();
    const [first] = answer.connections;
    const [status] = first.model_status as object[];
    Object.assign(first, {
      name: WIDE,
      base_url: `https://${WIDE}.example.test/v1`,
      models: [WIDE],
      prices: {},
      model_status: [{ ...status, model: WIDE }],
      key_refused_at: '2026-12-01T00:00:00Z',
    });
    await page.route(CONNECTIONS, (route) => route.fulfill({ json: answer }));
    await page.goto('/admin/models');
    const region = page.getByRole('region', { name: WIDE, exact: true });
    await expect(region).toContainText('Requests in the last 7 days: 2,401');
    const beyond = () =>
      page.locator('#agents-workspace').evaluate((main) => main.scrollWidth - main.clientWidth);
    expect(await beyond()).toBe(0);
    const table = region.getByRole('region', { name: `Models of ${WIDE}` });
    expect(await table.evaluate((box) => box.scrollWidth - box.clientWidth)).toBe(0);
    await page.getByRole('button', { name: `Usage by day of ${WIDE}` }).click();
    await expect(page.getByRole('dialog')).toBeInViewport({ ratio: 1 });
  });

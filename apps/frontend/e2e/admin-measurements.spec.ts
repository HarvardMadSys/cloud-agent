import type { Page } from '@playwright/test';

import { COLLECTING, routeMeasurements } from './adminMeasurementsFixtures';
import { settled } from './motion';
import { expect, test } from './network-change';

/** The second view. An address without parameters opens the first. */
const SAMPLES = '/admin/measurements?view=samples';
const timings = (page: Page) => page.getByRole('table', { name: 'Timings' });
const samples = (page: Page) => page.getByRole('table', { name: 'Samples' });
const names = (page: Page) => samples(page).getByRole('button');
const section = (page: Page) => page.getByRole('region', { name: 'Samples' });
const query = (page: Page) => new URL(page.url()).search;

async function expectNoSpill(page: Page) {
  for (const table of [timings(page), samples(page)])
    expect(
      await table.locator('xpath=..').evaluate((box) => box.scrollWidth - box.clientWidth),
    ).toBe(0);
  const main = page.locator('#agents-workspace');
  expect(await main.evaluate((element) => element.scrollWidth - element.clientWidth)).toBe(0);
}

test.describe('an address of before', () => {
  for (const { address, asked, shown, everyRun } of [
    { address: 'run=prun-1', asked: { run_id: 'prun-1' }, shown: null },
    { address: 'operation=files.list', asked: { operation: 'files.list' }, shown: null },
    {
      address: 'operation=files.list&operation=files.open',
      asked: { operation: 'files.list,files.open' },
      shown: ['Operation', 'File listing, File opening'],
    },
    {
      address: 'request_kind=files.read',
      asked: { request_kind: 'files.read' },
      shown: ['Request', 'files.read'],
    },
    {
      address: 'coverage_scope=host_startup',
      asked: { coverage_scope: 'host_startup' },
      shown: ['Scope', 'host_startup'],
    },
    { address: 'outcome=failed', asked: { outcome: 'failed' }, shown: ['Result', 'Failed'] },
    {
      address: 'collection_complete=false',
      asked: { collection_complete: 'false' },
      shown: ['Samples', 'Partly measured only'],
    },
    {
      address: 'job_id=ajob_1',
      asked: { job_id: 'ajob_1' },
      shown: ['Turn', 'ajob_1'],
      everyRun: true,
    },
    {
      address: 'thread_id=thread_1',
      asked: { thread_id: 'thread_1' },
      shown: ['Task', 'thread_1'],
      everyRun: true,
    },
    {
      address: 'attempt_id=12',
      asked: { attempt_id: '12' },
      shown: ['Startup', '#12'],
      everyRun: true,
    },
    {
      address: 'interaction_id=aint_7',
      asked: { interaction_id: 'aint_7' },
      shown: ['Interaction', 'aint_7'],
      everyRun: true,
    },
  ] as const satisfies readonly {
    address: string;
    asked: Record<string, string>;
    shown: readonly [string, string] | null;
    everyRun?: boolean;
  }[])
    test(address, async ({ page }) => {
      const reads = await routeMeasurements(page);
      await page.goto(`/admin/measurements?${address}`);
      await expect(names(page).first()).toBeVisible();
      for (const [name, value] of Object.entries(asked))
        expect(reads.at(-1)!.getAll(name).join()).toBe(value);
      expect(query(page)).toBe(`?${address}`);
      // A link that names records reads them from every run, and has the timings of none.
      expect(reads.at(-1)!.get('run_id')).toBe(
        everyRun ? null : 'run_id' in asked ? asked.run_id : 'prun-2',
      );
      await expect(section(page).getByText('From every run')).toHaveCount(everyRun ? 1 : 0);
      await expect(timings(page)).toHaveCount(everyRun ? 0 : 1);
      if (!shown) return;
      const [label, value] = shown;
      // The chip comes before the rows, which can have the same word.
      await expect(section(page).getByText(value, { exact: true }).first()).toBeVisible();
      await section(page)
        .getByRole('button', { name: `Remove the filter ${label}`, exact: true })
        .click();
      await expect.poll(() => query(page)).toBe('?view=samples');
    });

  test('measurement=msm_1 opens the sample over its list', async ({ page }) => {
    await routeMeasurements(page);
    await page.goto('/admin/measurements?run=prun-2&measurement=msm_1');
    const drawer = page.getByRole('dialog', { name: 'Sandbox startup' });
    await expect(drawer.getByRole('table', { name: 'Where the time went' })).toBeVisible();
    await expect(drawer.getByRole('link', { name: 'ajob_1' })).toHaveAttribute(
      'href',
      '/admin/runs/ajob_1',
    );
    await expect(samples(page)).toBeAttached();
  });

  test('one that the page cannot read stays as it is, and reads nothing', async ({ page }) => {
    const reads = await routeMeasurements(page);
    await page.goto('/admin/measurements?run=prun-1&host=runner-a');
    await expect(page.getByText(/Unsupported filter: host.* Nothing was read\./)).toBeVisible();
    expect(query(page)).toBe('?run=prun-1&host=runner-a');
    expect(reads).toHaveLength(0);
    await page.getByRole('link', { name: 'Show all measurements' }).click();
    await expect(names(page).first()).toBeVisible();
  });
});

test('the timings and the samples are read by keyboard alone', async ({ page }) => {
  const reads = await routeMeasurements(page);
  await page.goto(SAMPLES);
  await timings(page).getByRole('button', { name: 'File opening · read file' }).focus();
  await page.keyboard.press('Enter');
  await expect.poll(() => query(page)).toBe('?operation=files.open&request_kind=files.read');
  expect(reads.at(-1)!.getAll('operation')).toEqual(['files.open']);
  await expect(names(page)).toHaveText(['File opening · read file']);

  // The focus is at the samples now, for all to see, and their first control comes next.
  const heading = page.getByRole('heading', { name: 'Samples' });
  await expect(heading).toBeFocused();
  await expect(heading).toHaveCSS('outline-style', 'solid');
  await page.keyboard.press('Tab');
  await expect(section(page).getByRole('button', { name: 'All', exact: true })).toBeFocused();
  await page.keyboard.press('Enter');
  await section(page).getByRole('button', { name: 'Remove the filter Request' }).press('Enter');
  await expect(names(page).nth(1)).toBeVisible();

  const first = names(page).first();
  await first.focus();
  await page.keyboard.press('Enter');
  const drawer = page.getByRole('dialog');
  await expect(drawer).toHaveAccessibleName('File listing');
  await page.keyboard.press('j');
  await expect(drawer).toHaveAccessibleName('Sandbox startup · cold');
  await expect.poll(() => query(page)).toBe('?measurement=msm_1');
  await page.keyboard.press('k');
  await expect(drawer).toHaveAccessibleName('File listing');
  await page.keyboard.press('Escape');
  await expect(drawer).toHaveCount(0);
  await expect(first).toBeFocused();
  expect(query(page)).toBe('?view=samples');

  // Back closes the drawer too, and does not leave the page.
  await page.keyboard.press('Enter');
  await expect(drawer).toBeVisible();
  await page.goBack();
  await expect(drawer).toHaveCount(0);
  await expect(names(page).first()).toBeVisible();
});

test('measurement is turned on in a dialog, by keyboard, for a server that was chosen', async ({
  page,
}) => {
  let answered: object | null = null;
  const sent: unknown[] = [];
  await routeMeasurements(page);
  await page.route('**/api/admin/agent/profiling-control', (route) =>
    answered ? route.fulfill({ json: answered }) : route.fallback(),
  );
  await page.route('**/api/admin/agent/profiling-runs', (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    sent.push(route.request().postDataJSON());
    answered = COLLECTING;
    return route.fulfill({ status: 202, json: { control: COLLECTING } });
  });
  await page.goto(SAMPLES);
  await expect(names(page).first()).toBeVisible();
  const turnOn = page.getByRole('button', { name: 'Turn on' });
  await turnOn.press('Enter');
  const dialog = page.getByRole('dialog', { name: 'Turn on measurement' });
  const server = dialog.getByRole('combobox', { name: 'Server' });
  await expect(server).toBeFocused();
  await dialog.getByRole('button', { name: 'Turn on' }).press('Enter');
  await expect(dialog.getByText(/^Choose a server, or All servers\./)).toBeVisible();
  expect(sent).toEqual([]);

  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(turnOn).toBeFocused();

  await page.keyboard.press('Enter');
  await server.press('Enter');
  await page.getByRole('option', { name: 'All servers' }).click();
  await dialog.getByRole('checkbox', { name: 'File access' }).press('Space');
  await dialog.getByRole('button', { name: 'Turn on' }).press('Enter');
  await expect(dialog).toHaveCount(0);
  expect(sent).toHaveLength(1);
  expect(sent[0]).toMatchObject({
    expected_revision: 3,
    operations: ['terminal.open'],
    target: { host: null },
    duration_seconds: null,
  });
  await expect(page.getByRole('button', { name: 'Turn off' })).toBeFocused();
  await expect(page.getByText(/· All servers/).first()).toBeVisible();
});

for (const { width, touch } of [
  { width: 1440, touch: false },
  { width: 1024, touch: false },
  { width: 390, touch: true },
  { width: 320, touch: true },
])
  test.describe(`at ${width}px${touch ? ' with touch' : ''}`, () => {
    test.use({ viewport: { width, height: 900 }, hasTouch: touch, isMobile: touch });

    test('nothing moves as each answer arrives', async ({ page }) => {
      const held = new Map<string, () => void>();
      await routeMeasurements(
        page,
        { control: COLLECTING },
        (path) => new Promise<void>((resolve) => held.set(path, resolve)),
      );
      const places = () =>
        page.evaluate(() =>
          ['h1', '#timings-heading', '#samples-heading'].map((heading) => {
            const place = document
              .querySelector(`#agents-workspace ${heading}`)
              ?.getBoundingClientRect();
            return { heading, x: place?.x, y: place?.y };
          }),
        );
      await page.goto(SAMPLES);
      await expect(page.getByRole('heading', { name: 'Timings' })).toBeVisible();
      await expect.poll(() => held.has('profiling-runs')).toBe(true);
      const answer = async (path: string) => {
        await expect.poll(() => held.has(path)).toBe(true);
        held.get(path)!();
      };
      const above = (await places()).slice(0, 2);
      await answer('profiling-runs');
      await expect.poll(() => held.has('measurements')).toBe(true);
      await answer('profiling-control');
      await expect(page.getByText(/since /)).toBeVisible();
      // The samples stand under rows of any height, so they come once those are there.
      const heading = page.getByRole('heading', { name: 'Samples' });
      await expect(heading).toBeHidden();
      await answer('summary');
      await expect(timings(page).getByRole('button', { name: 'File listing' })).toBeVisible();
      await expect(heading).toBeVisible();
      const before = await places();
      expect(before.slice(0, 2)).toEqual(above);
      await answer('measurements');
      await expect(names(page).first()).toBeVisible();
      expect(await places()).toEqual(before);
    });

    test('what the list knows of a sample stays where it is as the rest arrives', async ({
      page,
    }) => {
      let bring = () => {};
      await routeMeasurements(page, {}, (path) =>
        path === 'sample' ? new Promise<void>((resolve) => (bring = resolve)) : Promise.resolve(),
      );
      await page.goto(SAMPLES);
      await names(page).nth(2).click();
      const drawer = page.getByRole('dialog', { name: 'Terminal opening · create terminal' });
      await expect(drawer).toContainText('Partly measured');
      await settled(drawer);
      const facts = () => drawer.locator('dl').boundingBox();
      const before = await facts();
      bring();
      await expect(drawer.getByRole('alert')).toBeVisible();
      await expect(drawer.getByRole('table', { name: 'Where the time went' })).toBeVisible();
      expect(await facts()).toEqual(before);
    });

    test('its tables fit, and so does a sample in its drawer', async ({ page }) => {
      await routeMeasurements(page, { control: COLLECTING });
      await page.goto(SAMPLES);
      await expect(names(page).first()).toBeVisible();
      await expect(timings(page).getByRole('button').first()).toBeVisible();
      await expectNoSpill(page);
      const row = samples(page).locator('tbody tr').nth(1);
      if (touch) {
        expect((await row.boundingBox())!.height).toBeGreaterThanOrEqual(44);
        await row.tap();
      } else await row.getByRole('button').click();
      const drawer = page.getByRole('dialog', { name: 'Sandbox startup' });
      await expect(drawer.getByRole('table', { name: 'Where the time went' })).toBeVisible();
      await settled(drawer);
      expect(await drawer.evaluate((panel) => panel.scrollWidth - panel.clientWidth)).toBe(0);
      const link = (await drawer.getByRole('link', { name: 'ajob_1' }).boundingBox())!;
      if (touch) expect(link.height).toBeGreaterThanOrEqual(44);
      await drawer.getByRole('button', { name: 'Close' }).click();
      await expect(drawer).toHaveCount(0);
    });
  });

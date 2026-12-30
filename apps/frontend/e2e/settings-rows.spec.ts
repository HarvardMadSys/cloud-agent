import { type Locator, type Page } from '@playwright/test';
import { connectionFields } from '../src/test/compute';
import { heldAdministrator, readsOf } from './adminPages';
import { fingerHeight } from './finger';
import { noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';
import { SettingsServer } from './settingsServer';

// How the parts of a row of a setting stand: its name, its control and what is said of it. The
// settings of auto-scaling have every kind of control.

const connections = [
  { id: 'lab', provider_id: 'cloudlab' },
  { id: 'key', provider_id: 'existing_ssh' },
].map((one) => ({
  ...connectionFields,
  ...one,
  name: one.id,
  configuration: {},
  status: 'verified',
  masked_summary: '',
  revision: 1,
  blocked_reasons: [],
}));

let server: SettingsServer;

test.beforeEach(async ({ page }) => {
  const { answer } = await heldAdministrator(page, 'few', { connections: { connections } });
  for (const read of readsOf('/admin/settings/auto-scaling')) await answer(read);
  server = new SettingsServer({
    'autoscaling/max_hosts': { value: 1 },
    'autoscaling/renewal_policy.renew_before_seconds': { value: 7200 },
  });
  await server.route(page);
});

test.afterEach(noUnknownCalls);

const row = (page: Page, key: string) => page.locator(`[data-setting="autoscaling//${key}"]`);
const review = (page: Page) =>
  page.getByRole('region', { name: 'Unsaved changes' }).getByRole('button', { name: 'Review' });
const box = async (one: Locator) => {
  const { x, y, width, height } = (await one.boundingBox())!;
  return { left: x, right: x + width, top: y, bottom: y + height, width };
};
/** Opens the settings with those of the lease, which are folded otherwise. */
async function open(page: Page, width: number) {
  await page.setViewportSize({ width, height: 844 });
  await page.goto('/admin/settings/auto-scaling#renewal_policy.stop_claims_before_seconds');
  await expect(row(page, 'max_hosts').getByRole('textbox')).toBeVisible();
}

for (const width of [1440, 900, 390, 320])
  test(`what a number was is said in full at ${width}px`, async ({ page }) => {
    await open(page, width);
    for (const [key, entered, was] of [
      ['max_hosts', '0', 'Was 1'],
      ['renewal_policy.extend_to_horizon_seconds', '9', 'Was 4 hours'],
      ['renewal_policy.stop_new_groups_before_seconds', '9999', 'Was 30 minutes'],
    ]) {
      const one = row(page, key);
      await one.getByRole('textbox').fill(entered);
      const line = one.getByText(was, { exact: true });
      await expect(line).toBeVisible();
      const cut = await line.evaluate((words) => {
        const { overflowX, textOverflow } = getComputedStyle(words);
        return {
          overflowX,
          textOverflow,
          over: words.scrollWidth > words.parentElement!.clientWidth,
        };
      });
      expect(cut).toEqual({ overflowX: 'visible', textOverflow: 'clip', over: false });
    }
  });

for (const [width, touch] of [
  [1440, false],
  [390, true],
] as const)
  test.describe(`at ${width}px`, () => {
    if (touch) test.use({ hasTouch: true, isMobile: true });

    test('the controls end at one edge, and the numbers with a unit are as wide', async ({
      page,
    }) => {
      await open(page, width);
      const edge = (await box(row(page, 'max_hosts').getByRole('textbox'))).right;
      const ends = [
        // The drawing: under a finger the button of a switch is larger.
        row(page, 'enabled').getByRole('switch').locator('span').first(),
        row(page, 'renewal_policy.enabled').getByRole('switch').locator('span').first(),
        row(page, 'renewal_policy.renew_before_seconds').getByRole('combobox'),
        row(page, 'cloudlab.project').getByRole('textbox'),
      ];
      for (const one of ends) expect((await box(one)).right).toBeCloseTo(edge, 0);
      const amounts = page.locator('[data-setting^="autoscaling//"]').filter({
        has: page.getByRole('combobox', { name: /unit/i }),
      });
      expect(await amounts.count()).toBeGreaterThan(5);
      const widths = await amounts
        .getByRole('textbox')
        .evaluateAll((all) => all.map((one) => Math.round(one.getBoundingClientRect().width)));
      expect(new Set(widths).size).toBe(1);
    });

    test('the crosses of a review stand under that of the dialog', async ({ page }) => {
      await open(page, width);
      await row(page, 'max_hosts').getByRole('textbox').fill('0');
      await row(page, 'cloudlab.project').getByRole('textbox').fill('another-project');
      await review(page).click();
      const dialog = page.getByRole('dialog', { name: 'Review 2 changes' });
      await settled(dialog);
      const middle = async (name: string | RegExp) => {
        const cross = dialog.getByRole('button', { name }).first().locator('svg');
        const { left, right } = await box(cross);
        return (left + right) / 2;
      };
      expect(await middle(/^Leave out/)).toBeCloseTo(await middle('Close review'), 0);
    });
  });

test.describe('with a finger', () => {
  test.use({ hasTouch: true, isMobile: true });

  test('what is said of a field starts under it, and of a number ends under it', async ({
    page,
  }) => {
    await open(page, 390);
    const most = row(page, 'max_hosts');
    await most.getByRole('textbox').fill('3');
    await expect(most.getByRole('alert')).toHaveCSS('text-align', 'right');
    await most.getByRole('button', { name: /^Undo/ }).click();
    const project = row(page, 'cloudlab.project');
    const field = project.getByRole('textbox');
    const height = async () => (await box(field)).top - (await box(project)).top;
    const before = await height();
    await field.fill('another-project');
    const message = 'The account is not in a project of this name, or its token cannot read it.';
    server.refusal = { key: 'cloudlab.project', message };
    await review(page).click();
    const dialog = page.getByRole('dialog', { name: 'Review 1 change' });
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog.getByRole('alert')).toHaveText(message);
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(dialog).toBeHidden();
    const refusal = project.getByRole('alert');
    await expect(refusal).toHaveCSS('text-align', 'left');
    expect((await box(refusal)).left).toBe((await box(field)).left);
    expect((await box(refusal)).top).toBeGreaterThanOrEqual((await box(field)).bottom);
    // What is said moves the field by nothing.
    expect(await height()).toBe(before);
  });

  test('what leads on from a row is 44px high and covered by nothing', async ({ page }) => {
    await open(page, 390);
    const pool = row(page, 'enabled');
    await pool.getByRole('switch').click();
    const needs = pool.getByRole('alert').getByRole('button');
    await expect(needs.first()).toBeVisible();
    for (const one of await needs.all())
      expect(await fingerHeight(one), (await one.textContent())!).toBeGreaterThanOrEqual(44);
    expect(await fingerHeight(pool.getByRole('button', { name: /^Undo/ }))).toBeGreaterThanOrEqual(
      44,
    );

    // Under a number they reach into the next row, whose (i) keeps what it needs.
    for (const [key, next] of [
      ['max_hosts', 'scale_down_enabled'],
      ['renewal_policy.extend_to_horizon_seconds', 'renewal_policy.move_out_before_seconds'],
    ]) {
      const one = row(page, key);
      const { height } = (await one.boundingBox())!;
      await one.getByRole('textbox').fill('0');
      expect(await fingerHeight(one.getByRole('button', { name: /^Undo/ }))).toBeGreaterThanOrEqual(
        44,
      );
      const about = row(page, next).getByRole('button', { name: /^About/ });
      expect(await fingerHeight(about)).toBeGreaterThanOrEqual(32);
      await one.getByRole('button', { name: /^Undo/ }).click();
      expect((await one.boundingBox())!.height).toBe(height);
    }

    const project = row(page, 'cloudlab.project');
    await project.getByRole('textbox').fill('another-project');
    const undo = project.getByRole('button', { name: /^Undo/ });
    expect(await fingerHeight(undo)).toBeGreaterThanOrEqual(44);
    expect(await fingerHeight(project.getByRole('textbox'))).toBeGreaterThanOrEqual(44);

    const types = page
      .locator('[data-setting^="autoscaling//"]')
      .filter({ has: page.getByRole('list') });
    await expect(types).toHaveCount(1);
    for (const one of await types.getByRole('button', { name: /^Remove/ }).all())
      expect(await fingerHeight(one)).toBeGreaterThanOrEqual(44);
    expect(await fingerHeight(types.getByPlaceholder('Add'))).toBeGreaterThanOrEqual(44);
  });
});

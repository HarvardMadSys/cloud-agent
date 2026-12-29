import { noUnknownCalls, runNewTask } from './fixture';
import { expect, test } from './network-change';
import { agentConfig, offers } from './modelConnectionFixtures';

const connectionId = `mconn_${'a'.repeat(32)}`;
const otherId = `mconn_${'b'.repeat(32)}`;
const personalLabel = 'fixture-model · Personal inference';
const otherLabel = 'fixture-model · Second provider';
const personal = {
  id: connectionId,
  name: 'Personal inference',
  models: ['fixture-model'],
  ...offers({ 'fixture-model': ['codex'] }),
};
const other = { ...personal, id: otherId, name: 'Second provider' };

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
});

test.afterEach(noUnknownCalls);

for (const unavailable of [false, true]) {
  test(`personal source survives reload ${unavailable ? 'and becomes unavailable' : 'and can switch to the same model on another connection'}`, async ({
    page,
  }, testInfo) => {
    let enabled = true;
    const submitted: Record<string, unknown>[] = [];
    await page.route('**/api/v1/agent/config*', (route) =>
      route.fulfill({
        json: agentConfig({
          repos: ['fixture/repository'],
          runtimes: ['codex'],
          default_model: 'fixture-model',
          default_model_connection_id: otherId,
          github_connected: true,
          github_install_url: null,
          model_connections_enabled: true,
          model_connections: enabled ? [personal, other] : [other],
        }),
      }),
    );
    await page.route('**/api/v1/agent/jobs', async (route) => {
      if (route.request().method() !== 'POST') return route.continue();
      submitted.push(route.request().postDataJSON());
      // Refused, so that no running upstream provider is fabricated.
      await route.fulfill({
        status: 422,
        json: { detail: 'Browser fixture captured the choice.' },
      });
    });
    await page.goto('/?repo=fixture%2Frepository');
    const chip = page.getByRole('button', { name: 'Agent, model and reasoning' });
    const picker = page.getByRole('listbox', { name: 'Model', exact: true });
    await chip.click();
    await expect(picker.getByRole('option', { name: otherLabel, exact: true })).toBeVisible();
    await expect(picker.getByRole('option', { name: personalLabel, exact: true })).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath('distinct-model-sources.png'),
      animations: 'disabled',
    });
    await picker.getByRole('option', { name: personalLabel, exact: true }).click();
    await page.keyboard.press('Escape');
    await page.locator('#new-task-prompt').fill('Use the chosen provider');
    enabled = !unavailable;
    await page.reload();
    await expect(page.locator('#new-task-prompt')).toHaveValue('Use the chosen provider');

    if (unavailable) {
      await expect(chip).toContainText('unavailable');
      await expect(page.getByRole('button', { name: 'Run', exact: true })).toBeDisabled();
      // Enter does nothing until the project's environment is read, which Run does not show here.
      await expect(async () => {
        await page.locator('#new-task-prompt').press('Enter');
        await expect(picker).toBeFocused({ timeout: 500 });
      }).toPass({ timeout: 10_000 });
      expect(submitted).toEqual([]);
      const kept = picker.getByRole('option', { selected: true });
      await expect(kept).toContainText('unavailable');
      await expect(kept).not.toHaveText('fixture-model');
      return;
    }

    await expect(chip).toContainText(personalLabel);
    await runNewTask(page);
    await expect.poll(() => submitted.length).toBe(1);
    expect(submitted[0]).toMatchObject({
      model: 'fixture-model',
      model_connection_id: connectionId,
    });
    await expect(page.locator('#new-task-prompt')).toBeEnabled();
    await chip.click();
    await picker.getByRole('option', { name: otherLabel, exact: true }).click();
    await page.keyboard.press('Escape');
    await page.locator('#new-task-prompt').press('Enter');
    await expect.poll(() => submitted.length).toBe(2);
    expect(submitted[1]).toMatchObject({ model: 'fixture-model', model_connection_id: otherId });
  });
}

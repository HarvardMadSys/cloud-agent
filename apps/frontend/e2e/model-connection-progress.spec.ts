import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';

import { chatOnly, connectionList, connectionView } from './modelConnectionFixtures';

// How far a save is with each model, as the server streams it. The page's own `fetch` answers the
// save, since a routed request can only be answered whole.

const MODELS = ['o3', 'gpt-5', 'vendor/model-with-a-rather-long-name', 'claude-model', 'm5', 'm6'];

const TEXT = {
  en: {
    add: 'Add connection',
    name: 'Connection name',
    key: 'API key',
    models: 'Model IDs',
    keep: 'Add',
    chips: 'Models to save',
    save: 'Verify and save',
    cancel: 'Cancel',
    count: (checked: number) => `${checked} of ${MODELS.length} checked`,
    states: { waiting: 'Waiting', checking: 'Checking', checked: 'Checked' },
  },
  'zh-CN': {
    add: '添加连接',
    name: '连接名称',
    key: 'API key',
    models: '模型 ID',
    keep: '添加',
    chips: '要保存的模型',
    save: '验证并保存',
    cancel: '取消',
    count: (checked: number) => `已检查 ${checked}/${MODELS.length} 个`,
    states: { waiting: '等待中', checking: '检查中', checked: '已检查' },
  },
} as const;

type State = keyof (typeof TEXT)['en']['states'];

declare global {
  interface Window {
    streamSave?: (event: string, data: unknown) => void;
  }
}

test.afterEach(noUnknownCalls);

for (const variant of [
  { locale: 'en', width: 1440, theme: 'light', reducedMotion: 'no-preference' },
  { locale: 'zh-CN', width: 390, theme: 'dark', reducedMotion: 'reduce' },
] as const) {
  test(`shows how far a save is with each model, and nothing moves (${variant.locale}, ${variant.width}px, motion ${variant.reducedMotion})`, async ({
    page,
  }, testInfo) => {
    const text = TEXT[variant.locale];
    await page.setViewportSize({ width: variant.width, height: 1000 });
    await page.emulateMedia({ reducedMotion: variant.reducedMotion });
    await page.addInitScript(({ locale, theme }) => {
      localStorage.setItem('agents.locale', locale);
      localStorage.setItem('agents.theme', theme);
      const send = window.fetch.bind(window);
      window.fetch = async (input, init) => {
        const saves = init?.method === 'POST' && String(input).endsWith('/model-connections');
        if (!saves) return send(input, init);
        const encoder = new TextEncoder();
        const body = new ReadableStream<Uint8Array>({
          start(controller) {
            window.streamSave = (event, data) =>
              controller.enqueue(
                encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`),
              );
          },
        });
        return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } });
      };
    }, variant);
    await page.route('**/api/v1/agent/model-connections', (route) =>
      route.fulfill({ json: connectionList([], { max_models: 16 }) }),
    );

    await page.goto('/settings/models');
    await page.getByRole('button', { name: text.add, exact: true }).click();
    await page.getByLabel(text.name, { exact: true }).fill('Provider');
    await page.getByLabel('Base URL', { exact: true }).fill('https://provider.example/v1');
    await page.getByLabel(text.key, { exact: true }).fill('private-key');
    for (const model of MODELS) {
      await page.getByLabel(text.models, { exact: true }).fill(model);
      await page.getByRole('button', { name: text.keep, exact: true }).click();
    }
    await page.getByRole('button', { name: text.save, exact: true }).click();

    const chips = page.getByRole('list', { name: text.chips }).getByRole('listitem');
    const count = page.getByText(text.count(0), { exact: true });
    await expect(count).toBeVisible();
    await expect(chips.filter({ hasText: text.states.waiting })).toHaveCount(MODELS.length);

    // Where each chip, Save and Cancel are in the form, which the page may scroll.
    const places = () =>
      page.locator('form').evaluate((form) => {
        const origin = form.getBoundingClientRect();
        return [...form.querySelectorAll('li, button')].map((part) => {
          const { x, y, width, height } = part.getBoundingClientRect();
          return [x - origin.x, y - origin.y, width, height].map(Math.round);
        });
      });
    const tell = (state: (index: number) => State) =>
      page.evaluate(
        (models) => window.streamSave!('progress', { models }),
        MODELS.map((model, index) => ({ model, state: state(index) })),
      );
    // The form may still be opening when the save is pressed.
    let before = await places();
    await expect
      .poll(async () => {
        const last = before;
        before = await places();
        return JSON.stringify(last) === JSON.stringify(before);
      })
      .toBe(true);

    await tell((index) => (index < 3 ? 'checked' : index < 5 ? 'checking' : 'waiting'));
    await expect(page.getByText(text.count(3), { exact: true })).toBeVisible();
    for (const [index, state] of (
      ['checked', 'checked', 'checked', 'checking', 'checking', 'waiting'] as const
    ).entries()) {
      await expect(chips.nth(index)).toContainText(MODELS[index]);
      await expect(chips.nth(index).getByText(text.states[state], { exact: true })).toBeVisible();
    }
    expect(await places()).toEqual(before);
    const turning = await chips
      .nth(3)
      .evaluate(
        (chip) =>
          chip
            .getAnimations({ subtree: true })
            .filter(({ effect }) => effect?.getComputedTiming().iterations === Infinity).length,
      );
    expect(turning).toBe(variant.reducedMotion === 'reduce' ? 0 : 1);
    await page.locator('form').screenshot({ path: testInfo.outputPath('progress.png') });

    await tell(() => 'checked');
    await expect(page.getByText(text.count(MODELS.length), { exact: true })).toBeVisible();
    expect(await places()).toEqual(before);

    const saved = connectionView({
      id: `mconn_${'d'.repeat(32)}`,
      name: 'Provider',
      base_url: 'https://provider.example/v1',
      model_status: MODELS.map(chatOnly),
    });
    await page.evaluate((body) => window.streamSave!('answer', { status: 201, body }), saved);
    await expect(page.getByRole('article', { name: 'Provider' })).toBeVisible();
  });
}

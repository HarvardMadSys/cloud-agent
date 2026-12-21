import { agentConfig, offers } from './modelConnectionFixtures';
import { expect, test } from './network-change';

// The new task's model list, where the deployment provides the models and
// their provider lists a context size and prices: one line of figures under
// each, whole at both sizes and in both languages, and what the figures are
// under the last row, which the arrow keys reach. The fixture serves every response.

const PROVIDED = `oconn_${'e'.repeat(32)}`;
const MODELS = ['glm-5.4', 'qwen3.6-35b', 'minimax-m3.1-flash', 'gemma-4-31b', 'free-model'];
const SIZES = [
  { width: 1084, height: 685 },
  { width: 404, height: 685 },
];
const TEXT = {
  en: {
    chip: 'Agent, model and reasoning',
    model: 'Model',
    facts: '1M context · $15.00 in / $75.00 out per 1M tokens',
    free: '$0.00 in / $0.00 out per 1M tokens',
    note: /^For included models, .*this deployment pays\. .* on these models: Claude Code uses at most 200k\.$/,
  },
  'zh-CN': {
    chip: 'Agent、模型和推理强度',
    model: '模型',
    facts: '1M 上下文 · 每 1M token 输入 $15.00 / 输出 $75.00',
    free: '每 1M token 输入 $0.00 / 输出 $0.00',
    note: /^“已包含”的模型，.*由本部署承担。.*在这些模型上.*Claude Code 最多使用 200k。$/,
  },
} as const;

test.beforeEach(async ({ page, request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route('**/api/v1/agent/config', (route) =>
    route.fulfill({
      json: agentConfig({
        repos: ['fixture/repository'],
        runtimes: ['claude-code', 'codex'],
        default_model: 'glm-5.4',
        default_model_connection_id: PROVIDED,
        github_connected: true,
        provided_sources: [
          {
            id: PROVIDED,
            name: 'Campus',
            models: MODELS,
            ...offers(Object.fromEntries(MODELS.map((model) => [model, ['claude-code']]))),
            model_notes: { 'glm-5.4': { description: 'Strongest', recommended: true } },
            model_context_lengths: {
              'glm-5.4': 1_000_000,
              'qwen3.6-35b': 200_000,
              'gemma-4-31b': 131_072,
            },
            model_prices: {
              'glm-5.4': { input_price: 15_000_000, output_price: 75_000_000 },
              'qwen3.6-35b': { input_price: 300_000, output_price: 1_200_000 },
              'free-model': { input_price: 0, output_price: 0 },
            },
          },
        ],
      }),
    }),
  );
});

test.afterEach(async ({ request }) => {
  const state = await (await request.get('/__fixture/state')).json();
  expect(state.unknown).toEqual([]);
});

for (const locale of ['en', 'zh-CN'] as const) {
  for (const viewport of SIZES) {
    test(`each provided model shows what its provider lists, in ${locale} at ${viewport.width}px`, async ({
      page,
    }, info) => {
      const text = TEXT[locale];
      await page.setViewportSize(viewport);
      await page.addInitScript((value) => localStorage.setItem('agents.locale', value), locale);
      await page.goto('/?repo=fixture%2Frepository');
      await page.getByRole('button', { name: text.chip }).click();
      const panel = page.getByRole('dialog', { name: text.chip });
      await expect(panel).toBeInViewport({ ratio: 1 });
      const list = panel.getByRole('listbox', { name: text.model, exact: true });

      const facts = list.getByText(text.facts, { exact: true });
      await expect(facts).toBeVisible();
      await expect(list.getByText(text.free, { exact: true })).toHaveCount(1);
      // One line each, all starting at the same place, none cut off.
      const lines = await list.locator('[id$="-facts"]').evaluateAll((elements) =>
        elements.map((element) => ({
          left: Math.round(element.getBoundingClientRect().left),
          height: element.getBoundingClientRect().height,
          cut: element.scrollWidth > element.clientWidth,
        })),
      );
      // The model whose provider lists neither has no line at all.
      expect(lines).toHaveLength(MODELS.length - 1);
      expect(new Set(lines.map((line) => line.left)).size).toBe(1);
      for (const line of lines) {
        expect(line.height).toBeLessThanOrEqual(17);
        expect(line.cut).toBe(false);
      }

      // The list is described by the explanation, which takes no room from the rows.
      await expect(list).toHaveAccessibleDescription(text.note);
      expect((await list.locator('..').boundingBox())!.height).toBeGreaterThanOrEqual(180);
      await page.screenshot({
        path: info.outputPath(`provided-model-facts-${locale}-${viewport.width}.png`),
      });

      // The arrow keys bring it into view with the last row, with no hover.
      await expect(list).toBeFocused();
      for (let press = 0; press < MODELS.length; press += 1) await page.keyboard.press('ArrowDown');
      await expect(panel.getByText(text.note)).toBeInViewport({ ratio: 1 });
      await expect(list.getByRole('option').last()).toBeInViewport({ ratio: 1 });
      await page.screenshot({
        path: info.outputPath(`provided-model-facts-${locale}-${viewport.width}-note.png`),
      });
    });
  }
}

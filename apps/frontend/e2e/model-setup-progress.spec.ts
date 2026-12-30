import { noUnknownCalls } from './fixture';
import { expect, test } from './network-change';
import { nimboLooks } from './nimboSeen';

import {
  agentConfig,
  ALL_AGENTS,
  chatOnly,
  connectionList,
  connectionView,
  offers,
} from './modelConnectionFixtures';

// One click that sets up a new owner's models, as the server streams it. The page's own `fetch`
// answers it, since a routed request can only be answered whole.

const MODELS = [
  'model-one',
  'vendor/model-with-a-rather-long-name-for-a-phone',
  'model-three',
  'm4',
];
const BASE_URL = 'https://provider.example/v1';
const OFFER = { name: 'Provider', base_url: BASE_URL, creates_account: true };

const TEXT = {
  en: {
    setUp: 'Set up models',
    running: 'Setting up your models',
    account: 'Creating your account',
    checking: (model: string) => `Checking ${model}`,
    count: (checked: number) => `${checked} of ${MODELS.length}`,
    usable: 'Your first model is ready',
    done: 'Your models are ready',
    added: `${MODELS.length} models added`,
  },
  'zh-CN': {
    setUp: '设置模型',
    running: '正在设置你的模型',
    account: '正在创建账号',
    checking: (model: string) => `正在检查 ${model}`,
    count: (checked: number) => `${checked}/${MODELS.length}`,
    usable: '你的第一个模型已就绪',
    done: '你的模型已就绪',
    added: `已添加 ${MODELS.length} 个模型`,
  },
} as const;

declare global {
  interface Window {
    streamSetup?: (event: string, data: unknown) => void;
  }
}

test.afterEach(noUnknownCalls);

for (const variant of [
  { path: '/', locale: 'en', width: 1440, theme: 'light', reducedMotion: 'no-preference' },
  {
    path: '/settings/models',
    locale: 'zh-CN',
    width: 390,
    theme: 'dark',
    reducedMotion: 'reduce',
  },
] as const) {
  test(`says how far setting up the models is, and keeps its size (${variant.path}, ${variant.locale}, ${variant.width}px, motion ${variant.reducedMotion})`, async ({
    page,
  }, testInfo) => {
    const text = TEXT[variant.locale];
    await page.setViewportSize({ width: variant.width, height: 900 });
    await page.emulateMedia({ reducedMotion: variant.reducedMotion });
    await page.addInitScript(({ locale, theme }) => {
      localStorage.setItem('agents.locale', locale);
      localStorage.setItem('agents.theme', theme);
      const send = window.fetch.bind(window);
      window.fetch = async (input, init) => {
        if (!String(input).endsWith('/model-sign-in/account')) return send(input, init);
        const encoder = new TextEncoder();
        const body = new ReadableStream<Uint8Array>({
          start(controller) {
            window.streamSetup = (event, data) =>
              controller.enqueue(
                encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`),
              );
          },
        });
        return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } });
      };
    }, variant);

    let saved: string[] = [];
    const connection = () =>
      connectionView({
        id: `mconn_${'d'.repeat(32)}`,
        name: 'Provider',
        base_url: BASE_URL,
        model_status: saved.map(chatOnly),
      });
    const offered = () => ({
      id: connection().id,
      name: 'Provider',
      models: saved,
      ...offers(Object.fromEntries(saved.map((model) => [model, ALL_AGENTS]))),
    });
    await page.route('**/api/v1/agent/model-connections', (route) =>
      route.fulfill({
        json: {
          ...connectionList(saved.length ? [connection()] : []),
          sign_in: saved.length ? null : OFFER,
        },
      }),
    );
    await page.route('**/api/v1/agent/config*', (route) =>
      route.fulfill({
        json: agentConfig({
          model_sign_in: saved.length ? null : OFFER,
          model_connection_required: !saved.length,
          runtimes: ['codex'],
          model_connections: saved.length ? [offered()] : [],
        }),
      }),
    );
    // A temporary workspace reads the account's global environment.
    await page.route('**/api/v1/agent/environment-globals', (route) =>
      route.fulfill({
        json: {
          id: null,
          name: 'Global',
          repo: null,
          revision: 0,
          variables: [],
          setup_script: '',
          start_script: '',
          verify_script: '',
          actions: [],
        },
      }),
    );
    const tell = (checked: number, checking: number) =>
      page.evaluate((data) => window.streamSetup!('progress', data), {
        stage: 'models',
        models: MODELS.map((model, index) => ({
          model,
          state: index < checked ? 'checked' : index < checking ? 'checking' : 'waiting',
        })),
        saved,
      });

    const looks = await nimboLooks(page);
    await page.goto(variant.path);
    await page.getByRole('button', { name: text.setUp, exact: true }).click();
    const setup = page.getByRole('group', { name: text.running, exact: true });
    await expect(setup.getByText(text.account, { exact: true })).toBeVisible();
    await expect(setup).toBeFocused();
    const size = () =>
      setup.evaluate((part) => [part.clientWidth, part.clientHeight].map(Math.round));
    const before = await size();
    const shot = (name: string) =>
      setup.locator('..').screenshot({ path: testInfo.outputPath(`${name}.png`) });
    await shot('1-account');

    await tell(0, 3);
    await expect(setup.getByText(text.checking(MODELS[0]), { exact: true })).toBeVisible();
    await expect(setup.getByText(text.count(0), { exact: true })).toBeVisible();
    const bar = setup.getByRole('progressbar');
    await expect(bar).toHaveAttribute('aria-valuenow', '1');
    expect(await size()).toEqual(before);
    // The lights along the bar and the spinner, which reduced motion stops.
    const moving = await setup.evaluate(
      (part) =>
        part
          .getAnimations({ subtree: true })
          .filter(({ effect }) => effect?.getComputedTiming().iterations === Infinity).length,
    );
    expect(moving > 0).toBe(variant.reducedMotion === 'no-preference');
    await shot('2-checking');

    saved = MODELS.slice(0, 1);
    await tell(1, 4);
    await expect(setup.getByText(text.usable, { exact: true })).toBeVisible();
    await expect(setup.getByText(text.checking(MODELS[1]), { exact: true })).toBeVisible();
    expect(await size()).toEqual(before);
    await shot('3-usable');
    await page.screenshot({ path: testInfo.outputPath('3-page.png') });
    if (variant.path === '/') {
      // A task can start on the first model while the others are still checked, once it is chosen.
      await page.locator('#new-task-prompt').fill('Fix the tests');
      const choose = page.getByRole('button', { name: 'Choose model', exact: true });
      await expect(page.getByText('No model is chosen yet.', { exact: true })).toBeVisible();
      await page.screenshot({ path: testInfo.outputPath('3-choose.png') });
      await choose.click();
      await page
        .getByRole('listbox', { name: 'Model', exact: true })
        .getByRole('option', { name: MODELS[0], exact: true })
        .click();
      await expect(page.getByRole('button', { name: 'Run', exact: true })).toBeEnabled();
      await expect(choose).toHaveCount(0);
      await expect(setup).toBeVisible();
    }

    saved = MODELS;
    await tell(4, 4);
    await page.evaluate((body) => window.streamSetup!('answer', { status: 201, body }), {
      connection: connection(),
      skipped_models: [],
    });
    await expect(setup.getByText(text.done, { exact: true })).toBeVisible();
    await expect(setup.getByText(text.added, { exact: true })).toBeVisible();
    expect(await size()).toEqual(before);
    await shot('4-done');
    await expect(setup).toHaveCount(0);
    if (variant.path === '/') {
      // It drops onto the box in the notice's place, glad and without a word, and is a toy again.
      const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
      await expect.poll(async () => (await looks()).join()).toContain('landing');
      await expect.poll(looks).toContain('happy');
      await expect(nimbo).not.toHaveAttribute('data-landing');
      await expect(nimbo.locator('> span')).toHaveCSS('opacity', '1');
      await expect(page.locator('.ui-nimbo-line')).toHaveCount(0);
      await expect(nimbo).toHaveAttribute('data-mood', 'calm');
    }
  });
}

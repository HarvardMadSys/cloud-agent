import { type Page } from '@playwright/test';
import { configure, messageBox, noUnknownCalls } from './fixture';
import { agentConfig, offers } from './modelConnectionFixtures';
import { playbackRate, settled } from './motion';
import { expect, test } from './network-change';

// How the composer's controls change in place: what goes fades out as an
// inert copy and what comes is there at once, a pill travels between the
// reasoning levels, and nothing around them moves.

const LAPTOP = { width: 1084, height: 685 };
const CHIP = 'Agent, model and reasoning';
const CONNECTION = `mconn_${'d'.repeat(32)}`;
const CLAUDE_MODELS = Array.from({ length: 9 }, (_, index) => `claude-model-${index + 1}`);

const RUNNING = {
  state: 'running',
  conversation_state: 'running',
  current_attempt_id: 1,
  telemetry_attempt_id: 1,
  finished_at: null,
};

interface Copy {
  text: string;
  inert: boolean;
  left: number;
  right: number;
  top: number;
  transform: string;
}

/** Notes every copy drawn while something leaves; one lasts less than a round trip from here. */
async function watchCopies(page: Page) {
  await page.evaluate(() => {
    const seen: unknown[] = [];
    (window as unknown as { copies: unknown[] }).copies = seen;
    new MutationObserver((changes) => {
      for (const node of changes.flatMap((change) => [...change.addedNodes])) {
        if (!(node instanceof HTMLElement) || !node.hasAttribute('data-exit-ghost')) continue;
        const { left, right, top } = node.getBoundingClientRect();
        const leaving = node.getAnimations()[0]?.effect as KeyframeEffect | undefined;
        seen.push({
          text: node.textContent,
          inert: node.inert && node.ariaHidden === 'true',
          left,
          right,
          top,
          transform: String(leaving?.getKeyframes().at(-1)?.transform ?? ''),
        });
      }
    }).observe(document.body, { childList: true, subtree: true });
  });
}

function copies(page: Page): Promise<Copy[]> {
  return page.evaluate(() => (window as unknown as { copies: Copy[] }).copies);
}

test.beforeEach(async ({ page }) => {
  await page.setViewportSize(LAPTOP);
});

test.afterEach(noUnknownCalls);

async function newTask(page: Page) {
  const offered = offers({
    ...Object.fromEntries(CLAUDE_MODELS.map((model) => [model, ['claude-code']])),
    'codex-model': ['codex'],
  });
  offered.model_efforts['claude-model-1'] = {
    'claude-code': { status: 'supported', levels: ['low', 'medium', 'high'], reason: 'not_read' },
  };
  await page.route('**/api/v1/agent/config', (route) =>
    route.fulfill({
      json: agentConfig({
        repos: ['fixture/repository'],
        runtimes: ['claude-code', 'codex'],
        default_model: 'claude-model-1',
        default_model_connection_id: CONNECTION,
        model_connections_enabled: true,
        model_connections: [
          {
            id: CONNECTION,
            name: 'Fixture provider',
            models: [...CLAUDE_MODELS, 'codex-model'],
            ...offered,
          },
        ],
        github_connected: true,
        github_install_url: null,
      }),
    }),
  );
  await page.goto('/?repo=fixture%2Frepository');
  await expect(page.getByRole('button', { name: CHIP })).toHaveAccessibleDescription(
    /^Claude Code · claude-model-1/,
  );
  await settled(page.locator('body'));
}

async function openSettings(page: Page) {
  await page.getByRole('button', { name: CHIP }).click();
  const panel = page.getByRole('dialog', { name: CHIP });
  await expect(panel).toBeVisible();
  await settled(panel);
  return panel;
}

test('Prompt options fades out as the menus beside it do, and turns round on a double toggle', async ({
  page,
}) => {
  await newTask(page);
  const trigger = page.getByRole('button', { name: 'Prompt options' });
  const panel = page.getByRole('dialog', { name: 'Prompt options' });
  await trigger.click();
  await settled(panel);
  const placed = (await panel.boundingBox())!;
  await watchCopies(page);

  await page.keyboard.press('Escape');
  await expect(panel).toHaveCount(0);
  await expect(trigger).toBeFocused();
  const [copy, ...others] = await copies(page);
  expect(others).toEqual([]);
  expect(copy).toMatchObject({ inert: true });
  expect(Math.abs(copy.left - placed.x)).toBeLessThan(1);
  expect(Math.abs(copy.top - placed.y)).toBeLessThan(1);
  await expect(page.locator('[data-exit-ghost]')).toHaveCount(0);

  // Two presses in one task: closed and open again, once each.
  await trigger.click();
  await settled(panel);
  await trigger.evaluate((button: HTMLButtonElement) => {
    button.click();
    button.click();
  });
  await expect(panel).toHaveCount(1);
  await settled(page.locator('body'));
  expect(await panel.boundingBox()).toEqual(placed);
  await expect(page.locator('[data-exit-ghost]')).toHaveCount(0);
});

test('a pill travels between the reasoning levels, and a new choice turns it round', async ({
  page,
}) => {
  await newTask(page);
  const panel = await openSettings(page);
  const bar = panel.getByRole('radiogroup', { name: 'Reasoning' });
  await playbackRate(page, 0.3);
  // Read after each frame's paint, from inside the page.
  const frames = await bar.evaluate(async (element) => {
    const radio = (value: string) =>
      element.querySelector<HTMLInputElement>(`input[value="${value}"]`)!;
    const [low, high] = [radio('low'), radio('high')];
    const painted = () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => {
          const channel = new MessageChannel();
          channel.port1.onmessage = () => resolve();
          channel.port2.postMessage(null);
        }),
      );
    const seen: { left: number; width: number; joined: boolean; turned: boolean }[] = [];
    let turned = false;
    const startsAt = () =>
      element.querySelectorAll('[aria-hidden="true"] > span > span')[1].getBoundingClientRect()
        .left;
    const moving = () => element.getAnimations({ subtree: true });
    const turn = { from: 0, to: 0 };
    high.click();
    for (let frame = 0; frame < 120; frame += 1) {
      await painted();
      if (!element.hasAttribute('data-travelling')) break;
      const [middle, start, end] = [
        ...element.querySelectorAll('[aria-hidden="true"] > span > span'),
      ].map((part) => part.getBoundingClientRect());
      seen.push({
        left: start.left,
        width: end.right - start.left,
        joined: middle.left <= start.right && middle.right >= end.left,
        turned,
      });
      if (!turned && start.left > low.parentElement!.getBoundingClientRect().left + 3) {
        // Stopped while it turns, so the place it sets off from can be
        // compared with the last one drawn whatever the frame rate.
        moving().forEach((one) => one.pause());
        turn.from = startsAt();
        low.click();
        await painted();
        const back = moving();
        back.forEach((one) => {
          one.pause();
          one.currentTime = 0;
        });
        turn.to = startsAt();
        back.forEach((one) => one.play());
        turned = true;
      }
    }
    const box = low.parentElement!.getBoundingClientRect();
    return { seen, turn, low: { left: box.left, width: box.width } };
  });
  expect(frames.seen.length).toBeGreaterThan(6);
  expect(frames.seen.every((frame) => frame.joined)).toBe(true);
  const before = frames.seen.filter((frame) => !frame.turned);
  const after = frames.seen.filter((frame) => frame.turned);
  // It was on its way right, and goes back from there without a jump.
  expect(before.at(-1)!.left).toBeGreaterThan(before[0].left);
  expect(frames.turn.from).toBeGreaterThan(frames.low.left + 3);
  expect(Math.abs(frames.turn.to - frames.turn.from)).toBeLessThan(1);
  expect(Math.abs(after.at(-1)!.left - frames.low.left)).toBeLessThan(3);
  expect(Math.abs(after.at(-1)!.width - frames.low.width)).toBeLessThan(3);

  // At rest the level draws its own ground again.
  await expect(bar).not.toHaveAttribute('data-travelling');
  await expect(bar.getByRole('radio', { name: 'Low' })).toBeChecked();
  const ground = await bar
    .getByText('Low', { exact: true })
    .evaluate((label) => getComputedStyle(label.parentElement!).backgroundColor);
  expect(ground).not.toBe('rgba(0, 0, 0, 0)');
});

test('changing the agent fades one model list into the next and keeps the search field', async ({
  page,
}) => {
  await newTask(page);
  const panel = await openSettings(page);
  const search = panel.getByRole('combobox', { name: 'Search…' });
  const list = panel.getByRole('listbox', { name: 'Model', exact: true });
  const [searchAt, listAt] = [(await search.boundingBox())!, (await list.boundingBox())!];
  await watchCopies(page);
  await panel
    .getByRole('radiogroup', { name: 'Agent' })
    .getByText('Codex', { exact: true })
    .click();
  await expect(list.getByRole('option')).toHaveText([
    'claude-model-1 (unavailable)',
    'codex-model',
  ]);
  const drawn = await copies(page);
  expect(drawn).toHaveLength(1);
  expect(drawn[0].text).toContain('claude-model-9');
  await settled(panel);
  expect((await search.boundingBox())!.width).toBe(searchAt.width);
  const [searchNow, listNow] = [(await search.boundingBox())!, (await list.boundingBox())!];
  expect(listNow.y - searchNow.y).toBe(listAt.y - searchAt.y);
});

test('the Skills dialog keeps its size and place as its list arrives', async ({ page }) => {
  let answer = () => {};
  const held = new Promise<void>((resolve) => (answer = resolve));
  await page.route('**/api/v1/agent/skills', async (route) => {
    await held;
    await route.fulfill({
      json: {
        skills: Array.from({ length: 9 }, (_, index) => ({
          id: index + 1,
          name: `Skill ${index + 1}`,
          description: '',
          source: 'created',
          default_enabled: false,
          revision: 1,
          instruction_bytes: 10,
        })),
      },
    });
  });
  // Held from the start: New task reads the skills too, and the dialog shows the ones it has.
  await newTask(page);
  await page.getByRole('button', { name: 'Add to message' }).click();
  await page.getByRole('menuitem', { name: /^Skills/ }).click();
  const dialog = page.getByRole('dialog', { name: 'Skills' });
  await expect(dialog.getByRole('status')).toHaveText('Loading skills…');
  await settled(page.locator('body'));
  const loading = await dialog.boundingBox();
  await watchCopies(page);
  answer();
  await expect(dialog.getByRole('switch')).toHaveCount(9);
  expect((await copies(page)).map((copy) => copy.text)).toEqual(['Loading skills…']);
  await settled(dialog);
  expect(await dialog.boundingBox()).toEqual(loading);
});

test('the heading holds still while the draft grows', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await newTask(page);
  const heading = page.getByRole('heading', { name: 'What shall we build?' });
  const at = await heading.boundingBox();
  const field = page.getByRole('textbox', { name: 'What shall we build?' });
  const resting = (await field.boundingBox())!.height;
  await field.fill(Array.from({ length: 6 }, (_, index) => `line ${index + 1}`).join('\n'));
  await settled(page.locator('body'));
  expect((await field.boundingBox())!.height).toBeGreaterThan(resting + 20);
  expect(await heading.boundingBox()).toEqual(at);
});

test('Send fades into Queue in one slot as the follow-up’s turn starts', async ({ page }) => {
  await page.goto('/source');
  const box = page.getByRole('textbox', { name: 'Add a follow-up' });
  await box.fill('Add a test for the parser');
  const send = page.getByRole('button', { name: 'Send', exact: true });
  await expect(send).toBeEnabled();
  await settled(page.locator('body'));
  const at = (await send.boundingBox())!;
  const fromEdge = async (button: { x: number; width: number }) => {
    const composer = (await messageBox(page).boundingBox())!;
    return composer.x + composer.width - button.x - button.width;
  };
  // Measured in the composer, which the marks of a second turn make narrower.
  const inset = await fromEdge(at);
  await watchCopies(page);
  await box.press('Enter');
  const queue = page.getByRole('button', { name: 'Queue', exact: true });
  await expect(queue).toBeVisible();
  await settled(page.locator('.ui-composer-controls'));
  const after = (await queue.boundingBox())!;
  expect(Math.abs((await fromEdge(after)) - inset)).toBeLessThan(1);
  // The round Send, at the edge both share, is what fades out first.
  const slot = (await copies(page)).filter(
    (copy) => Math.abs(copy.right - after.x - after.width) < 1,
  );
  expect(slot.length).toBeGreaterThan(0);
  expect(slot[0].right - slot[0].left).toBeLessThan(at.width + 1);
});

for (const reduced of [false, true]) {
  test(`the queue tray rises from the composer and sinks back (reduced motion: ${reduced})`, async ({
    page,
    request,
  }) => {
    await page.emulateMedia({ reducedMotion: reduced ? 'reduce' : 'no-preference' });
    await configure(request, { jobs: { source: RUNNING } });
    const message = {
      id: 'apmsg_1',
      thread_id: 'thread-source',
      position: 1,
      state: 'queued',
      revision: 1,
      prompt: 'Then update the changelog',
      attachments: [],
      last_error: null,
    };
    let waiting: unknown[] = [];
    await page.route('**/api/v1/agent/threads/thread-source/messages**', async (route) => {
      const method = route.request().method();
      if (method === 'POST') waiting = [message];
      if (method === 'DELETE') waiting = [];
      if (method !== 'GET') return route.fulfill({ json: { pending: message, job: null } });
      return route.fulfill({
        json: {
          thread_id: 'thread-source',
          pending_messages: waiting,
          queue_paused_reason: null,
          latest_job_id: 'source',
          latest_turn_no: 1,
          latest_job_state: 'running',
          mid_turn_input_supported: true,
        },
      });
    });
    await page.goto('/source');
    const box = page.getByRole('textbox', { name: 'Add a follow-up' });
    await expect(page.getByRole('button', { name: 'Steer now' })).toBeVisible();
    // What each entrance of the tray animates, noted as it starts.
    await page.evaluate(() => {
      const played: string[] = [];
      (window as unknown as { played: string[] }).played = played;
      const animate = Element.prototype.animate;
      Element.prototype.animate = function (frames, options) {
        if ((this as HTMLElement).dataset.testid === 'pending-message-queue') {
          played.push(JSON.stringify((frames as Keyframe[])[0]));
        }
        return animate.call(this, frames, options);
      };
    });
    await box.fill(message.prompt);
    await box.press('Enter');
    const tray = page.getByRole('region', { name: 'Queued messages' });
    await expect(tray.getByText(message.prompt)).toBeVisible();
    expect(await page.evaluate(() => (window as unknown as { played: string[] }).played)).toEqual(
      reduced ? ['{"opacity":0}'] : ['{"opacity":0}', '{"transform":"translateY(8px)"}'],
    );
    await settled(page.locator('body'));
    const at = (await tray.boundingBox())!;

    await watchCopies(page);
    await tray.getByRole('button', { name: 'Delete queued message' }).click();
    await expect(tray).toHaveCount(0);
    const [copy] = (await copies(page)).filter(({ text }) => text.includes(message.prompt));
    expect(copy).toMatchObject({ inert: true });
    expect(Math.abs(copy.top - at.y)).toBeLessThan(1);
    expect(Math.abs(copy.left - at.x)).toBeLessThan(1);
    expect(copy.transform).toBe(reduced ? '' : 'translateY(8px)');
    await expect(page.locator('[data-exit-ghost]')).toHaveCount(0);
  });
}

test('with reduced motion the pill does not travel and Prompt options leaves no copy', async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await newTask(page);
  const panel = await openSettings(page);
  const bar = panel.getByRole('radiogroup', { name: 'Reasoning' });
  const travelled = await bar.evaluate((element) => {
    element.querySelector<HTMLInputElement>('input[value="high"]')!.click();
    return element.hasAttribute('data-travelling');
  });
  expect(travelled).toBe(false);
  await expect(bar.getByRole('radio', { name: 'High' })).toBeChecked();
  await expect(bar).not.toHaveAttribute('data-travelling');
  await page.keyboard.press('Escape');

  await page.getByRole('button', { name: 'Prompt options' }).click();
  await watchCopies(page);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Prompt options' })).toHaveCount(0);
  expect(await copies(page)).toEqual([]);
});

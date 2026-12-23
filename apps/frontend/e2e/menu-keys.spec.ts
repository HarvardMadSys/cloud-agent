import { type APIRequestContext, type Page } from '@playwright/test';
import { box, configure, event, noUnknownCalls, view } from './fixture';
import { expect, test } from './network-change';

// Escape belongs to the menu on screen wherever focus is. A press beside a menu's rows leaves focus
// on the page, where Escape stops the run.

const LONG = Array.from({ length: 120 }, (_, index) => `Line ${index + 1} of the notes.`);

async function openRunningTask(page: Page, request: APIRequestContext) {
  await configure(request, {
    jobs: {
      source: { state: 'running', conversation_state: 'running', current_attempt_id: 1 },
    },
    threadEvents: {
      source: [
        event(1, 'lifecycle', { phase: 'started' }, 60),
        event(2, 'lifecycle', { phase: 'turn_started' }, 57),
        event(3, 'message', { text: LONG.join('\n\n') }, 40),
      ],
    },
  });
  const stops: string[] = [];
  await page.route('**/api/v1/agent/jobs/source/cancel', (route) => {
    stops.push(route.request().url());
    return route.fulfill({ status: 200, json: {} });
  });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/source');
  await expect(page.getByLabel('Add a follow-up', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Stop', exact: false })).toBeVisible();
  return stops;
}

test.afterEach(noUnknownCalls);

test('Escape closes the + menu and Prompt options after a press on their padding, and leaves the run going', async ({
  page,
  request,
}) => {
  const stops = await openRunningTask(page, request);

  const plus = page.getByRole('button', { name: 'Add to message' });
  await plus.click();
  const menu = page.getByRole('menu', { name: 'Add to message' });
  await menu.getByText('Add', { exact: true }).click();
  await expect(menu).toBeVisible();
  await page.keyboard.press('ArrowDown');
  await expect(menu.getByRole('menuitem').first()).toBeFocused();
  await menu.getByText('Add', { exact: true }).click();
  await page.keyboard.press('Escape');
  await expect(menu).toBeHidden();
  expect(stops).toEqual([]);
  await expect(plus).toBeFocused();

  const options = page.getByRole('button', { name: 'Prompt options' });
  await options.click();
  const panel = page.getByRole('dialog', { name: 'Prompt options' });
  const { height } = await box(panel);
  await panel.click({ position: { x: 4, y: height - 4 } });
  await expect(panel).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(panel).toBeHidden();
  await expect(options).toBeFocused();
  expect(stops).toEqual([]);

  // With nothing open the key is the page's.
  await page.keyboard.press('Escape');
  await expect.poll(() => stops.length).toBe(1);
});

test('the account menu stays open while the conversation behind it scrolls', async ({
  page,
  request,
}) => {
  await openRunningTask(page, request);
  const account = page.getByRole('button', { name: /^Account menu/ }).first();
  await account.click();
  const menu = page.getByRole('menu', { name: 'Account menu', exact: true });
  await expect(menu).toBeVisible();
  const at = await box(menu);
  const scrolled = await view(page).evaluate(
    (scroller) =>
      new Promise<number>((resolve) => {
        const from = scroller.scrollTop;
        scroller.addEventListener('scroll', () => resolve(from - scroller.scrollTop), {
          once: true,
        });
        scroller.scrollTop = from > 200 ? from - 200 : from + 200;
      }),
  );
  expect(Math.abs(scrolled)).toBeGreaterThan(100);
  await expect(menu).toBeVisible();
  expect(await box(menu)).toEqual(at);
});

test('Prompt options left open takes no Escape meant for a dialog or the command list', async ({
  page,
  request,
}) => {
  const stops = await openRunningTask(page, request);
  const options = page.getByRole('button', { name: 'Prompt options' });
  await options.focus();
  await page.keyboard.press('Enter');
  const panel = page.getByRole('dialog', { name: 'Prompt options' });
  await expect(panel).toBeVisible();

  const plus = page.getByRole('button', { name: 'Add to message' });
  await page.keyboard.press('Shift+Tab');
  await expect(plus).toBeFocused();
  await page.keyboard.press('Enter');
  await page.getByRole('menuitem', { name: /^Skills/ }).press('Enter');
  const skills = page.getByRole('dialog', { name: 'Skills' });
  await expect(skills).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(skills).toBeHidden();
  await expect(panel).toBeVisible();

  const message = page.getByLabel('Add a follow-up', { exact: true });
  await message.focus();
  await page.keyboard.press('/');
  const commands = page.getByRole('listbox', { name: 'Commands' });
  await expect(commands).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(commands).toBeHidden();
  await expect(panel).toBeVisible();
  await expect(message).toHaveValue('/');

  expect(stops).toEqual([]);
});

// Safari does not focus a button on a click, so what it opens can leave focus on the page.
const blur = (page: Page) =>
  page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());

for (const from of ['nothing', 'the empty message box']) {
  test(`Escape with ${from} focused closes Prompt options, and only the next one stops the run`, async ({
    page,
    request,
  }) => {
    const stops = await openRunningTask(page, request);
    const options = page.getByRole('button', { name: 'Prompt options' });
    const message = page.getByLabel('Add a follow-up', { exact: true });
    await options.click();
    const panel = page.getByRole('dialog', { name: 'Prompt options' });
    await expect(panel).toBeVisible();
    if (from === 'nothing') await blur(page);
    else await message.focus();

    await page.keyboard.press('Escape');
    await expect(panel).toBeHidden();
    await expect(from === 'nothing' ? options : message).toBeFocused();
    expect(stops).toEqual([]);

    await page.keyboard.press('Escape');
    await expect.poll(() => stops.length).toBe(1);
  });
}

test('Escape with nothing focused closes the + menu and the pickers beside it, and leaves the run going', async ({
  page,
  request,
}) => {
  const stops = await openRunningTask(page, request);
  for (const name of ['Add to message', 'Model for this run', 'Reasoning for this run']) {
    const button = page.getByRole('button', { name, exact: true });
    await button.click();
    const popup = page.getByRole(name === 'Add to message' ? 'menu' : 'dialog', { name });
    await expect(popup).toBeVisible();
    await blur(page);
    await page.keyboard.press('Escape');
    await expect(popup).toBeHidden();
    await expect(button).toBeFocused();
  }
  expect(stops).toEqual([]);
});

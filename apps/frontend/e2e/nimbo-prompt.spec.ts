import { type Locator, type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

test.afterEach(noUnknownCalls);

const line = (page: Page) => page.locator('.ui-nimbo-line');

async function arrive(page: Page) {
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Agent, model and reasoning' })).toBeVisible();
  const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
  await expect(nimbo).toBeVisible();
  await settled(page.locator('body'));
  const prompt = page.getByRole('textbox', { name: 'What shall we build?' });
  await prompt.focus();
  return { nimbo, prompt };
}

/**
 * Does `act` until Nimbo shows `mood`: what it makes of the page comes a moment after the page, and
 * nothing on screen tells when.
 */
async function until(nimbo: Locator, mood: string, act: () => Promise<void>) {
  await expect(async () => {
    await act();
    await expect(nimbo).toHaveAttribute('data-mood', mood, { timeout: 1_000 });
  }).toPass();
}

test('Nimbo is amazed as a task grows long, and the caret stays in the box', async ({ page }) => {
  const { nimbo, prompt } = await arrive(page);
  await prompt.fill('a'.repeat(1_199));
  await page.waitForTimeout(1_500);
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
  await expect(line(page)).toBeHidden();
  const before = await page.locator('main').boundingBox();
  await until(nimbo, 'amazed', async () => {
    await prompt.press('a');
    await prompt.press('Backspace');
    await prompt.press('a');
  });
  await expect(line(page)).toHaveText(/^Ooh, (a long one|plenty to read)!/);
  await expect(line(page)).toHaveAttribute('aria-hidden', 'true');
  await expect(prompt).toBeFocused();
  expect(await page.locator('main').boundingBox()).toEqual(before);
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
});

test('Nimbo asks what to make at Enter and at Run with an empty box, and nothing starts', async ({
  page,
}) => {
  const { nimbo, prompt } = await arrive(page);
  await until(nimbo, 'confused', () => prompt.press('Enter'));
  await expect(line(page)).toHaveText(/what we’re making|What shall we make/);
  await expect(prompt).toBeFocused();
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');

  const run = page.getByRole('button', { name: 'Run', exact: true });
  await expect(run).toBeDisabled();
  const box = (await run.boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect(nimbo).toHaveAttribute('data-mood', 'confused');
});

test('Nimbo watches a file that is held over the task box', async ({ page }) => {
  const { nimbo, prompt } = await arrive(page);
  const files = await page.evaluateHandle(() => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(['a,b'], 'report.csv', { type: 'text/csv' }));
    return transfer;
  });
  await until(nimbo, 'amazed', () => prompt.dispatchEvent('dragover', { dataTransfer: files }));
  await page.waitForTimeout(2_500);
  await expect(nimbo).toHaveAttribute('data-mood', 'amazed');
  await prompt.dispatchEvent('dragleave', { dataTransfer: files });
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
});

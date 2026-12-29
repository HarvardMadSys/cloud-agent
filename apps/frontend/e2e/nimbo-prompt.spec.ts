import { type Page } from '@playwright/test';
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
 * Writes down what Nimbo shows from now on, at each change, with where the page's content lies. A
 * mood can come once a page and last two seconds, and a busy machine may not look in time.
 */
async function watch(page: Page) {
  const shown = await page.evaluateHandle(() => {
    const seen: { mood?: string; line?: string | null; hidden?: string | null; main: object }[] =
      [];
    const note = () => {
      const said = document.querySelector('.ui-nimbo-line');
      const { x, y, width, height } = document.querySelector('main')!.getBoundingClientRect();
      seen.push({
        mood: document.querySelector<HTMLElement>('button.ui-nimbo')?.dataset.mood,
        line: said?.textContent,
        hidden: said?.getAttribute('aria-hidden'),
        main: { x, y, width, height },
      });
    };
    note();
    new MutationObserver(note).observe(document.body, {
      subtree: true,
      childList: true,
      attributeFilter: ['data-mood'],
    });
    return seen;
  });
  return {
    moods: async () => (await shown.jsonValue()).map(({ mood }) => mood),
    /** As it was when the first line came. */
    said: async () => (await shown.jsonValue()).find(({ line }) => line),
  };
}

type Watch = Awaited<ReturnType<typeof watch>>;

/**
 * Does `act` until Nimbo has shown `mood`: what it makes of the page comes a moment after the page,
 * and nothing on screen tells when.
 */
async function until({ moods }: Watch, mood: string, act: () => Promise<void>) {
  await expect(async () => {
    await act();
    await expect.poll(moods, { timeout: 1_000 }).toContain(mood);
  }).toPass();
}

test('Nimbo is amazed as a task grows long, and the caret stays in the box', async ({ page }) => {
  const { nimbo, prompt } = await arrive(page);
  await prompt.fill('a'.repeat(1_199));
  await page.waitForTimeout(1_500);
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
  await expect(line(page)).toBeHidden();
  const main = await page.locator('main').boundingBox();
  const seen = await watch(page);
  await until(seen, 'amazed', async () => {
    await prompt.press('a');
    await prompt.press('Backspace');
    await prompt.press('a');
  });
  await expect.poll(seen.said).toMatchObject({
    line: expect.stringMatching(/^Ooh, (a long one|plenty to read)!/),
    hidden: 'true',
    main,
  });
  await expect(prompt).toBeFocused();
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
});

test('Nimbo asks what to make at Enter and at Run with an empty box, and nothing starts', async ({
  page,
}) => {
  const { nimbo, prompt } = await arrive(page);
  const atEnter = await watch(page);
  await until(atEnter, 'confused', () => prompt.press('Enter'));
  await expect
    .poll(atEnter.said)
    .toMatchObject({ line: expect.stringMatching(/what we’re making|What shall we make/) });
  await expect(prompt).toBeFocused();
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');

  const run = page.getByRole('button', { name: 'Run', exact: true });
  await expect(run).toBeDisabled();
  const box = (await run.boundingBox())!;
  const atRun = await watch(page);
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect.poll(atRun.moods).toContain('confused');
});

test('Nimbo watches a file that is held over the task box', async ({ page }) => {
  const { nimbo, prompt } = await arrive(page);
  const files = await page.evaluateHandle(() => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(['a,b'], 'report.csv', { type: 'text/csv' }));
    return transfer;
  });
  const seen = await watch(page);
  await until(seen, 'amazed', () => prompt.dispatchEvent('dragover', { dataTransfer: files }));
  await page.waitForTimeout(2_500);
  await expect(nimbo).toHaveAttribute('data-mood', 'amazed');
  await prompt.dispatchEvent('dragleave', { dataTransfer: files });
  await expect(nimbo).toHaveAttribute('data-mood', 'calm');
});

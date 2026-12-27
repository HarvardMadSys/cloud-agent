import { type Page } from '@playwright/test';
import { configure, emit, setServiceLoad, state } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// Nimbo stands for the service: it shows the load, and tells of a task that finished meanwhile.

test.afterEach(async ({ request }) => {
  const seen = await state(request);
  expect(seen.unknown).toEqual([]);
  expect(seen.creates).toEqual([]);
});

async function arrive(page: Page) {
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Agent, model and reasoning' })).toBeVisible();
  const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
  await expect(nimbo).toBeVisible();
  await settled(page.locator('body'));
  return nimbo;
}

test('Nimbo is busy while the service is, and says so once without taking the caret', async ({
  page,
  request,
}) => {
  await setServiceLoad(request, 'busy');
  const nimbo = await arrive(page);
  const prompt = page.getByRole('textbox', { name: 'What shall we build?' });
  await prompt.focus();
  const words = 'Puffing as fast as I can—your task might start a bit slower.';
  await expect(nimbo).toHaveAttribute('data-mood', 'busy');
  const line = page.locator('.ui-nimbo-line');
  await expect(line).toHaveText(words);
  // Read out through the live region that was in the page before the line.
  await expect(page.locator('.ui-nimbo ~ [aria-live="polite"]')).toHaveText(words);
  await expect(prompt).toBeFocused();
  // The line goes at a press, and the mood stays for as long as the load does.
  await line.click();
  await expect(line).toHaveCount(0);
  await expect(prompt).toBeFocused();
  await expect(nimbo).toHaveAttribute('data-mood', 'busy');
});

test('Nimbo juggles while a task runs, and its word that the task is done opens it', async ({
  page,
  request,
}) => {
  const running = { state: 'running', conversation_state: 'running', revision: 2 };
  await configure(request, { changesLive: true, jobs: { source: running } });
  const nimbo = await arrive(page);
  await expect(nimbo.locator('.ui-nimbo-ball')).toHaveCount(1);
  const done = { state: 'succeeded', conversation_state: 'idle', revision: 3 };
  await configure(request, { jobs: { source: done } });
  await expect(async () => {
    const sent = await emit(request, {
      job: 'source',
      changes: [{ event: 'job', data: { id: 'source', thread_id: 'thread-source', ...done } }],
    });
    expect(sent.changeStreams).toBeGreaterThan(0);
  }).toPass();
  const told = page.getByRole('button', {
    name: 'Yay, all done! ‘Source conversation’ is ready for you.',
  });
  await expect(told).toBeVisible();
  await expect(nimbo.locator('.ui-nimbo-ball')).toHaveCount(0);
  await told.click();
  await expect(page).toHaveURL(/\/source$/);
});

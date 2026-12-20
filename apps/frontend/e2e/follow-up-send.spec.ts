import { type APIRequestContext } from '@playwright/test';
import { expect, test } from './network-change';

// A follow-up on an idle conversation becomes its next turn. The fixture holds
// the send and the new turn's first conversation read, so each moment between
// Enter and the new turn on screen can be looked at.

async function configure(request: APIRequestContext, settings: Record<string, unknown>) {
  expect((await request.post('/__fixture/config', { data: settings })).ok()).toBe(true);
}
async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}
async function release(request: APIRequestContext, key: string, fail = false) {
  expect((await request.post('/__fixture/release', { data: { key, fail } })).ok()).toBe(true);
}
async function held(request: APIRequestContext, key: string) {
  await expect.poll(async () => (await state(request)).pending).toContain(key);
}

const PROMPT = 'Add a test for the parser';

test.beforeEach(async ({ request, page }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await configure(request, { changes: { source: [{ code: ' M', path: 'src/parser.ts' }] } });
});

test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test('a follow-up shows at once, once, and the changes stay until its run starts', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 884, height: 685 });
  await page.goto('/source');
  const transcript = page.getByRole('region', { name: 'Task progress' });
  const changes = page.getByRole('button', { name: 'Changes 1' });
  const viewChanges = transcript.getByRole('button', { name: 'View changes' });
  await expect(changes).toBeVisible();
  await expect(viewChanges).toBeVisible();

  await configure(request, { delayMessage: true, delayThread: true });
  const box = page.getByRole('textbox', { name: 'Add a follow-up' });
  await box.fill(PROMPT);
  await box.press('Enter');
  await held(request, 'message');
  // Sending: the message is in the transcript, and only there.
  const sent = transcript.getByText(PROMPT, { exact: true });
  await expect(sent).toHaveCount(1);
  await expect(transcript.getByText('Sending…', { exact: true })).toBeVisible();
  await expect(box).toHaveValue('');
  await expect(changes).toBeVisible();
  await expect(viewChanges).toBeVisible();

  // Accepted: the page moves to the new turn while its conversation is read.
  await release(request, 'message');
  await expect(page).toHaveURL(/\/followup-1$/);
  await held(request, 'thread');
  await expect(transcript.getByText('Sending…', { exact: true })).toHaveCount(0);
  await expect(sent).toHaveCount(1);
  await expect(changes).toBeVisible();
  await expect(viewChanges).toBeVisible();

  // The new turn, waiting for a host: its own message, and the workspace's
  // changes as the previous turn read them, since no host has it yet.
  await release(request, 'thread');
  await expect(transcript.getByText('Waiting to start', { exact: true })).toBeVisible();
  await expect(sent).toHaveCount(1);
  await expect(changes).toBeVisible();
  await expect(viewChanges).toBeVisible();
  expect((await state(request)).messages).toEqual([
    expect.objectContaining({ id: 'followup-1', prompt: PROMPT }),
  ]);
});

test('a follow-up that fails goes back to the box and is sent once on retry', async ({
  page,
  request,
}) => {
  await page.goto('/source');
  const transcript = page.getByRole('region', { name: 'Task progress' });
  await configure(request, { delayMessage: true });
  const box = page.getByRole('textbox', { name: 'Add a follow-up' });
  await box.fill(PROMPT);
  await box.press('Enter');
  await held(request, 'message');
  await expect(transcript.getByText(PROMPT, { exact: true })).toHaveCount(1);

  await release(request, 'message', true);
  await expect(
    page.getByRole('alert').filter({ hasText: 'Delayed operation failed' }),
  ).toBeVisible();
  await expect(box).toHaveValue(PROMPT);
  await expect(transcript.getByText(PROMPT, { exact: true })).toHaveCount(0);
  expect((await state(request)).messages).toEqual([]);

  await box.press('Enter');
  await expect(page).toHaveURL(/\/followup-1$/);
  await expect(transcript.getByText(PROMPT, { exact: true })).toHaveCount(1);
  await expect(box).toHaveValue('');
  expect((await state(request)).messages).toHaveLength(1);
});

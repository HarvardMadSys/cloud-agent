import { type APIRequestContext } from '@playwright/test';
import { configure, noUnknownCalls, release, state } from './fixture';
import { expect, test } from './network-change';

async function held(request: APIRequestContext, key: string) {
  await expect.poll(async () => (await state(request)).pending).toContain(key);
}

const PROMPT = 'Add a test for the parser';

test.beforeEach(async ({ request, page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await configure(request, { changes: { source: [{ code: ' M', path: 'src/parser.ts' }] } });
});

test.afterEach(noUnknownCalls);

test('a follow-up shows at once, once, and the header keeps the changes until its run starts', async ({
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
  const sent = transcript.getByText(PROMPT, { exact: true });
  await expect(sent).toHaveCount(1);
  const outgoing = transcript.locator('[data-outgoing-message]');
  await expect(outgoing.getByText('Sending…', { exact: true })).toBeVisible();
  await expect(box).toHaveValue('');
  await expect(changes).toBeVisible();
  await expect(viewChanges).toHaveCount(0);

  await release(request, 'message');
  await expect(page).toHaveURL(/\/followup-1$/);
  await held(request, 'thread');
  await expect(transcript.getByText('Sending…', { exact: true })).toHaveCount(0);
  await expect(sent).toHaveCount(1);
  await expect(changes).toBeVisible();
  await expect(viewChanges).toHaveCount(0);

  await release(request, 'thread');
  await expect(transcript.getByText('Waiting to start', { exact: true })).toBeVisible();
  await expect(sent).toHaveCount(1);
  await expect(changes).toBeVisible();
  await expect(viewChanges).toHaveCount(0);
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

test('Watch PR keeps the focus while its message is sent, and after a refusal', async ({
  page,
  request,
}) => {
  await configure(request, {
    jobs: { source: { published_pr_url: 'https://github.com/fixture/repository/pull/1' } },
    delayMessage: true,
  });
  await page.goto('/source');
  const watch = page.getByRole('button', { name: 'Watch PR and merge' });
  await expect(watch).toBeEnabled();
  await watch.press('Enter');
  await held(request, 'message');
  await expect(watch).toBeDisabled();
  await expect(watch).toBeFocused();
  // Nothing more is sent while it waits.
  await page.keyboard.press('Enter');

  await release(request, 'message', true);
  await expect(
    page.getByRole('alert').filter({ hasText: 'Delayed operation failed' }),
  ).toBeVisible();
  await expect(watch).toBeEnabled();
  await expect(watch).toBeFocused();
  expect((await state(request)).messages).toEqual([]);

  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/followup-1$/);
  expect((await state(request)).messages).toHaveLength(1);
});

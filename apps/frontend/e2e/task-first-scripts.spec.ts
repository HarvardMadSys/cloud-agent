import { type Page } from '@playwright/test';
import { holdTheRest } from './buildParts';
import { configure, noUnknownCalls, outlineGone } from './fixture';
import { expect, test } from './network-change';

// A task shows what its reader sent and what the agent asks, and opens its workspace, while every
// script that the page does not ask for as it opens is held back. A script that stalls fails only
// after two minutes, so none of these parts may wait for one.

const TASK = '/(agents)/[jobId]/page';
const WAITING = 'Then update the changelog';

const RUNNING = {
  state: 'running',
  conversation_state: 'running',
  current_attempt_id: 1,
  telemetry_attempt_id: 1,
  finished_at: null,
};

let rest: Awaited<ReturnType<typeof holdTheRest>>;

test.beforeEach(async ({ page, request }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await configure(request, { jobs: { source: RUNNING } });
  rest = await holdTheRest(page, TASK);
});

// Every test here would pass if nothing were held.
test.afterEach(() => expect.poll(rest.caught, 'scripts held back').toBeGreaterThan(0));
test.afterEach(noUnknownCalls);

async function askQuestion(page: Page) {
  await page.route('**/api/v1/agent/threads/thread-source/questions', (route) =>
    route.fulfill({
      json: {
        job_id: 'source',
        attempt_id: 1,
        questions: [
          {
            request_id: 'request-1',
            questions: [
              {
                id: 'direction',
                header: 'Direction',
                question: 'Which direction should we take?',
                multiple: false,
                options: [{ label: 'North' }, { label: 'South' }],
                allow_custom: true,
                kind: null,
              },
            ],
          },
        ],
      },
    }),
  );
}

/** A message waits: from the start, or once it is sent. */
async function letMessageWait(page: Page, waits = true) {
  const message = {
    id: 'apmsg_1',
    thread_id: 'thread-source',
    position: 1,
    state: 'queued',
    revision: 1,
    prompt: WAITING,
    attachments: [],
    last_error: null,
  };
  await page.route('**/api/v1/agent/threads/thread-source/messages', (route) => {
    if (route.request().method() === 'POST') {
      waits = true;
      return route.fulfill({ json: { pending: message, job: null } });
    }
    return route.fulfill({
      json: {
        thread_id: 'thread-source',
        pending_messages: waits ? [message] : [],
        queue_paused_reason: null,
        latest_job_id: 'source',
        latest_turn_no: 1,
        latest_job_state: 'running',
        mid_turn_input_supported: true,
      },
    });
  });
}

const GOAL = {
  goal_id: 'goal-1',
  objective: 'Every test passes',
  state: 'paused',
  pause_reason: 'round_limit',
  revision: 1,
  rounds_used: 3,
  max_rounds: 3,
};
const goalBar = (page: Page) => page.getByRole('region', { name: 'Current goal' });
const tray = (page: Page) => page.getByRole('region', { name: 'Queued messages' });

test('a task shows its goal and its waiting messages with only its first scripts', async ({
  page,
  request,
}) => {
  await configure(request, { jobs: { source: { goal: GOAL } } });
  await letMessageWait(page);
  await page.goto('/source', { waitUntil: 'commit' });
  await expect(goalBar(page)).toBeVisible();
  await expect(tray(page).getByText(WAITING)).toBeVisible();
  await outlineGone(page);
});

test('a message sent with only the first scripts of its task shows where it waits', async ({
  page,
}) => {
  await letMessageWait(page, false);
  await page.goto('/source', { waitUntil: 'commit' });
  const field = page.getByRole('textbox', { name: 'Add a follow-up' });
  await field.fill(WAITING);
  await field.press('Enter');
  await expect(tray(page).getByText(WAITING)).toBeVisible();
  await expect(field).toHaveValue('');
});

test('a question opens with only the first scripts of its task', async ({ page }) => {
  await askQuestion(page);
  await page.goto('/source', { waitUntil: 'commit' });
  const dialog = page.getByRole('dialog', { name: 'The agent has a question' });
  await expect(dialog.getByRole('radio', { name: 'North' })).toBeFocused();
});

test('the workspace opens with only the first scripts of its task', async ({ page }) => {
  await page.goto('/source', { waitUntil: 'commit' });
  await page.locator('button[aria-controls="job-workspace-pane"]').click();
  const views = page.getByRole('tablist', { name: 'Workspace views' });
  await expect(views.getByRole('tab', { name: 'Git', selected: true })).toBeFocused();
});

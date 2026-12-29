// @vitest-environment jsdom
import { pageConfig, threadQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import { offering, waitingBody } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { getAgentConfig } from '@/lib/api/agents';
import {
  getThreadQueue,
  submitThreadMessage,
  type PendingMessageApi,
} from '@/lib/api/pendingMessages';
import { listSkills } from '@/lib/api/skills';
import { APIError } from '@/lib/utils/errors';
import { JobDetail } from './JobDetail';
import type { AgentJob } from '@/components/features/agents/types';
import { loadPopupParts } from '@/test/popupParts';

// The server fills what a message leaves out from the turn that ran just before it, which may be
// another waiting message's.

const REVIEW = { id: 7, name: 'Review', description: 'Review changes', revision: 1 };
const onFast = () => displayJob({ state: 'running', turnNo: 2, model: 'fast-test' });
const FAST = { model: 'fast-test', model_connection_id: waitingBody('').model_connection_id };

function waiting(more: Partial<PendingMessageApi>): PendingMessageApi {
  return {
    id: 'apmsg_1',
    thread_id: 'ajob_1',
    position: 1,
    state: 'queued',
    revision: 1,
    prompt: 'Quick one first',
    ...more,
  };
}

async function open(job: Partial<AgentJob>, messages: PendingMessageApi[] = []) {
  const state = job.state === 'done' ? 'succeeded' : 'running';
  vi.mocked(getThreadQueue).mockResolvedValue(
    threadQueue({ thread_id: 'ajob_1', pending_messages: messages, latest_job_state: state }),
  );
  const view = render(<JobDetail job={displayJob(job)} userId="alice" />);
  await screen.findByLabelText('Model for this run');
  if (messages.length) await screen.findByRole('region', { name: 'Queued messages' });
  return view;
}

async function send(prompt: string, times = 1) {
  const box = screen.getByLabelText('Add a follow-up');
  fireEvent.change(box, { target: { value: prompt } });
  fireEvent.keyDown(box, { key: 'Enter' });
  await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(times));
  return vi.mocked(submitThreadMessage).mock.lastCall![1];
}

beforeAll(loadPopupParts);

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.mocked(getAgentConfig).mockResolvedValue(pageConfig(offering(['qwen-test', 'fast-test'])));
  vi.mocked(listSkills).mockResolvedValue([REVIEW] as never);
  vi.mocked(submitThreadMessage)
    .mockReset()
    .mockResolvedValue({ pending: waiting({ id: 'apmsg_2', position: 2 }), job: null });
});
afterEach(() => cleanup());

it('names the model it shows behind a message on another one', async () => {
  await open({ state: 'running' }, [waiting(FAST)]);
  expect(await send('Hard one')).toEqual(waitingBody('Hard one'));
});

it('names it also behind a line that has stopped, where nothing runs', async () => {
  await open({ state: 'done' }, [waiting(FAST)]);
  expect(await send('Hard one')).toEqual(waitingBody('Hard one'));
});

it('names the skills it shows behind a message with others', async () => {
  await open({ state: 'running', skills: [REVIEW] }, [waiting({ skill_ids: [] })]);
  expect(await send('Hard one')).toEqual(waitingBody('Hard one', { skill_ids: [7] }));
});

it('leaves the skills to be inherited where nothing changes them', async () => {
  await open({ state: 'running', skills: [REVIEW] }, [waiting({ ...FAST, skill_ids: null })]);
  expect(await send('Hard one')).toEqual(waitingBody('Hard one'));
});

it('names it in an idle chat too, where another tab may just have started a turn', async () => {
  await open({ state: 'done' });
  expect(await send('Go on')).toEqual(waitingBody('Go on'));
});

it('sends what it shows after a failed send, although a turn on another model started', async () => {
  vi.mocked(submitThreadMessage).mockRejectedValueOnce(new TypeError('Load failed'));
  const view = await open({ state: 'done' });
  await send('Hard one');
  await waitFor(() => expect(screen.getByLabelText('Add a follow-up')).toHaveValue('Hard one'));
  view.rerender(<JobDetail job={onFast()} userId="alice" />);
  expect(screen.getByLabelText('Model for this run')).toHaveAccessibleDescription('qwen-test');
  expect(await send('Hard one', 2)).toEqual(waitingBody('Hard one'));
});

it('keeps a model picked while the failing send was under way', async () => {
  let fail!: (cause: unknown) => void;
  vi.mocked(submitThreadMessage).mockReturnValueOnce(new Promise((_, reject) => (fail = reject)));
  await open({ state: 'done' });
  await send('Hard one');
  fireEvent.click(screen.getByLabelText('Model for this run'));
  fireEvent.click(screen.getByRole('option', { name: 'fast-test' }));
  await act(async () => fail(new TypeError('Load failed')));
  expect(screen.getByLabelText('Model for this run')).toHaveAccessibleDescription('fast-test');
  expect(await send('Hard one', 2)).toEqual(waitingBody('Hard one', FAST));
});

it.each([
  ['drops', 'refusal', new APIError('invalid_skill_selection', 'Gone', 400), undefined],
  ['keeps', 'lost answer', new TypeError('Load failed'), [7]],
])('%s the inherited skills it named after a %s', async (_does, _after, cause, next) => {
  vi.mocked(submitThreadMessage).mockRejectedValueOnce(cause);
  const view = await open({ state: 'running', skills: [REVIEW] }, [waiting({ skill_ids: [] })]);
  expect((await send('Hard one')).skill_ids).toEqual([7]);
  await waitFor(() => expect(screen.getByLabelText('Add a follow-up')).toHaveValue('Hard one'));
  // Now it inherits none, like the message in line.
  view.rerender(<JobDetail job={displayJob({ state: 'running', skills: [] })} userId="alice" />);
  expect((await send('Hard one', 2)).skill_ids).toEqual(next);
});

it('keeps the draft and names the model of a message that had already arrived on another', async () => {
  const made = { pending: null, job: { model: 'qwen-test', reasoning_effort: 'high' } };
  vi.mocked(submitThreadMessage).mockRejectedValueOnce(
    new APIError('message_already_arrived', 'Arrived', 409, { made }),
  );
  await open({ state: 'done' });
  fireEvent.click(screen.getByLabelText('Model for this run'));
  fireEvent.click(screen.getByRole('option', { name: 'fast-test' }));
  await send('Continue');
  expect(await screen.findByText(/had already arrived and runs on qwen-test · High/)).toBeVisible();
  expect(screen.getByLabelText('Add a follow-up')).toHaveValue('Continue');
  expect(await send('Continue', 2)).toEqual(waitingBody('Continue', FAST));
});

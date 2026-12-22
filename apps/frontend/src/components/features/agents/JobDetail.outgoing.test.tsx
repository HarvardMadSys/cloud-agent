// @vitest-environment jsdom
import { threadQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getThreadQueue,
  submitThreadMessage,
  type PendingMessageApi,
  type ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';

import { composerDraftStorageKey } from './composer/useComposerDraft';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

const PROMPT = 'Now handle empty input';

function turn(no: number, overrides: Partial<AgentJob> = {}): AgentJob {
  return displayJob({
    id: `job-${no}`,
    turnNo: no,
    threadId: 'thread',
    title: 'Parser',
    prompt: 'Write the parser',
    ...overrides,
  });
}

const queue = (state: string) =>
  threadQueue({
    thread_id: 'thread',
    latest_job_id: 'job-1',
    latest_turn_no: 1,
    latest_job_state: state,
  });

/** A send the test answers when it chooses. */
function heldSend() {
  let answer!: (result: ThreadMessageResultApi) => void;
  let refuse!: (cause: Error) => void;
  vi.mocked(submitThreadMessage).mockImplementationOnce(
    () =>
      new Promise((resolve, reject) => {
        answer = resolve;
        refuse = reject;
      }),
  );
  return {
    answer: (result: ThreadMessageResultApi) => act(async () => answer(result)),
    refuse: (cause: Error) => act(async () => refuse(cause)),
  };
}

const nextTurn = { id: 'job-2', turn_no: 2 } as NonNullable<ThreadMessageResultApi['job']>;
const transcript = () => screen.getByRole('region', { name: 'Task progress' });
const savedDraft = () =>
  JSON.parse(localStorage.getItem(composerDraftStorageKey('alice', 'thread')) ?? 'null')?.value;

async function send(text: string) {
  const box = screen.getByLabelText('Add a follow-up');
  fireEvent.change(box, { target: { value: text } });
  await waitFor(() => expect(screen.getByRole('button', { name: /^(Send|Queue)$/ })).toBeEnabled());
  fireEvent.keyDown(box, { key: 'Enter' });
  await waitFor(() => expect(submitThreadMessage).toHaveBeenCalled());
  return box;
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.mocked(getThreadQueue).mockReset();
  vi.mocked(submitThreadMessage).mockReset();
  window.history.replaceState(null, '', '/job-1');
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('a follow-up that starts the next turn', () => {
  it('shows at once as sending, then as sent, and once when its turn is on the page', async () => {
    vi.mocked(getThreadQueue).mockResolvedValue(queue('succeeded'));
    const request = heldSend();
    const { rerender } = render(<JobDetail job={turn(1)} userId="alice" />);
    // Empty before the send, so a screen reader announces "Sending…" when it fills.
    expect(within(transcript()).getByRole('status')).toBeEmptyDOMElement();

    const box = await send(PROMPT);
    expect(box).toHaveValue('');
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(within(transcript()).getByRole('status')).toHaveTextContent('Sending…');
    // Storage keeps the text until the server has it, for a reload meanwhile.
    expect(savedDraft()).toBe(PROMPT);

    await request.answer({ pending: null, job: nextTurn });
    await waitFor(() => expect(window.location.pathname).toBe('/job-2'));
    expect(within(transcript()).queryByText('Sending…')).not.toBeInTheDocument();
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(box).toHaveValue('');
    expect(savedDraft()).toBe('');

    rerender(
      <JobDetail job={turn(2, { prompt: PROMPT, state: 'queued', attempts: [] })} userId="alice" />,
    );
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(transcript().querySelector('[data-outgoing-message]')).toBeNull();
  });

  it('keeps the finished turn on the page, whole, as the next one takes its place', async () => {
    vi.mocked(getThreadQueue).mockResolvedValue(queue('succeeded'));
    const request = heldSend();
    const REPLY = 'The parser reads every field';
    const events: AgentJob['events'] = [{ kind: 'message', text: REPLY }];
    const { rerender } = render(<JobDetail job={turn(1, { events })} userId="alice" />);
    const pill = screen.getByRole('group', { name: 'Run status' });
    const finished = transcript().querySelector('[data-turn-key="job-1"]')!;
    const reply = within(transcript()).getByText(REPLY);
    expect(pill).toHaveTextContent('Done');

    await send(PROMPT);
    expect(pill).toHaveTextContent('Queued');
    expect(within(transcript()).getAllByText('Write the parser')).toHaveLength(1);
    const starting = transcript().querySelector('[data-outgoing-message]')!;
    expect(finished.nextElementSibling).toBe(starting);

    await request.answer({ pending: null, job: nextTurn });
    const history: NonNullable<AgentJob['historyTurns']> = [
      {
        jobId: 'job-1',
        turnNo: 1,
        state: 'done',
        forkable: false,
        messages: [{ id: 1, role: 'user', content: 'Write the parser', jobId: 'job-1' }],
        events,
      },
    ];
    const next = { prompt: PROMPT, state: 'queued', attempts: [], historyTurns: history } as const;
    rerender(<JobDetail job={turn(2, { ...next, attempts: [] })} userId="alice" />);
    expect(pill).toHaveTextContent('Queued');
    expect(within(transcript()).getByText(REPLY)).toBe(reply);
    expect(transcript().querySelector('[data-turn-key="job-1"]')).toBe(finished);
    expect(transcript().querySelector('[data-turn-key="job-2"]')).toBe(starting);
    expect(within(transcript()).getAllByText('Write the parser')).toHaveLength(1);
  });

  it('puts a failed send back in the box with the reason, and sends it as it was', async () => {
    vi.mocked(getThreadQueue).mockResolvedValue(queue('succeeded'));
    const first = heldSend();
    render(<JobDetail job={turn(1)} userId="alice" />);

    const box = await send(PROMPT);
    expect(box).toHaveValue('');
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);

    await first.refuse(new Error('The server did not answer'));
    expect(await screen.findByRole('alert')).toHaveTextContent('The server did not answer');
    expect(box).toHaveValue(PROMPT);
    expect(within(transcript()).queryByText(PROMPT)).not.toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Run status' })).toHaveTextContent('Done');

    const retry = heldSend();
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(2));
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    await retry.answer({ pending: null, job: nextTurn });
    expect(vi.mocked(submitThreadMessage).mock.calls).toEqual([
      ['thread', { prompt: PROMPT }],
      ['thread', { prompt: PROMPT }],
    ]);
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(box).toHaveValue('');
  });
});

describe('a follow-up sent while a turn runs', () => {
  it('stays in the box until the queue shows it, and only there', async () => {
    vi.mocked(getThreadQueue).mockResolvedValue(queue('running'));
    const request = heldSend();
    render(<JobDetail job={turn(1, { state: 'running' })} userId="alice" />);

    const box = await send(PROMPT);
    expect(box).toHaveValue(PROMPT);
    expect(within(transcript()).queryByText(PROMPT)).not.toBeInTheDocument();
    expect(screen.queryByText('Sending…')).not.toBeInTheDocument();

    const pending: PendingMessageApi = {
      id: 'message-1',
      thread_id: 'thread',
      position: 1,
      state: 'queued',
      revision: 1,
      prompt: PROMPT,
    };
    await request.answer({ pending, job: null });
    await waitFor(() => expect(box).toHaveValue(''));
    expect(
      within(screen.getByRole('region', { name: 'Queued messages' })).getByText(PROMPT),
    ).toBeInTheDocument();
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(document.querySelector('[data-outgoing-message]')).toBeNull();
  });
});

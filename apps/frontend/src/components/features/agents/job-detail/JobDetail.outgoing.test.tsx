// @vitest-environment jsdom
import { laterTurn, settledTurn, threadQueue } from '@/test/jobDetailPage';
import { answerConversation, ReadTaskPage } from '@/test/readTaskPage';
import { displayJob } from '@/test/displayJob';
import { waitingBody } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getThreadQueue,
  submitThreadMessage,
  type PendingMessageApi,
  type ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';

import { resetAgentPush, setAgentPushLive } from '@/components/features/agents/agentPush';
import { composerDraftStorageKey } from '@/components/features/agents/composer/useComposerDraft';
import { JobDetail } from './JobDetail';
import type { AgentJob } from '@/components/features/agents/types';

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

const pendingMessage = (prompt: string): PendingMessageApi => ({
  id: 'message-1',
  thread_id: 'thread',
  position: 1,
  state: 'queued',
  revision: 1,
  prompt,
});

const nextTurn = { id: 'job-2', turn_no: 2 } as NonNullable<ThreadMessageResultApi['job']>;
const transcript = () => screen.getByRole('region', { name: 'Task progress' });
/** What the conversation says to a screen reader about messages on their way. */
const announced = () =>
  within(transcript())
    .getAllByRole('status')
    .map((line) => line.textContent)
    .join('');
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
    expect(announced()).toBe('');

    const box = await send(PROMPT);
    expect(box).toHaveValue('');
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(announced()).toBe('Sending…');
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
    const events: AgentJob['events'] = [{ kind: 'message', text: 'The parser reads every field' }];
    render(<JobDetail job={turn(1, { events })} userId="alice" />);
    const finished = transcript().querySelector('[data-turn-key="job-1"]')!;
    const before = finished.innerHTML;

    const box = await send(PROMPT);
    expect(box).toHaveValue('');
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(screen.getByRole('group', { name: 'Run status' })).toHaveTextContent('Queued');

    await first.refuse(new Error('The server did not answer'));
    expect(await screen.findByRole('alert')).toHaveTextContent('The server did not answer');
    expect(box).toHaveValue(PROMPT);
    expect(within(transcript()).queryByText(PROMPT)).not.toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Run status' })).toHaveTextContent('Done');
    expect(transcript().querySelector('[data-turn-key="job-1"]')).toBe(finished);
    expect(finished.innerHTML).toBe(before);

    const retry = heldSend();
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(2));
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    await retry.answer({ pending: null, job: nextTurn });
    expect(vi.mocked(submitThreadMessage).mock.calls).toEqual([
      ['thread', waitingBody(PROMPT)],
      ['thread', waitingBody(PROMPT)],
    ]);
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(box).toHaveValue('');
  });

  it('keeps what was written in the chat opened again when a send of before fails', async () => {
    vi.mocked(getThreadQueue).mockResolvedValue(queue('succeeded'));
    const first = heldSend();
    const box = () => screen.findByRole('textbox');
    const open = async () => {
      cleanup();
      render(<JobDetail job={turn(1)} userId="alice" />);
      return box();
    };
    await open();
    await send(PROMPT);
    const again = await open();
    expect(again).toHaveValue(PROMPT);
    fireEvent.change(again, { target: { value: 'And then the empty file' } });
    await first.refuse(new Error('The server did not answer'));
    expect(again).toHaveValue('And then the empty file');
    expect(await open()).toHaveValue('And then the empty file');
  });
});

describe.each([
  ['has not said so yet', 'succeeded'],
  ['says it waits for a host', 'queued'],
])(
  'a second follow-up, sent before the page shows the first one’s turn, when the queue %s',
  (_, state) => {
    const SECOND = 'And then the empty file';
    const REPLY = 'The parser reads every field';
    const pill = () => screen.getByRole('group', { name: 'Run status' });

    /** The first message is a turn on the server; the page still shows the finished one. */
    async function firstWaits() {
      vi.mocked(getThreadQueue).mockResolvedValue(queue('succeeded'));
      const first = heldSend();
      const finished = turn(1, { events: [{ kind: 'message', text: REPLY }] });
      const { rerender } = render(<JobDetail job={finished} userId="alice" />);
      await send(PROMPT);
      await first.answer({ pending: null, job: nextTurn });
      await waitFor(() => expect(window.location.pathname).toBe('/job-2'));
      vi.mocked(getThreadQueue).mockResolvedValue({ ...queue(state), latest_job_id: 'job-2' });
      await act(async () => document.dispatchEvent(new Event('visibilitychange')));
      expectFirst();

      const second = heldSend();
      const box = await send(SECOND);
      await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(2));
      // It is not a turn of its own: the box keeps it until the server says where it went.
      expect(box).toHaveValue(SECOND);
      expectFirst();
      return { second, box, rerender };
    }

    /** The first message alone stands as the next turn, after the finished one. */
    function expectFirst() {
      expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
      const [starting, ...others] = transcript().querySelectorAll('[data-outgoing-message]');
      expect(others).toEqual([]);
      expect(starting).toHaveTextContent(PROMPT);
      expect(starting).not.toHaveTextContent('Sending…');
      expect(within(transcript()).getAllByText(REPLY)).toHaveLength(1);
      expect(pill()).toHaveTextContent('Queued');
    }

    it('leaves the first in place when the server queues it', async () => {
      const { second, box, rerender } = await firstWaits();
      const pending = pendingMessage(SECOND);
      await second.answer({ pending, job: null });
      await waitFor(() => expect(box).toHaveValue(''));
      expectFirst();
      const queued = screen.getByRole('region', { name: 'Queued messages' });
      expect(within(queued).getByText(SECOND)).toBeInTheDocument();

      const read = turn(2, { prompt: PROMPT, state: 'queued', attempts: [] });
      rerender(<JobDetail job={read} userId="alice" />);
      expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
      expect(transcript().querySelector('[data-outgoing-message]')).toBeNull();
    });

    it('leaves the first in place when it fails, and keeps its own text in the box', async () => {
      const { second, box } = await firstWaits();
      await second.refuse(new Error('The server did not answer'));
      expect(await screen.findByRole('alert')).toHaveTextContent('The server did not answer');
      expect(box).toHaveValue(SECOND);
      expectFirst();
    });
  },
);

describe('a follow-up sent while a turn runs', () => {
  it('stays in the box until the queue shows it, and only there', async () => {
    vi.mocked(getThreadQueue).mockResolvedValue(queue('running'));
    const request = heldSend();
    render(<JobDetail job={turn(1, { state: 'running' })} userId="alice" />);

    const box = await send(PROMPT);
    expect(box).toHaveValue(PROMPT);
    expect(within(transcript()).queryByText(PROMPT)).not.toBeInTheDocument();
    expect(screen.queryByText('Sending…')).not.toBeInTheDocument();

    await request.answer({ pending: pendingMessage(PROMPT), job: null });
    await waitFor(() => expect(box).toHaveValue(''));
    expect(
      within(screen.getByRole('region', { name: 'Queued messages' })).getByText(PROMPT),
    ).toBeInTheDocument();
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(document.querySelector('[data-outgoing-message]')).toBeNull();
  });
});

describe('a message that arrives after its page was left and opened again', () => {
  const onNewerTurn = vi.fn();
  const page = <ReadTaskPage jobId="ajob_1" onNewerTurn={onNewerTurn} />;
  // The clock would read the queue every few seconds without it.
  beforeEach(() => setAgentPushLive(true));
  afterEach(resetAgentPush);

  it.each([
    ['as it was left', PROMPT, ''],
    ['with the draft changed since', 'And the logs?', 'And the logs?'],
  ])('moves the page to its turn, %s', async (_how, text, left) => {
    const jobs = [settledTurn('ajob_1', 1, { thread_id: 'ajob_1' })];
    answerConversation(jobs);
    vi.mocked(getThreadQueue).mockImplementation(async () =>
      threadQueue({ latest_job_id: 'ajob_1', latest_turn_no: 1, latest_job_state: 'succeeded' }),
    );
    const { answer } = heldSend();
    const view = render(page);
    await screen.findByLabelText('Add a follow-up');
    await send(PROMPT);
    view.unmount();

    render(page);
    const box = await screen.findByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: text } });
    const next = laterTurn({ state: 'running', task_prompt: PROMPT });
    jobs.push(next);
    await answer({ pending: null, job: next });
    await waitFor(() => expect(onNewerTurn).toHaveBeenCalledWith(next.id));
    expect(box).toHaveValue(left);
  });

  it('shows where it waits, if a turn still runs', async () => {
    const running = settledTurn('ajob_1', 1, {
      thread_id: 'ajob_1',
      state: 'running',
      conversation_state: 'running',
    });
    answerConversation([running]);
    const waiting: PendingMessageApi[] = [];
    vi.mocked(getThreadQueue).mockImplementation(async () =>
      threadQueue({
        latest_job_id: 'ajob_1',
        latest_turn_no: 1,
        latest_job_state: 'running',
        pending_messages: [...waiting],
      }),
    );
    const { answer } = heldSend();
    const view = render(page);
    await screen.findByLabelText('Add a follow-up');
    await send(PROMPT);
    view.unmount();

    render(page);
    const box = await screen.findByLabelText('Add a follow-up');
    expect(box).toHaveValue(PROMPT);
    const pending = { ...pendingMessage(PROMPT), thread_id: 'ajob_1' };
    waiting.push(pending);
    await answer({ pending, job: null });
    const queued = await screen.findByRole('region', { name: 'Queued messages' });
    expect(within(queued).getByText(PROMPT)).toBeInTheDocument();
    expect(box).toHaveValue('');
  });
});

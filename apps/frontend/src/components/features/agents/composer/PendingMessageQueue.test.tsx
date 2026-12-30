// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { deleteAttachment } from '@/lib/api/attachments';
import {
  deletePendingMessage,
  editPendingMessage,
  getThreadQueue,
  resumeThreadQueue,
  sendPendingMessageNow,
  type PendingMessageApi,
  type ThreadQueueApi,
} from '@/lib/api/pendingMessages';
import { readAnswered } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';
import { stubMedia } from '@/lib/mediaTestSupport';
import { PHONE_QUERY } from '@/lib/phoneQuery';
import { deferred } from '@/test/deferred';
import { expectReady } from '@/test/heldRequest';

import {
  PUSH_BATCH_MS,
  PUSH_FALLBACK_POLL_MS,
  receiveHint,
  receiveJobChange,
  receiveThreadChange,
  resetAgentPush,
  setAgentPushLive,
} from '../agentPush';
import { PendingMessageQueue } from './PendingMessageQueue';
import { IDLE_QUEUE_POLL_MS, usePendingMessages } from './usePendingMessages';

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn(),
  editPendingMessage: vi.fn(),
  deletePendingMessage: vi.fn(),
  resumeThreadQueue: vi.fn(),
  sendPendingMessageNow: vi.fn(),
}));
vi.mock('@/lib/api/attachments', () => ({ deleteAttachment: vi.fn() }));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn() } }));

function message(overrides: Partial<PendingMessageApi> = {}): PendingMessageApi {
  return {
    id: 'apmsg_a',
    thread_id: 'athr_1',
    position: 1,
    state: 'queued',
    revision: 1,
    prompt: 'A: add a regression test',
    attachments: [],
    last_error: null,
    ...overrides,
  };
}

let server: ThreadQueueApi;

function queueWith(messages: PendingMessageApi[], extra: Partial<ThreadQueueApi> = {}) {
  server = {
    thread_id: 'athr_1',
    pending_messages: messages,
    queue_paused_reason: null,
    latest_job_id: 'ajob_1',
    latest_turn_no: 1,
    latest_job_state: 'running',
    mid_turn_input_supported: false,
    ...extra,
  };
}

/** What the server holds after a write: the message as the write left it. */
function stored(row: PendingMessageApi): PendingMessageApi {
  server = {
    ...server,
    pending_messages: server.pending_messages.map((old) => (old.id === row.id ? row : old)),
  };
  return row;
}

/** The hook and the cards together, the way the composer uses them. */
function Harness({
  onSent,
  onQueue,
  liveTurn,
  compact,
}: {
  onSent?: (jobId: string) => void;
  compact?: boolean;
  liveTurn?: Parameters<typeof PendingMessageQueue>[0]['liveTurn'];
  onQueue?: (queue: ReturnType<typeof usePendingMessages>) => void;
}) {
  const queue = usePendingMessages({
    threadId: 'athr_1',
    active: true,
    onSent: onSent ? (jobId) => onSent(jobId) : undefined,
  });
  onQueue?.(queue);
  return <PendingMessageQueue queue={queue} liveTurn={liveTurn} compact={compact} />;
}

/** An edit the way the server takes it: at the row's revision, or refused. */
async function serverEdit(
  _threadId: string,
  messageId: string,
  revision: number,
  patch: Parameters<typeof editPendingMessage>[3],
) {
  const row = server.pending_messages.find((candidate) => candidate.id === messageId)!;
  if (row.revision !== revision) {
    throw new APIError('revision_conflict', 'changed', 409, { current: structuredClone(row) });
  }
  const prompt = patch.prompt ?? row.prompt;
  const state = patch.state ?? row.state;
  // Only a message that was refused stays refused.
  const last_error = state === 'queued' || row.state === 'queued' ? null : row.last_error;
  return {
    pending: stored({ ...row, ...patch, prompt, state, last_error, revision: row.revision + 1 }),
    job: null,
  };
}

beforeEach(() => {
  vi.resetAllMocks();
  queueWith([
    message(),
    message({ id: 'apmsg_b', position: 2, prompt: 'B: then update the changelog' }),
  ]);
  vi.mocked(getThreadQueue).mockImplementation(async () => structuredClone(server));
  vi.mocked(deleteAttachment).mockResolvedValue(undefined);
});
afterEach(() => {
  cleanup();
  resetAgentPush();
});

describe('PendingMessageQueue', () => {
  it('lists waiting messages in send order under one header, and says why one was refused', async () => {
    queueWith([
      message({ id: 'apmsg_b', position: 2, prompt: 'second' }),
      message({ id: 'apmsg_a', position: 1, prompt: 'first' }),
      message({
        id: 'apmsg_c',
        position: 3,
        prompt: 'refused',
        state: 'held',
        last_error: "Model 'gone' is not available to agent jobs on this deployment.",
      }),
    ]);
    render(<Harness />);

    const region = await screen.findByRole('region', { name: 'Queued messages' });
    const cards = within(region).getAllByRole('listitem');
    expect(cards.map((card) => card.getAttribute('data-message-id'))).toEqual([
      'apmsg_a',
      'apmsg_b',
      'apmsg_c',
    ]);
    expect(within(region).getByRole('button', { name: '3 pending' })).toBeInTheDocument();
    expect(within(cards[0]).queryByText(/Not sent|On hold|Sending/)).toBeNull();
    expect(
      within(cards[2]).getByText(/^Not sent · Model 'gone' is not available/),
    ).toBeInTheDocument();
  });

  it('folds the list away and back under its header', async () => {
    render(<Harness />);
    const toggle = await screen.findByRole('button', { name: '2 pending' });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');

    fireEvent.click(toggle);

    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
    fireEvent.click(toggle);
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
  });

  it('is one line over the Trajectory’s steps until the reader opens it', async () => {
    const { rerender } = render(<Harness compact />);
    const toggle = await screen.findByRole('button', { name: '2 pending' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('list')).toHaveClass('max-h-32');

    rerender(<Harness />);
    expect(screen.getByRole('list')).toHaveClass('max-h-60');
    fireEvent.click(toggle);
    rerender(<Harness compact />);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
  });

  it('says on its folded line that a message was not sent', async () => {
    queueWith([
      message(),
      message({
        id: 'apmsg_c',
        position: 2,
        prompt: 'refused',
        state: 'held',
        last_error: "Model 'gone' is not available to agent jobs on this deployment.",
      }),
    ]);
    render(<Harness compact />);
    const region = await screen.findByRole('region', { name: 'Queued messages' });
    const toggle = within(region).getByRole('button', { name: '2 pending' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(within(region).getByText('Not sent')).toBeVisible();

    fireEvent.click(toggle);
    expect(within(region).queryByText('Not sent')).toBeNull();
    expect(within(region).getByText(/^Not sent · Model 'gone' is not available/)).toBeVisible();
  });

  it('names each message’s actions in words, shown without hovering', async () => {
    render(<Harness />);
    const card = (await screen.findAllByRole('listitem'))[0];
    const actions = within(card).getByRole('button', {
      name: 'Edit queued message',
    }).parentElement!;
    expect(actions).not.toHaveClass('opacity-0');
    expect(within(card).getByRole('button', { name: 'Edit queued message' })).toHaveTextContent(
      'Edit',
    );
    expect(within(card).getByRole('button', { name: 'Delete queued message' })).toHaveTextContent(
      'Delete',
    );
  });

  it('adds nothing to its folded line while every message waits', async () => {
    render(<Harness compact />);
    const region = await screen.findByRole('region', { name: 'Queued messages' });
    await within(region).findByRole('button', { name: '2 pending' });
    expect(within(region).queryByText(/Not sent/)).toBeNull();
  });

  it('holds a message while it is edited and saves it back into line', async () => {
    vi.mocked(editPendingMessage)
      .mockImplementationOnce(async () => ({
        pending: stored(message({ state: 'held', revision: 2 })),
        job: null,
      }))
      .mockImplementationOnce(async () => ({
        pending: stored(message({ revision: 3, prompt: 'A: add a regression test first' })),
        job: null,
      }));
    render(<Harness />);
    const card = (await screen.findAllByRole('listitem'))[0];

    fireEvent.click(within(card).getByRole('button', { name: 'Edit queued message' }));
    await waitFor(() =>
      expect(editPendingMessage).toHaveBeenCalledWith('athr_1', 'apmsg_a', 1, { state: 'held' }),
    );
    const editor = await within(card).findByRole('textbox', { name: 'Edit queued message' });
    fireEvent.change(editor, { target: { value: 'A: add a regression test first' } });
    fireEvent.keyDown(editor, { key: 'Enter', isComposing: true });
    expect(editPendingMessage).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(editor, { key: 'Enter' });

    await waitFor(() =>
      expect(editPendingMessage).toHaveBeenLastCalledWith('athr_1', 'apmsg_a', 2, {
        prompt: 'A: add a regression test first',
        state: 'queued',
      }),
    );
    await waitFor(() =>
      expect(within(card).queryByRole('textbox', { name: 'Edit queued message' })).toBeNull(),
    );
  });

  it('edits only the prompt, so a personal source stays with its message', async () => {
    const personal = {
      model: 'mine',
      model_connection_id: 'mconn_0123456789abcdef0123456789abcdef',
    };
    queueWith([message(personal)]);
    vi.mocked(editPendingMessage)
      .mockResolvedValueOnce({
        pending: stored(message({ ...personal, state: 'held', revision: 2 })),
        job: null,
      })
      .mockResolvedValueOnce({ pending: stored(message({ ...personal, revision: 3 })), job: null });
    render(<Harness />);
    const card = (await screen.findAllByRole('listitem'))[0];
    fireEvent.click(within(card).getByRole('button', { name: 'Edit queued message' }));
    const editor = await within(card).findByRole('textbox', { name: 'Edit queued message' });
    fireEvent.change(editor, { target: { value: 'A: reworded' } });
    fireEvent.keyDown(editor, { key: 'Enter' });
    // No `model`, so no source either: the server keeps both as stored. Sending
    // the model without its connection would move the message to the Gateway.
    await waitFor(() =>
      expect(editPendingMessage).toHaveBeenLastCalledWith('athr_1', 'apmsg_a', 2, {
        prompt: 'A: reworded',
        state: 'queued',
      }),
    );
  });

  it('cancelling an edit lets the message go unchanged', async () => {
    vi.mocked(editPendingMessage)
      .mockImplementationOnce(async () => ({
        pending: stored(message({ state: 'held', revision: 2 })),
        job: null,
      }))
      .mockImplementationOnce(async () => ({
        pending: stored(message({ revision: 3 })),
        job: null,
      }));
    render(<Harness />);
    const card = (await screen.findAllByRole('listitem'))[0];
    fireEvent.click(within(card).getByRole('button', { name: 'Edit queued message' }));
    const editor = await within(card).findByRole('textbox', { name: 'Edit queued message' });
    fireEvent.change(editor, { target: { value: 'never saved' } });

    // An input method's Escape drops the word being composed, not the edit.
    fireEvent.keyDown(editor, { key: 'Escape', isComposing: true });
    expect(editPendingMessage).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(editor, { key: 'Escape' });

    await waitFor(() =>
      expect(editPendingMessage).toHaveBeenLastCalledWith('athr_1', 'apmsg_a', 2, {
        state: 'queued',
      }),
    );
  });

  it.each([
    ['Escape', () => fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Escape' })],
    ['Cancel', () => fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))],
  ])('closes the editor of a refused message with %s, and leaves it held', async (_, cancel) => {
    vi.mocked(editPendingMessage).mockImplementation(serverEdit);
    queueWith([message({ state: 'held', last_error: 'Model gone.' })]);
    render(<Harness />);
    fireEvent.click(await screen.findByRole('button', { name: 'Edit queued message' }));
    await screen.findByRole('textbox', { name: 'Edit queued message' });
    cancel();
    await waitFor(() => expect(screen.queryByRole('textbox')).toBeNull());
    expect(editPendingMessage).not.toHaveBeenCalled();
    expect(screen.getByText('Not sent · Model gone.')).toBeInTheDocument();
  });

  it('puts a message back in line on cancel after a "Send now" that failed', async () => {
    vi.mocked(editPendingMessage).mockImplementation(serverEdit);
    queueWith([message({ last_error: 'The host was unreachable.' })]);
    render(<Harness />);
    fireEvent.click(await screen.findByRole('button', { name: 'Edit queued message' }));
    await screen.findByRole('textbox', { name: 'Edit queued message' });
    await waitFor(() => expect(server.pending_messages[0].state).toBe('held'));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(server.pending_messages[0].state).toBe('queued'));
  });

  it('keeps an unsaved edit while the reader is on another page', async () => {
    vi.mocked(editPendingMessage).mockImplementation(serverEdit);
    const page = render(<Harness />);
    const card = (await screen.findAllByRole('listitem'))[0];
    fireEvent.click(within(card).getByRole('button', { name: 'Edit queued message' }));
    const editor = await within(card).findByRole('textbox', { name: 'Edit queued message' });
    fireEvent.change(editor, { target: { value: 'A: half written' } });
    page.unmount();

    render(<Harness />);
    const returned = await screen.findByRole('textbox', { name: 'Edit queued message' });
    expect(returned).toHaveValue('A: half written');
    // The page just opened, so the message box keeps its focus.
    expect(returned).not.toHaveFocus();
    expect(screen.getByText(/^Held while you edit; nothing behind it is sent/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(server.pending_messages[0]).toMatchObject({
        prompt: 'A: half written',
        state: 'queued',
      }),
    );
    await waitFor(() => expect(screen.queryByRole('textbox')).toBeNull());

    cleanup();
    render(<Harness />);
    expect(await screen.findByText('A: half written')).toBeInTheDocument();
    expect(screen.queryByRole('textbox')).toBeNull();
  });

  it('says that a message is on hold with no editor here, and lets it go on', async () => {
    vi.mocked(editPendingMessage).mockImplementation(serverEdit);
    queueWith([message({ state: 'held', revision: 2 })]);
    render(<Harness />);
    const card = (await screen.findAllByRole('listitem'))[0];
    expect(within(card).getByText(/^On hold/)).toBeVisible();

    fireEvent.click(within(card).getByRole('button', { name: 'Put this message back in line' }));
    await waitFor(() =>
      expect(editPendingMessage).toHaveBeenCalledWith('athr_1', 'apmsg_a', 2, { state: 'queued' }),
    );
    await waitFor(() => expect(within(card).queryByText(/^On hold/)).toBeNull());
  });

  it('offers no way past the hold of a message that was refused', async () => {
    queueWith([message({ state: 'held', last_error: 'Model gone.' })]);
    render(<Harness />);
    const card = (await screen.findAllByRole('listitem'))[0];
    expect(within(card).queryByText(/^On hold/)).toBeNull();
    expect(
      within(card).queryByRole('button', { name: 'Put this message back in line' }),
    ).toBeNull();
  });

  it('saves at the revision the draft was written against, not the one read since', async () => {
    vi.mocked(editPendingMessage).mockImplementation(serverEdit);
    let queue!: ReturnType<typeof usePendingMessages>;
    render(<Harness onQueue={(live) => (queue = live)} />);
    const card = (await screen.findAllByRole('listitem'))[0];
    fireEvent.click(within(card).getByRole('button', { name: 'Edit queued message' }));
    const editor = await within(card).findByRole('textbox', { name: 'Edit queued message' });
    fireEvent.change(editor, { target: { value: 'my version' } });

    const row = server.pending_messages[0];
    stored({ ...row, prompt: 'from the other tab', state: 'queued', revision: row.revision + 1 });
    await act(async () => {
      await queue.refresh();
    });
    expect(within(card).getByText('from the other tab')).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Save' }));

    // Refused: the draft was written against the held revision, 2.
    expect(await within(card).findByRole('alert')).toHaveTextContent(/another tab/);
    expect(editPendingMessage).toHaveBeenLastCalledWith('athr_1', 'apmsg_a', 2, {
      prompt: 'my version',
      state: 'queued',
    });
    expect(server.pending_messages[0].prompt).toBe('from the other tab');
    expect(within(card).getByRole('textbox', { name: 'Edit queued message' })).toHaveValue(
      'my version',
    );

    fireEvent.click(within(card).getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(within(card).queryByRole('textbox', { name: 'Edit queued message' })).toBeNull(),
    );
    expect(editPendingMessage).toHaveBeenLastCalledWith('athr_1', 'apmsg_a', 3, {
      prompt: 'my version',
      state: 'queued',
    });
    expect(server.pending_messages[0].prompt).toBe('my version');
  });

  it('deletes at the revision read, and the card goes', async () => {
    vi.mocked(deletePendingMessage).mockImplementation(async () => {
      server = { ...server, pending_messages: server.pending_messages.slice(1) };
      return { pending: null, job: null };
    });
    render(<Harness />);
    const card = (await screen.findAllByRole('listitem'))[0];

    fireEvent.click(within(card).getByRole('button', { name: 'Delete queued message' }));

    await waitFor(() => expect(deletePendingMessage).toHaveBeenCalledWith('athr_1', 'apmsg_a', 1));
    await waitFor(() => expect(screen.getAllByRole('listitem')).toHaveLength(1));
    expect(screen.getByText('B: then update the changelog')).toBeInTheDocument();
  });

  it('says why a paused queue stopped and continues it on request', async () => {
    queueWith([message()], { queue_paused_reason: 'stopped', latest_job_state: 'cancelled' });
    vi.mocked(resumeThreadQueue).mockImplementation(async () => {
      queueWith([], { latest_job_id: 'ajob_2', latest_turn_no: 2 });
      return { pending: null, job: { id: 'ajob_2' } as never, queue_paused_reason: null };
    });
    const onSent = vi.fn();
    render(<Harness onSent={onSent} />);

    expect(await screen.findByText('Paused: stopped')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Continue sending queued messages' }));

    await waitFor(() => expect(resumeThreadQueue).toHaveBeenCalledWith('athr_1'));
    await waitFor(() => expect(onSent).toHaveBeenCalledWith('ajob_2'));
    await waitFor(() => expect(screen.queryByText('Paused: stopped')).toBeNull());
  });

  it('offers to add to the turn only while one that can take it is live', async () => {
    queueWith([message()], { mid_turn_input_supported: false });
    const { unmount } = render(<Harness />);
    await screen.findAllByRole('listitem');
    expect(screen.queryByRole('button', { name: 'Add to this run now' })).toBeNull();
    unmount();

    queueWith([message()], { mid_turn_input_supported: true, latest_job_state: 'queued' });
    const second = render(<Harness />);
    expectReady(await screen.findByRole('button', { name: 'Add to this run now' }));
    second.unmount();

    queueWith([message()], { mid_turn_input_supported: true, latest_job_state: 'running' });
    const third = render(<Harness />);
    expectReady(await screen.findByRole('button', { name: 'Add to this run now' }));
    third.unmount();

    queueWith([message()], {
      mid_turn_input_supported: true,
      latest_job_state: 'cancelled',
      queue_paused_reason: 'stopped',
    });
    render(<Harness />);
    await screen.findAllByRole('listitem');
    expect(screen.queryByRole('button', { name: 'Add to this run now' })).toBeNull();
  });

  it('adds a message to the live turn at the revision read, and it waits there until taken', async () => {
    queueWith([message(), message({ id: 'apmsg_b', position: 2, prompt: 'B' })], {
      mid_turn_input_supported: true,
    });
    vi.mocked(sendPendingMessageNow).mockImplementation(async () => ({
      pending: stored(message({ state: 'sending', revision: 2 })),
      job: null,
    }));
    const onSent = vi.fn();
    let queue: ReturnType<typeof usePendingMessages> | undefined;
    render(<Harness onSent={onSent} onQueue={(current) => (queue = current)} />);
    const card = (await screen.findAllByRole('listitem'))[0];

    fireEvent.click(within(card).getByRole('button', { name: 'Add to this run now' }));

    await waitFor(() => expect(sendPendingMessageNow).toHaveBeenCalledWith('athr_1', 'apmsg_a', 1));
    const tag = await within(card).findByText('Adding');
    expect(tag).toHaveAttribute(
      'title',
      'Goes in before its next tool call; if this run answers first, it starts the next run.',
    );

    server = { ...server, pending_messages: server.pending_messages.slice(1) };
    await act(async () => {
      await queue!.refresh();
    });
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
    expect(screen.getByText('B')).toBeInTheDocument();
    expect(onSent).not.toHaveBeenCalled();
  });

  it('a message the live turn cannot have stays in line and says why', async () => {
    queueWith([message()], { mid_turn_input_supported: true });
    vi.mocked(sendPendingMessageNow).mockImplementation(async () => ({
      pending: stored(message({ revision: 3 })),
      job: null,
      not_delivered_reason: 'unreachable',
    }));
    render(<Harness />);
    const card = (await screen.findAllByRole('listitem'))[0];

    fireEvent.click(within(card).getByRole('button', { name: 'Add to this run now' }));

    expect(await within(card).findByRole('status')).toHaveTextContent(
      'Could not reach the host of this run; it will be sent when the run ends.',
    );
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
  });

  it('a message with files cannot join the running turn', async () => {
    queueWith(
      [
        message({
          attachments: [
            { id: 41, path: 'uploads/notes.txt', content_type: 'text/plain', size_bytes: 5 },
          ],
        }),
      ],
      { mid_turn_input_supported: true },
    );
    render(<Harness />);
    const card = (await screen.findAllByRole('listitem'))[0];

    const send = within(card).getByRole('button', { name: 'Add to this run now' });

    expect(send).toBeDisabled();
    expect(send).toHaveAttribute(
      'title',
      'A message with files starts a run of its own; it cannot join the run in progress.',
    );
  });

  it("adds only a message that inherits, or matches, the live turn's model and source", async () => {
    const A = 'mconn_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
    const B = 'mconn_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';
    const cases: {
      live: { model: string; modelConnectionId?: string | null };
      chosen: Partial<PendingMessageApi>;
      allowed: boolean;
    }[] = [
      { live: { model: 'mine', modelConnectionId: A }, chosen: {}, allowed: true },
      {
        live: { model: 'mine', modelConnectionId: A },
        chosen: { model: 'mine', model_connection_id: A },
        allowed: true,
      },
      { live: { model: 'gpt-5' }, chosen: { model: 'gpt-5' }, allowed: true },
      {
        live: { model: 'mine' },
        chosen: { model: 'mine', model_connection_id: A },
        allowed: false,
      },
      { live: { model: 'mine', modelConnectionId: A }, chosen: { model: 'mine' }, allowed: false },
      {
        live: { model: 'mine', modelConnectionId: A },
        chosen: { model: 'mine', model_connection_id: B },
        allowed: false,
      },
    ];
    for (const { live, chosen, allowed } of cases) {
      queueWith([message(chosen)], { mid_turn_input_supported: true });
      const view = render(<Harness liveTurn={live} />);
      const card = (await screen.findAllByRole('listitem'))[0];
      const send = within(card).getByRole('button', { name: 'Add to this run now' });
      if (allowed) {
        expectReady(send);
      } else {
        expect(send).toBeDisabled();
        expect(send).toHaveAttribute(
          'title',
          'This message uses a different model or source than the run in progress, so it starts its own next run.',
        );
      }
      view.unmount();
    }
  });

  it("adds only a message that names no skills, or the live turn's", async () => {
    const cases: { live: number[]; chosen: number[] | null; allowed: boolean }[] = [
      { live: [3], chosen: null, allowed: true },
      { live: [3, 12], chosen: [12, 3], allowed: true },
      { live: [], chosen: [3], allowed: false },
      { live: [3], chosen: [], allowed: false },
    ];
    for (const { live, chosen, allowed } of cases) {
      queueWith([message({ skill_ids: chosen })], { mid_turn_input_supported: true });
      const view = render(<Harness liveTurn={{ model: 'mine', skillIds: live }} />);
      const card = (await screen.findAllByRole('listitem'))[0];
      const send = within(card).getByRole('button', { name: 'Add to this run now' });
      if (allowed) {
        expectReady(send);
      } else {
        expect(send).toBeDisabled();
        expect(send).toHaveAttribute(
          'title',
          'This message uses different skills than the run in progress, so it starts its own next run.',
        );
      }
      view.unmount();
    }
  });

  it('keeps a message in line when the server refuses it for another model or source', async () => {
    queueWith([message()], { mid_turn_input_supported: true });
    vi.mocked(sendPendingMessageNow).mockRejectedValue(
      new APIError('send_now_model_mismatch', 'different model', 409),
    );
    render(<Harness />);
    const card = (await screen.findAllByRole('listitem'))[0];
    fireEvent.click(within(card).getByRole('button', { name: 'Add to this run now' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This message uses a different model or source than the run in progress',
    );
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
  });
});

describe('usePendingMessages', () => {
  it('retains waiting messages after a failed read and clears the stale notice on retry', async () => {
    let queue!: ReturnType<typeof usePendingMessages>;
    render(
      <Harness
        onQueue={(value) => {
          queue = value;
        }}
      />,
    );
    await screen.findByText('A: add a regression test');
    vi.mocked(getThreadQueue).mockRejectedValueOnce(new Error('Offline'));
    await act(async () => queue.refresh());
    expect(screen.getByText('A: add a regression test')).toBeInTheDocument();
    expect(
      screen.getByText('Refresh failed — showing the last successful read.'),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(queue.refreshError).toBeNull());
    expect(
      screen.queryByText('Refresh failed — showing the last successful read.'),
    ).not.toBeInTheDocument();
  });

  it('keeps waiting messages without a notice while the server does not answer, and reads once it does', async () => {
    let queue!: ReturnType<typeof usePendingMessages>;
    render(
      <Harness
        onQueue={(value) => {
          queue = value;
        }}
      />,
    );
    await screen.findByText('A: add a regression test');
    vi.mocked(getThreadQueue).mockRejectedValueOnce(new APIError('NETWORK_ERROR', 'Failed'));
    await act(async () => queue.refresh());
    expect(screen.getByText('A: add a regression test')).toBeInTheDocument();
    expect(queue.refreshError).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();

    const reads = vi.mocked(getThreadQueue).mock.calls.length;
    act(() => readAnswered());
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalledTimes(reads + 1));
  });

  it('lets an older read that went unanswered after a newer one was answered ask for nothing', async () => {
    let queue!: ReturnType<typeof usePendingMessages>;
    render(
      <Harness
        onQueue={(value) => {
          queue = value;
        }}
      />,
    );
    await screen.findByText('A: add a regression test');
    let fail!: (cause: unknown) => void;
    vi.mocked(getThreadQueue).mockImplementationOnce(
      () =>
        new Promise((_, reject) => {
          fail = reject;
        }),
    );
    const older = queue.refresh();
    await act(async () => queue.refresh());
    await act(async () => {
      fail(new APIError('NETWORK_ERROR', 'Failed'));
      await older;
    });

    // The newer read was answered: the queue on screen is current, and the
    // end of the outage the older read began reads nothing again.
    const reads = vi.mocked(getThreadQueue).mock.calls.length;
    act(() => readAnswered());
    await act(async () => {});
    expect(getThreadQueue).toHaveBeenCalledTimes(reads);
    expect(queue.refreshError).toBeNull();
  });

  it('does not stack its timer’s reads behind a slow one, but reads at once for news', async () => {
    vi.useFakeTimers();
    try {
      renderHook(() => usePendingMessages({ threadId: 'athr_1', active: true }));
      await act(async () => {});
      const slow = deferred<ThreadQueueApi>();
      vi.mocked(getThreadQueue).mockReset().mockReturnValue(slow.promise);
      await act(async () => vi.advanceTimersByTimeAsync(10_000));
      expect(getThreadQueue).toHaveBeenCalledTimes(1);

      await act(async () => document.dispatchEvent(new Event('visibilitychange')));
      expect(getThreadQueue).toHaveBeenCalledTimes(2);

      await act(async () => slow.resolve(structuredClone(server)));
      await act(async () => vi.advanceTimersByTimeAsync(2_000));
      expect(getThreadQueue).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it('replaces a read left unanswered for 30 seconds, and never applies its answer', async () => {
    vi.useFakeTimers();
    try {
      const { result } = renderHook(() => usePendingMessages({ threadId: 'athr_1', active: true }));
      await act(async () => {});
      const lost = deferred<ThreadQueueApi>();
      const next = deferred<ThreadQueueApi>();
      vi.mocked(getThreadQueue)
        .mockReset()
        .mockReturnValueOnce(lost.promise)
        .mockReturnValue(next.promise);
      await act(async () => vi.advanceTimersByTimeAsync(30_000));
      expect(getThreadQueue).toHaveBeenCalledTimes(1);
      await act(async () => vi.advanceTimersByTimeAsync(2_000));
      expect(getThreadQueue).toHaveBeenCalledTimes(2);
      expect(vi.mocked(getThreadQueue).mock.calls[0][1]?.aborted).toBe(true);

      await act(async () => lost.resolve({ ...structuredClone(server), pending_messages: [] }));
      expect(result.current.messages).toHaveLength(2);
      await act(async () => next.resolve({ ...structuredClone(server), pending_messages: [] }));
      expect(result.current.messages).toHaveLength(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not poll a hidden tab and reads immediately when visible again', async () => {
    vi.useFakeTimers();
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    try {
      const { result } = renderHook(() => usePendingMessages({ threadId: 'athr_1', active: true }));
      await act(async () => {});
      const reads = vi.mocked(getThreadQueue).mock.calls.length;
      visibility.mockReturnValue('hidden');
      await act(async () => vi.advanceTimersByTimeAsync(10_000));
      expect(getThreadQueue).toHaveBeenCalledTimes(reads);
      expect(result.current.messages).toHaveLength(2);
      visibility.mockReturnValue('visible');
      await act(async () => document.dispatchEvent(new Event('visibilitychange')));
      expect(getThreadQueue).toHaveBeenCalledTimes(reads + 1);
    } finally {
      visibility.mockRestore();
      vi.useRealTimers();
    }
  });
  it.each([
    [false, IDLE_QUEUE_POLL_MS],
    [true, PUSH_FALLBACK_POLL_MS],
  ])(
    'retries an unread idle queue, then stops polling (push live: %s)',
    async (pushLive, interval) => {
      vi.useFakeTimers();
      try {
        queueWith([], { latest_job_state: 'succeeded' });
        vi.mocked(getThreadQueue).mockRejectedValue(new Error('Temporary read failure'));
        act(() => setAgentPushLive(pushLive));
        const { result } = renderHook(() =>
          usePendingMessages({ threadId: 'athr_1', active: false }),
        );
        await act(async () => {});
        expect(result.current.loaded).toBe(false);
        const reads = vi.mocked(getThreadQueue).mock.calls.length;

        vi.mocked(getThreadQueue).mockResolvedValue(structuredClone(server));
        await act(async () => vi.advanceTimersByTimeAsync(interval));
        expect(getThreadQueue).toHaveBeenCalledTimes(reads + 1);
        expect(result.current.loaded).toBe(true);
        expect(result.current.messages).toEqual([]);

        await act(async () => vi.advanceTimersByTimeAsync(interval * 2));
        expect(getThreadQueue).toHaveBeenCalledTimes(reads + 1);
      } finally {
        vi.useRealTimers();
      }
    },
  );

  it('reports a message the server sent, with the turn it follows', async () => {
    const onSent = vi.fn();
    const { result } = renderHook(() =>
      usePendingMessages({ threadId: 'athr_1', active: true, onSent }),
    );
    await waitFor(() => expect(result.current.messages).toHaveLength(2));

    queueWith([message({ id: 'apmsg_b', position: 2, prompt: 'B' })], {
      latest_job_id: 'ajob_2',
      latest_turn_no: 2,
      latest_job_state: 'queued',
    });
    await act(async () => {
      await result.current.refresh();
    });

    expect(onSent).toHaveBeenCalledExactlyOnceWith('ajob_2', { requested: false, after: 'ajob_1' });
    expect(result.current.messages.map((row) => row.id)).toEqual(['apmsg_b']);
    await act(async () => {
      await result.current.refresh();
    });
    expect(onSent).toHaveBeenCalledTimes(1);
  });

  it('reports a message this page sent even when no read saw it waiting', async () => {
    queueWith([]);
    const onSent = vi.fn();
    const { result } = renderHook(() =>
      usePendingMessages({ threadId: 'athr_1', active: true, onSent }),
    );
    await waitFor(() => expect(result.current.loaded).toBe(true));

    // Sent while ajob_1 runs; ajob_1 ends before the next read, and the server
    // sends the message as the next turn.
    act(() => {
      result.current.apply({ pending: message(), job: null });
    });
    expect(result.current.messages.map((row) => row.id)).toEqual(['apmsg_a']);
    queueWith([], { latest_job_id: 'ajob_2', latest_turn_no: 2, latest_job_state: 'queued' });
    await act(async () => {
      await result.current.refresh();
    });

    expect(onSent).toHaveBeenCalledExactlyOnceWith('ajob_2', { requested: false, after: 'ajob_1' });
    expect(result.current.messages).toEqual([]);
  });

  it('does not mistake a message this page deleted for one that was sent', async () => {
    const onSent = vi.fn();
    vi.mocked(deletePendingMessage).mockResolvedValue({ pending: null, job: null });
    const { result } = renderHook(() =>
      usePendingMessages({ threadId: 'athr_1', active: true, onSent }),
    );
    await waitFor(() => expect(result.current.messages).toHaveLength(2));

    await act(async () => {
      await result.current.remove(result.current.messages[0]);
    });
    queueWith([message({ id: 'apmsg_b', position: 2 })], { latest_job_id: 'ajob_round' });
    await act(async () => {
      await result.current.refresh();
    });

    expect(onSent).not.toHaveBeenCalled();
  });

  it('deletes the files of a message once the message is deleted, and only then', async () => {
    queueWith([
      message({
        attachments: [
          { id: 41, path: 'a.pdf', content_type: 'application/pdf', size_bytes: 5 },
          { id: 42, path: 'b.pdf', content_type: 'application/pdf', size_bytes: 5 },
        ],
      }),
    ]);
    const { result } = renderHook(() => usePendingMessages({ threadId: 'athr_1', active: true }));
    await waitFor(() => expect(result.current.messages).toHaveLength(1));

    // Refused: the message still waits, or is a turn by now, and its files go with it.
    vi.mocked(deletePendingMessage).mockRejectedValueOnce(
      new APIError('revision_conflict', 'changed', 409),
    );
    await act(async () => {
      await result.current.remove(result.current.messages[0]);
    });
    expect(deleteAttachment).not.toHaveBeenCalled();

    vi.mocked(deletePendingMessage).mockResolvedValue({ pending: null, job: null });
    // A file that is already gone does not turn the deletion into a failure.
    vi.mocked(deleteAttachment).mockRejectedValueOnce(
      new APIError('upload_not_found', 'gone', 404),
    );
    await act(async () => {
      expect(await result.current.remove(result.current.messages[0])).toMatchObject({ ok: true });
    });
    expect(vi.mocked(deleteAttachment).mock.calls.map(([id]) => id)).toEqual([41, 42]);
  });

  it('never lets an older read put back a queue a newer answer replaced', async () => {
    let answer!: (queue: ThreadQueueApi) => void;
    const { result } = renderHook(() => usePendingMessages({ threadId: 'athr_1', active: false }));
    await waitFor(() => expect(result.current.loaded).toBe(true));
    vi.mocked(getThreadQueue).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          answer = resolve;
        }),
    );
    const slow = result.current.refresh();
    act(() => {
      result.current.apply({ pending: message({ id: 'apmsg_new', position: 9 }), job: null });
    });
    await act(async () => {
      answer({ ...server, pending_messages: [] });
      await slow;
    });

    expect(result.current.messages.map((row) => row.id)).toContain('apmsg_new');
  });

  it('reads the queue once when a conversation opens, and again when its turn starts or ends', async () => {
    const { result, rerender } = renderHook(
      ({ active }) => usePendingMessages({ threadId: 'athr_1', active }),
      { initialProps: { active: true } },
    );
    await waitFor(() => expect(result.current.loaded).toBe(true));
    expect(vi.mocked(getThreadQueue).mock.calls).toEqual([['athr_1']]);

    rerender({ active: false });
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalledTimes(2));
    rerender({ active: true });
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalledTimes(3));
  });
});

describe('the queue with the owner change stream', () => {
  it('reads a pushed change to its queue at once and drops the two-second clock', async () => {
    vi.useFakeTimers();
    try {
      act(() => setAgentPushLive(true));
      renderHook(() => usePendingMessages({ threadId: 'athr_1', active: true }));
      await act(async () => {});
      const reads = vi.mocked(getThreadQueue).mock.calls.length;

      await act(async () => vi.advanceTimersByTimeAsync(5_000));
      expect(getThreadQueue).toHaveBeenCalledTimes(reads);

      await act(async () => {
        receiveHint('queue', 'athr_1');
        await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
      });
      expect(getThreadQueue).toHaveBeenCalledTimes(reads + 1);

      await act(async () => {
        receiveHint('queue', 'athr_other');
        await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
      });
      expect(getThreadQueue).toHaveBeenCalledTimes(reads + 1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('offers to add to a first turn once its sandbox is there, until the turn stops', async () => {
    vi.useFakeTimers();
    try {
      act(() => setAgentPushLive(true));
      queueWith([message()], { mid_turn_input_supported: false });
      render(<Harness />);
      await act(async () => {});
      const add = () => screen.queryByRole('button', { name: 'Add to this run now' });
      expect(screen.getAllByRole('listitem')).toHaveLength(1);
      expect(add()).toBeNull();
      const pushed = async (push: () => void) => {
        await act(async () => {
          push();
          await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
        });
      };

      queueWith([message()], { mid_turn_input_supported: true });
      await pushed(() => receiveHint('queue', 'athr_1'));
      expectReady(add()!);

      // The owner stopped the turn: it still runs, and takes nothing more.
      queueWith([message()], { mid_turn_input_supported: false });
      await pushed(() =>
        receiveJobChange({ id: 'ajob_1', thread_id: 'athr_1', revision: 3, state: 'running' }),
      );
      expect(add()).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('reads the queue for a change to its conversation, not for an answer stored in it', async () => {
    vi.useFakeTimers();
    try {
      act(() => setAgentPushLive(true));
      renderHook(() => usePendingMessages({ threadId: 'athr_1', active: true }));
      await act(async () => {});
      const reads = vi.mocked(getThreadQueue).mock.calls.length;
      const push = async (revision: number, second: number) => {
        await act(async () => {
          receiveThreadChange({
            id: 'athr_1',
            revision,
            title: 'Task',
            title_source: 'generated',
            pinned_at: null,
            archived_at: null,
            deleted_at: null,
            updated_at: `2026-12-03T10:00:${String(second).padStart(2, '0')}Z`,
          });
          await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
        });
      };

      await push(1, 0);
      expect(getThreadQueue).toHaveBeenCalledTimes(reads + 1);
      for (let answer = 1; answer <= 10; answer += 1) await push(1 + answer, answer);
      expect(getThreadQueue).toHaveBeenCalledTimes(reads + 1);
      await push(12, 10);
      expect(getThreadQueue).toHaveBeenCalledTimes(reads + 2);
      // The queue resumed while the turn runs, and an answer, sent as one push:
      // only its revision, two on, tells it from an answer's.
      await push(14, 11);
      expect(getThreadQueue).toHaveBeenCalledTimes(reads + 3);
      await push(15, 12);
      expect(getThreadQueue).toHaveBeenCalledTimes(reads + 3);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('on a phone', () => {
  beforeEach(() => stubMedia((query) => query === PHONE_QUERY));
  afterEach(() => vi.unstubAllGlobals());

  it('says of one message that it is next, and folds several under their number', async () => {
    queueWith([message()]);
    const { unmount } = render(<Harness />);
    expect(await screen.findByText('A: add a regression test')).toHaveTextContent('Next:');
    unmount();

    queueWith([
      message(),
      message({ id: 'apmsg_b', position: 2, prompt: 'B: then the changelog' }),
    ]);
    render(<Harness />);
    const heading = await screen.findByRole('button', { expanded: false });
    expect(screen.queryByText('B: then the changelog')).toBeNull();
    fireEvent.click(heading);
    expect(screen.getByText('B: then the changelog')).toBeInTheDocument();
  });

  it('leaves a message open in its editor when another one comes', async () => {
    // An id of its own: a left editor comes back with its message, in another test too.
    const edited = { id: 'apmsg_edited' };
    queueWith([message(edited)]);
    vi.mocked(editPendingMessage).mockResolvedValueOnce({
      pending: stored(message({ ...edited, state: 'held', revision: 2 })),
      job: null,
    });
    render(<Harness />);
    fireEvent.click(await screen.findByRole('button', { name: 'Edit queued message' }));
    const editor = await screen.findByRole('textbox', { name: 'Edit queued message' });
    queueWith([
      message({ ...edited, state: 'held' }),
      message({ id: 'apmsg_b', position: 2, prompt: 'B: then the changelog' }),
    ]);
    act(() => receiveHint('queue', 'athr_1'));
    await screen.findByText('B: then the changelog', {}, { timeout: 3000 });
    expect(editor).toBeInTheDocument();
  });

  it('keeps one message in view on the tabs where the queue is compact, and once others have gone', async () => {
    queueWith([message()]);
    render(<Harness compact />);
    expect(await screen.findByText('A: add a regression test')).toBeInTheDocument();
    cleanup();

    queueWith([
      message(),
      message({ id: 'apmsg_b', position: 2, prompt: 'B: then the changelog' }),
    ]);
    render(<Harness />);
    const heading = await screen.findByRole('button', { expanded: false });
    fireEvent.click(heading);
    fireEvent.click(heading);
    expect(screen.queryByText('B: then the changelog')).toBeNull();
    queueWith([message({ id: 'apmsg_b', position: 2, prompt: 'B: then the changelog' })]);
    act(() => receiveHint('queue', 'athr_1'));
    expect(
      await screen.findByText('B: then the changelog', {}, { timeout: 3000 }),
    ).toHaveTextContent('Next:');
  });
});

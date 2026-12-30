// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import toast from 'react-hot-toast';
import { beforeEach, expect, it, vi } from 'vitest';

import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { submitThreadMessage, type ThreadMessageResultApi } from '@/lib/api/pendingMessages';
import { readAnswered } from '@/lib/api/serverReach';
import { useAction } from '@/lib/useAction';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { useGoalCommand } from '../goal/useGoalCommand';
import {
  clearComposerDrafts,
  useComposerDraftStore,
  useComposerDraftValue,
} from './useComposerDraft';
import { useMessageSend } from './useMessageSend';

vi.mock('react-hot-toast', () => ({ default: vi.fn() }));
vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  submitThreadMessage: vi.fn(),
}));

const ANSWER = { pending: null, job: { id: 'job-2' } } as unknown as ThreadMessageResultApi;
const sent = () => vi.mocked(submitThreadMessage).mock.calls.map(([, body]) => body.prompt);

const apply = vi.fn();
const reset = vi.fn();
const whileSending = vi.fn(<T,>(request: Promise<T>) => request);
const writeGoal = vi.fn<(objective: string) => Promise<void>>();
const describeFailure = vi.fn((cause: unknown, name: unknown) => `${String(name)}: ${cause}`);
const compose = vi.fn();
const onSent = vi.fn();

/** A chat with its draft, its commands and what it sends. */
function open(text?: string) {
  const view = renderHook(() => {
    const draft = useComposerDraftStore({ userId: 'owner', threadId: 'thread' });
    const action = useAction<'draft' | 'goal' | 'retry'>(describeFailure);
    const { send, sendOwn, waiting } = useMessageSend<'goal' | 'retry'>({
      action,
      threadId: 'thread',
      queue: { apply },
      draft,
      files: { whileSending, reset } as never,
      box: { current: null },
      blocked: false,
      compose,
      onSent,
    });
    const retry = () => sendOwn('retry', { prompt: 'The first message' }, 'retry:1');
    const command = useGoalCommand({
      value: useComposerDraftValue(draft),
      setValue: draft.setValue,
      focusComposer: () => {},
      setHint: () => {},
      onApply: async (objective) => {
        await action.run(() => writeGoal(objective), 'goal');
      },
      onError: () => {},
      goals: true,
      actions: { retry: { run: () => void retry() } },
    });
    return { draft, action, send, waiting, retry, command };
  });
  if (text) act(() => view.result.current.draft.setValue(text));
  const chat = () => view.result.current;
  return { ...view, chat, text: () => chat().draft.capture().value };
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  vi.mocked(submitThreadMessage).mockResolvedValue(ANSWER);
  writeGoal.mockResolvedValue(undefined);
  compose.mockResolvedValue({});
});

it('sends one message for two presses at once', async () => {
  const { chat, text } = open('Why keep the files?');
  await act(async () => {
    const { send } = chat();
    await Promise.all([send(), send()]);
  });
  expect(sent()).toEqual(['Why keep the files?']);
  expect(text()).toBe('');
});

it.each([
  ['/goal All tests pass', []],
  ['/retry', ['The first message']],
])('runs %s once for two presses at once, and sends no such text', async (text, messages) => {
  const view = open(text);
  const { send, command } = view.chat();
  await act(async () => {
    await Promise.all([send(command.submit), send(command.submit)]);
  });
  expect(sent()).toEqual(messages);
  expect(writeGoal).toHaveBeenCalledTimes(messages.length ? 0 : 1);
  expect(view.text()).toBe('');
});

it('keeps what was typed after the command, which a second press did not empty', async () => {
  const written = deferred();
  writeGoal.mockReturnValue(written.promise);
  const { chat, text } = open('/goal All tests pass');
  const { send, command } = chat();
  let both!: Promise<unknown>;
  act(() => void (both = Promise.all([send(command.submit), send(command.submit)])));
  act(() => chat().draft.setValue('Next, the docs'));
  await act(async () => {
    written.resolve();
    await both;
  });
  expect(text()).toBe('Next, the docs');
  expect(sent()).toEqual([]);
});

it('does nothing for a message of its own while a goal is written', async () => {
  const written = deferred();
  writeGoal.mockReturnValue(written.promise);
  const { chat } = open('/goal All tests pass');
  let goal!: Promise<unknown>;
  act(() => void (goal = chat().send(chat().command.submit)));
  await act(async () => void (await chat().retry()));
  await act(async () => {
    written.resolve();
    await goal;
  });
  expect(sent()).toEqual([]);
});

it('sends what was typed while the draft was looked up, and keeps what was typed after', async () => {
  const lookedUp = deferred<boolean>();
  const answered = deferred<ThreadMessageResultApi>();
  vi.mocked(submitThreadMessage).mockReturnValue(answered.promise);
  const { chat, text } = open('Why keep');
  let sending!: Promise<unknown>;
  act(() => void (sending = chat().send(() => lookedUp.promise)));
  act(() => chat().draft.setValue('Why keep the files?'));
  await act(async () => lookedUp.resolve(false));
  expect(sent()).toEqual(['Why keep the files?']);
  act(() => chat().draft.setValue('And the logs?'));
  await act(async () => {
    answered.resolve(ANSWER);
    await sending;
  });
  expect(text()).toBe('And the logs?');
});

it('leaves the draft and its files alone when it sends a message of its own', async () => {
  const { chat, text } = open('Not ready yet');
  await act(async () => void (await chat().retry()));
  expect(submitThreadMessage).toHaveBeenCalledExactlyOnceWith(
    'thread',
    { prompt: 'The first message' },
    { requestId: 'retry:1' },
  );
  expect(apply).toHaveBeenCalledExactlyOnceWith(ANSWER);
  expect(text()).toBe('Not ready yet');
  expect(whileSending).not.toHaveBeenCalled();
  expect(reset).not.toHaveBeenCalled();
});

it('sends nothing, and says nothing, when the draft is not to go after all', async () => {
  compose.mockResolvedValue(null);
  const { chat, text } = open('Why keep the files?');
  await act(async () => void (await chat().send()));
  expect(sent()).toEqual([]);
  expect(chat().action.error).toBeNull();
  expect(text()).toBe('Why keep the files?');
});

it('announces a change of the conversation only for a page that may have missed it', async () => {
  const announced = vi.fn();
  const stop = onAgentSessionsChanged(announced);
  const here = open('Why keep the files?');
  await act(async () => void (await here.chat().send()));
  expect(announced).not.toHaveBeenCalled();
  here.unmount();

  const answer = deferred<ThreadMessageResultApi>();
  vi.mocked(submitThreadMessage).mockReturnValue(answer.promise);
  const gone = open('And the logs?');
  act(() => void gone.chat().send());
  gone.unmount();
  await act(async () => answer.resolve(ANSWER));
  expect(announced).toHaveBeenCalledExactlyOnceWith({ threadIds: ['thread'] });
  stop();
});

it('forgets a draft that went after the reader had left, and tells the page nothing', async () => {
  const answered = deferred<ThreadMessageResultApi>();
  vi.mocked(submitThreadMessage).mockReturnValue(answered.promise);
  const { chat, unmount } = open('Why keep the files?');
  let sending!: Promise<unknown>;
  await act(async () => void (sending = chat().send()));
  unmount();
  answered.resolve(ANSWER);
  expect(await sending).toBeNull();
  expect(onSent).not.toHaveBeenCalled();
  expect(open().text()).toBe('');
});

it('words a failure only by what failed last', async () => {
  vi.mocked(submitThreadMessage).mockRejectedValueOnce('offline');
  const { chat } = open('Why keep the files?');
  await act(async () => void (await chat().retry()));
  expect(chat().action.error).toBe('retry: offline');

  describeFailure.mockClear();
  act(() => chat().action.clear());
  expect(chat().action.error).toBeNull();
  vi.mocked(submitThreadMessage).mockRejectedValueOnce('refused');
  await act(async () => void (await chat().send()));
  expect(chat().action.error).toBe('draft: refused');
  expect(describeFailure.mock.calls.every((call) => call.join() === 'refused,draft')).toBe(true);
});

const noAnswer = () => new APIError('NETWORK_ERROR', 'Failed to fetch');

it('keeps a message while the server is out of reach, and sends it once it is back', async () => {
  vi.mocked(submitThreadMessage).mockRejectedValueOnce(noAnswer());
  const { chat, text } = open('Why keep the files?');
  await act(async () => void chat().send());
  expect(chat().waiting).not.toBeNull();
  expect(chat().action.error).toBeNull();
  expect(onSent).not.toHaveBeenCalled();
  await act(async () => readAnswered());
  expect(sent()).toEqual(['Why keep the files?', 'Why keep the files?']);
  expect(chat().waiting).toBeNull();
  expect(onSent).toHaveBeenCalledOnce();
  expect(text()).toBe('');
});

it('puts a message that is taken back in the box, without an error', async () => {
  vi.mocked(submitThreadMessage).mockRejectedValue(noAnswer());
  const { chat, text } = open('Why keep the files?');
  await act(async () => void chat().send());
  await act(async () => chat().waiting?.takeBack());
  expect(chat().waiting).toBeNull();
  expect(chat().action.busy).toBe(false);
  expect(chat().action.error).toBeNull();
  expect(text()).toBe('Why keep the files?');
  await act(async () => readAnswered());
  expect(sent()).toHaveLength(1);
});

it('offers no way back while a try is out', async () => {
  const second = deferred<ThreadMessageResultApi>();
  vi.mocked(submitThreadMessage)
    .mockRejectedValueOnce(noAnswer())
    .mockReturnValueOnce(second.promise);
  const { chat } = open('Why keep the files?');
  await act(async () => void chat().send());
  await act(async () => readAnswered());
  expect(chat().waiting).toBeNull();
  await act(async () => second.reject(noAnswer()));
  expect(chat().waiting).not.toBeNull();
});

it('sends what was changed after a message is taken back', async () => {
  vi.mocked(submitThreadMessage).mockRejectedValueOnce(noAnswer());
  const { chat } = open('Why keep the files?');
  await act(async () => void chat().send());
  await act(async () => chat().waiting?.takeBack());
  act(() => chat().draft.setValue('Why keep the folder?'));
  await act(async () => void chat().send());
  expect(sent()).toEqual(['Why keep the files?', 'Why keep the folder?']);
});

it.each([
  [{}, 'Your message may not have been sent. It is saved as a draft.'],
  [
    { attachment_ids: ['a'] },
    'Your message may not have been sent. It is saved as a draft, without its files.',
  ],
])(
  'sends nothing more once the reader has left, says so, and keeps the text',
  async (rest, said) => {
    compose.mockResolvedValue(rest);
    vi.mocked(submitThreadMessage).mockRejectedValue(noAnswer());
    const { chat, unmount } = open('Why keep the files?');
    await act(async () => void chat().send());
    expect(toast).not.toHaveBeenCalled();
    unmount();
    await act(async () => readAnswered());
    expect(sent()).toHaveLength(1);
    expect(vi.mocked(toast).mock.calls).toEqual([[said]]);
    expect(open().text()).toBe('Why keep the files?');
  },
);

it('sends nothing for an account that signed out while a message waited', async () => {
  vi.mocked(submitThreadMessage).mockRejectedValue(noAnswer());
  const { chat, unmount } = open('Why keep the files?');
  await act(async () => void chat().send());
  clearComposerDrafts('owner');
  unmount();
  await act(async () => readAnswered());
  expect(sent()).toHaveLength(1);
  expect(toast).not.toHaveBeenCalled();
  expect(open().text()).toBe('');
});

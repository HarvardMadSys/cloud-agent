// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { useRef, useState } from 'react';
import { act, render, screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

import { submitThreadMessage, type ThreadMessageResultApi } from '@/lib/api/pendingMessages';
import { readAnswered } from '@/lib/api/serverReach';
import { onPhone } from '@/lib/phoneScreen';
import { onTouchScreen } from '@/lib/touchScreen';
import { useAction } from '@/lib/useAction';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { focusAfterSend, useMessageSend } from './useMessageSend';

vi.mock('@/lib/phoneScreen', () => ({ onPhone: vi.fn() }));
vi.mock('@/lib/touchScreen', () => ({ onTouchScreen: vi.fn() }));
vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  submitThreadMessage: vi.fn(),
}));

const ANSWER = { pending: null, job: { id: 'job-2' } } as unknown as ThreadMessageResultApi;
const OFFLINE = new APIError('NETWORK_ERROR', 'Failed to fetch');
const draft = {
  capture: () => ({ value: 'Why keep the files?' }),
  acknowledge: () => {},
  restore: () => {},
} as never;
const files = { whileSending: <T,>(request: Promise<T>) => request, reset: () => {} } as never;

/** A chat whose stopped run has Retry until the turn that it starts is drawn. */
function Chat() {
  const box = useRef<HTMLTextAreaElement>(null);
  const [drawn, setDrawn] = useState(false);
  const action = useAction<'draft' | 'retry'>();
  const { send, sendOwn, waiting } = useMessageSend<'retry'>({
    action,
    threadId: 'thread',
    queue: { apply: () => {} },
    draft,
    files,
    box,
    blocked: false,
    compose: () => ({}),
    onSent: () => setDrawn(true),
  });
  const sending = Boolean(action.busy);
  return (
    <div role="region" aria-label="Task progress" tabIndex={0}>
      <input aria-label="Title" />
      {drawn ? null : (
        <button
          aria-disabled={sending}
          onClick={() => void sendOwn('retry', { prompt: 'Again' }, 'retry:1')}
        >
          Retry
        </button>
      )}
      <textarea ref={box} aria-label="Message" />
      <button
        disabled={sending}
        onClick={() => {
          focusAfterSend(box.current);
          void send();
        }}
      >
        Send
      </button>
      {waiting ? <button onClick={waiting.takeBack}>Edit</button> : null}
    </div>
  );
}

const answered = () => {
  const answer = deferred<ThreadMessageResultApi>();
  vi.mocked(submitThreadMessage).mockReturnValueOnce(answer.promise);
  return answer;
};
const button = (name: string) => screen.getByRole('button', { name });
const box = () => screen.getByRole('textbox', { name: 'Message' });
const title = () => screen.getByRole('textbox', { name: 'Title' });
const region = () => screen.getByRole('region', { name: 'Task progress' });

async function press(name: string) {
  await act(async () => {
    button(name).focus();
    button(name).click();
  });
}

beforeEach(() => {
  vi.mocked(submitThreadMessage).mockReset().mockResolvedValue(ANSWER);
  vi.mocked(onPhone).mockReturnValue(false);
  vi.mocked(onTouchScreen).mockReturnValue(false);
  render(<Chat />);
});

it.each([
  [false, box],
  [true, region],
])('moves from Send as that is disabled (touch screen: %s)', async (touch, place) => {
  vi.mocked(onTouchScreen).mockReturnValue(touch);
  const answer = answered();
  await press('Send');
  expect(place()).toHaveFocus();
  act(() => title().focus());
  await act(async () => answer.resolve(ANSWER));
  expect(title()).toHaveFocus();
});

it.each([
  ['a laptop', false, false, box],
  ['a narrow window', true, false, box],
  ['a tablet', false, true, box],
  ['a phone', true, true, region],
])('goes from the box with its keyboard only on a phone: %s', (_, phone, touch, place) => {
  vi.mocked(onPhone).mockReturnValue(phone);
  vi.mocked(onTouchScreen).mockReturnValue(touch);
  box().focus();
  focusAfterSend(box());
  expect(place()).toHaveFocus();
});

it('stays on Retry while it is held, and moves to the box as its card goes', async () => {
  const answer = answered();
  await press('Retry');
  expect(button('Retry')).toHaveFocus();
  await act(async () => answer.resolve(ANSWER));
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
  expect(box()).toHaveFocus();
});

it('stays where the reader went while Retry was held', async () => {
  const answer = answered();
  await press('Retry');
  act(() => title().focus());
  await act(async () => answer.resolve(ANSWER));
  expect(title()).toHaveFocus();
});

it('stays on a Retry that was refused', async () => {
  const answer = answered();
  await press('Retry');
  await act(async () => answer.reject(new Error('refused')));
  expect(button('Retry')).toHaveFocus();
});

it('moves from Edit when the message goes, and to the box when it is taken back', async () => {
  vi.mocked(submitThreadMessage).mockRejectedValueOnce(OFFLINE);
  await press('Send');
  act(() => button('Edit').focus());
  const answer = answered();
  await act(async () => readAnswered());
  expect(box()).toHaveFocus();
  await act(async () => answer.reject(OFFLINE));

  // Also on a touch screen: the reader asked for the text.
  vi.mocked(onTouchScreen).mockReturnValue(true);
  await press('Edit');
  expect(box()).toHaveFocus();
});

it('leaves a reader alone when a message that waited goes', async () => {
  vi.mocked(submitThreadMessage).mockRejectedValueOnce(OFFLINE);
  await press('Send');
  act(() => box().blur());
  await act(async () => readAnswered());
  expect(submitThreadMessage).toHaveBeenCalledTimes(2);
  expect(document.body).toHaveFocus();
});
